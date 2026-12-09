"""A decision over a SELECTION of findings: one reason, one decision, computed from their combined activity, closing
exactly the ones chosen. Whatever was left unticked stays open, as its own incident."""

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


def _incident(client, text):
    return next(i for i in client.get("/api/incidents").json() if text in i["headline"])


def _open(client, ids):
    return client.post("/api/selections", headers=USER, json={"finding_ids": ids})


def _record(client, sid, decision, scope=None, **extra):
    rule = {"scope": scope} if scope else {}
    if scope and decision in ("benign_new_normal", "benign_expected"):
        said = client.post(f"/api/sessions/{sid}/new-normal/evaluate", headers=USER, json={"scope": scope}).json()
        rule.update(level=said["level"], weekdays=said["chosen"]["weekdays"], hours=said["chosen"]["hours"])
    return client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": decision, "rationale": "Dealt with together, as one matter", "rule": {**rule, **extra}})


@slow
def test_a_selection_session_knows_what_it_covers_and_what_it_leaves_open(client):
    attack = _incident(client, "scanned")
    chosen = attack["finding_ids"][:4]
    view = _open(client, chosen).json()
    assert {f["finding_id"] for f in view["selection"]["findings"]} == set(chosen)
    left = view["selection"]["leaves_open"]
    assert len(left) == 1 and left[0]["incident_id"] == attack["incident_id"]
    assert left[0]["findings"] == attack["finding_count"] - 4
    assert client.get("/api/closed").json() == []                          # opening it closes nothing


@slow
def test_escalating_a_selection_closes_nothing_and_watches_each_ticked_entity(client):
    attack = _incident(client, "scanned")
    sid = _open(client, attack["finding_ids"][:3]).json()["session_id"]
    done = _record(client, sid, "escalate", [{"column": "client_ip", "value": "wks-0412"}])
    assert done.status_code == 200 and client.get("/api/closed").json() == []
    assert len(client.get("/api/entities/machine/wks-0412").json()["notes"]) == 1


@slow
def test_a_decision_over_a_selection_closes_exactly_the_chosen_findings(client):
    payroll = _incident(client, "Payroll: new event type")
    chosen, rest = payroll["finding_ids"][:4], payroll["finding_ids"][4:]
    sid = _open(client, chosen).json()["session_id"]
    done = _record(client, sid, "benign_one_off", [{"column": "system", "value": "Payroll"}])
    assert done.status_code == 200
    assert set(done.json()["closure"]["finding_ids"]) == set(chosen)
    incident = next(i for i in client.get("/api/incidents").json() if i["incident_id"] == payroll["incident_id"])
    assert incident["status"] == "open" and incident["closed_count"] == len(chosen)    # still open: the rest is not closed
    view = client.get(f"/api/incidents/{payroll['incident_id']}").json()
    assert view["closed_finding_ids"] == sorted(chosen) and not set(rest) & set(view["closed_finding_ids"])
    assert client.get("/api/closed").json()[0]["finding_ids"] == sorted(chosen)
    page = client.get("/api/entity-views/system/Payroll").json()
    assert {f["finding_id"] for f in page["history"]} >= set(chosen)                   # the closed part is history
    open_now = {f["finding_id"] for g in page["groups"] for f in g["findings"]}
    assert set(rest) & open_now and not set(chosen) & open_now                         # the rest is still open


@slow
def test_the_activity_behind_a_selection_is_the_union_of_its_findings_not_a_double_count(client):
    from statpivot.newnormal import activity, combine

    inc = _incident(client, "u1047")
    store = client.app.state.service.store
    fs = [store.get_finding(f) for f in inc["finding_ids"]]
    with store.cursor() as con:
        each = [sum(r["events"] for r in activity(con, f)) for f in fs]
        both = sum(r["events"] for r in activity(con, combine(fs[0], fs)))
    assert len(fs) >= 2 and max(each) <= both <= sum(each)


@slow
def test_a_selection_can_be_a_new_normal_and_the_rule_covers_what_was_chosen(client):
    inc = _incident(client, "u0712")
    sid = _open(client, inc["finding_ids"]).json()["session_id"]
    options = client.get(f"/api/sessions/{sid}/new-normal?quick=true", headers=USER).json()
    dims = {d["column"]: d["value"] for d in options["dimensions"]}
    scope = [{"column": "user_id", "value": dims["user_id"]}, {"column": "client_ip", "value": dims["client_ip"]}]
    done = _record(client, sid, "benign_new_normal", scope)
    assert done.status_code == 200 and done.json()["artefact"]["kind"] == "new_normal"
    assert set(done.json()["closure"]["finding_ids"]) == set(inc["finding_ids"])


@slow
def test_closed_or_unknown_findings_cannot_be_selected(client):
    inc = _incident(client, "u0712")
    sid = _open(client, inc["finding_ids"]).json()["session_id"]
    _record(client, sid, "benign_one_off", [{"column": "user_id", "value": "u0712"}])
    again = _open(client, inc["finding_ids"])
    assert again.status_code == 422 and "already closed" in again.json()["detail"]
    assert _open(client, ["no-such-finding"]).status_code == 404
    assert client.post("/api/selections", json={"finding_ids": ["x"]}).status_code == 401


@slow
def test_an_incident_says_how_many_of_its_findings_are_closed(client):
    payroll = _incident(client, "Payroll: new event type")
    assert payroll["closed_count"] == 0
    sid = _open(client, payroll["finding_ids"][:3]).json()["session_id"]
    _record(client, sid, "benign_one_off", [{"column": "system", "value": "Payroll"}])
    partly = next(i for i in client.get("/api/incidents").json() if i["incident_id"] == payroll["incident_id"])
    assert partly["closed_count"] == 3 and partly["finding_count"] == payroll["finding_count"]
    # Closing the rest of it, as a whole-incident decision, closes only what is still open: no overlap with the first.
    rest = client.post(f"/api/incidents/{payroll['incident_id']}/sessions", headers=USER).json()["session_id"]
    done = _record(client, rest, "benign_one_off", [{"column": "system", "value": "Payroll"}])
    assert done.status_code == 200 and not set(done.json()["closure"]["finding_ids"]) & set(payroll["finding_ids"][:3])
    assert not any(i["incident_id"] == payroll["incident_id"] for i in client.get("/api/incidents").json())

