"""The whole flow over the API: advice, record, the incident closes at once, a re-trawl keeps it closed, and the
rule can be revoked. (Scope narrowness is in test_new_normal_scope.py.)"""

import shutil

import pytest

from incident_helpers import USER, make_client
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.trawl import Trawler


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


def open_session(client, actor):
    incident = next(i for i in client.get("/api/incidents").json() if i["actor"] == actor)
    session = client.post(f"/api/incidents/{incident['incident_id']}/sessions", headers=USER).json()
    return incident, session["session_id"]


def record(client, session_id, option, level=None):
    chosen = option["windows"][option["window"]]
    return client.post(f"/api/sessions/{session_id}/decision", headers=USER, json={
        "decision": "benign_new_normal", "rationale": "Finance month-end processing, now routine",
        "rule": {"scope": option["scope"], "level": level or option["level"], "weekdays": chosen["weekdays"],
                 "hours": chosen["hours"], "expires_days": 90}})


@pytest.mark.slow
def test_the_form_is_prefilled_with_advice_a_level_and_working_hours(client, entity_map):
    _, sid = open_session(client, "u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    advice, chosen = options["advice"], options["candidates"][options["advice"]["choice"]]
    assert chosen["kind"] == "pair" and advice["window"] == "working_hours"
    assert options["working_hours"] == entity_map.working_hours
    assert chosen["level"] >= 1 and options["margin"] == 0.2
    # The preview looks back over four weeks at what the rule would have covered, counting what the level counts: this
    # finding is 9 Creates, so the level is Creates a day (11). The busiest earlier day had 3 Creates; the user's views and
    # searches, which used to be mixed in (14 "events"), are not Creates and no longer inflate it.
    preview = options["preview"]
    assert preview["busiest_day"] == 3 and preview["days_over_level"] == 0 and preview["active_days"] >= 8


@pytest.mark.slow
def test_a_decision_closes_the_whole_incident_at_once_and_a_retrawl_keeps_it_closed(client):
    incident, sid = open_session(client, "u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    outcome = record(client, sid, options["candidates"][options["advice"]["choice"]])
    assert outcome.status_code == 200, outcome.text
    body = outcome.json()
    assert body["artefact"]["kind"] == "new_normal" and body["closure"]["incident_id"] == incident["incident_id"]
    assert set(body["closure"]["finding_ids"]) == set(incident["finding_ids"])      # the whole incident
    # Closed immediately, before any re-trawl.
    assert incident["incident_id"] not in {i["incident_id"] for i in client.get("/api/incidents").json()}
    closed = client.get("/api/closed").json()
    assert closed[0]["incident_id"] == incident["incident_id"] and closed[0]["active"]
    assert closed[0]["summary"].startswith("New normal: up to") and "by u0712" in closed[0]["summary"]
    assert client.post("/api/retrawl", headers=USER).status_code == 200
    assert incident["actor"] not in {i["actor"] for i in client.get("/api/incidents").json()}


@pytest.mark.slow
def test_revoking_the_rule_reopens_the_incident(client):
    incident, sid = open_session(client, "u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    body = record(client, sid, options["candidates"][options["advice"]["choice"]]).json()
    client.post("/api/retrawl", headers=USER)
    assert client.post(f"/api/rules/{body['artefact']['rule_id']}/revoke", headers=USER,
                       json={"reason": "Not a lasting change after all"}).status_code == 200
    client.post("/api/retrawl", headers=USER)
    assert incident["actor"] in {i["actor"] for i in client.get("/api/incidents").json()}
    assert not client.get("/api/closed").json()[0]["active"]


@pytest.mark.slow
def test_a_decision_without_a_scope_is_refused_and_closes_nothing(client):
    _, sid = open_session(client, "u0712")
    refused = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_new_normal", "rationale": "Finance month-end, as every month", "rule": {"level": 10}})
    assert refused.status_code == 422 and "about" in refused.json()["detail"]
    assert client.get("/api/closed").json() == []
