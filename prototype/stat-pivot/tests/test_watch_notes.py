"""Escalate and data quality follow the ticked dimensions: a watch note goes on EVERY ticked entity (each with the
analyst's reason and the incident it came from), a ticked feed is the one a source-quality problem is recorded against,
and each entity shows its notes on its own page and in the graph."""

import shutil

import pytest

from incident_helpers import USER, make_client
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.trawl import Trawler
from statpivot.words import data_quality_said, escalate_said, outcomes_for

slow = pytest.mark.slow
USER_ITEM = {"column": "user_id", "value": "u0018"}
APP_ITEM = {"column": "system", "value": "HR Portal"}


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


def test_the_escalate_sentence_names_every_ticked_entity_and_does_not_oversell():
    said = escalate_said([USER_ITEM, APP_ITEM])
    assert "user u0018 and application HR Portal" in said["still_alerts"] and "each of these gets" in said["still_alerts"]
    assert "does not raise an alert by itself" in said["still_alerts"] and "problem" not in said
    assert escalate_said([])["problem"]


def test_a_ticked_feed_is_what_a_data_quality_note_names():
    out = outcomes_for({"entity_dim": "user", "entity": "u1", "bucket": "2026-11-11T00:00:00"},
                       [USER_ITEM, {"column": "feed", "value": "FEED-IDP"}], ["user_id", "feed"],
                       {"tolerated": "t", "still_alerts": "s"}, "events", True)
    assert "the feed FEED-IDP" in out["data_quality"]["tolerated"] and out["data_quality"]["problem"] is None
    nothing = data_quality_said(None)
    assert nothing["problem"] and "Tick the feed" in nothing["problem"]


@slow
def test_escalating_with_two_things_ticked_puts_a_note_on_each_with_the_reason_and_the_incident(client):
    incident, sid = _session(client, actor="u0712")
    dims, scope = _scope_of(client, sid, "user_id", "system")
    done = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "escalate", "rationale": "Odd for month-end, asking Finance", "rule": {"scope": scope}})
    assert done.status_code == 200 and len(done.json()["artefact"]["annotation_ids"]) == 2
    for kind, name in (("user", dims["user_id"]), ("system", dims["system"])):
        page = client.get(f"/api/entities/{kind}/{name}").json()
        assert [n["label"] for n in page["notes"]] == ["watch"]
        assert page["notes"][0]["note"] == "Odd for month-end, asking Finance"
        assert page["notes"][0]["incident_id"] == incident["incident_id"]
    graph = client.get("/api/graph", params={"centre": f"user:{dims['user_id']}"}).json()
    assert next(n for n in graph["nodes"] if n["id"] == f"user:{dims['user_id']}")["notes"] == 1


@slow
def test_escalating_with_one_unrelated_thing_ticked_watches_that_not_the_finding_entity(client):
    _, sid = _session(client, actor="u0712")
    dims, scope = _scope_of(client, sid, "system")
    client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "escalate", "rationale": "Watching the application", "rule": {"scope": scope}})
    assert len(client.get(f"/api/entities/system/{dims['system']}").json()["notes"]) == 1
    assert client.get(f"/api/entities/user/{dims['user_id']}").json()["notes"] == []


@slow
def test_with_nothing_ticked_escalate_still_watches_the_findings_own_entity(client):
    _, sid = _session(client, actor="u0712")
    client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "escalate", "rationale": "Watching this user", "rule": {}})
    assert len(client.get("/api/entities/user/u0712").json()["notes"]) == 1


@slow
def test_a_repeated_escalation_adds_no_second_note_on_any_entity(client):
    _, sid = _session(client, actor="u0712")
    dims, scope = _scope_of(client, sid, "user_id", "system")
    body = {"decision": "escalate", "rationale": "Odd for month-end", "rule": {"scope": scope}}
    client.post(f"/api/sessions/{sid}/decision", headers=USER, json=body)
    again = client.post(f"/api/sessions/{sid}/decision", headers=USER, json=body).json()
    assert again.get("duplicate")
    assert len(client.get(f"/api/entities/user/{dims['user_id']}").json()["notes"]) == 1
    assert len(client.get(f"/api/entities/system/{dims['system']}").json()["notes"]) == 1


@slow
def test_a_data_quality_problem_is_recorded_against_the_ticked_feed(client):
    gap = next(g for g in client.get("/api/overview").json()["data_gaps"]["periods"] if g["feed"] == "FEED-NET")
    sid = client.post(f"/api/incidents/{gap['incident_id']}/sessions", headers=USER).json()["session_id"]
    done = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "data_quality", "rationale": "The collector was restarted that evening",
        "rule": {"scope": [{"column": "feed", "value": "FEED-NET"}]}})
    assert done.status_code == 200 and done.json()["artefact"]["entity"] == "FEED-NET"
    notes = client.get("/api/entities/feed/FEED-NET").json()["notes"]
    assert [n["label"] for n in notes] == ["source_quality_issue"]


@slow
def test_the_evaluation_says_what_escalate_and_data_quality_would_do_for_the_ticks(client):
    _, sid = _session(client, actor="u0712")
    dims, scope = _scope_of(client, sid, "user_id", "system")
    got = client.post(f"/api/sessions/{sid}/new-normal/evaluate", headers=USER, json={"scope": scope}).json()
    said = got["outcomes"]["escalate"]["still_alerts"]
    assert f"user {dims['user_id']} and application {dims['system']}" in said
    assert got["outcomes"]["data_quality"]["problem"] and got["outcomes"]["unsure"]["problem"] is None

