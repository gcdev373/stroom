"""New systems: listed for review, held out of the statistics, and monitored once an analyst declares them live."""

import shutil
from datetime import datetime

import duckdb
import pytest

from incident_helpers import USER, make_client
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.state import StateError, StateStore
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
    """A client over its own copy of the data, so a re-trawl here cannot change the shared world."""
    copy = tmp_path / "data"
    shutil.copytree(world, copy)
    return make_client(copy, entity_map, tmp_path, MockEngine())


def _by_system(client):
    return {s["system"]: s for s in client.get("/api/new-systems").json()}


@pytest.mark.slow
def test_new_applications_are_listed_with_a_profile(client):
    systems = _by_system(client)
    expenses, badge = systems["Expenses"], systems["Badge Reader"]
    assert expenses["status"] == badge["status"] == "new"
    assert {a["action"] for a in expenses["actions"]} == {"View", "Create", "Update", "Export"}
    assert expenses["users"] > 100 and expenses["feeds"] == ["FEED-APPS"]
    assert [a["action"] for a in badge["actions"]] == ["Authenticate"] and badge["device_count"] == 1
    assert any("one kind of action" in note for note in badge["notes"])      # a thin integration is called out
    assert not expenses["baseline_ready"] and expenses["history_days"] < 21


@pytest.mark.slow
def test_a_system_that_has_always_been_there_is_not_new(client):
    assert not {"Payroll", "HR Portal", "Reporting", "Identity"} & set(_by_system(client))


@pytest.mark.slow
def test_a_new_system_raises_no_findings_and_does_not_disturb_its_feed(world):
    names = {n for (n,) in duckdb.connect().execute(
        f"SELECT DISTINCT entity FROM '{world}/findings.parquet'").fetchall()}
    assert not {"Expenses", "Badge Reader"} & names
    assert not duckdb.connect().execute(
        f"SELECT 1 FROM '{world}/stats.parquet' WHERE entity IN ('Expenses', 'Badge Reader')").fetchall()


@pytest.mark.slow
def test_a_new_security_source_is_listed_but_still_raises_findings(client):
    edr = _by_system(client)["Endpoint Protection"]
    assert edr["held_back"] is False and any("security source" in note for note in edr["notes"])


@pytest.mark.slow
def test_overview_lists_the_new_systems(client):
    overview = client.get("/api/overview").json()
    assert {"Expenses", "Badge Reader"} <= {s["system"] for s in overview["new_systems"]}


@pytest.mark.slow
def test_marking_a_system_live_needs_a_rationale_a_name_and_a_new_system(client):
    assert client.post("/api/new-systems/Expenses/live", json={"rationale": "ok"}).status_code == 401
    assert client.post("/api/new-systems/Expenses/live", json={"rationale": "x"}, headers=USER).status_code == 422
    assert client.post("/api/new-systems/Payroll/live", json={"rationale": "already running"},
                       headers=USER).status_code == 404


@pytest.mark.slow
def test_live_starts_the_statistics_and_is_monitored_afterwards(client):
    live = client.post("/api/new-systems/Expenses/live", headers=USER, json={
        "rationale": "Go-live was on Friday; the ramp-up week is over", "start": "2026-11-09T00:00:00",
        "expected_actions": ["View", "Create"]})
    assert live.status_code == 200 and live.json()["kind"] == "system_live"
    rule = next(r for r in client.get("/api/rules").json() if r["kind"] == "system_live")
    assert rule["body"]["entity"] == "Expenses" and rule["body"]["expected_actions"] == ["Create", "View"]
    assert rule["reason"].startswith("Go-live")
    # Applying it needs a re-trawl, which is explicit.
    assert _by_system(client)["Expenses"]["status"] == "new"
    assert client.post("/api/retrawl", headers=USER).status_code == 200
    systems = _by_system(client)
    assert systems["Expenses"]["status"] == "live" and systems["Expenses"]["live_from"].startswith("2026-11-09")
    assert systems["Badge Reader"]["status"] == "new"                       # only the one declared
    assert "Expenses" not in {s["system"] for s in client.get("/api/overview").json()["new_systems"]}
    # Its statistics start at the live date, not before.
    data_dir = client.app.state.service.config.data_dir
    # (The series are zero-filled across the whole range, so look for the first bucket with events in it.)
    first = duckdb.connect().execute(
        f"SELECT min(bucket) FROM '{data_dir}/stats.parquet' WHERE entity = 'Expenses' AND entity_dim = 'system' "
        "AND action = '*' AND measure = 'count' AND value > 0").fetchone()[0]
    assert first is not None and first.isoformat() >= "2026-11-09"
    assert client.post("/api/new-systems/Expenses/live", headers=USER,
                       json={"rationale": "again"}).status_code == 422       # cannot be declared twice


@pytest.mark.slow
def test_revoking_the_declaration_returns_the_system_to_new_after_a_retrawl(client):
    client.post("/api/new-systems/Badge Reader/live", headers=USER, json={"rationale": "Door controllers connected"})
    client.post("/api/retrawl", headers=USER)
    assert _by_system(client)["Badge Reader"]["status"] == "live"
    rule = next(r for r in client.get("/api/rules").json() if r["kind"] == "system_live")
    assert client.post(f"/api/rules/{rule['rule_id']}/revoke", headers=USER,
                       json={"reason": "Declared too early"}).status_code == 200
    client.post("/api/retrawl", headers=USER)
    assert _by_system(client)["Badge Reader"]["status"] == "new"


def test_system_live_rules_are_validated_and_do_not_expire(tmp_path):
    state = StateStore(tmp_path / "s.sqlite")
    with pytest.raises(StateError):
        state.add_rule("system_live", {"entity_dim": "user", "entity": "u1", "start": "2026-11-09"}, "a",
                       datetime(2026, 11, 9))
    with pytest.raises(StateError):
        state.add_rule("system_live", {"entity_dim": "system", "entity": "X", "start": "not a date"}, "a",
                       datetime(2026, 11, 9))
    rule = state.add_rule("system_live", {"entity_dim": "system", "entity": "X", "start": "2026-11-09"}, "a",
                          datetime(2026, 11, 9), reason="live")
    assert "expires" not in rule["body"] and state.live_systems() == {"X": datetime(2026, 11, 9)}
    assert state.trawl_inputs() == ([], [])                  # it is not a suppression: it adds nothing there

