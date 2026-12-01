"""LlmEngine drives the tool loop and structured output correctly, tested with a scripted fake client.

No endpoint is contacted. The fake records every request, so we can check what would be sent to the proxy:
the tools, response_format and reasoning_effort, and that untrusted content is wrapped as data.
"""

import json

import pytest

from fake_llm import FakeClient, message
from statpivot.config import load_config
from statpivot.generate import Generator
from statpivot.service import TriageService
from statpivot.trawl import Trawler
from statpivot.triage import LlmEngine

LIVE = {"LLM_BASE_URL": "https://proxy.test/v1", "LLM_API_KEY": "test-key-value", "LLM_MODEL": "m"}

WHAT_CHANGED = {
    "title": "What changed just before?", "rationale": "Config changes", "intent": "what_changed",
    "filters": [{"dim": "system", "op": "eq", "values": ["Reporting"]},
                {"dim": "action", "op": "in", "values": ["Update"]}],
    "window": {"anchor": "finding", "from_hours": -24, "to_hours": 24, "start": None, "end": None},
    "measure": "count", "group_by": ["user", "description"], "time_grain": "none", "compare": "none",
    "view": "table", "limit": 20}

FINAL = {"headline": "Reporting distinct users 8x normal", "what_happened": "x", "significance": "medium",
         "hypotheses": [{"id": "h1", "statement": "Rollout", "kind": "routine", "status": "open",
                         "evidence": ["t2"]}],
         "caveats": [], "steps": [{"tests": ["h1"], "spec": WHAT_CHANGED}]}


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory, entity_map):
    path = tmp_path_factory.mktemp("data")
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(path / "events.parquet")
    Trawler(entity_map).run(path / "events.parquet", path)
    return path


@pytest.mark.slow
def test_tool_loop_then_structured_answer(data_dir, entity_map, tmp_path):
    config = load_config({"STATPIVOT_DATA_DIR": str(data_dir), "STATPIVOT_STATE_DB": str(tmp_path / "s.sqlite"),
                          "STATPIVOT_AUDIT_DIR": str(tmp_path / "audit"), **LIVE})
    series_args = {"entity_dim": "system", "entity": "Reporting", "action": "View", "measure": "distinct_user",
                   "grain": "day", "days_before": 14, "days_after": 1}
    fake = FakeClient([
        message(tool_calls=[("describe_ontology", {}), ("run_pivot", WHAT_CHANGED)]),
        message(tool_calls=[("get_series", series_args), ("run_pivot", {**WHAT_CHANGED, "group_by": ["salary"]})]),
        message(content="done"),
        message(content=json.dumps(FINAL)),
    ])
    service = TriageService(config, entity_map, engine=LlmEngine(config.llm, config.audit_dir, client=fake))
    finding = next(f for f in service.store.list_findings() if f["entity"] == "Reporting")
    view = service.open_session(finding["finding_id"], "analyst1")

    assert view["engine"] == "llm"
    assert view["assessment"]["headline"].startswith("Reporting")
    tool_requests, final_request = fake.requests[:3], fake.requests[3]
    assert all(req["tools"] and req["reasoning_effort"] == "medium" for req in tool_requests)
    assert final_request["response_format"]["json_schema"]["strict"] is True
    assert "temperature" not in final_request

    tool_messages = [m for m in final_request["messages"] if m["role"] == "tool"]
    # Tool results go back as delimited, untrusted data, and the planted change is visible to the model.
    assert all(m["content"].startswith("<<DATA tool:") for m in tool_messages)
    assert any("Sales KPI" in m["content"] for m in tool_messages)
    # An invalid pivot comes back as an error the model can repair, not an exception.
    assert any("Unknown group_by dimension" in m["content"] for m in tool_messages)
    assert "<<DATA incident_context" in final_request["messages"][1]["content"]

    audit = "".join(path.read_text() for path in (tmp_path / "audit").glob("llm-*.jsonl"))
    assert '"kind": "assessment"' in audit
    assert "test-key-value" not in audit


def test_rule_draft_uses_strict_schema_and_low_effort(tmp_path):
    config = load_config({**LIVE, "STATPIVOT_AUDIT_DIR": str(tmp_path)})
    draft = {"decision": "benign_expected", "rationale": "Monday export",
             "rule": {"action": "Export", "measure": "count", "kind": "spike", "ceiling": 60, "weekdays": [1],
                      "hours": None, "expires_days": 90, "feed": None}}
    fake = FakeClient([message(content=json.dumps(draft))])
    engine = LlmEngine(config.llm, config.audit_dir, client=fake)
    assert engine.draft_rule({"finding": {}}, [], "benign_expected") == draft
    assert fake.requests[0]["response_format"]["json_schema"]["name"] == "rule_draft"
    assert fake.requests[0]["reasoning_effort"] == "low"


@pytest.mark.slow
def test_an_incident_with_evidence_is_assessed_in_one_call_with_no_tool_rounds(data_dir, entity_map, tmp_path):
    from statpivot.incident_service import IncidentService

    config = load_config({"STATPIVOT_DATA_DIR": str(data_dir), "STATPIVOT_STATE_DB": str(tmp_path / "s.sqlite"),
                          "STATPIVOT_AUDIT_DIR": str(tmp_path / "audit"), **LIVE})
    fake = FakeClient([message(content=json.dumps(FINAL))])
    triage = TriageService(config, entity_map, engine=LlmEngine(config.llm, config.audit_dir, client=fake))
    incidents = IncidentService(triage)
    incident = next(i for i in triage.store.list_incidents() if i.get("actor") == "u0117")
    incidents.start_assessment(incident["incident_id"], "analyst1")
    for _ in range(100):
        status = incidents.assessment_status(incident["incident_id"])
        if status["status"] != "running":
            break
        import time
        time.sleep(0.05)
    assert status["status"] == "done"
    assert len(fake.requests) == 1                              # one model call, not a tool loop plus an answer
    request = fake.requests[0]
    assert "tools" not in request and request["response_format"]["json_schema"]["strict"] is True
    prompt = request["messages"][1]["content"]
    assert "<<DATA incident_context" in prompt
    # The statistics and the automatic pivots are already in the message, with their takeaways.
    assert "u0117" in prompt and "automatic_pivots" in prompt and "nobody else in the top ten" in prompt
    assert "off_hours_score" in prompt
