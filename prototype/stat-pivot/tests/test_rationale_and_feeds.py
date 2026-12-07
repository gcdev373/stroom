"""The reason is the analyst's; a repeated decision is recorded once; a late feed is the feed's baseline, not a user's;
every option says what it tolerates; the options need no model call; and a rule has a page the graph links to."""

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


def _session(client, **match):
    incident = next(i for i in client.get("/api/incidents").json() if all(i.get(k) == v for k, v in match.items()))
    return incident, client.post(f"/api/incidents/{incident['incident_id']}/sessions", headers=USER).json()["session_id"]


def _record(client, sid, pair, rationale="Finance runs this every month-end", **extra):
    window = pair["windows"][pair["window"]]
    return client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_new_normal", "rationale": rationale,
        "rule": {"scope": pair["scope"], "level": pair["level"], "weekdays": window["weekdays"],
                 "hours": window["hours"], "level_kind": pair["level_kind"], **extra}})


def _gap_session(client, feed):
    gap = next(g for g in client.get("/api/overview").json()["data_gaps"]["periods"] if g["feed"] == feed)
    sid = client.post(f"/api/incidents/{gap['incident_id']}/sessions", headers=USER).json()["session_id"]
    return gap, sid


@slow
def test_a_repeated_decision_is_recorded_once(client):
    _, sid = _session(client, actor="u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    pair = options["candidates"][options["advice"]["choice"]]
    first, second = _record(client, sid, pair).json(), _record(client, sid, pair).json()     # a double click
    assert first["artefact"]["rule_id"] == second["artefact"]["rule_id"] and second.get("duplicate")
    assert len(client.get("/api/rules").json()) == 1 and len(client.get("/api/closed").json()) == 1
    assert len(client.get("/api/decisions").json()) == 1


@slow
def test_the_reason_must_be_the_analysts_own_words(client):
    _, sid = _session(client, actor="u0712")
    pair = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()["candidates"][0]
    for blank in ("", "   ", "ok"):
        refused = _record(client, sid, pair, rationale=blank)
        assert refused.status_code == 422 and "why" in refused.json()["detail"].lower()
    assert client.get("/api/rules").json() == [] and client.get("/api/closed").json() == []


@slow
def test_the_assistant_suggests_settings_but_never_the_reason(client):
    _, sid = _session(client, actor="u0712")
    draft = client.post(f"/api/sessions/{sid}/draft", json={"decision": "benign_new_normal"}, headers=USER).json()["draft"]
    assert draft["rationale"] == ""
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    assert "rationale" not in options["advice"]


@slow
def test_every_option_says_what_it_tolerates_and_what_still_alerts(client):
    _, sid = _session(client, actor="u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    assert options["candidates"]
    for c in options["candidates"]:
        assert c["tolerated"] and c["still_alerts"] and c["unit"] and c["level_kind"] == "daily"


@slow
def test_the_options_come_back_without_asking_the_model(client):
    _, sid = _session(client, actor="u0712")

    class Boom(MockEngine):
        def advise_scope(self, context, candidates):
            raise AssertionError("the model must not be asked for the quick answer")

    client.app.state.service.engine = Boom()
    quick = client.get(f"/api/sessions/{sid}/new-normal?quick=true", headers=USER)
    assert quick.status_code == 200 and quick.json()["candidates"] and quick.json()["advice"]["choice"] >= 0


@slow
def test_a_late_feed_is_a_baseline_of_the_feed_not_of_the_user_and_their_machine(client):
    gap, sid = _gap_session(client, "FEED-NET")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    scopes = [c["scope"] for c in options["candidates"]]
    assert [{"column": "feed", "value": "FEED-NET"}] in scopes
    assert all(item["column"] in ("feed", "device", "client_ip") for scope in scopes for item in scope)
    assert not any(item["column"] == "user_id" for scope in scopes for item in scope)
    feed = next(c for c in options["candidates"] if c["kind"] == "feed")
    assert feed["level_kind"] == "delay" and feed["unit"] == "seconds" and feed["level"] > 1287
    assert "later than that" in feed["still_alerts"]


@slow
def test_a_feed_baseline_is_filed_against_the_feed_and_still_alerts_when_later(client):
    gap, sid = _gap_session(client, "FEED-NET")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    feed = next(c for c in options["candidates"] if c["kind"] == "feed")
    recorded = _record(client, sid, feed, rationale="The supplier batches this feed up every Thursday evening").json()
    rule = client.get(f"/api/rules/{recorded['artefact']['rule_id']}").json()
    assert rule["nodes"] == ["feed:FEED-NET"] and "late" in rule["summary"]
    assert rule["decision"]["rationale"].startswith("The supplier batches")
    assert rule["incident_id"] == gap["incident_id"]
    # Inside the declared delay it is suppressed; anything later would still alert.
    from statpivot.newnormal import rule_applies

    finding = client.app.state.service.store.get_finding(
        client.get(f"/api/incidents/{gap['incident_id']}").json()["incident"]["primary_finding_id"])
    body = {**rule["body"], "weekdays": None, "hours": None}
    with client.app.state.service.store.cursor() as con:
        assert rule_applies(con, finding, body) == "suppressed"
        assert rule_applies(con, finding, {**body, "level": 10}) == "rule_exceeded"
        assert rule_applies(con, finding, {**body, "scope": [{"column": "feed", "value": "FEED-IDP"}]}) is None


@slow
def test_a_rule_has_a_page_with_its_reason_and_the_graph_lists_it_with_a_link(client):
    incident, sid = _session(client, actor="u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    pair = options["candidates"][options["advice"]["choice"]]
    rule_id = _record(client, sid, pair, rationale="Finance close, every month-end").json()["artefact"]["rule_id"]
    page = client.get(f"/api/rules/{rule_id}").json()
    assert page["decision"]["rationale"] == "Finance close, every month-end"
    assert page["incident_id"] == incident["incident_id"]
    assert page["summary"].startswith("New normal for") and page["history"][0]["rule_id"] == rule_id
    listed = client.get("/api/entities/user/u0712").json()["rules"][0]
    assert listed["rule_id"] == rule_id and listed["reason"] == "Finance close, every month-end" and listed["summary"]
    assert client.get("/api/rules/r-nothing").status_code == 404

