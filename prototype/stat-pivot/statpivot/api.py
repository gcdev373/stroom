"""HTTP API (FastAPI) for the triage UI.

Run:  python -m statpivot serve

Identity: the prototype takes the analyst's name from the ``X-Statpivot-User`` header (set by the UI's sign-in box
or by a fronting proxy). Real authentication (OIDC via Stroom's identity provider) is deferred and listed in the
README. Every write records the user.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from statpivot.config import PROTOTYPE_ROOT, AppConfig, load_config
from statpivot.ontology import EntityMap, load_entity_map
from statpivot.pivot import PivotError
from statpivot.entityview import EntityViews
from statpivot.incident_service import IncidentService
from statpivot.service import NotFound, TriageService
from statpivot.state import StateError

LOG = logging.getLogger("statpivot.api")
USER_PATTERN = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
UI_DIST = PROTOTYPE_ROOT / "ui" / "dist"
CSP = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; connect-src 'self'"


class OpenSession(BaseModel):
    finding_id: str = Field(max_length=64)


class RunStep(BaseModel):
    spec: dict[str, Any]
    proposed: bool = False


class Ask(BaseModel):
    question: str | None = Field(default=None, max_length=1000)


class Draft(BaseModel):
    decision: str | None = None


class Decide(BaseModel):
    decision: str
    rationale: str = Field(max_length=2000)
    rule: dict[str, Any] | None = None
    ai_draft: dict[str, Any] | None = None


class MarkLive(BaseModel):
    rationale: str = Field(min_length=3, max_length=2000)
    start: str | None = None
    expected_actions: list[str] | None = None


class BackgroundBody(BaseModel):
    group: str = Field(max_length=200)
    include: bool


class SelectionBody(BaseModel):
    finding_ids: list[str] = Field(min_length=1, max_length=500)


class GroupBody(BaseModel):
    finding_ids: list[str] = Field(min_length=1, max_length=500)
    title: str | None = Field(default=None, max_length=200)


class GroupTitle(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class NewNormalEvaluate(BaseModel):
    scope: list[dict[str, str]]
    window: str | None = None
    custom: dict[str, Any] | None = None


class OutcomeExplain(BaseModel):
    decision: str
    rule: dict[str, Any] = {}


class NewNormalPreview(BaseModel):
    scope: list[dict[str, str]]
    weekdays: list[int] | None = None
    hours: list[int] | None = None
    level: float = Field(gt=0)


class Revoke(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


def current_user(x_statpivot_user: str | None = Header(default=None)) -> str:
    """The analyst's identity (prototype: a header). Missing or malformed names are rejected."""
    if not x_statpivot_user or not USER_PATTERN.match(x_statpivot_user):
        raise HTTPException(401, "Sign in first (X-Statpivot-User header missing or invalid)")
    return x_statpivot_user


def _install_handlers(app: FastAPI) -> None:
    for error, status in ((NotFound, 404), (PivotError, 422), (StateError, 422)):
        async def handler(_: Request, exc: Exception, status=status):
            return JSONResponse({"detail": str(exc)}, status_code=status)
        app.add_exception_handler(error, handler)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = CSP
        return response


def create_app(config: AppConfig | None = None, entity_map: EntityMap | None = None,
               service: TriageService | None = None) -> FastAPI:
    """Build the app. Tests can inject a service with a mock engine and temporary data."""
    config = config or load_config()
    if service is None:
        entity_map = entity_map or load_entity_map(config.schema_dir,
                                                   PROTOTYPE_ROOT / "curation" / "entity-curation.yaml")
        service = TriageService(config, entity_map)
    app = FastAPI(title="stat-pivot prototype", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.service = service
    incidents = IncidentService(service)
    app.state.incidents = incidents
    _install_handlers(app)
    LOG.info("Starting with configuration %s", config.describe())

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "engine": service.engine.name, "llm": config.llm.describe(),
                "data": service.store.data_bounds()}

    @app.get("/api/ontology")
    def ontology() -> dict[str, Any]:
        return service.entity_map.to_dict()

    @app.get("/api/findings")
    def findings(include_suppressed: bool = False) -> list[dict[str, Any]]:
        return service.store.list_findings(include_suppressed=include_suppressed, limit=200)

    @app.get("/api/overview")
    def overview() -> dict[str, Any]:
        return service.store.overview()

    @app.get("/api/incidents")
    def list_incidents(category: str | None = None, include_suppressed: bool = False) -> list[dict[str, Any]]:
        if category and category not in service.entity_map.categories:
            raise HTTPException(422, f"Unknown category '{category}'")
        return service.store.list_incidents(category=category, include_suppressed=include_suppressed)

    @app.get("/api/incidents/{incident_id}")
    def get_incident(incident_id: str, finding: str | None = None) -> dict[str, Any]:
        return incidents.view(incident_id, finding)

    @app.get("/api/incidents/{incident_id}/stages/{stage}")
    def incident_stage(incident_id: str, stage: str) -> dict[str, Any]:
        return incidents.stage(incident_id, stage)

    @app.get("/api/findings/{finding_id}/incident")
    def finding_incident(finding_id: str) -> dict[str, str]:
        return {"incident_id": incidents.incident_for_finding(finding_id)}

    @app.post("/api/incidents/{incident_id}/assessment")
    def start_assessment(incident_id: str, force: bool = False, user: str = Depends(current_user)) -> dict[str, Any]:
        return incidents.start_assessment(incident_id, user, force=force)

    @app.get("/api/incidents/{incident_id}/assessment")
    def assessment_status(incident_id: str) -> dict[str, Any]:
        incidents.incident_or_404(incident_id)
        return incidents.assessment_status(incident_id)

    @app.post("/api/incidents/{incident_id}/sessions")
    def open_incident_session(incident_id: str, finding: str | None = None,
                              user: str = Depends(current_user)) -> dict[str, Any]:
        return incidents.open_session(incident_id, user, finding)

    @app.post("/api/incidents/{incident_id}/background")
    def set_background(incident_id: str, body: BackgroundBody, user: str = Depends(current_user)) -> dict[str, Any]:
        """Add (or take back) a group of earlier activity as part of this incident: one tick for the whole group."""
        return incidents.set_background(incident_id, body.group, body.include, user)

    @app.get("/api/source-health")
    def source_health() -> dict[str, Any]:
        return {"periods": service.store.health_periods(), "hourly": service.store.source_health()}

    @app.post("/api/sessions")
    def open_session(body: OpenSession, user: str = Depends(current_user)) -> dict[str, Any]:
        return service.open_session(body.finding_id, user)

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.view(session_id)

    @app.post("/api/sessions/{session_id}/steps")
    def run_step(session_id: str, body: RunStep, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.run_step(session_id, body.spec, body.proposed)

    @app.post("/api/sessions/{session_id}/ask")
    def ask(session_id: str, body: Ask, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.ask(session_id, body.question)

    @app.post("/api/sessions/{session_id}/draft")
    def draft(session_id: str, body: Draft, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.draft_decision(session_id, body.decision)

    @app.get("/api/sessions/{session_id}/new-normal")
    def new_normal(session_id: str, quick: bool = False, _: str = Depends(current_user)) -> dict[str, Any]:
        """The options for what a finding could be the new normal of. ``quick`` skips the model: the options and a
        rule-based recommendation come back at once, and the page asks again without it for the model's."""
        return service.new_normal_options(session_id, advise=not quick)

    @app.post("/api/sessions/{session_id}/new-normal/evaluate")
    def new_normal_evaluate(session_id: str, body: NewNormalEvaluate, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.evaluate_new_normal(session_id, body.scope, body.window, body.custom)

    @app.post("/api/sessions/{session_id}/outcome/explain")
    def outcome_explain(session_id: str, body: OutcomeExplain, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.explain_outcome(session_id, body.decision, body.rule)

    @app.post("/api/sessions/{session_id}/new-normal/preview")
    def new_normal_preview(session_id: str, body: NewNormalPreview, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.new_normal_preview(session_id, body.scope, body.weekdays, body.hours, body.level)

    @app.get("/api/graph")
    def graph(centre: list[str] | None = Query(default=None), incident: str | None = None, depth: int = 1,
              cap: int = 60, days: int | None = None, rels: list[str] | None = Query(default=None),
              expand: list[str] | None = Query(default=None)) -> dict[str, Any]:
        """A neighbourhood: of the given nodes (``kind:name``) or of everything an incident is about."""
        from statpivot.graph import incident_centres

        centres = list(centre or [])
        if incident:
            found = service.store.get_incident(incident)
            if not found:
                raise NotFound(f"No incident {incident}")
            centres += [c for c in incident_centres(found) if c not in centres]
        if not centres:
            raise HTTPException(422, "Give a centre (kind:name) or an incident")
        return service.store.graph(centres, depth, cap, days, rels, expand)

    @app.get("/api/graph/estate")
    def graph_estate() -> dict[str, Any]:
        return service.store.estate()

    @app.get("/api/entities")
    def entities(q: str = "", kind: str | None = None) -> list[dict[str, Any]]:
        return service.store.entities(q, kind)

    def rule_view(rule: dict[str, Any]) -> dict[str, Any]:
        """A rule as the pages show it: what it is in words, what it is about, and the incident it was recorded from."""
        from statpivot.graph import rule_nodes
        from statpivot.state import describe_artefact

        incident_id = service.store.incident_id_for_finding(rule["finding_id"]) if rule.get("finding_id") else None
        return {**rule, "nodes": rule_nodes(rule), "summary": describe_artefact(rule), "incident_id": incident_id}

    entity_views = EntityViews(service.store, service.state)

    @app.post("/api/selections")
    def open_selection(body: SelectionBody, user: str = Depends(current_user)) -> dict[str, Any]:
        """A session over several findings, for one decision that closes exactly these (the rest stays open)."""
        return service.open_selection(body.finding_ids, user)

    @app.post("/api/groups")
    def group_findings(body: GroupBody, user: str = Depends(current_user)) -> dict[str, Any]:
        """Group findings into one incident (an analyst's grouping: exact, and kept across re-trawls)."""
        return service.group_findings(body.finding_ids, body.title, user)

    @app.patch("/api/groups/{group_id}")
    def rename_group(group_id: str, body: GroupTitle, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.state.rename_group(group_id, body.title)

    @app.delete("/api/groups/{group_id}")
    def ungroup(group_id: str, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.ungroup(group_id)

    @app.get("/api/entity-views")
    def entity_list(kind: str | None = None, q: str = "", include_quiet: bool = False, limit: int = 100) -> dict[str, Any]:
        """Entities ordered by how many open findings relate to them, with the kinds for the tabs."""
        return {"entities": entity_views.entity_list(kind, include_quiet, q, min(max(limit, 1), 500)),
                "kinds": entity_views.kinds()}

    @app.get("/api/entity-views/{kind}/{name:path}")
    def entity_page(kind: str, name: str) -> dict[str, Any]:
        """One entity: its open findings in three tiers (about it, in an incident involving it, context), then history."""
        found = entity_views.page(kind, name)
        if not found:
            raise NotFound(f"No {kind} named {name}")
        return found

    @app.get("/api/entities/{kind}/{name:path}")
    def entity(kind: str, name: str) -> dict[str, Any]:
        found = service.store.entity(kind, name)
        if not found:
            raise NotFound(f"No {kind} named {name}")
        # The known behaviours, new normals and declarations recorded about this entity (or a scope that includes it),
        # each with the reason the analyst gave, so the graph can list them and link to each one.
        node = f"{kind}:{name}"
        found["rules"] = [{k: r[k] for k in ("rule_id", "kind", "body", "user", "reason", "summary", "created",
                                             "incident_id")}
                          for r in map(rule_view, service.state.list_rules()) if node in r["nodes"]]
        found["notes"] = [{**n, "incident_id": service.store.incident_id_for_finding(n["finding_id"])
                           if n.get("finding_id") else None}
                          for n in service.state.notes_by_node().get(node, [])]
        return found

    @app.get("/api/closed")
    def closed() -> list[dict[str, Any]]:
        by_id = {i["incident_id"]: i for i in service.store.closed_incidents()}
        return [{**closure, "headline": (by_id.get(closure["incident_id"]) or {}).get("headline")}
                for closure in service.state.closures()]

    @app.post("/api/sessions/{session_id}/decision")
    def decide(session_id: str, body: Decide, _: str = Depends(current_user)) -> dict[str, Any]:
        return service.decide(session_id, body.decision, body.rationale, body.rule, body.ai_draft)

    @app.get("/api/new-systems")
    def new_systems() -> list[dict[str, Any]]:
        return service.store.new_systems()

    @app.get("/api/new-systems/{system}")
    def new_system(system: str) -> dict[str, Any]:
        found = service.store.new_system(system)
        if not found:
            raise NotFound(f"'{system}' is not a new system")
        return found

    @app.post("/api/new-systems/{system}/live")
    def mark_live(system: str, body: MarkLive, user: str = Depends(current_user)) -> dict[str, Any]:
        return service.mark_live(system, user, body.rationale, body.start, body.expected_actions)

    @app.get("/api/rules")
    def rules(include_revoked: bool = False) -> list[dict[str, Any]]:
        # Each rule says which entities of the graph it is about, so the Rules page can link to them.
        return [rule_view(rule) for rule in service.state.list_rules(include_revoked=include_revoked)]

    @app.get("/api/rules/{rule_id}")
    def rule(rule_id: str) -> dict[str, Any]:
        """One rule with its history and the decision that made it: the page every list of rules links to."""
        found = service.state.get_rule(rule_id)
        if not found:
            raise NotFound(f"No rule {rule_id}")
        decision = next((d for d in service.state.decisions_for(found["finding_id"])
                         if d["artefact_id"] == rule_id), None) if found.get("finding_id") else None
        return {**rule_view(found), "history": service.state.rule_history(rule_id),
                "decision": decision and {k: decision[k] for k in ("decision_id", "decision", "rationale", "user",
                                                                     "created")}}

    @app.get("/api/rules/{rule_id}/history")
    def rule_history(rule_id: str) -> list[dict[str, Any]]:
        return service.state.rule_history(rule_id)

    @app.post("/api/rules/{rule_id}/revoke")
    def revoke(rule_id: str, body: Revoke, user: str = Depends(current_user)) -> dict[str, Any]:
        return service.state.revoke_rule(rule_id, user, body.reason)

    @app.get("/api/decisions")
    def decisions() -> list[dict[str, Any]]:
        return service.state.decisions_for()

    @app.post("/api/retrawl")
    def retrawl(_: str = Depends(current_user)) -> dict[str, Any]:
        return service.retrawl()

    if (UI_DIST / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            return FileResponse(UI_DIST / "index.html")

    return app
