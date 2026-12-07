"""The decision panel: every option says what it tolerates and names every dimension it is about; the analyst can tick
dimensions in and out and get a fresh sentence; the other outcomes are explained the same way; and a question to the
assistant gets an answer the page can show."""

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


def _evaluate(client, sid, scope, **extra):
    return client.post(f"/api/sessions/{sid}/new-normal/evaluate", headers=USER, json={"scope": scope, **extra})


@slow
def test_the_options_offer_every_dimension_to_tick_and_say_who_and_against_what(client):
    _, sid = _session(client, actor="u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    columns = {d["column"] for d in options["dimensions"]}
    assert {"user_id", "client_ip", "system"} <= columns
    for c in options["candidates"]:
        assert " doing " not in c["tolerated"]
        assert c["tolerated"].startswith(("up to", "events", "at least"))


@slow
def test_ticking_dimensions_gives_a_fresh_sentence_for_that_combination(client):
    _, sid = _session(client, actor="u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    dims = {d["column"]: d["value"] for d in options["dimensions"]}
    user = {"column": "user_id", "value": dims["user_id"]}
    app = {"column": "system", "value": dims["system"]}
    both = _evaluate(client, sid, [user, app]).json()
    alone = _evaluate(client, sid, [user]).json()
    assert f"by {user['value']}" in both["tolerated"] and f"against {app['value']}" in both["tolerated"]
    assert f"by {user['value']}" in alone["tolerated"] and "against any application" in alone["tolerated"]
    assert both["scope"] == [user, app] and both["preview"] and both["unit"]
    # The analyst's own level and days replace the defaults, and the sentence follows.
    own = _evaluate(client, sid, [user, app], custom={"level": 6, "weekdays": [3], "hours": [7, 15]}).json()
    assert "up to 6 " in own["tolerated"] and "on Wednesdays, 07:00-15:59" in own["tolerated"] and own["level"] == 6
    assert _evaluate(client, sid, []).status_code == 422


@slow
def test_a_scope_of_three_things_can_be_recorded(client):
    _, sid = _session(client, actor="u0712")
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    dims = {d["column"]: d["value"] for d in options["dimensions"]}
    scope = [{"column": c, "value": dims[c]} for c in ("user_id", "client_ip", "system")]
    said = _evaluate(client, sid, scope).json()
    done = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_new_normal", "rationale": "Month-end close, every month",
        "rule": {"scope": scope, "level": said["level"], "weekdays": said["chosen"]["weekdays"],
                 "hours": said["chosen"]["hours"]}})
    assert done.status_code == 200
    rule = client.get(f"/api/rules/{done.json()['artefact']['rule_id']}").json()
    assert len(rule["nodes"]) == 3 and f"against {dims['system']}" in rule["summary"]


@slow
def test_a_feed_finding_offers_the_feed_and_says_so_in_the_same_grammar(client):
    gap = next(g for g in client.get("/api/overview").json()["data_gaps"]["periods"] if g["feed"] == "FEED-NET")
    sid = client.post(f"/api/incidents/{gap['incident_id']}/sessions", headers=USER).json()["session_id"]
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    assert any(d["column"] == "feed" for d in options["dimensions"])
    feed = next(c for c in options["candidates"] if c["kind"] == "feed")
    assert "from the feed FEED-NET arriving up to" in feed["tolerated"] and "late" in feed["tolerated"]
    assert feed["still_alerts"].startswith("anything arriving later than that")
    again = _evaluate(client, sid, feed["scope"]).json()
    assert "FEED-NET" in again["tolerated"] and again["level_kind"] == "delay"


@slow
def test_every_other_outcome_says_what_it_tolerates_and_what_still_alerts(client):
    _, sid = _session(client, actor="u0712")
    for decision in ("benign_expected", "benign_one_off", "data_quality", "escalate", "unsure"):
        said = client.post(f"/api/sessions/{sid}/outcome/explain", headers=USER,
                           json={"decision": decision, "rule": {}}).json()
        assert said["tolerated"] and said["still_alerts"], decision
    expected = client.post(f"/api/sessions/{sid}/outcome/explain", headers=USER,
                           json={"decision": "benign_expected", "rule": {}}).json()
    assert expected["rule"]["ceiling"] > 0 and " doing " not in expected["tolerated"]
    own = client.post(f"/api/sessions/{sid}/outcome/explain", headers=USER,
                      json={"decision": "benign_expected", "rule": {"ceiling": 99}}).json()
    assert "up to 99 " in own["tolerated"]


@slow
def test_a_question_is_answered_and_the_answer_comes_back_with_it(client):
    _, sid = _session(client, actor="u0712")
    view = client.post(f"/api/sessions/{sid}/ask", headers=USER, json={"question": "Are these all one department?"}).json()
    assert view["conversation"][-1]["question"] == "Are these all one department?"
    assert view["conversation"][-1]["answer"] and not view["conversation"][-1]["error"]
    assert view["assessment"]["answer"] == view["conversation"][-1]["answer"]
    # A plain refresh is not a question and adds nothing to the conversation.
    again = client.post(f"/api/sessions/{sid}/ask", headers=USER, json={}).json()
    assert len(again["conversation"]) == 1 and again["assessment"]["answer"] is None

