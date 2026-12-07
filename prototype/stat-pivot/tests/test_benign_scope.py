"""One set of ticked dimensions drives every benign outcome: the new normal, expected behaviour and a one-off are all
scoped by what is ticked, say what they tolerate in the same words, and are recorded as scoped rules. The other
outcomes (escalate, data quality, not sure) are not blocked by any of it."""

import shutil

import pytest

from incident_helpers import USER, make_client
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.state import DECISIONS
from statpivot.trawl import Trawler, exclusions_from_rules
from statpivot.words import benign_outcomes

slow = pytest.mark.slow
USER_ITEM = {"column": "user_id", "value": "u0018"}
APP_ITEM = {"column": "system", "value": "HR Portal"}
MACHINE_ITEM = {"column": "client_ip", "value": "10.1.2.3"}
FINDING = {"bucket": "2026-11-11T00:00:00", "entity_dim": "user", "entity": "u0018"}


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


def _session(client, **match):
    incident = next(i for i in client.get("/api/incidents").json() if all(i.get(k) == v for k, v in match.items()))
    return incident, client.post(f"/api/incidents/{incident['incident_id']}/sessions", headers=USER).json()["session_id"]


def _scope_of(client, sid, *columns):
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    dims = {d["column"]: d["value"] for d in options["dimensions"]}
    return dims, [{"column": c, "value": dims[c]} for c in columns]


def test_the_outcomes_are_listed_in_the_order_the_panel_shows_them():
    assert list(DECISIONS)[:3] == ["benign_new_normal", "benign_expected", "benign_one_off"]
    assert set(DECISIONS) == {"benign_new_normal", "benign_expected", "benign_one_off", "data_quality", "escalate",
                              "unsure"}


def test_a_one_off_is_left_out_of_the_baseline_of_what_is_ticked_that_has_one():
    said = {"tolerated": "up to 6 searches a day", "still_alerts": "anything more"}
    out = benign_outcomes(FINDING, [USER_ITEM, APP_ITEM, MACHINE_ITEM], ["user_id", "client_ip", "system"], said,
                          "searches", True)
    one_off = out["benign_one_off"]
    assert one_off["problem"] is None and "user u0018 and application HR Portal" in one_off["tolerated"]
    assert "machine" not in one_off["tolerated"].split("learned from for")[1]      # a machine has no baseline
    assert out["benign_new_normal"]["tolerated"] == said["tolerated"] == out["benign_expected"]["tolerated"]


def test_a_machine_or_a_department_alone_cannot_be_a_one_off():
    said = {"tolerated": "t", "still_alerts": "s"}
    out = benign_outcomes(FINDING, [MACHINE_ITEM], ["client_ip"], said, "events", True)
    assert out["benign_one_off"]["problem"] and "baselines are kept for" in out["benign_one_off"]["problem"]
    assert out["benign_new_normal"]["problem"] is None


def test_activity_that_stopped_cannot_be_a_new_normal_but_can_be_a_one_off():
    said = {"tolerated": "t", "still_alerts": "s"}
    out = benign_outcomes(FINDING, [APP_ITEM], ["system"], said, "searches", False)
    assert "nothing to tolerate" in out["benign_new_normal"]["problem"] and out["benign_one_off"]["problem"] is None


@slow
def test_the_evaluation_carries_every_benign_outcome_for_the_ticked_scope(client):
    _, sid = _session(client, actor="u0712")
    dims, scope = _scope_of(client, sid, "user_id", "system")
    got = client.post(f"/api/sessions/{sid}/new-normal/evaluate", headers=USER, json={"scope": scope}).json()
    assert set(got["outcomes"]) == set(DECISIONS)       # all six, each for the ticked scope
    assert f"against {dims['system']}" in got["outcomes"]["benign_expected"]["tolerated"]
    assert f"user {dims['user_id']}" in got["outcomes"]["benign_one_off"]["tolerated"]


@slow
def test_expected_behaviour_chosen_with_ticks_is_a_scoped_capped_rule_marked_as_expected(client):
    incident, sid = _session(client, actor="u0712")
    dims, scope = _scope_of(client, sid, "user_id", "system")
    said = client.post(f"/api/sessions/{sid}/new-normal/evaluate", headers=USER, json={"scope": scope}).json()
    done = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_expected", "rationale": "This is the month-end routine",
        "rule": {"scope": scope, "level": said["level"], "weekdays": said["chosen"]["weekdays"],
                 "hours": said["chosen"]["hours"], "level_kind": "daily"}})
    assert done.status_code == 200 and done.json()["closure"]["incident_id"] == incident["incident_id"]
    rule = client.get(f"/api/rules/{done.json()['artefact']['rule_id']}").json()
    assert rule["kind"] == "new_normal" and rule["body"]["basis"] == "expected"
    assert rule["summary"].startswith("Expected behaviour:") and f"against {dims['system']}" in rule["summary"]


@slow
def test_a_scoped_one_off_is_filed_under_the_thing_with_a_baseline_and_excludes_each_of_them(client):
    _, sid = _session(client, actor="u0712")
    dims, scope = _scope_of(client, sid, "user_id", "client_ip", "system")
    done = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_one_off", "rationale": "A one-off data load", "rule": {"scope": scope}})
    assert done.status_code == 200 and done.json()["artefact"]["kind"] == "baseline_exclusion"
    rule = client.get(f"/api/rules/{done.json()['artefact']['rule_id']}").json()
    assert rule["body"]["entity_dim"] == "user" and rule["body"]["entity"] == dims["user_id"]
    assert rule["summary"].startswith("One-off left out of the baseline of user")
    made = exclusions_from_rules([{"rule_id": "r", **rule["body"]}])
    assert {(e.entity_dim, e.entity) for e in made} == {("user", dims["user_id"]), ("system", dims["system"])}


@slow
def test_a_one_off_with_only_a_machine_ticked_is_refused(client):
    _, sid = _session(client, actor="u0712")
    _, scope = _scope_of(client, sid, "client_ip")
    refused = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_one_off", "rationale": "A one-off data load", "rule": {"scope": scope}})
    assert refused.status_code == 422 and "baselines are kept for" in refused.json()["detail"]
    assert client.get("/api/closed").json() == []


@slow
def test_escalate_and_the_other_outcomes_never_need_a_scope(client):
    _, sid = _session(client, actor="u0712")
    watched = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "escalate", "rationale": "Watching this one for a week", "rule": {}})
    assert watched.status_code == 200 and watched.json()["artefact"]["label"] == "watch"
    assert client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "unsure", "rationale": "Not sure yet, will ask them", "rule": {}}).status_code == 200


@slow
def test_activity_that_stopped_still_offers_its_own_entity_to_tick(client):
    incident = next(i for i in client.get("/api/incidents").json() if "HR Portal has sent no Search" in i["headline"])
    sid = client.post(f"/api/incidents/{incident['incident_id']}/sessions", headers=USER).json()["session_id"]
    options = client.get(f"/api/sessions/{sid}/new-normal?quick=true", headers=USER).json()
    assert options["candidates"] == [] and [d["column"] for d in options["dimensions"]] == ["system"]
    got = client.post(f"/api/sessions/{sid}/new-normal/evaluate", headers=USER,
                      json={"scope": [{"column": "system", "value": "HR Portal"}]}).json()
    assert got["outcomes"]["benign_one_off"]["problem"] is None
    assert "nothing to tolerate" in got["outcomes"]["benign_new_normal"]["problem"]

