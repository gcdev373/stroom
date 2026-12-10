"""Triage state: decisions, known-behaviour rules, baseline exclusions and entity annotations.

This is the only writable store. It is kept apart from the regenerated Parquet files so re-running the pipeline
never loses what people have recorded. Records are append-only: editing a rule creates a new version, revoking
one records who and why. Every write names the user.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DECISIONS = {
    "benign_new_normal": "Benign: the new normal (the level has permanently changed)",
    "benign_expected": "Benign: expected behaviour (it regularly happens)",
    "benign_one_off": "Benign: a one-off (leave it out of the baseline)",
    "data_quality": "Explained by data quality (mark it against the source)",
    "escalate": "Escalate: of interest (watch the entity)",
    "unsure": "Not sure (keep it open)",
}
# Outcomes that end the matter: the whole incident is closed when one is recorded.
CLOSING_DECISIONS = ("benign_expected", "benign_one_off", "benign_new_normal")
MAX_RULE_DAYS = 365
DEFAULT_RULE_DAYS = 90

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
  decision_id TEXT PRIMARY KEY, finding_id TEXT NOT NULL, decision TEXT NOT NULL, rationale TEXT,
  user TEXT NOT NULL, created TEXT NOT NULL, session_id TEXT, evidence TEXT, ai_draft TEXT, artefact_id TEXT);
CREATE TABLE IF NOT EXISTS rules (
  rule_id TEXT NOT NULL, version INTEGER NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL,
  status TEXT NOT NULL, user TEXT NOT NULL, created TEXT NOT NULL, finding_id TEXT, decision_id TEXT,
  reason TEXT, PRIMARY KEY (rule_id, version));
CREATE TABLE IF NOT EXISTS annotations (
  annotation_id TEXT PRIMARY KEY, entity_dim TEXT NOT NULL, entity TEXT NOT NULL, label TEXT NOT NULL,
  note TEXT, user TEXT NOT NULL, created TEXT NOT NULL, finding_id TEXT);
CREATE TABLE IF NOT EXISTS closures (
  closure_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, finding_ids TEXT NOT NULL, decision_id TEXT,
  rule_id TEXT, decision TEXT NOT NULL, user TEXT NOT NULL, created TEXT NOT NULL, rationale TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS incident_groups (
  group_id TEXT PRIMARY KEY, title TEXT, finding_ids TEXT NOT NULL, user TEXT NOT NULL, created TEXT NOT NULL,
  updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS background_added (
  finding_id TEXT PRIMARY KEY, group_key TEXT NOT NULL, user TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  session_id TEXT PRIMARY KEY, finding_id TEXT NOT NULL, user TEXT NOT NULL, created TEXT NOT NULL,
  updated TEXT NOT NULL, trail TEXT NOT NULL);
"""


MIN_RATIONALE = 10            # characters: a decision is recorded with the analyst's own reason, never an empty one
LEVEL_KINDS = ("daily", "delay", "floor")


def describe_artefact(artefact: dict[str, Any]) -> str:
    """One line saying what a decision or rule is: used in the Closed view, the audit trail and the graph's hover."""
    from statpivot.words import explain_rule

    kind = str(artefact.get("kind") or "")
    return explain_rule(kind, artefact.get("body") or {}) if kind else "recorded"


class StateError(ValueError):
    """Invalid triage input (shown to the analyst)."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _iso(value: Any, label: str) -> str:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None).isoformat()
    except ValueError as exc:
        raise StateError(f"{label} must be an ISO date-time") from exc


class StateStore:
    """SQLite-backed triage state. Thread-safe via a single lock (the prototype has few writers)."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(_SCHEMA)
            self._db.commit()

    def _rows(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._db.execute(sql, params).fetchall()]

    def _write(self, sql: str, params: tuple) -> None:
        with self._lock:
            self._db.execute(sql, params)
            self._db.commit()

    # ------------------------------------------------------------------ rules

    def validate_rule(self, kind: str, body: dict[str, Any], anchor: datetime) -> dict[str, Any]:
        """Normalise and check a rule body. Every rule is scoped and every rule expires.

        Validity is measured on the *data* timeline (bucket times), anchored at the finding the rule came from,
        so it behaves the same for replayed or synthetic data as for live data.
        """
        if kind not in ("known_behaviour", "baseline_exclusion", "baseline_reset", "watch", "system_live",
                    "new_normal"):
            raise StateError(f"Unknown rule kind '{kind}'")
        if kind == "system_live":
            return self._validate_system_live(body)
        if kind == "new_normal":
            return self._validate_new_normal(body, anchor)
        scope = None
        if kind == "baseline_exclusion" and body.get("scope"):
            # A one-off for whichever ticked things have a baseline: filed under the first of them.
            from statpivot.scopes import COLUMN_DIM, ScopeError, baseline_items, clean_scope

            try:
                scope = clean_scope(body["scope"])
            except ScopeError as exc:
                raise StateError(str(exc)) from exc
            keep = baseline_items(scope)
            if not keep:
                raise StateError("Tick a user, application, server or feed: baselines are kept for those, "
                                 "not for a machine or a department")
            body = {**body, "entity_dim": COLUMN_DIM[keep[0]["column"]], "entity": keep[0]["value"]}
        for key in ("entity_dim", "entity"):
            if not str(body.get(key) or "").strip():
                raise StateError(f"A rule needs a scope: '{key}' is required")
        clean = {key: body.get(key) for key in ("entity_dim", "entity", "action", "measure", "kind")
                 if body.get(key) not in (None, "", "*")}
        if scope:
            clean["scope"] = scope
        if kind == "known_behaviour":
            if body.get("ceiling") is None:
                raise StateError("A known-behaviour rule needs a ceiling, so something much bigger still alerts")
            clean["ceiling"] = float(body["ceiling"])
            if clean["ceiling"] <= 0:
                raise StateError("ceiling must be positive")
            if body.get("weekdays"):
                days = sorted({int(day) for day in body["weekdays"]})
                if not all(1 <= day <= 7 for day in days):
                    raise StateError("weekdays are ISO numbers 1 (Monday) to 7 (Sunday)")
                clean["weekdays"] = days
            if body.get("hours"):
                lo, hi = (int(value) for value in body["hours"])
                if not 0 <= lo <= hi <= 23:
                    raise StateError("hours must be [from, to] within 0-23")
                clean["hours"] = [lo, hi]
        if kind in ("baseline_exclusion",):
            clean["start"] = _iso(body.get("start"), "start")
            clean["end"] = _iso(body.get("end"), "end")
            if clean["end"] <= clean["start"]:
                raise StateError("end must be after start")
        if kind == "baseline_reset":
            clean["start"] = _iso(body.get("start"), "start")
        default_from = anchor.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        clean["valid_from"] = _iso(body.get("valid_from") or default_from.isoformat(), "valid_from")
        valid_from = datetime.fromisoformat(clean["valid_from"])
        clean["expires"] = _iso(body.get("expires") or (valid_from + timedelta(days=DEFAULT_RULE_DAYS)).isoformat(),
                                "expires")
        expires = datetime.fromisoformat(clean["expires"])
        if expires <= valid_from:
            raise StateError("expires must be after valid_from")
        if expires - valid_from > timedelta(days=MAX_RULE_DAYS):
            raise StateError(f"Rules may last at most {MAX_RULE_DAYS} days; they must be reviewed")
        return clean

    @staticmethod
    def _validate_new_normal(body: dict[str, Any], anchor: datetime) -> dict[str, Any]:
        """A declared new normal: what it is about (a scope of one or two things), the level, when it applies.

        The level is required: it is what keeps this from being a blind spot, since activity above it still alerts.
        """
        from statpivot.scopes import ScopeError, clean_scope, primary_entity

        try:
            scope = clean_scope(body.get("scope"))
        except ScopeError as exc:
            raise StateError(str(exc)) from exc
        try:
            level = float(body.get("level"))
        except (TypeError, ValueError) as exc:
            raise StateError("A new normal needs a level: the most per day that is still normal") from exc
        if level <= 0:
            raise StateError("The level must be positive")
        entity_dim, entity = primary_entity(scope)
        clean: dict[str, Any] = {"scope": scope, "entity_dim": entity_dim, "entity": entity, "level": level}
        if body.get("basis") == "expected":
            clean["basis"] = "expected"                    # recorded as expected behaviour rather than a changed level
        if body.get("level_kind") in LEVEL_KINDS and body["level_kind"] != "daily":
            clean["level_kind"] = body["level_kind"]       # a feed's delay or volume floor, not a per-day maximum
            if body.get("per") in ("hour", "day"):
                clean["per"] = body["per"]
        for key in ("action", "measure", "kind"):
            if body.get(key) not in (None, "", "*"):
                clean[key] = body[key]
        if body.get("weekdays"):
            days = sorted({int(day) for day in body["weekdays"]})
            if not all(1 <= day <= 7 for day in days):
                raise StateError("weekdays are ISO numbers 1 (Monday) to 7 (Sunday)")
            clean["weekdays"] = days
        if body.get("hours"):
            lo, hi = (int(value) for value in body["hours"])
            if not 0 <= lo <= hi <= 23:
                raise StateError("hours must be [from, to] within 0-23")
            clean["hours"] = [lo, hi]
        default_from = anchor.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        clean["valid_from"] = _iso(body.get("valid_from") or default_from.isoformat(), "valid_from")
        valid_from = datetime.fromisoformat(clean["valid_from"])
        clean["expires"] = _iso(body.get("expires") or (valid_from + timedelta(days=DEFAULT_RULE_DAYS)).isoformat(),
                                "expires")
        if datetime.fromisoformat(clean["expires"]) - valid_from > timedelta(days=MAX_RULE_DAYS):
            raise StateError(f"A new normal may last at most {MAX_RULE_DAYS} days; it must be reviewed")
        if datetime.fromisoformat(clean["expires"]) <= valid_from:
            raise StateError("expires must be after valid_from")
        return clean

    @staticmethod
    def _validate_system_live(body: dict[str, Any]) -> dict[str, Any]:
        """A declaration that a new system is in service from ``start``: its statistics begin then.

        Unlike a suppression it does not expire (a system does not stop being live after 90 days); it stays until
        revoked, and the Rules page shows it. ``expected_actions`` optionally records what it should send.
        """
        system = str(body.get("entity") or "").strip()
        if body.get("entity_dim") not in (None, "system") or not system:
            raise StateError("A live declaration names a system: entity_dim 'system' and an entity")
        clean: dict[str, Any] = {"entity_dim": "system", "entity": system, "start": _iso(body.get("start"), "start")}
        expected = [str(a).strip() for a in (body.get("expected_actions") or []) if str(a).strip()]
        if expected:
            clean["expected_actions"] = sorted(set(expected))
        return clean

    def live_systems(self) -> dict[str, datetime]:
        """Systems declared live and the time their statistics start."""
        return {rule["body"]["entity"]: datetime.fromisoformat(rule["body"]["start"])
                for rule in self.list_rules() if rule["kind"] == "system_live"}

    def add_rule(self, kind: str, body: dict[str, Any], user: str, anchor: datetime, finding_id: str | None = None,
                 decision_id: str | None = None, reason: str | None = None) -> dict[str, Any]:
        """Create version 1 of a new rule.

        Recording the same rule again for the same finding (a double click, a second submit, a retried request) returns
        the rule that already exists, marked ``duplicate``, instead of making a second identical one.
        """
        clean = self.validate_rule(kind, body, anchor)
        if finding_id:
            for rule in self.list_rules():
                if rule["kind"] == kind and rule["finding_id"] == finding_id and rule["body"] == clean:
                    return {**rule, "duplicate": True}
        rule_id = "r-" + uuid.uuid4().hex[:10]
        self._write("INSERT INTO rules VALUES (?, 1, ?, ?, 'active', ?, ?, ?, ?, ?)",
                    (rule_id, kind, json.dumps(clean), user, _now(), finding_id, decision_id, reason))
        return self.get_rule(rule_id)

    def update_rule(self, rule_id: str, body: dict[str, Any], user: str, anchor: datetime,
                    reason: str) -> dict[str, Any]:
        """Append a new version of an active rule; history is kept."""
        current = self.get_rule(rule_id)
        if not current or current["status"] != "active":
            raise StateError(f"No active rule {rule_id}")
        clean = self.validate_rule(current["kind"], {**current["body"], **body}, anchor)
        self._write("INSERT INTO rules VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)",
                    (rule_id, current["version"] + 1, current["kind"], json.dumps(clean), user, _now(),
                     current["finding_id"], current["decision_id"], reason))
        return self.get_rule(rule_id)

    def revoke_rule(self, rule_id: str, user: str, reason: str) -> dict[str, Any]:
        """Revoke a rule by appending a 'revoked' version. A reason is required."""
        if not reason or not reason.strip():
            raise StateError("A reason is required to revoke a rule")
        current = self.get_rule(rule_id)
        if not current or current["status"] != "active":
            raise StateError(f"No active rule {rule_id}")
        self._write("INSERT INTO rules VALUES (?, ?, ?, ?, 'revoked', ?, ?, ?, ?, ?)",
                    (rule_id, current["version"] + 1, current["kind"], json.dumps(current["body"]), user, _now(),
                     current["finding_id"], current["decision_id"], reason))
        return self.get_rule(rule_id)

    def get_rule(self, rule_id: str) -> dict[str, Any] | None:
        """Latest version of a rule."""
        rows = self._rows("SELECT * FROM rules WHERE rule_id = ? ORDER BY version DESC LIMIT 1", (rule_id,))
        return self._rule(rows[0]) if rows else None

    def rule_history(self, rule_id: str) -> list[dict[str, Any]]:
        """Every version of a rule, oldest first."""
        return [self._rule(row) for row in
                self._rows("SELECT * FROM rules WHERE rule_id = ? ORDER BY version", (rule_id,))]

    def list_rules(self, include_revoked: bool = False) -> list[dict[str, Any]]:
        """Latest version of every rule."""
        rows = self._rows("""
            SELECT r.* FROM rules r JOIN (SELECT rule_id, max(version) AS v FROM rules GROUP BY rule_id) m
              ON r.rule_id = m.rule_id AND r.version = m.v ORDER BY r.created DESC""")
        rules = [self._rule(row) for row in rows]
        return rules if include_revoked else [rule for rule in rules if rule["status"] == "active"]

    @staticmethod
    def _rule(row: dict[str, Any]) -> dict[str, Any]:
        return {**row, "body": json.loads(row["body"])}

    def rules_by_node(self) -> dict[str, int]:
        """How many active rules (known behaviours, new normals, live declarations...) each graph node is about."""
        from statpivot.graph import rule_nodes

        out: dict[str, int] = {}
        for rule in self.list_rules():
            for node in rule_nodes(rule):
                out[node] = out.get(node, 0) + 1
        return out

    def new_normal_rules(self) -> list[dict[str, Any]]:
        """Active new-normal rules in the shape the trawler takes."""
        return [{"rule_id": rule["rule_id"], **rule["body"]} for rule in self.list_rules()
                if rule["kind"] == "new_normal"]

    def trawl_inputs(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Active rules in the shapes the trawler takes: (known-behaviour rules, baseline exclusions)."""
        known, exclusions = [], []
        for rule in self.list_rules():
            body = rule["body"]
            if rule["kind"] == "known_behaviour":
                known.append({"rule_id": rule["rule_id"], **body})
            elif rule["kind"] == "baseline_exclusion":
                exclusions.append({"rule_id": rule["rule_id"], **body})
            elif rule["kind"] == "baseline_reset":
                # Learn nothing from before the reset point.
                exclusions.append({"rule_id": rule["rule_id"], **body, "start": "1970-01-01T00:00:00",
                                   "end": body["start"]})
        return known, exclusions

    # ------------------------------------------------------------------ decisions and annotations

    def record_decision(self, finding: dict[str, Any], decision: str, rationale: str, user: str,
                        session_id: str | None, evidence: list[Any], ai_draft: dict[str, Any] | None,
                        rule: dict[str, Any] | None) -> dict[str, Any]:
        """Record a triage decision and the artefact it creates (rule, exclusion or annotation)."""
        if decision not in DECISIONS:
            raise StateError(f"decision must be one of {sorted(DECISIONS)}")
        if not rationale or len(rationale.strip()) < MIN_RATIONALE:
            raise StateError("Say why, in your own words (at least a short sentence): what do you know about this "
                             "that the data cannot show? It is what the next analyst will read.")
        decision_id = "d-" + uuid.uuid4().hex[:10]
        anchor = datetime.fromisoformat(finding["bucket"])
        scope = {"entity_dim": finding["entity_dim"], "entity": finding["entity"]}
        overrides = rule or {}
        artefact = None
        if decision == "benign_expected" and overrides.get("scope"):
            # Chosen with the tick boxes: the same scoped, capped rule as a new normal, recorded as expected behaviour.
            artefact = self.add_rule("new_normal", {"action": None if finding["action"] == "*" else finding["action"],
                                                    "measure": finding["measure"], "kind": finding["kind"],
                                                    "basis": "expected", **overrides}, user, anchor,
                                     finding["finding_id"], decision_id, rationale)
        elif decision == "benign_expected":
            artefact = self.add_rule("known_behaviour", {**scope, **overrides}, user, anchor,
                                     finding["finding_id"], decision_id, rationale)
        elif decision == "benign_one_off":
            day = anchor.replace(hour=0, minute=0, second=0, microsecond=0)
            last = max((datetime.fromisoformat(str(m["bucket"])) for m in finding.get("_union") or []), default=anchor)
            last_day = last.replace(hour=0, minute=0, second=0, microsecond=0)
            default = {**({} if overrides.get("scope") else scope), "start": day.isoformat(),
                       "end": (max(day, last_day) + timedelta(days=1)).isoformat()}
            artefact = self.add_rule("baseline_exclusion", {**default, **overrides}, user, anchor,
                                     finding["finding_id"], decision_id, rationale)
        elif decision == "benign_new_normal":
            if not overrides.get("scope"):
                raise StateError("Say what the new normal is about (the user, their machine, both, the department...)")
            artefact = self.add_rule("new_normal", {"action": None if finding["action"] == "*" else finding["action"],
                                                    "measure": finding["measure"], "kind": finding["kind"],
                                                    **overrides}, user, anchor, finding["finding_id"],
                                     decision_id, rationale)
        elif decision == "escalate":
            artefact = self._watch(finding, overrides.get("scope"), rationale, user)
        elif decision == "data_quality":
            # A feed ticked in the panel is the one; otherwise the one named, otherwise the finding's own feed.
            ticked = next((i["value"] for i in overrides.get("scope") or [] if i.get("column") == "feed"), None)
            feed = ticked or overrides.get("feed") or (finding["entity"] if finding["entity_dim"] == "feed" else None)
            if not feed:
                raise StateError("Say which feed the data-quality problem was on ('feed')")
            artefact = self.annotate("feed", feed, "source_quality_issue", rationale, user, finding["finding_id"])
        if (artefact or {}).get("duplicate"):
            earlier = next((d for d in self.decisions_for(finding["finding_id"])
                            if d["artefact_id"] == (artefact.get("rule_id") or artefact.get("annotation_id"))), None)
            if earlier:
                return {"decision_id": earlier["decision_id"], "decision": decision, "artefact": artefact,
                        "duplicate": True}
        artefact_id = (artefact or {}).get("rule_id") or (artefact or {}).get("annotation_id")
        self._write("INSERT INTO decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (decision_id, finding["finding_id"], decision, rationale, user, _now(), session_id,
                     json.dumps(evidence, default=str), json.dumps(ai_draft) if ai_draft else None, artefact_id))
        return {"decision_id": decision_id, "decision": decision, "artefact": artefact}

    def _watch(self, finding: dict[str, Any], scope: Any, rationale: str, user: str) -> dict[str, Any]:
        """A watch note on every ticked entity (or, with nothing ticked, on the finding's own entity), each with the
        analyst's reason and the finding it came from, so each shows it on its own page and in the graph."""
        from statpivot.scopes import COLUMN_DIM, ScopeError, clean_scope

        if scope:
            try:
                targets = [(COLUMN_DIM[i["column"]], i["value"]) for i in clean_scope(scope)]
            except ScopeError as exc:
                raise StateError(str(exc)) from exc
        else:
            targets = [(finding["entity_dim"], finding["entity"])]
        made = [self.annotate(dim, entity, "watch", rationale, user, finding["finding_id"]) for dim, entity in targets]
        return {**made[0], "annotation_ids": [m["annotation_id"] for m in made],
                "entities": [{"entity_dim": m["entity_dim"], "entity": m["entity"]} for m in made],
                "duplicate": all(m.get("duplicate") for m in made)}

    def notes(self) -> list[dict[str, Any]]:
        """Every annotation (watch notes, source-quality notes), newest first."""
        return self._rows("SELECT * FROM annotations ORDER BY created DESC")

    def notes_by_node(self) -> dict[str, list[dict[str, Any]]]:
        """Annotations keyed by the graph node they are about (``kind:name``), so each entity can show its own."""
        from statpivot.graph import finding_node

        out: dict[str, list[dict[str, Any]]] = {}
        for note in self.notes():
            node = finding_node(note["entity_dim"], note["entity"])
            if node:
                out.setdefault(node, []).append(note)
        return out

    def annotate(self, entity_dim: str, entity: str, label: str, note: str, user: str,
                 finding_id: str | None = None) -> dict[str, Any]:
        """Attach a label (e.g. 'watch') to an entity in the world model (once per finding: a repeat is the same one)."""
        if finding_id:
            same = self._rows("SELECT * FROM annotations WHERE entity_dim = ? AND entity = ? AND label = ? AND finding_id = ?",
                              (entity_dim, entity, label, finding_id))
            if same:
                return {"annotation_id": same[0]["annotation_id"], "entity_dim": entity_dim, "entity": entity,
                        "label": label, "duplicate": True}
        annotation_id = "a-" + uuid.uuid4().hex[:10]
        self._write("INSERT INTO annotations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (annotation_id, entity_dim, entity, label, note, user, _now(), finding_id))
        return {"annotation_id": annotation_id, "entity_dim": entity_dim, "entity": entity, "label": label}

    # ------------------------------------------------------------------ analyst groupings of findings

    def groups(self) -> list[dict[str, Any]]:
        """Every analyst grouping, newest first. A group keeps its findings together as one incident, and apart from
        every other: it is exact. (A group of one finding keeps that finding out of the incident it would otherwise
        join.)"""
        return [{**row, "finding_ids": json.loads(row["finding_ids"])}
                for row in self._rows("SELECT * FROM incident_groups ORDER BY created DESC")]

    def group_of(self, finding_id: str) -> dict[str, Any] | None:
        return next((g for g in self.groups() if finding_id in g["finding_ids"]), None)

    def create_group(self, finding_ids: list[str], title: str | None, user: str) -> dict[str, Any]:
        """Group findings. A finding is in at most one group, so any already in another are moved (and a group left
        with none is removed). Returns the new group and the ids of the groups that changed."""
        ids = sorted({str(f) for f in finding_ids})
        if not ids:
            raise StateError("Choose at least one finding to group")
        title = (title or "").strip()[:200] or None
        changed: list[str] = []
        for old in self.groups():
            left = [f for f in old["finding_ids"] if f not in ids]
            if len(left) != len(old["finding_ids"]):
                changed.append(old["group_id"])
                if left:
                    self._write("UPDATE incident_groups SET finding_ids = ?, updated = ? WHERE group_id = ?",
                                (json.dumps(left), _now(), old["group_id"]))
                else:
                    self._write("DELETE FROM incident_groups WHERE group_id = ?", (old["group_id"],))
        group_id = "g" + uuid.uuid4().hex[:11]
        self._write("INSERT INTO incident_groups VALUES (?, ?, ?, ?, ?, ?)",
                    (group_id, title, json.dumps(ids), user, _now(), _now()))
        return {"group_id": group_id, "title": title, "finding_ids": ids, "user": user, "changed": changed}

    def rename_group(self, group_id: str, title: str | None) -> dict[str, Any]:
        found = next((g for g in self.groups() if g["group_id"] == group_id), None)
        if not found:
            raise StateError(f"No group {group_id}")
        title = (title or "").strip()[:200] or None
        self._write("UPDATE incident_groups SET title = ?, updated = ? WHERE group_id = ?", (title, _now(), group_id))
        return {**found, "title": title}

    def delete_group(self, group_id: str) -> dict[str, Any]:
        found = next((g for g in self.groups() if g["group_id"] == group_id), None)
        if not found:
            raise StateError(f"No group {group_id}")
        self._write("DELETE FROM incident_groups WHERE group_id = ?", (group_id,))
        return found

    # ------------------------------------------------------------------ background added to an incident

    def added_background(self) -> set[str]:
        """Findings an analyst has chosen to treat as part of the incident they sit behind."""
        return {row["finding_id"] for row in self._rows("SELECT finding_id FROM background_added")}

    def set_background(self, finding_ids: list[str], group_key: str, include: bool, user: str) -> None:
        """Add (or take back) a group of background findings. Idempotent: adding twice records it once."""
        for fid in finding_ids:
            if include:
                self._write("INSERT OR IGNORE INTO background_added VALUES (?, ?, ?, ?)", (fid, group_key, user, _now()))
            else:
                self._write("DELETE FROM background_added WHERE finding_id = ?", (fid,))

    # ------------------------------------------------------------------ closures

    def close_incident(self, incident_id: str, finding_ids: list[str], decision_id: str, rule_id: str | None,
                       decision: str, user: str, rationale: str, summary: str) -> dict[str, Any]:
        """Record that a decision closed a whole incident.

        The closure is kept against the *findings*, because an incident id is a hash of its members and changes when
        a re-trawl groups them differently.
        """
        again = next((c for c in self.closures() if c["decision_id"] == decision_id), None)
        if again:
            return {"closure_id": again["closure_id"], "incident_id": again["incident_id"],
                    "finding_ids": again["finding_ids"], "duplicate": True}
        closure_id = "c-" + uuid.uuid4().hex[:10]
        self._write("INSERT INTO closures VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (closure_id, incident_id, json.dumps(sorted(finding_ids)), decision_id, rule_id, decision, user,
                     _now(), rationale, summary))
        return {"closure_id": closure_id, "incident_id": incident_id, "finding_ids": sorted(finding_ids)}

    def closures(self) -> list[dict[str, Any]]:
        """Every closure with whether it still holds: one that rests on a rule stops holding when it is revoked."""
        active = {rule["rule_id"] for rule in self.list_rules()}
        out = []
        for row in self._rows("SELECT * FROM closures ORDER BY created DESC"):
            out.append({**row, "finding_ids": json.loads(row["finding_ids"]),
                        "active": row["rule_id"] is None or row["rule_id"] in active})
        return out

    def closed_finding_ids(self) -> set[str]:
        """Findings that are closed right now."""
        return {fid for closure in self.closures() if closure["active"] for fid in closure["finding_ids"]}

    def decisions_for(self, finding_id: str | None = None) -> list[dict[str, Any]]:
        """Decisions, optionally for one finding."""
        if finding_id:
            return self._rows("SELECT * FROM decisions WHERE finding_id = ? ORDER BY created", (finding_id,))
        return self._rows("SELECT * FROM decisions ORDER BY created DESC")

    def knowledge_for(self, entity_dim: str, entity: str) -> dict[str, Any]:
        """Everything recorded about an entity: rules and annotations (given to the AI as context)."""
        rules = [rule for rule in self.list_rules()
                 if rule["body"].get("entity_dim") == entity_dim and rule["body"].get("entity") == entity]
        annotations = self._rows("SELECT * FROM annotations WHERE entity_dim = ? AND entity = ? ORDER BY created",
                                 (entity_dim, entity))
        return {"rules": rules, "annotations": annotations}

    # ------------------------------------------------------------------ sessions (the evidence trail)

    def save_session(self, session_id: str, finding_id: str, user: str, trail: list[Any]) -> None:
        """Insert or update a triage session's trail."""
        now = _now()
        self._write("""INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(session_id) DO UPDATE SET updated = excluded.updated, trail = excluded.trail""",
                    (session_id, finding_id, user, now, now, json.dumps(trail, default=str)))

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        """One session with its trail."""
        rows = self._rows("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
        return {**rows[0], "trail": json.loads(rows[0]["trail"])} if rows else None
