"""Attack chains: one incident per attack, the sequence as the story, in kill-chain order."""

import pytest

from security_helpers import find_chain, trawl_world
from statpivot import world


@pytest.fixture(scope="module")
def world_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("data")


@pytest.fixture(scope="module")
def trawled(world_dir, entity_map):
    return trawl_world(world_dir, entity_map)


@pytest.mark.slow
def test_the_scan_chain_is_one_incident_in_kill_chain_order(trawled):
    _, incidents, _ = trawled
    doc = find_chain(incidents, scanner="wks-0412")
    assert doc["category"] == "security" and doc["concern_level"] == 5
    assert [s["stage"] for s in doc["chain"]["stages"]] == [
        "Reconnaissance", "Credential access", "Execution", "Detection"]
    assert doc["chain"]["targets"] == ["srv-fin-01"]
    assert doc["chain"]["account"]["user"] == "svc-backup" and doc["chain"]["account"]["failures"] == 3
    assert doc["chain"]["account"]["from"] == "wks-0412"       # the logon came from the scanner
    assert set(doc["chain"]["commands"]) == {"whoami", "net", "certutil", "powershell", "sc"}
    assert doc["chain"]["exfil"]["to"] == world.EXFIL_IP
    assert doc["finding_count"] >= 10
    assert "wks-0412 scanned 602 ports on srv-fin-01" in doc["headline"]
    assert "svc-backup then logged on from wks-0412" in doc["headline"]


@pytest.mark.slow
def test_the_idss_lateness_is_reported_with_the_chain(trawled):
    _, incidents, _ = trawled
    doc = find_chain(incidents, scanner="wks-0412")
    assert doc["chain"]["alert"]["late_minutes"] >= 20
    assert "reconnaissance" in doc["chain"]["alert"]["what"].lower()
    assert "minutes late" in " ".join(doc["facts"])


@pytest.mark.slow
def test_the_spray_is_one_incident_ending_in_a_new_source_success(trawled):
    _, incidents, _ = trawled
    doc = find_chain(incidents, spray="203.0.113.77")
    assert doc["category"] == "security" and doc["chain"]["spray"]["accounts"] == 25
    assert doc["chain"]["account"]["user"] == "u0233" and doc["chain"]["account"]["from"] == "203.0.113.77"
    assert "tried 25 accounts" in doc["headline"] and "u0233 then logged on" in doc["headline"]


@pytest.mark.slow
def test_chains_outrank_the_rest_and_are_not_merged_with_each_other_or_the_business_stories(trawled):
    _, incidents, _ = trawled
    scan, spray = find_chain(incidents, scanner="wks-0412"), find_chain(incidents, spray="203.0.113.77")
    assert scan["incident_id"] != spray["incident_id"]
    assert incidents[0]["doc"]["incident_id"] == scan["incident_id"]
    assert any(i["doc"].get("actor") == "u0117" and i["doc"]["concern_level"] >= 4 for i in incidents)
    reporting = next(i["doc"] for i in incidents if i["doc"]["primary"]["entity"] == "Reporting")
    assert reporting["shape"] == "broad" and reporting["category"] == "service_usage"


@pytest.mark.slow
def test_a_chain_can_be_assessed_and_the_assessment_judges_it_as_concerning(trawled, world_dir, entity_map, tmp_path):
    """Regression: the assessment path must handle the host/address entity dimensions the chain introduces, and
    must not offer a routine change as the explanation for a compromise."""
    from incident_helpers import USER, make_client, wait_for_assessment
    from statpivot.mock_engine import MockEngine

    client = make_client(world_dir, entity_map, tmp_path, MockEngine())
    for chain_key in ({"scanner": "wks-0412"}, {"spray": "203.0.113.77"}):
        incident = next(i for i in client.get("/api/incidents").json()
                        if i.get("chain") and (
                            (chain_key.get("scanner") and (i["chain"].get("scanner") or {}).get("host")
                             == chain_key["scanner"])
                            or (chain_key.get("spray") and (i["chain"].get("spray") or {}).get("address")
                                == chain_key["spray"])))
        client.post(f"/api/incidents/{incident['incident_id']}/assessment", headers=USER)
        status = wait_for_assessment(client, incident["incident_id"])
        assert status["status"] == "done", status.get("error")
        hypotheses = {h["id"]: h for h in status["assessment"]["hypotheses"]}
        assert hypotheses["h2"]["kind"] == "concerning" and hypotheses["h2"]["status"] == "supported"
        assert not any("release or configuration change" in h["statement"] for h in hypotheses.values())
        assert status["assessment"]["significance"] == "high" or incident["concern_level"] >= 4
        assert status["assessment"]["steps"]                     # it proposes somewhere deeper to look
        view = client.get(f"/api/incidents/{incident['incident_id']}").json()
        assert view["auto_pivots"] and all(not p["error"] for p in view["auto_pivots"])


@pytest.mark.slow
def test_incidents_stay_far_fewer_than_findings(trawled):
    result, incidents, _ = trawled
    assert result.report["incidents"] < result.report["findings"] / 3
    assert len(incidents) == result.report["incidents"]
