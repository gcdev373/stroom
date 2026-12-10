"""Incident view: the instant page, and the assessment that arrives afterwards.

Opening an incident never waits for the model:

1. ``view`` returns immediately with the generated headline, the contribution statistics, the primary finding's
   chart, and the automatic pivots (cached by incident and data version; a few milliseconds when computed).
2. ``start_assessment`` begins the model call in the background, with all of that already in the first message, so
   it needs no tool-call rounds and one streamed request is enough. ``assessment_status`` is polled by the page.

The assessment is cached per incident and data version. Failures are reported in the status, never raised to the page.
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from statpivot.autopivot import cache_key, run_auto_pivots
from statpivot.graph import incident_centres
from statpivot.service import NotFound, TriageService
from statpivot.state import StateError
from statpivot.stages import stage_list
from statpivot.triage import Tools


@dataclass
class AssessmentJob:
    """The state of one background assessment."""

    status: str = "pending"            # pending | running | done | error
    started: float = field(default_factory=time.monotonic)
    seconds: float | None = None
    assessment: dict[str, Any] | None = None
    error: str | None = None


class IncidentService:
    """Serves incidents to the UI on top of :class:`TriageService` (which owns the store, state and engine)."""

    def __init__(self, triage: TriageService):
        self.triage = triage
        self.store = triage.store
        self._auto: dict[str, list[dict[str, Any]]] = {}
        self._jobs: dict[str, AssessmentJob] = {}
        # Reentrant: start_assessment reports status while holding the lock.
        self._lock = threading.RLock()
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="assess")

    # ------------------------------------------------------------------ instant page

    def incident_or_404(self, incident_id: str) -> dict[str, Any]:
        incident = self.store.get_incident(incident_id)
        if not incident:
            raise NotFound(f"No incident {incident_id}")
        return incident

    def auto_pivots(self, incident: dict[str, Any]) -> list[dict[str, Any]]:
        """The automatic pivots for an incident, computed once per data version."""
        key = cache_key(incident, self.store.version)
        with self._lock:
            cached = self._auto.get(key)
        if cached is not None:
            return cached
        finding = self.store.get_finding(incident["primary_finding_id"])
        results = run_auto_pivots(self.store, incident, finding)
        with self._lock:
            self._auto[key] = results
            if len(self._auto) > 500:                      # bounded: drop the oldest entries
                for stale in list(self._auto)[:100]:
                    self._auto.pop(stale, None)
        return results

    def gaps(self, incident: dict[str, Any]) -> list[dict[str, Any]]:
        """The unhealthy feed periods this incident is about, each with the feed's hourly series and learned normal."""
        about = {"latency": ("late",), "drop": ("silent", "low")}.get(incident["primary"]["kind"], ())
        out = []
        for period in incident.get("source_periods") or []:
            if period["status"] in about and period["feed"] == incident["primary"]["entity"]:
                out.append({**period, "series": self.store.period_series(period),
                            "dependent": self.store.findings_blinded_by(period)})
        return out[:3]

    def stage(self, incident_id: str, stage: str) -> dict[str, Any]:
        """The evidence for one stage of an attack chain (see :mod:`statpivot.stages`)."""
        from statpivot.stages import stage_view

        incident = self.incident_or_404(incident_id)
        if not incident.get("chain"):
            raise NotFound(f"Incident {incident_id} is not an attack chain")
        found = stage_view(self.store, incident, stage, self.store.get_finding(incident["primary_finding_id"]))
        if found is None:
            raise NotFound(f"There is nothing to show for stage '{stage}' of this incident")
        return found

    def incident_for_finding(self, finding_id: str) -> str:
        """The id of the incident a finding belongs to, so a finding opens as the page for its incident."""
        incident_id = self.store.incident_id_for_finding(finding_id)
        if not incident_id:
            raise NotFound(f"No finding {finding_id}")
        return incident_id

    def background_view(self, incident: dict[str, Any]) -> list[dict[str, Any]]:
        """The incident's background activity groups, each with whether the analyst has added it and the findings in it
        (sorted by time, with what they are and whether they are closed)."""
        added, closed = self.triage.state.added_background(), self.store.closed_ids()
        out = []
        for group in incident.get("background") or []:
            findings = [self.store.get_finding(f) for f in group["finding_ids"]]
            out.append({**{k: group[k] for k in ("key", "label", "count", "first", "last", "kind", "measure", "action")},
                        "added": all(f in added for f in group["finding_ids"]),
                        "closed": sum(1 for f in group["finding_ids"] if f in closed),
                        "findings": [{k: f[k] for k in ("finding_id", "kind", "grain", "entity_dim", "entity", "action",
                                                        "measure", "bucket", "value", "expected", "source_health")}
                                     for f in findings if f]})
        return out

    def set_background(self, incident_id: str, group_key: str, include: bool, user: str) -> dict[str, Any]:
        """Add a background group to the incident (so a decision on it covers the group too) or take it back."""
        incident = self.incident_or_404(incident_id)
        group = next((g for g in incident.get("background") or [] if g["key"] == group_key), None)
        if group is None:
            raise NotFound(f"No background group {group_key} in this incident")
        closed = [f for f in group["finding_ids"] if f in self.store.closed_ids()]
        if include and closed:
            raise StateError(f"{len(closed)} of these findings are already closed; they cannot be added")
        self.triage.state.set_background(group["finding_ids"], group_key, include, user)
        return {"incident_id": incident_id, "group": group_key, "added": include,
                "covers": self.incident_or_404(incident_id)["effective_finding_ids"]}

    def view(self, incident_id: str, finding_id: str | None = None) -> dict[str, Any]:
        """Everything the page needs to render at once, with no model call.

        ``finding_id`` focuses the page on one finding of the incident (the one the analyst clicked): its chart is
        shown instead of the primary finding's. A finding that is not in the incident is ignored.
        """
        incident = self.incident_or_404(incident_id)
        focus = finding_id if finding_id in incident["finding_ids"] else incident["primary_finding_id"]
        finding = self.store.get_finding(focus)
        members = [self.store.get_finding(fid) for fid in incident["finding_ids"]]
        return {
            "incident": incident,
            "stages": stage_list(incident) if incident.get("chain") else None,
            "gaps": self.gaps(incident),
            "focus_finding_id": focus,
            "closed_finding_ids": sorted(set(incident["finding_ids"]) & self.store.closed_ids()),
            "background": self.background_view(incident),
            "centres": incident_centres(incident),           # what it involves: each a way in to everything open about it
            "series": self.store.series_for_finding(finding),
            "findings": [m for m in members if m],
            "auto_pivots": self.auto_pivots(incident),
            "source_health": [row for row in self.store.health_summary() if self._overlaps(row, incident)],
            "recorded_knowledge": self.triage.state.knowledge_for(incident["primary"]["entity_dim"],
                                                                  incident["primary"]["entity"]),
            "assessment": self.assessment_status(incident_id),
            "engine": self.triage.engine.name,
        }

    @staticmethod
    def _overlaps(row: dict[str, Any], incident: dict[str, Any]) -> bool:
        return row["end"] > incident["start"] and row["start"] < incident["end"]

    # ------------------------------------------------------------------ asynchronous assessment

    def _job_key(self, incident_id: str) -> str:
        return f"{incident_id}|{self.store.version}"

    def assessment_status(self, incident_id: str) -> dict[str, Any]:
        """The current state of the incident's assessment: pending, running, done or error."""
        with self._lock:
            job = self._jobs.get(self._job_key(incident_id))
        if job is None:
            return {"status": "pending"}
        elapsed = job.seconds if job.seconds is not None else round(time.monotonic() - job.started, 1)
        return {"status": job.status, "seconds": elapsed, "assessment": job.assessment, "error": job.error,
                "engine": self.triage.engine.name}

    def start_assessment(self, incident_id: str, user: str, force: bool = False) -> dict[str, Any]:
        """Begin the assessment in the background (idempotent: an existing one is reused unless ``force``)."""
        incident = self.incident_or_404(incident_id)
        key = self._job_key(incident_id)
        with self._lock:
            existing = self._jobs.get(key)
            if existing and not force and existing.status in ("running", "done"):
                return self.assessment_status(incident_id)
            self._jobs[key] = AssessmentJob(status="running")
        self._pool.submit(self._run_assessment, key, incident, user)
        return self.assessment_status(incident_id)

    def _run_assessment(self, key: str, incident: dict[str, Any], user: str) -> None:
        job = self._jobs[key]
        try:
            finding = self.store.get_finding(incident["primary_finding_id"])
            context = self.triage.context_for(finding)
            context["incident"] = _incident_for_model(incident)
            context["automatic_pivots"] = [_pivot_for_model(p) for p in self.auto_pivots(incident)]
            tools = Tools(self.store, self.triage.state, finding)
            assessment = self.triage.engine.assess(context, tools)
            # Evidence the model should cite is the automatic pivots, labelled by their keys.
            job.assessment, job.status = assessment, "done"
        except Exception as exc:  # noqa: BLE001 - reported in the status; the page keeps working
            from statpivot.llm import redact

            job.error, job.status = redact(f"{type(exc).__name__}: {exc}", self.triage.config.llm), "error"
        finally:
            job.seconds = round(time.monotonic() - job.started, 1)

    def open_session(self, incident_id: str, user: str, finding_id: str | None = None) -> dict[str, Any]:
        """Open a triage session for the incident's primary finding (or the focused one), seeded with the automatic
        pivots as steps.

        The sessions machinery (steps, questions, decisions, the evidence trail) is unchanged; the automatic pivots
        simply appear in the trail as steps that were ``ran automatically``.
        """
        incident = self.incident_or_404(incident_id)
        focus = finding_id if finding_id in incident["finding_ids"] else incident["primary_finding_id"]
        covers = incident["effective_finding_ids"]
        if len(covers) > 1 and set(covers) != set(incident.get("core_finding_ids") or covers):
            # Background has been added: the decision is over the core plus those groups, from their combined activity.
            view = self.triage.open_selection(covers, user)
        else:
            view = self.triage.open_session(focus, user, assess=False)
        session = self.triage.session_or_404(view["session_id"])
        for pivot in self.auto_pivots(incident):
            if pivot["error"]:
                continue
            self.triage._append(session, {  # noqa: SLF001 - same package, one writer of the trail
                "type": "step", "proposed_by": "auto", "step_id": "s-" + uuid.uuid4().hex[:8],
                "spec": pivot["spec"], "description": pivot["description"], "window": pivot["window"],
                "columns": pivot["columns"], "rows": pivot["rows"], "overlay": pivot["overlay"],
                "row_count": pivot["row_count"], "ms": pivot["ms"], "prefetched": True,
                "takeaway": pivot["takeaway"]})
        return self.triage.view(view["session_id"])


def _incident_for_model(incident: dict[str, Any]) -> dict[str, Any]:
    keep = ("headline", "facts", "category", "concern_level", "shape", "actor", "actor_department", "distinct_users",
            "top_share", "systems", "start", "end", "change_record", "recent_changes", "source_degraded", "evidence",
            "primary", "finding_count", "chain", "event_health", "source_periods")
    return {key: incident.get(key) for key in keep}


def _pivot_for_model(pivot: dict[str, Any]) -> dict[str, Any]:
    """A compact view of an automatic pivot for the model: what was asked, the takeaway, and the top rows."""
    return {"id": pivot["key"], "question": pivot["title"], "description": pivot["description"],
            "takeaway": pivot["takeaway"], "top_rows": pivot["rows"][:8], "error": pivot["error"]}
