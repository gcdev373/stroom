"""An incident is one incident with a core (the event) and background (earlier activity by the same person), presented as
activity groups the analyst can add with one tick. Nothing about which findings are in the incident changes."""

import shutil
from datetime import datetime, timedelta

import pytest

from incident_helpers import USER, make_client
from statpivot.background import background_groups, core_ids
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.trawl import Trawler

slow = pytest.mark.slow
NOV14 = datetime(2026, 11, 14)


def _f(fid, when, kind="new_value", measure="new_object", action="Export", grain="hour", entity="Document Store"):
    return {"finding_id": fid, "bucket": when.isoformat(), "kind": kind, "measure": measure, "action": action,
            "grain": grain, "entity": entity, "entity_dim": "system"}


def test_the_core_is_the_cluster_around_the_primary_and_grows_through_nearby_findings():
    near = [_f("p", NOV14, "off_hours", "count", grain="day"), _f("d", NOV14 + timedelta(days=1), "drift", "count", grain="day")]
    far = [_f(f"o{i}", datetime(2026, 11, 2) + timedelta(days=i)) for i in range(7)]
    assert core_ids(near + far, "p") == ["p", "d"]
    assert core_ids(near, "p") == ["p", "d"]
    # A finding a few hours from the cluster is part of it, and so is one that is only close to that one.
    chain = [_f("a", NOV14), _f("b", NOV14 + timedelta(hours=5)), _f("c", NOV14 + timedelta(hours=10))]
    assert core_ids(chain, "a") == ["a", "b", "c"]
    assert core_ids(chain + [_f("z", NOV14 + timedelta(days=3))], "a") == ["a", "b", "c"]


def test_the_background_is_grouped_by_what_kind_of_thing_it_is_and_labelled_in_words():
    far = [_f(f"o{i}", datetime(2026, 11, 2) + timedelta(days=i)) for i in range(7)]
    other = [_f("v", datetime(2026, 11, 8), "drift", "count", "View", "day")]
    groups = background_groups(far + other + [_f("p", NOV14)], ["p"], "u0117")
    labels = {g["label"]: g for g in groups}
    history = labels["u0117 has a history of exporting things nobody has exported before"]
    assert history["count"] == 7 and history["first"].startswith("2026-11-02") and history["last"].startswith("2026-11-08")
    assert len(groups) == 2 and sum(g["count"] for g in groups) == 8
    assert groups[0]["last"] >= groups[1]["last"]                     # most recent first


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


def _bulk(client):
    return next(i for i in client.get("/api/incidents").json() if "u0117" in i["headline"])


@slow
def test_the_overnight_export_is_one_incident_whose_core_is_the_night_and_whose_history_is_background(client):
    inc = _bulk(client)
    assert inc["finding_count"] == 9 and len(inc["core_finding_ids"]) == 2
    assert inc["start"].startswith("2026-11-14")                        # the time range describes the event, not two weeks
    [history] = inc["background"]
    assert history["count"] == 7 and "history of exporting things nobody has exported before" in history["label"]
    assert set(history["finding_ids"]).isdisjoint(inc["core_finding_ids"])
    assert set(history["finding_ids"]) | set(inc["core_finding_ids"]) == set(inc["finding_ids"])


@slow
def test_the_incident_page_lists_the_background_groups_unadded_with_their_findings_by_time(client):
    inc = _bulk(client)
    view = client.get(f"/api/incidents/{inc['incident_id']}").json()
    [group] = view["background"]
    assert group["added"] is False and group["count"] == 7 and group["closed"] == 0
    times = [f["bucket"] for f in group["findings"]]
    assert times == sorted(times)


@slow
def test_a_decision_on_the_incident_closes_the_core_and_leaves_the_background_open(client):
    inc = _bulk(client)
    sid = client.post(f"/api/incidents/{inc['incident_id']}/sessions", headers=USER).json()["session_id"]
    done = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_one_off", "rationale": "A one-off data migration by this user",
        "rule": {"scope": [{"column": "user_id", "value": "u0117"}]}})
    assert done.status_code == 200 and set(done.json()["closure"]["finding_ids"]) == set(inc["core_finding_ids"])
    after = client.get(f"/api/incidents/{inc['incident_id']}").json()["incident"]
    assert after["status"] == "closed" and after["closed_count"] == 2          # the incident is its core
    page = client.get("/api/entity-views/user/u0117").json()
    open_ids = {f["finding_id"] for g in page["groups"] for f in g["findings"]}
    bg_open = {f["finding_id"] for g in page["groups"] for b in g["background"] for f in b["findings"]}
    assert not open_ids & set(inc["core_finding_ids"]) and len(bg_open) == 7   # the history is still there, still open


@slow
def test_adding_the_background_makes_a_decision_cover_it_too_and_taking_it_back_reverses_that(client):
    inc = _bulk(client)
    path, key = f"/api/incidents/{inc['incident_id']}/background", inc["background"][0]["key"]
    added = client.post(path, headers=USER, json={"group": key, "include": True})
    assert added.status_code == 200 and len(added.json()["covers"]) == 9
    assert client.get(f"/api/incidents/{inc['incident_id']}").json()["background"][0]["added"] is True
    client.post(path, headers=USER, json={"group": key, "include": True})                     # idempotent
    assert len(client.post(path, headers=USER, json={"group": key, "include": False}).json()["covers"]) == 2
    client.post(path, headers=USER, json={"group": key, "include": True})
    session = client.post(f"/api/incidents/{inc['incident_id']}/sessions", headers=USER).json()
    assert session["selection"] and len(session["selection"]["findings"]) == 9      # core plus what was added
    done = client.post(f"/api/sessions/{session['session_id']}/decision", headers=USER, json={
        "decision": "benign_one_off", "rationale": "All of it was one data migration",
        "rule": {"scope": [{"column": "user_id", "value": "u0117"}]}})
    assert done.status_code == 200 and set(done.json()["closure"]["finding_ids"]) == set(inc["finding_ids"])


@slow
def test_unknown_groups_are_refused_and_changing_it_needs_a_name(client):
    inc = _bulk(client)
    assert client.post(f"/api/incidents/{inc['incident_id']}/background", headers=USER,
                       json={"group": "nope", "include": True}).status_code == 404
    assert client.post(f"/api/incidents/{inc['incident_id']}/background",
                       json={"group": "x", "include": True}).status_code == 401

