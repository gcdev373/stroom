"""Entity-centric views of the findings: for one machine, application, feed, user... what is open about it now, with
what was closed before for context, and a list of every entity ordered by how much is open.

A finding is *related* to an entity in one of three ways, and the view says which so the analyst can judge:

* ``about``   - the finding's own entity is it (a spike in the application's volume, a user's off-hours activity);
* ``incident`` - the finding is in an incident that involves it (the machines and accounts of an attack chain, the user
  and the application of a spike), whatever the finding's own entity is;
* ``context`` - the finding merely touches it: its feed was silent when the finding happened, or another finding sits on
  an application the entity's finding names. Shown for context; never pre-selected for a group decision.

Being related is not the same as being grouped: grouping findings into one incident is an analyst's decision
(:mod:`statpivot.groups`); this module only shows what is nearby.
"""

from __future__ import annotations

from typing import Any

from statpivot.graph import finding_node, incident_centres, rule_nodes, split_id

TIERS = ("about", "incident", "context")
LIST_KINDS = ("user", "machine", "system", "feed", "server", "department")
HISTORY_LIMIT = 200


def node_of(kind: str, name: str) -> str:
    return f"{kind}:{name}"


def finding_entities(finding: dict[str, Any]) -> list[str]:
    """The graph nodes a finding is itself about (its own entity)."""
    node = finding_node(finding["entity_dim"], finding["entity"])
    return [node] if node else []


class EntityViews:
    """Reads the store's findings and incidents, and the state store's closures, rules and notes."""

    def __init__(self, store: Any, state: Any):
        self.store, self.state = store, state

    # ------------------------------------------------------------------ the raw material

    def _findings(self) -> dict[str, dict[str, Any]]:
        return {f["finding_id"]: f for f in self.store.query("SELECT * FROM findings")}

    def _incidents(self) -> list[dict[str, Any]]:
        """Every incident, open or closed (but not those a rule suppressed outright), with its centres."""
        out = []
        for incident in self.store.list_incidents(include_suppressed=True, limit=5000):
            out.append({**incident, "centres": incident_centres(incident)})
        return out

    def _closure_by_finding(self) -> dict[str, dict[str, Any]]:
        held: dict[str, dict[str, Any]] = {}
        for closure in self.state.closures():           # newest first: the latest closure wins
            for fid in closure["finding_ids"]:
                held.setdefault(fid, closure)
        return held

    # ------------------------------------------------------------------ relating findings to entities

    def relations(self) -> dict[str, dict[str, tuple[str, str]]]:
        """node id -> {finding_id: (tier, why)} for every finding, computed once per call.

        ``about`` beats ``incident`` beats ``context`` when one finding relates to the same entity in several ways.
        """
        findings = self._findings()
        incidents = self._incidents()
        by_finding = {fid: inc for inc in incidents for fid in inc["finding_ids"]}
        out: dict[str, dict[str, tuple[str, str]]] = {}

        def relate(node: str, fid: str, tier: str, why: str) -> None:
            slot = out.setdefault(node, {})
            if fid not in slot or TIERS.index(tier) < TIERS.index(slot[fid][0]):
                slot[fid] = (tier, why)

        for fid, finding in findings.items():
            for node in finding_entities(finding):
                relate(node, fid, "about", "it is what this finding is about")
            incident = by_finding.get(fid)
            if incident:
                for node in incident["centres"]:
                    relate(node, fid, "incident", "part of an incident that involves it")
            for part in (finding.get("degraded_feeds") or "").split(","):
                feed, _, status = part.strip().partition(":")          # stored as "FEED-NET:late, FEED-IDP:silent"
                if feed:
                    relate(node_of("feed", feed), fid, "context",
                           f"{feed} was {status or 'not healthy'} when this happened, so it was not fully visible "
                           "and may be incomplete")
        # Findings on an application the entity's incident touches: context for every centre of that incident.
        for incident in incidents:
            for system in incident.get("systems") or []:
                for fid, finding in findings.items():
                    if finding["entity_dim"] == "system" and finding["entity"] == system and fid not in incident["finding_ids"]:
                        for node in incident["centres"]:
                            relate(node, fid, "context", f"another finding on {system}, which this incident touches")
        return out

    # ------------------------------------------------------------------ one finding, as the pages show it

    def _row(self, finding: dict[str, Any], tier: str, incident: dict[str, Any] | None,
             closure: dict[str, Any] | None, why: str = "") -> dict[str, Any]:
        closed = closure is not None and closure["active"] and finding["status"] != "rule_exceeded"
        state = ("closed" if closed else "suppressed" if finding["status"] == "suppressed"
                 else "exceeded" if finding["status"] == "rule_exceeded" else "open")
        return {
            **{k: finding[k] for k in ("finding_id", "kind", "grain", "entity_dim", "entity", "action", "measure",
                                       "bucket", "value", "expected", "score", "status", "source_health",
                                       "degraded_feeds", "suppressed_by")},
            "tier": tier, "why": why, "state": state,
            "incident_id": incident["incident_id"] if incident else None,
            "incident_headline": incident["headline"] if incident else None,
            "closure": ({k: closure[k] for k in ("closure_id", "decision", "user", "created", "rationale", "summary",
                                                 "rule_id", "active")} if closure else None)}

    # ------------------------------------------------------------------ the list of entities

    def entity_list(self, kind: str | None = None, include_quiet: bool = False, query: str = "",
                    limit: int = 100) -> list[dict[str, Any]]:
        """Entities ordered by how many open findings relate to them (then by their highest concern).

        Only ``about`` and ``incident`` relations are counted as "its findings": a context finding is shown on the
        page but does not push an entity up the list.
        """
        findings = self._findings()
        incidents = self._incidents()
        by_finding = {fid: inc for inc in incidents for fid in inc["finding_ids"]}
        held = self._closure_by_finding()
        rows: list[dict[str, Any]] = []
        for node, related in self.relations().items():
            node_kind, name = split_id(node)
            if node_kind not in LIST_KINDS or (kind and node_kind != kind) or (query and query.lower() not in name.lower()):
                continue
            mine = {fid: tier for fid, (tier, _) in related.items() if tier != "context"}
            states = {fid: self._row(findings[fid], tier, by_finding.get(fid), held.get(fid))["state"]
                      for fid, tier in mine.items()}
            open_ids = [fid for fid, s in states.items() if s in ("open", "exceeded")]
            if not open_ids and not include_quiet:
                continue
            incident_ids = {by_finding[fid]["incident_id"] for fid in open_ids if fid in by_finding}
            top = max((by_finding[fid]["concern_level"] for fid in open_ids if fid in by_finding), default=0)
            rows.append({"kind": node_kind, "name": name, "node": node, "open": len(open_ids),
                         "incidents": len(incident_ids), "closed": sum(1 for s in states.values() if s == "closed"),
                         "suppressed": sum(1 for s in states.values() if s == "suppressed"), "top_concern": top,
                         "top_score": max((findings[fid]["score"] for fid in open_ids), default=0)})
        rows.sort(key=lambda r: (-r["open"], -r["top_concern"], -r["top_score"], r["kind"], r["name"]))
        return rows[:limit]

    def kinds(self) -> list[dict[str, Any]]:
        """For the tabs: each kind of entity with how many have something open."""
        counts = {k: 0 for k in LIST_KINDS}
        for row in self.entity_list(include_quiet=False, limit=100000):
            counts[row["kind"]] += 1
        return [{"kind": k, "with_open": counts[k]} for k in LIST_KINDS]

    # ------------------------------------------------------------------ one entity

    def page(self, kind: str, name: str) -> dict[str, Any] | None:
        """Everything about one entity: open findings in three tiers (grouped by incident), then history."""
        node = node_of(kind, name)
        findings = self._findings()
        related = self.relations().get(node)
        if related is None and not self.store.query("SELECT 1 FROM entities WHERE kind = ? AND id = ?", [kind, name]):
            return None
        related = related or {}
        incidents = {i["incident_id"]: i for i in self._incidents()}
        by_finding = {fid: incidents[iid] for iid, i in incidents.items() for fid in i["finding_ids"]}
        held = self._closure_by_finding()
        rows = [self._row(findings[fid], tier, by_finding.get(fid), held.get(fid), why)
                for fid, (tier, why) in related.items()]
        live = [r for r in rows if r["state"] in ("open", "exceeded")]
        done = [r for r in rows if r["state"] in ("closed", "suppressed")]
        live.sort(key=lambda r: (TIERS.index(r["tier"]), -r["score"], r["finding_id"]))
        done.sort(key=lambda r: ((r["closure"] or {}).get("created") or "", r["bucket"]), reverse=True)
        groups: dict[str, dict[str, Any]] = {}
        for row in live:
            key = row["incident_id"] or row["finding_id"]
            incident = incidents.get(row["incident_id"] or "")
            group = groups.setdefault(key, {
                "incident_id": row["incident_id"], "headline": row["incident_headline"] or row["entity"],
                "concern_level": incident["concern_level"] if incident else 0,
                "category": incident["category"] if incident else None,
                "size": len(incident.get("core_finding_ids") or incident["finding_ids"]) if incident else 1,
                "background": [],
                "grouped": ({k: incident["group"][k] for k in ("group_id", "title", "user")}
                            if incident and incident.get("group") else None),
                "findings": [], "tier": row["tier"]})
            group["tier"] = min(group["tier"], row["tier"], key=TIERS.index)
            core = set((incident or {}).get("core_finding_ids") or (incident or {}).get("finding_ids") or [row["finding_id"]])
            if row["finding_id"] in core:                 # the rest of an incident's findings are its background
                group["findings"].append(row)
        added = self.state.added_background()
        for group in groups.values():
            incident = incidents.get(group["incident_id"] or "")
            if incident and group["tier"] != "context":                  # context shows only what touches the entity
                have = {f["finding_id"] for f in group["findings"]}
                for fid in incident.get("core_finding_ids") or []:        # the whole event, not only what touches this entity
                    if fid not in have and fid in findings:
                        extra = self._row(findings[fid], "incident", incident, held.get(fid),
                                          "part of the same incident")
                        if extra["state"] in ("open", "exceeded"):
                            group["findings"].append(extra)
                for bg in incident.get("background") or []:
                    rows_bg = [self._row(findings[f], "background", incident, held.get(f), "earlier activity by the same person")
                               for f in bg["finding_ids"] if f in findings]
                    open_bg = [r for r in rows_bg if r["state"] in ("open", "exceeded")]
                    if open_bg:
                        group["background"].append({
                            **{k: bg[k] for k in ("key", "label", "count", "first", "last")},
                            "open": len(open_bg), "added": all(f in added for f in bg["finding_ids"]),
                            "findings": sorted(open_bg, key=lambda r: r["bucket"], reverse=True)})
            group["findings"].sort(key=lambda r: r["bucket"], reverse=True)         # newest first
            reasons = {f["why"] for f in group["findings"]}
            group["why"] = reasons.pop() if len(reasons) == 1 else None       # said once, not on every line
        ordered = sorted(groups.values(), key=lambda g: (TIERS.index(g["tier"]), -g["concern_level"], g["headline"]))
        profile = self.store.entity(kind, name) or {}
        def earlier(row: dict[str, Any]) -> bool:
            """Related only through the same person's history: shown as background, not as part of the event."""
            incident = incidents.get(row["incident_id"] or "")
            core = (incident or {}).get("core_finding_ids")
            return bool(incident) and core is not None and row["finding_id"] not in core and row["tier"] != "context"

        node_rules = [r for r in self.state.list_rules() if node in rule_nodes(r)]
        notes = self.state.notes_by_node().get(node, [])
        return {
            "kind": kind, "name": name, "node": node,
            "counts": {"open": sum(1 for r in live if r["tier"] != "context"),
                       "about": sum(1 for r in live if r["tier"] == "about" and not earlier(r)),
                       "incident": sum(1 for r in live if r["tier"] == "incident" and not earlier(r)),
                       "earlier": sum(1 for r in live if earlier(r)),
                       "context": sum(1 for r in live if r["tier"] == "context"),
                       "closed": sum(1 for r in done if r["state"] == "closed"),
                       "suppressed": sum(1 for r in done if r["state"] == "suppressed")},
            "groups": ordered, "history": done[:HISTORY_LIMIT], "history_total": len(done),
            "rules": [{k: r[k] for k in ("rule_id", "kind", "reason", "user", "created")} for r in node_rules],
            "notes": notes,
            "profile": {k: profile.get(k) for k in ("events", "degree", "first_seen", "last_seen")}}

