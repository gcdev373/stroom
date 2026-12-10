"""Entity-centric views: every entity ordered by how many open findings relate to it; one entity's page with what is open
(about it / in an incident that involves it / context) and, below, what was closed before."""

import shutil

import pytest

from incident_helpers import USER, make_client
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.trawl import Trawler

slow = pytest.mark.slow


@pytest.fixture(scope="module")
def world(tmp_path_factory, entity_map):
    data_dir = tmp_path_factory.mktemp("data")
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(data_dir / "events.parquet")
    Trawler(entity_map).run(data_dir / "events.parquet", data_dir)
    return data_dir


@pytest.fixture()
def client(world, entity_map, tmp_path):
    copy = tmp_path / "data"
    shutil.copytree(world, copy)
    return make_client(copy, entity_map, tmp_path, MockEngine())


def _list(client, **params):
    return client.get("/api/entity-views", params=params).json()


def _page(client, kind, name):
    return client.get(f"/api/entity-views/{kind}/{name}")


@slow
def test_entities_are_ordered_by_how_many_open_findings_relate_to_them(client):
    entities = _list(client)["entities"]
    assert entities and all(e["open"] > 0 for e in entities)
    keys = [(-e["open"], -e["top_concern"], -e["top_score"]) for e in entities]
    assert keys == sorted(keys)
    assert {"user", "machine", "system", "feed"} <= {e["kind"] for e in entities}


@slow
def test_the_list_can_be_narrowed_by_kind_and_by_name(client):
    machines = _list(client, kind="machine")["entities"]
    assert machines and {e["kind"] for e in machines} == {"machine"}
    named = _list(client, q="wks-04")["entities"]
    assert [e["name"] for e in named] == ["wks-0412"]
    kinds = {k["kind"]: k["with_open"] for k in _list(client)["kinds"]}
    assert kinds["machine"] == len(machines) and set(kinds) >= {"user", "system", "feed", "server", "department"}


@slow
def test_a_machine_in_an_attack_sees_the_whole_attack_as_an_incident_that_involves_it(client):
    page = _page(client, "machine", "wks-0412").json()
    c = page["counts"]
    assert c["open"] == c["about"] + c["incident"] + c["earlier"]                              # context is not "open"
    attack = next(g for g in page["groups"] if "scanned" in g["headline"])
    assert attack["tier"] == "about" and attack["size"] == len(attack["findings"]) > 10
    assert {"about", "incident"} <= {f["tier"] for f in attack["findings"]}
    other = _page(client, "machine", "srv-fin-01").json()      # a target of the same attack, with no finding of its own
    assert any("scanned" in g["headline"] for g in other["groups"] if g["tier"] in ("about", "incident"))


@slow
def test_a_finding_that_only_touches_an_entity_is_context_and_says_why(client):
    page = _page(client, "machine", "wks-0412").json()
    context = [g for g in page["groups"] if g["tier"] == "context"]
    assert context and all(f["tier"] == "context" and f["why"] for g in context for f in g["findings"])
    assert all(f["state"] == "open" for g in context for f in g["findings"])
    listed = next(e for e in _list(client)["entities"] if e["name"] == "wks-0412")
    c = page["counts"]
    assert listed["open"] == c["about"] + c["incident"] + c["earlier"]                  # context does not count


@slow
def test_a_feeds_silence_is_context_for_the_findings_it_blinded(client):
    page = _page(client, "feed", "FEED-NET").json()
    assert page["counts"]["about"] >= 1
    blinded = [f for g in page["groups"] for f in g["findings"] if "not fully visible" in f["why"]]
    assert blinded and all(f["tier"] == "context" and f["source_health"] == "degraded" for f in blinded)


@slow
def test_closing_an_incident_moves_its_findings_into_the_history_with_who_and_why(client):
    incident = next(i for i in client.get("/api/incidents").json() if i.get("actor") == "u0712")
    sid = client.post(f"/api/incidents/{incident['incident_id']}/sessions", headers=USER).json()["session_id"]
    assert _page(client, "user", "u0712").json()["counts"]["open"] >= 1
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    dims = {d["column"]: d["value"] for d in options["dimensions"]}
    scope = [{"column": "user_id", "value": dims["user_id"]}, {"column": "client_ip", "value": dims["client_ip"]}]
    said = client.post(f"/api/sessions/{sid}/new-normal/evaluate", headers=USER, json={"scope": scope}).json()
    closed = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_new_normal", "rationale": "Finance month-end processing, as every month",
        "rule": {"scope": scope, "level": said["level"], "weekdays": said["chosen"]["weekdays"],
                 "hours": said["chosen"]["hours"]}})
    assert closed.status_code == 200
    after = _page(client, "user", "u0712").json()
    assert after["counts"]["open"] == 0 and after["counts"]["closed"] >= 1
    entry = after["history"][0]
    assert entry["state"] == "closed" and entry["closure"]["user"] == "analyst1"
    assert entry["closure"]["rationale"] == "Finance month-end processing, as every month" and entry["closure"]["rule_id"]
    assert not any(e["name"] == "u0712" for e in _list(client)["entities"])                 # nothing open: off the list
    assert any(e["name"] == "u0712" for e in _list(client, include_quiet=True)["entities"])


@slow
def test_escalating_closes_nothing_so_the_entity_stays_open(client):
    incident = next(i for i in client.get("/api/incidents").json() if i.get("actor") == "u0712")
    sid = client.post(f"/api/incidents/{incident['incident_id']}/sessions", headers=USER).json()["session_id"]
    before = _page(client, "user", "u0712").json()["counts"]["open"]
    client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "escalate", "rationale": "Watching this one for a week", "rule": {}})
    page = _page(client, "user", "u0712").json()
    assert page["counts"]["open"] == before and [n["label"] for n in page["notes"]] == ["watch"]


@slow
def test_an_unknown_entity_is_a_404_and_a_quiet_one_is_an_empty_page(client):
    assert _page(client, "machine", "no-such-machine").status_code == 404
    page = _page(client, "user", "u0001").json()               # in the estate, never the subject of a finding
    assert page["groups"] == [] and page["counts"]["open"] == 0 and page["history"] == []



@slow
def test_an_incident_page_lists_what_it_involves_and_each_has_an_entity_page(client):
    incident = next(i for i in client.get("/api/incidents").json() if "scanned" in i["headline"])
    view = client.get(f"/api/incidents/{incident['incident_id']}").json()
    assert "machine:wks-0412" in view["centres"] and len(view["centres"]) >= 3
    for node in view["centres"]:
        kind, name = node.split(":", 1)
        assert _page(client, kind, name).status_code == 200, node

