"""Pivot compiler, state store and the triage API end to end, with the mock engine (no LLM needed)."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from statpivot.config import load_config
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.pivot import PivotError, PivotSpec, compile_pivot
from statpivot.service import TriageService
from statpivot.state import StateError, StateStore
from statpivot.trawl import Trawler

USER = {"X-Statpivot-User": "analyst1"}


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
    from statpivot.api import create_app

    config = load_config({"STATPIVOT_DATA_DIR": str(world), "STATPIVOT_STATE_DB": str(tmp_path / "s.sqlite"),
                          "STATPIVOT_AUDIT_DIR": str(tmp_path / "audit")})
    service = TriageService(config, entity_map, engine=MockEngine())
    return TestClient(create_app(config, entity_map, service))


def _finding(client, entity):
    return next(f for f in client.get("/api/findings").json() if f["entity"] == entity)


# ---------------------------------------------------------------- pivot compiler

def test_compiler_uses_bound_parameters_and_map_columns(entity_map):
    spec = PivotSpec.from_dict({"title": "t", "filters": [{"dim": "user", "op": "eq", "values": ["x'; DROP"]}],
                                "group_by": ["system"], "time_grain": "none"})
    compiled = compile_pivot(spec, entity_map, datetime(2026, 11, 10))
    assert "x'; DROP" not in compiled.sql
    assert "x'; DROP" in compiled.params
    assert "system_name" in compiled.sql


@pytest.mark.parametrize("bad, message", [
    ({"filters": [{"dim": "password", "op": "eq", "values": ["a"]}]}, "Unknown filter dimension"),
    ({"group_by": ["user; DROP TABLE events"]}, "Unknown group_by"),
    ({"measure": "sum:value"}, "measure must be"),
    ({"group_by": ["user", "system", "device"]}, "at most"),
    ({"window": {"anchor": "finding", "from_hours": -24 * 60, "to_hours": 0}}, "at most"),
    ({"compare": "baseline", "group_by": ["user"], "time_grain": "day"}, "compare needs no group_by"),
    ({"filters": [{"dim": "user", "op": "eq", "values": ["a", "b"]}]}, "exactly one value"),
])
def test_compiler_rejects_invalid_specs(entity_map, bad, message):
    with pytest.raises(PivotError, match=message):
        compile_pivot(PivotSpec.from_dict({"title": "t", **bad}), entity_map, datetime(2026, 11, 10))


# ---------------------------------------------------------------- state store

def test_rules_are_scoped_bounded_and_versioned(tmp_path):
    state = StateStore(tmp_path / "s.sqlite")
    anchor = datetime(2026, 11, 10)
    with pytest.raises(StateError, match="ceiling"):
        state.add_rule("known_behaviour", {"entity_dim": "system", "entity": "Reporting"}, "u", anchor)
    with pytest.raises(StateError, match="scope"):
        state.add_rule("known_behaviour", {"entity_dim": "system", "ceiling": 5}, "u", anchor)
    with pytest.raises(StateError, match="at most"):
        state.add_rule("known_behaviour", {"entity_dim": "system", "entity": "R", "ceiling": 5,
                                           "expires": (anchor + timedelta(days=800)).isoformat()}, "u", anchor)
    rule = state.add_rule("known_behaviour", {"entity_dim": "system", "entity": "R", "ceiling": 5}, "u", anchor)
    assert rule["body"]["expires"] > rule["body"]["valid_from"]
    state.update_rule(rule["rule_id"], {"ceiling": 9}, "v", anchor, "raise ceiling")
    with pytest.raises(StateError, match="reason"):
        state.revoke_rule(rule["rule_id"], "v", "")
    state.revoke_rule(rule["rule_id"], "v", "no longer needed")
    history = state.rule_history(rule["rule_id"])
    assert [entry["status"] for entry in history] == ["active", "active", "revoked"]
    assert state.list_rules() == []


# ---------------------------------------------------------------- API

def test_writes_require_a_user(client):
    finding = _finding(client, "Reporting")
    assert client.post("/api/sessions", json={"finding_id": finding["finding_id"]}).status_code == 401
    bad = {"X-Statpivot-User": "<script>"}
    assert client.post("/api/sessions", json={"finding_id": finding["finding_id"]}, headers=bad).status_code == 401


def test_security_headers_and_no_secrets(client):
    response = client.get("/api/health")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.json()["engine"] == "mock"
    assert "api_key" not in response.text


@pytest.mark.slow
def test_reporting_story_end_to_end(client):
    finding = _finding(client, "Reporting")
    session = client.post("/api/sessions", json={"finding_id": finding["finding_id"]}, headers=USER).json()
    sid = session["session_id"]
    steps = session["assessment"]["steps"]
    assert "What changed just before?" in [step["spec"]["title"] for step in steps]
    assert len(session["series"]["points"]) > 10

    # The AI's proposed "what changed" step reveals the planted configuration change, from the prefetch.
    step = next(step for step in steps if step["spec"]["title"] == "What changed just before?")
    result = client.post(f"/api/sessions/{sid}/steps", json={"spec": step["spec"], "proposed": True},
                         headers=USER).json()
    assert any("Sales KPI" in (row.get("description") or "") for row in result["rows"])
    assert result["prefetched"] is True

    # The assessment updates from the evidence, citing the step.
    updated = client.post(f"/api/sessions/{sid}/ask", json={}, headers=USER).json()
    h1 = next(hyp for hyp in updated["assessment"]["hypotheses"] if hyp["id"] == "h1")
    assert h1["status"] == "supported" and result["step_id"] in h1["evidence"]
    assert "What changed just before?" not in [s["spec"]["title"] for s in updated["assessment"]["steps"]]

    # The analyst's own pivot works; a bad one is rejected with a message saying how to fix it.
    own = {"title": "Departments", "filters": [{"dim": "system", "op": "eq", "values": ["Reporting"]}],
           "window": {"anchor": "finding", "from_hours": 0, "to_hours": 24}, "group_by": ["user_department"],
           "time_grain": "none", "measure": "distinct:user"}
    assert client.post(f"/api/sessions/{sid}/steps", json={"spec": own}, headers=USER).json()["row_count"] >= 5
    bad = client.post(f"/api/sessions/{sid}/steps", json={"spec": {**own, "group_by": ["salary"]}}, headers=USER)
    assert bad.status_code == 422 and "Unknown group_by" in bad.json()["detail"]

    # Benign one-off: the spike day is excluded from the baseline, so the next trawl drops the finding.
    draft = client.post(f"/api/sessions/{sid}/draft", json={"decision": "benign_one_off"},
                        headers=USER).json()["draft"]
    decision = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_one_off", "rationale": "Announced dashboard rollout", "rule": {}, "ai_draft": draft})
    assert decision.json()["artefact"]["kind"] == "baseline_exclusion"
    report = client.post("/api/retrawl", headers=USER).json()
    assert report["excluded_points"] > 0
    assert all(f["entity"] != "Reporting" or f["measure"] != "distinct_user"
               for f in client.get("/api/findings").json())


@pytest.mark.slow
def test_known_behaviour_rule_suppresses_and_can_be_revoked(client):
    finding = _finding(client, "Payroll")
    session = client.post("/api/sessions", json={"finding_id": finding["finding_id"]}, headers=USER).json()
    decision = client.post(f"/api/sessions/{session['session_id']}/decision", headers=USER, json={
        "decision": "benign_expected", "rationale": "Payroll release, expected",
        "rule": {"action": finding["action"], "measure": finding["measure"], "kind": finding["kind"],
                 "ceiling": finding["value"] * 1.5, "expires_days": 30}}).json()
    rule_id = decision["artefact"]["rule_id"]
    client.post("/api/retrawl", headers=USER)
    assert finding["finding_id"] not in [f["finding_id"] for f in client.get("/api/findings").json()]
    hidden = client.get("/api/findings?include_suppressed=true").json()
    assert next(f for f in hidden if f["finding_id"] == finding["finding_id"])["suppressed_by"] == rule_id

    assert client.post(f"/api/rules/{rule_id}/revoke", json={"reason": "x"}, headers=USER).status_code == 422
    client.post(f"/api/rules/{rule_id}/revoke", json={"reason": "Release reverted"}, headers=USER)
    client.post("/api/retrawl", headers=USER)
    assert finding["finding_id"] in [f["finding_id"] for f in client.get("/api/findings").json()]


@pytest.mark.slow
def test_feed_findings_get_source_steps_and_dependent_findings_get_caveats(client):
    feed = _finding(client, "FEED-IDP")
    session = client.post("/api/sessions", json={"finding_id": feed["finding_id"]}, headers=USER).json()
    assert "data_quality" in {hyp["kind"] for hyp in session["assessment"]["hypotheses"]}
    identity = _finding(client, "Identity")
    session = client.post("/api/sessions", json={"finding_id": identity["finding_id"]}, headers=USER).json()
    assert any("cannot see" in caveat for caveat in session["assessment"]["caveats"])


def test_unavailable_engine_degrades_gracefully(world, entity_map, tmp_path):
    from statpivot.api import create_app

    class Broken(MockEngine):
        name = "llm"

        def assess(self, context, tools):
            raise ConnectionError("proxy unreachable")

    config = load_config({"STATPIVOT_DATA_DIR": str(world), "STATPIVOT_STATE_DB": str(tmp_path / "s.sqlite")})
    client = TestClient(create_app(config, entity_map, TriageService(config, entity_map, engine=Broken())))
    finding = client.get("/api/findings").json()[0]
    session = client.post("/api/sessions", json={"finding_id": finding["finding_id"]}, headers=USER).json()
    assert session["assessment"]["error"] is True
    assert "unavailable" in session["assessment"]["headline"]
