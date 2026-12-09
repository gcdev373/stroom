"""Triage service: the application layer between the HTTP API and the store, state and AI engine.

A *session* is one analyst triaging one finding. Its trail (assessments, steps run, questions, decision) is the
evidence record, persisted in the state store so it survives restarts and can be replayed.
"""

from __future__ import annotations

import json
import math
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from statpivot.config import AppConfig
from statpivot.mock_engine import MockEngine
from statpivot.ontology import EntityMap
from statpivot.pivot import PivotError
from statpivot.state import CLOSING_DECISIONS, DECISIONS, StateError, StateStore, describe_artefact
from statpivot.store import Store
from statpivot.triage import LlmEngine, Tools, summarise_rows

TRAIL_ROWS_KEPT = 200  # per step, in the persisted trail


class NotFound(LookupError):
    """Unknown finding, session or rule."""


@dataclass
class Session:
    session_id: str
    finding: dict[str, Any]
    user: str
    tools: Tools
    trail: list[dict[str, Any]] = field(default_factory=list)
    prefetched: dict[str, Any] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    # When the analyst chose several findings to deal with together: all of them (``finding`` is the most concerning).
    selection: list[dict[str, Any]] = field(default_factory=list)


class TriageService:
    """Holds the open sessions and coordinates the engine, the store and the state store."""

    def __init__(self, config: AppConfig, entity_map: EntityMap, store: Store | None = None,
                 state: StateStore | None = None, engine=None):
        self.config = config
        self.entity_map = entity_map
        self.store = store or Store(config.data_dir, entity_map)
        self.state = state or StateStore(config.state_db)
        self.store.closed_provider = self.state.closed_finding_ids
        self.store.rules_provider = self.state.rules_by_node
        self.store.notes_provider = self.state.notes_by_node
        self.store.groups_provider = self.state.groups
        if engine is not None:
            self.engine = engine
        elif config.llm.enabled:
            self.engine = LlmEngine(config.llm, config.audit_dir)
        else:
            self.engine = MockEngine()
        self.sessions: dict[str, Session] = {}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="prefetch")

    # ------------------------------------------------------------------ context

    def finding_or_404(self, finding_id: str) -> dict[str, Any]:
        finding = self.store.get_finding(finding_id)
        if not finding:
            raise NotFound(f"No finding {finding_id}")
        return finding

    def context_for(self, finding: dict[str, Any]) -> dict[str, Any]:
        """The facts given to the engine up front: the finding, its series, feed health, recorded knowledge."""
        moment = datetime.fromisoformat(finding["bucket"])
        span = timedelta(days=1) if finding["grain"] == "day" or finding["kind"] == "drift" else timedelta(hours=2)
        health = [row for row in self.store.health_summary()
                  if datetime.fromisoformat(row["end"]) > moment - timedelta(hours=1)
                  and datetime.fromisoformat(row["start"]) < moment + span]
        series = self.store.series_for_finding(finding, days_before=14, days_after=2)
        return {
            "finding": finding,
            "series": {**series, "points": series["points"][-40:]},
            "source_health": health,
            "entity_profile": self.store.entity_profile(finding["entity_dim"], finding["entity"]),
            "recorded_knowledge": self.state.knowledge_for(finding["entity_dim"], finding["entity"]),
            "related_findings": [
                {key: other[key] for key in ("finding_id", "rank", "kind", "entity_dim", "entity", "measure", "bucket")}
                for other in self.store.list_findings(limit=60)
                if other["finding_id"] != finding["finding_id"]
                and abs(datetime.fromisoformat(other["bucket"]) - moment) <= timedelta(hours=36)][:10],
        }

    # ------------------------------------------------------------------ sessions

    def open_session(self, finding_id: str, user: str, assess: bool = True) -> dict[str, Any]:
        """Start triage: build context and (unless ``assess`` is false) get the engine's first assessment.

        With ``assess=False`` the session opens immediately with no model call. The incident page uses this: it shows
        the statistics and automatic pivots at once and asks for the assessment separately.
        """
        finding = self.finding_or_404(finding_id)
        session = Session("t-" + uuid.uuid4().hex[:10], finding, user, Tools(self.store, self.state, finding))
        self.sessions[session.session_id] = session
        if assess:
            context = self.context_for(finding)
            assessment = self._safe_engine(lambda: self.engine.assess(context, session.tools))
            self._append(session, {"type": "assessment", "assessment": assessment, "engine": self.engine.name})
            self._prefetch(session, assessment)
        return self.view(session.session_id)

    def open_selection(self, finding_ids: list[str], user: str) -> dict[str, Any]:
        """Start a session over several findings: one decision, one reason, over exactly these. Nothing is closed by
        opening it. The session's finding is the most concerning of them; the rest ride along in ``selection``."""
        ids = list(dict.fromkeys(finding_ids))
        if not ids:
            raise StateError("Choose at least one finding")
        found = [self.finding_or_404(f) for f in ids]
        closed = sorted(set(ids) & self.store.closed_ids())
        if closed:
            raise StateError(f"{len(closed)} of these findings are already closed; leave them out, or revoke the rule "
                             "that closed them")
        primary = max(found, key=lambda f: (f["score"], f["finding_id"]))
        session = Session("t-" + uuid.uuid4().hex[:10], primary, user, Tools(self.store, self.state, primary),
                          selection=found)
        self.sessions[session.session_id] = session
        return self.view(session.session_id)

    def _effective(self, session: Session) -> dict[str, Any]:
        """The finding the decision is about: the session's own, or the union of a selection (see ``combine``)."""
        from statpivot.newnormal import combine

        return combine(session.finding, session.selection) if session.selection else session.finding

    def _selection_view(self, session: Session) -> dict[str, Any] | None:
        """What a selection is, and what it leaves open: the other findings of the incidents it comes from."""
        if not session.selection:
            return None
        chosen = {f["finding_id"] for f in session.selection}
        closed = self.store.closed_ids()
        left: dict[str, dict[str, Any]] = {}
        for finding in session.selection:
            incident = self.store.get_incident(self.store.incident_id_for_finding(finding["finding_id"]) or "")
            if incident and incident["incident_id"] not in left:
                rest = [f for f in incident["finding_ids"] if f not in chosen and f not in closed]
                if rest:
                    left[incident["incident_id"]] = {"incident_id": incident["incident_id"],
                                                     "headline": incident["headline"], "findings": len(rest)}
        keep = ("finding_id", "kind", "grain", "entity_dim", "entity", "action", "measure", "bucket", "value", "expected",
                "score", "source_health")
        return {"findings": [{k: f[k] for k in keep} for f in session.selection],
                "primary_finding_id": session.finding["finding_id"], "leaves_open": list(left.values())}

    def session_or_404(self, session_id: str) -> Session:
        session = self.sessions.get(session_id)
        if not session:
            raise NotFound(f"No open session {session_id}")
        return session

    def view(self, session_id: str) -> dict[str, Any]:
        """What the UI shows: the finding, its chart series, feed health, the trail and the latest assessment."""
        session = self.session_or_404(session_id)
        assessments = [entry for entry in session.trail if entry["type"] == "assessment"]
        context = self.context_for(session.finding)
        return {
            "session_id": session.session_id,
            "finding": session.finding,
            "series": self.store.series_for_finding(session.finding),
            "context": {key: context[key] for key in ("source_health", "recorded_knowledge", "entity_profile",
                                                      "related_findings")},
            "engine": self.engine.name,
            "assessment": assessments[-1]["assessment"] if assessments else None,
            "trail": session.trail,
            # What the analyst has asked and what the assistant answered, oldest first.
            "conversation": [{"question": e["question"], "answer": e["assessment"].get("answer"), "at": e["at"],
                              "error": bool(e["assessment"].get("error"))}
                             for e in session.trail if e["type"] == "assessment" and e.get("question")],
            "decision_options": DECISIONS,
            "selection": self._selection_view(session),
        }

    def run_step(self, session_id: str, spec: dict[str, Any], proposed: bool) -> dict[str, Any]:
        """Run a step (a proposed card or the analyst's own spec), using the prefetched result when there is one."""
        session = self.session_or_404(session_id)
        future = session.prefetched.pop(_spec_key(spec), None)
        result = None
        if future is not None:
            try:
                result = future.result(timeout=30)
            except Exception:  # noqa: BLE001 - fall back to running it now
                result = None
        if result is None:
            result = session.tools.run_step(spec)
        entry = {"type": "step", "proposed_by": "ai" if proposed else "analyst", "step_id": result["step_id"],
                 "spec": result["spec"], "description": result["description"], "window": result["window"],
                 "columns": result["columns"], "rows": result["rows"][:TRAIL_ROWS_KEPT],
                 "overlay": result["overlay"], "row_count": result["row_count"], "ms": result["ms"],
                 "prefetched": future is not None and result is not None}
        self._append(session, entry)
        return entry

    def ask(self, session_id: str, question: str | None) -> dict[str, Any]:
        """Ask the engine to update its assessment from the trail, with an optional question from the analyst."""
        session = self.session_or_404(session_id)
        if question:
            self._append(session, {"type": "question", "text": question[:1000], "user": session.user})
        context = self.context_for(session.finding)
        trail = [_compact(entry) for entry in session.trail]
        assessment = self._safe_engine(lambda: self.engine.update(context, trail, question, session.tools))
        self._append(session, {"type": "assessment", "assessment": assessment, "engine": self.engine.name,
                               "question": question[:1000] if question else None})
        self._prefetch(session, assessment)
        return self.view(session_id)

    def draft_decision(self, session_id: str, decision: str | None) -> dict[str, Any]:
        """An AI-drafted decision and rule for the analyst to edit. Nothing is saved here."""
        session = self.session_or_404(session_id)
        trail = [_compact(entry) for entry in session.trail]
        context = self.context_for(session.finding)
        draft = self._safe_engine(lambda: self.engine.draft_rule(context, trail, decision))
        draft["rationale"] = ""          # the reason is the analyst's: they know what the data cannot show
        self._default_working_hours(session.finding, draft)
        return {"draft": draft, "engine": self.engine.name}

    def _default_working_hours(self, finding: dict[str, Any], draft: dict[str, Any]) -> None:
        """Benign behaviour that people initiate is expected in working hours by default.

        So the same thing at 03:00 or on a Sunday still alerts. Left alone when the analyst or the model already chose
        a window, and never applied to an off-hours finding (it would cover nothing) or to a server, feed or system.
        """
        rule = draft.get("rule")
        if not rule or draft.get("decision") != "benign_expected" or rule.get("weekdays") or rule.get("hours"):
            return
        if finding["entity_dim"] not in ("user", "host", "address") or finding["kind"] == "off_hours":
            return
        working = self.entity_map.working_hours
        rule["weekdays"] = list(working["weekdays"])
        rule["hours"] = list(working["hours"]) if finding["grain"] == "hour" else None

    def new_normal_options(self, session_id: str, advise: bool = True) -> dict[str, Any]:
        """What the finding's behaviour could be the new normal *of*, with advice on which, defaults and a preview.

        The candidates are computed from the events; the engine only chooses among them (and can ask the analyst a
        question). Nothing is saved here.
        """
        from statpivot.feednormal import dimensions as feed_dimensions, is_feed_finding
        from statpivot.newnormal import activity, candidates, dimensions, preview
        from statpivot.scopeadvice import rule_based_advice

        session = self.session_or_404(session_id)
        finding = self._effective(session)
        with self.store.cursor() as con:
            options = candidates(con, finding, self.entity_map.working_hours)
            dims = feed_dimensions(con, finding) if is_feed_finding(finding) else dimensions(activity(con, finding))
            if not dims:
                from statpivot.scopes import DIMENSION_WORDS, ENTITY_COLUMN

                column = ENTITY_COLUMN.get(finding["entity_dim"])
                if column:
                    dims = [{"column": column, "name": DIMENSION_WORDS[column]["name"], "value": finding["entity"],
                             "share": 1.0, "values": 1}]
            context = {"finding": {k: finding[k] for k in ("kind", "entity_dim", "entity", "action", "measure",
                                                             "bucket", "value", "expected")},
                       "working_hours": self.entity_map.working_hours}
            # ``advise=False`` answers at once with the rule-based recommendation; the engine's (a model call) is
            # fetched separately so the options never wait for it.
            advice = self._safe_advice(context, options) if advise else rule_based_advice(options)
            chosen = options[advice["choice"]] if 0 <= advice["choice"] < len(options) else None
            window = chosen["windows"][advice["window"]] if chosen else None
            check = (preview(con, chosen["scope"], window["weekdays"], window["hours"], window["level"],
                             datetime.fromisoformat(finding["bucket"]), finding) if chosen else None)
        return {"candidates": options, "advice": advice, "preview": check, "engine": self.engine.name,
                "dimensions": dims, "working_hours": self.entity_map.working_hours, "margin": 0.2}

    def new_normal_preview(self, session_id: str, scope: list[dict[str, str]], weekdays: list[int] | None,
                           hours: list[int] | None, level: float) -> dict[str, Any]:
        """The preview for a scope and window the analyst has edited."""
        from statpivot.newnormal import preview
        from statpivot.scopes import ScopeError, clean_scope

        session = self.session_or_404(session_id)
        try:
            items = clean_scope(scope)
        except ScopeError as exc:
            raise StateError(str(exc)) from exc
        with self.store.cursor() as con:
            effective = self._effective(session)
            return preview(con, items, weekdays, hours, level, datetime.fromisoformat(str(effective["bucket"])), effective)

    def evaluate_new_normal(self, session_id: str, scope: list[dict[str, str]], window: str | None,
                            custom: dict[str, Any] | None) -> dict[str, Any]:
        """Any combination of the activity's dimensions the analyst has ticked: what it would tolerate, what would
        still alert, its default level and windows, and a preview. ``custom`` carries their own level, days and hours."""
        from statpivot.newnormal import evaluate
        from statpivot.scopes import ScopeError, clean_scope

        session = self.session_or_404(session_id)
        try:
            items = clean_scope(scope)
        except ScopeError as exc:
            raise StateError(str(exc)) from exc
        with self.store.cursor() as con:
            return evaluate(con, self._effective(session), self.entity_map.working_hours, items, window, custom)

    def explain_outcome(self, session_id: str, decision: str, rule: dict[str, Any]) -> dict[str, Any]:
        """What a decision other than the new normal would record, in the same words, with the defaults it starts from
        (a ceiling 40% above what was seen, and working hours for something people do)."""
        from statpivot.words import explain_outcome

        finding = self._effective(self.session_or_404(session_id))
        rule = dict(rule or {})
        if decision == "benign_expected":
            if rule.get("ceiling") in (None, "") and finding.get("value"):
                rule["ceiling"] = float(math.ceil(float(finding["value"]) * 1.4))
            self._default_working_hours(finding, {"decision": decision, "rule": rule})      # a no-op if already chosen
        return {**explain_outcome(finding, decision, rule), "rule": rule}

    def _safe_advice(self, context: dict[str, Any], options: list[dict[str, Any]]) -> dict[str, Any]:
        """The engine's advice, or the rule-based advice if the model is unavailable: the form must always work."""
        from statpivot.scopeadvice import rule_based_advice

        try:
            return self.engine.advise_scope(context, options)
        except Exception:  # noqa: BLE001 - never block a decision on the model
            return rule_based_advice(options)

    def decide(self, session_id: str, decision: str, rationale: str, rule: dict[str, Any] | None,
               ai_draft: dict[str, Any] | None) -> dict[str, Any]:
        """Record the analyst's decision and the artefact it creates (rule, exclusion or annotation)."""
        session = self.session_or_404(session_id)
        finding = self._effective(session)
        rule = dict(rule or {})
        expires_days = rule.pop("expires_days", None)
        if expires_days:
            start = datetime.fromisoformat(str(finding["bucket"])).replace(hour=0, minute=0) - timedelta(days=1)
            rule.setdefault("valid_from", start.isoformat())
            rule["expires"] = (datetime.fromisoformat(rule["valid_from"])
                               + timedelta(days=int(expires_days))).isoformat()
        rule = {key: value for key, value in rule.items() if value not in (None, "", [])}
        evidence = [entry.get("step_id") for entry in session.trail if entry["type"] == "step"]
        outcome = self.state.record_decision(finding, decision, rationale, session.user,
                                             session.session_id, evidence, ai_draft, rule)
        outcome["closure"] = self._close_if_final(session, decision, rationale, outcome)
        if not outcome.get("duplicate"):
            self._append(session, {"type": "decision", **outcome, "rationale": rationale, "user": session.user})
        return outcome

    def _close_if_final(self, session: Session, decision: str, rationale: str,
                        outcome: dict[str, Any]) -> dict[str, Any] | None:
        """A benign outcome closes the whole incident the finding belongs to, at once and visibly."""
        if decision not in CLOSING_DECISIONS:
            return None
        incident_id = self.store.incident_id_for_finding(session.finding["finding_id"])
        incident = self.store.get_incident(incident_id) if incident_id else None
        finding_ids = incident["finding_ids"] if incident else [session.finding["finding_id"]]
        if session.selection:                    # a selection closes exactly what was chosen: the rest stays open
            finding_ids = [f["finding_id"] for f in session.selection]
        else:                                    # the whole incident: whatever an earlier decision has not closed
            finding_ids = [f for f in finding_ids if f not in self.store.closed_ids()] or finding_ids
        artefact = outcome.get("artefact") or {}
        summary = describe_artefact(artefact)
        return self.state.close_incident(incident_id or "", finding_ids, outcome["decision_id"],
                                         artefact.get("rule_id"), decision, session.user, rationale, summary)

    def mark_live(self, system: str, user: str, rationale: str, start: str | None,
                  expected_actions: list[str] | None) -> dict[str, Any]:
        """Declare a new system live: its statistics start at ``start`` (default: the suggested date).

        The rule is stored now and applied by the next trawl (which this does not run: re-trawling is explicit).
        """
        if not rationale or not rationale.strip():
            raise StateError("A rationale is required")
        known = {s["system"]: s for s in self.store.new_systems()}
        if system not in known:
            raise NotFound(f"'{system}' is not a new system")
        if known[system]["status"] == "live":
            raise StateError(f"'{system}' is already live")
        when = start or known[system]["suggested_live_from"]
        body = {"entity_dim": "system", "entity": system, "start": when, "expected_actions": expected_actions}
        return self.state.add_rule("system_live", body, user, datetime.fromisoformat(when), None, None,
                                   rationale.strip())

    def group_findings(self, finding_ids: list[str], title: str | None, user: str) -> dict[str, Any]:
        """Treat these findings as one incident, whatever the automatic grouping made of them (an analyst's grouping is
        exact and survives re-trawls). Closes nothing: the decision is separate. Rebuilds the incidents, which takes a
        few seconds. Findings already closed cannot be grouped, since a closure belongs to the incident it closed."""
        known = {f["finding_id"] for f in self.store.query("SELECT finding_id FROM findings")}
        missing = [f for f in finding_ids if f not in known]
        if missing:
            raise NotFound(f"No such finding: {', '.join(missing[:3])}")
        closed = sorted(set(finding_ids) & self.store.closed_ids())
        if closed:
            raise StateError(f"{len(closed)} of these findings are already closed; reopen them (revoke the rule that "
                             "closed them) before grouping them with others")
        before = {i["incident_id"] for i in self.store.list_incidents(include_suppressed=True, limit=5000)
                  if set(i["finding_ids"]) & set(finding_ids)}
        group = self.state.create_group(finding_ids, title, user)
        self.retrawl()
        return {**group, "incident_id": group["group_id"], "replaced_incidents": sorted(before)}

    def ungroup(self, group_id: str) -> dict[str, Any]:
        """Dissolve an analyst's grouping: its findings go back to being grouped automatically."""
        group = self.state.delete_group(group_id)
        self.retrawl()
        return {**group, "incident_ids": sorted({self.store.incident_id_for_finding(f) or ""
                                                  for f in group["finding_ids"]} - {""})}

    def retrawl(self) -> dict[str, Any]:
        """Re-run the trawler with the current rules and exclusions, then reload the store."""
        from statpivot.trawl import Trawler, exclusions_from_rules

        known, exclusions = self.state.trawl_inputs()
        result = Trawler(self.entity_map, exclusions=exclusions_from_rules(exclusions),
                         system_live=self.state.live_systems()).run(
            self.config.data_dir / "events.parquet", self.config.data_dir, rules=known,
            new_normals=self.state.new_normal_rules(), groupings=self.state.groups())
        self.store.reload()
        return result.report

    # ------------------------------------------------------------------ internals

    def _safe_engine(self, call) -> dict[str, Any]:
        try:
            return call()
        except Exception as exc:  # noqa: BLE001 - the UI must keep working if the model is unavailable
            from statpivot.llm import redact

            return {"headline": "The AI assistant is unavailable", "answer": None,
                    "what_happened": redact(f"{type(exc).__name__}: {exc}", self.config.llm),
                    "significance": "low", "hypotheses": [], "steps": [], "error": True,
                    "caveats": ["You can still run your own steps and record a decision."]}

    def _prefetch(self, session: Session, assessment: dict[str, Any]) -> None:
        """Run proposed steps in the background so that clicking a card is instant."""
        for step in assessment.get("steps") or []:
            key = _spec_key(step["spec"])
            if key not in session.prefetched:
                session.prefetched[key] = self._pool.submit(_try_step, session.tools, step["spec"])

    def _append(self, session: Session, entry: dict[str, Any]) -> None:
        with session.lock:
            session.trail.append({"at": datetime.now().isoformat(timespec="seconds"), **entry})
            self.state.save_session(session.session_id, session.finding["finding_id"], session.user, session.trail)


def _try_step(tools: Tools, spec: dict[str, Any]) -> dict[str, Any] | None:
    try:
        return tools.run_step(spec)
    except PivotError:
        return None


def _spec_key(spec: dict[str, Any]) -> str:
    keep = {key: value for key, value in spec.items() if key not in ("title", "rationale")}
    return json.dumps(keep, sort_keys=True, default=str)


def _compact(entry: dict[str, Any]) -> dict[str, Any]:
    """A trail entry trimmed for the model: summaries rather than every row."""
    if entry["type"] != "step":
        return entry
    return {"type": "step", "step_id": entry["step_id"], "spec": entry["spec"], "description": entry["description"],
            "summary": summarise_rows(entry["rows"], limit=15), "rows": entry["rows"][:15],
            "overlay": [{"bucket": p["bucket"], "value": p["value"], "expected": p["expected"], "upper": p["upper"]}
                        for p in (entry.get("overlay") or [])]}
