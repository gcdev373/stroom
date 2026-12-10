"""Incidents: findings grouped into the story an analyst actually cares about.

One real event produces many findings (the Reporting spike alone is a system, two hosts, a feed, a new object and a
change record). This module:

1. enriches every finding with contributors, shape and actor features (see :mod:`statpivot.contrib`);
2. groups findings that overlap in time and share an entity or an actor into one **incident**;
3. chooses a **primary** finding, re-attributing to the actor when a single user explains the activity;
4. assigns a **category** from the shape (the batch triage step may later re-classify within the allowed list);
5. computes a deterministic **concern score**, so ordering never needs the LLM;
6. writes a generated **headline** and one-line reasons, so the page is useful before any model call.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

import duckdb

from statpivot.chain import NET_KINDS, chain_concern, chain_headline, chain_keys, chain_summary, is_chain_finding
from statpivot.contrib import enrich_finding
from statpivot.healthdetect import EVENT_HEALTH_KINDS
from statpivot.healthstory import feed_periods, health_headline, health_summary, period_story
from statpivot.background import background_groups, core_ids
from statpivot.ontology import EntityMap

GROUP_GAP = timedelta(hours=6)       # findings further apart than this are not the same incident
CHAIN_GAP = timedelta(hours=3)       # ... except for an attack chain, whose stages are minutes apart
CONCERN_LEVELS = [(80, 5), (45, 4), (25, 3), (12, 2), (0, 1)]


def finding_window(f: dict[str, Any]) -> tuple[datetime, datetime]:
    """The time a finding covers."""
    start = datetime.fromisoformat(str(f["bucket"]))
    long = f["grain"] == "day" or f["kind"] in ("drift", "off_hours")
    return start, start + (timedelta(days=1) if long else timedelta(hours=1))


ACTOR_KINDS = ("drift", "off_hours", "new_value")
SYMPTOM_DIMS = ("feed", "device")


class _Groups:
    """Union-find over finding indexes."""

    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a: int, b: int) -> None:
        self.parent[self.find(a)] = self.find(b)


def driver_system(con: duckdb.DuckDBPyConnection, f: dict[str, Any]) -> str | None:
    """The system that explains a feed or device finding: the one whose own series moved most in the same direction.

    This stops a feed or host from bridging unrelated incidents just because they share it.
    """
    if f["entity_dim"] not in SYMPTOM_DIMS or f["kind"] not in ("spike", "drop"):
        return None
    order = "DESC" if f["kind"] == "spike" else "ASC"
    row = con.execute(f"""
        SELECT entity FROM scored WHERE entity_dim = 'system' AND grain = ? AND bucket = ? AND action = ?
          AND measure = ? ORDER BY value - expected {order}, entity LIMIT 1""",
                      [f["grain"], f["bucket"], f["action"], f["measure"]]).fetchone()
    return row[0] if row else None


def related_keys(f: dict[str, Any], e: dict[str, Any], driver: str | None) -> set[str]:
    """Names that tie findings into one incident. Deliberately narrow: shared feeds or random contributors must
    not merge unrelated incidents."""
    if f["entity_dim"] == "user":
        return {f["entity"]}
    if f["kind"] in EVENT_HEALTH_KINDS:
        # A missing or collapsed event type is about what we can see, not about what happened: it groups only with
        # the same system's other event-type findings, never with the spikes, new types or late feeds around it.
        return {f"event-health:{f['entity']}"}
    keys = {driver} if driver else set()
    if f["entity_dim"] == "system" or f["kind"] in ("latency", "drop"):
        keys.add(f["entity"])
    if e.get("actor"):
        keys.add(e["actor"])
    return keys


def group_findings(findings: list[dict[str, Any]], enrich: list[dict[str, Any]],
                   drivers: list[str | None], chains: list[set[str]] | None = None,
                   pinned: list[list[int]] | None = None) -> list[list[int]]:
    """Group findings that are close in time and share a key, or that are the same actor behaving the same way.

    ``chains`` holds each finding's relationship keys (hosts, addresses, accounts; see :mod:`statpivot.chain`). Two
    findings that share one and are within the chain gap are the same attack, however different their entities.

    ``pinned`` holds the analyst's groups (indexes into ``findings``). A pinned finding joins only its own group, and a
    group takes nothing else in: an analyst's grouping is exact, however the automatic rules would have grouped them.
    """
    groups = _Groups(len(findings))
    windows = [finding_window(f) for f in findings]
    chains = chains or [set() for _ in findings]
    # A finding with relationship keys joins only through them. Joining a chain through a shared system name would
    # swallow an unrelated daily finding on that system (an outage the same morning) into the attack.
    exclusive = [is_chain_finding(f) for f in findings]
    keys = [c if (x and c) else related_keys(f, e, d) | c
            for f, e, d, c, x in zip(findings, enrich, drivers, chains, exclusive)]
    actors = [None if x else (e.get("actor") if f["kind"] in ACTOR_KINDS or f["entity_dim"] == "user" else None)
              for f, e, x in zip(findings, enrich, exclusive)]
    pinned = pinned or []
    pinned_in = {i for group in pinned for i in group}
    for i in range(len(findings)):
        for j in range(i + 1, len(findings)):
            if i in pinned_in or j in pinned_in:
                continue
            (si, ei), (sj, ej) = windows[i], windows[j]
            gap = CHAIN_GAP if chains[i] and chains[j] else GROUP_GAP
            close = si < ej + gap and sj < ei + gap
            if close and keys[i] & keys[j]:
                groups.union(i, j)
            elif actors[i] and actors[i] == actors[j]:
                groups.union(i, j)  # the same person doing the same kind of thing, however far apart
    for group in pinned:
        for i in group[1:]:
            groups.union(group[0], i)
    buckets: dict[int, list[int]] = {}
    for i in range(len(findings)):
        buckets.setdefault(groups.find(i), []).append(i)
    return list(buckets.values())


# --------------------------------------------------------------------------------------------- primary and category

PRIMARY_PRIORITY = {"off_hours": 0, "drift": 1, "new_value": 3, "spike": 2, "drop": 2, "latency": 2}


def choose_primary(members: list[dict[str, Any]], enrich: list[dict[str, Any]]) -> int:
    """Index (within the group) of the finding that best tells the story.

    An actor-attributed finding wins (the user, not the system, is the story); otherwise the highest score.
    """
    def key(i: int) -> tuple:
        f, e = members[i], enrich[i]
        actor_story = f["entity_dim"] == "user" or (e.get("actor") and f["kind"] in ACTOR_KINDS)
        new_type = f["kind"] == "new_value" and f["measure"] == "new_event_type"
        chain_head = f["kind"] in ("port_scan", "host_sweep", "spray")
        rank = (0 if (actor_story and f["kind"] == "off_hours") or chain_head else
                1 if (actor_story and f["kind"] == "drift") or new_type or f["kind"] in NET_KINDS else 2)
        return (rank, -float(f["score"]), PRIMARY_PRIORITY.get(f["kind"], 5))
    return min(range(len(members)), key=key)


def categorise(primary: dict[str, Any], e: dict[str, Any], members: list[dict[str, Any]],
               has_change: bool) -> tuple[str, list[str]]:
    """Primary category and secondary tags from the shape of the incident. Returns (category, secondary)."""
    secondary: list[str] = []
    kinds = {m["kind"] for m in members}
    degraded = any(m["source_health"] == "degraded" for m in members)
    if kinds & set(NET_KINDS):
        category = "security"
    elif kinds & set(EVENT_HEALTH_KINDS):
        category = "data_source"       # the system runs but we cannot see one kind of event
    elif primary["entity_dim"] == "feed":
        category = "data_source"
    elif primary["kind"] in ("off_hours", "drift") and e.get("actor"):
        category = "security"
    elif primary["kind"] == "new_value" and primary["measure"] == "new_event_type":
        category = "operational_change"
    elif e["shape"] == "one_actor" and (e.get("off_hours_score", 0) >= 0.6 or e.get("objects_peers_never_touch", 0) >= 3
                                        or e.get("new_objects_for_actor", 0) >= 3 or "drift" in kinds):
        category = "security"
    elif e["shape"] == "broad":
        category = "service_usage"
    elif e["shape"] == "few_actors" and primary["kind"] == "spike" and has_change:
        category = "operational_change"
    elif primary["kind"] == "new_value" and e["shape"] != "one_actor":
        category = "operational_change"
    else:
        category = "service_usage"
    if has_change and category != "operational_change":
        secondary.append("operational_change")
    if degraded and category != "data_source":
        secondary.append("data_source")
    return category, secondary


def concern_score(primary: dict[str, Any], e: dict[str, Any], members: list[dict[str, Any]], criticality: float,
                  category: str, has_change: bool = False) -> float:
    """0-100, deterministic. Combines how unusual it is, who is involved, when, and how much the entity matters.

    The batch triage step adds its own 1-5 rating next to this; ordering never depends on a model call.
    """
    unusual = min(float(primary["score"]), 120.0) / 120.0                          # 0-1
    actor = 0.0
    if e.get("actor"):
        actor = (0.5 * e.get("off_hours_score", 0.0)
                 + 0.3 * min(e.get("objects_peers_never_touch", 0) / 10.0, 1.0)
                 + 0.2 * min(e.get("new_objects_for_actor", 0) / 5.0, 1.0))
    sustained = 0.15 if any(m["kind"] == "drift" for m in members) else 0.0
    breadth = min(e.get("distinct_users", 0) / 1000.0, 1.0) * 0.5 if e["shape"] == "broad" else 0.0
    actor_signal = min(actor + sustained, 1.0)
    # An actor doing something unusual *for them* is as concerning as a big statistical deviation: the deviation of a
    # single person is small in absolute terms even when it is exactly what matters.
    unusual = max(unusual, actor_signal)
    base = 40 * unusual + 35 * max(actor_signal, breadth) + 25 * criticality
    if category == "data_source":
        # A visibility problem is not harm in itself, so it is capped; it climbs when many findings depend on it.
        dependent = min(sum(1 for m in members if m["entity_dim"] != "feed"), 10)
        base = min(25 * unusual + 15 + 40 * criticality + 1.5 * dependent, 75.0)
    elif e["shape"] == "broad" and has_change:
        base *= 0.85                         # many people, soon after a change: probably a rollout
    if primary.get("source_health") == "degraded":
        base *= 0.8                                                                  # we cannot be sure: say less
    return round(min(base, 100.0), 1)


def concern_level(score: float) -> int:
    """Map a 0-100 concern score to the shared 1-5 scale."""
    return next(level for floor, level in CONCERN_LEVELS if score >= floor)


# --------------------------------------------------------------------------------------------- headline

def _clock(start: datetime, end: datetime) -> str:
    return f"{start:%H:%M}-{end:%H:%M}" if start.date() == end.date() else f"{start:%a %H:%M}-{end:%a %H:%M}"


def headline(primary: dict[str, Any], e: dict[str, Any], category: str) -> tuple[str, list[str]]:
    """A one-line story and supporting facts, written from the statistics alone (no model call)."""
    when = datetime.fromisoformat(str(primary["bucket"]))
    actor, kind = e.get("actor"), primary["kind"]
    action = primary["action"] if primary["action"] not in ("*", None) else "activity"
    facts: list[str] = []
    systems = ", ".join(s["system"] for s in e.get("systems", [])[:2])
    window = ""
    if e.get("contributors"):
        first = min(datetime.fromisoformat(c["first"]) for c in e["contributors"])
        last = max(datetime.fromisoformat(c["last"]) for c in e["contributors"])
        window = _clock(first, last + timedelta(hours=1)) if first.date() == last.date() else f"{first:%d %b}-{last:%d %b}"
    if actor and kind in ("off_hours", "drift", "spike", "new_value"):
        dept = f" ({e['actor_department']})" if e.get("actor_department") else ""
        n, objs = e.get("actor_events_in_window", 0), e.get("objects_touched", 0)
        if kind == "off_hours":
            text = (f"{actor}{dept} did {n:,.0f} {_plural(action, n)} on {systems or 'the system'} between {window} "
                    f"on {when:%a %d %b}")
        elif kind == "drift":
            text = f"{actor}{dept} has been steadily increasing {_plural(action)} on {systems or 'the system'}"
        else:
            text = f"{actor}{dept}: {n:,.0f} {_plural(action, n)} on {systems or 'the system'} ({window})"
        if e.get("off_hours_score", 0) >= 0.6:
            facts.append(f"Active at hours {_hours(e.get('window_hours', []))} - almost never before "
                         f"(unusualness {e['off_hours_score']:.0%})")
        if e.get("objects_peers_never_touch", 0):
            facts.append(f"{e['objects_peers_never_touch']} of {objs} objects: nobody else in the department "
                         "has ever touched them")
        if e.get("new_objects_for_actor", 0):
            facts.append(f"{e['new_objects_for_actor']} objects this user had never {_past(action)} before")
        return text + ".", facts
    if kind == "new_value":
        label = primary["measure"].replace("new_", "").replace("_", " ")
        subject = f" '{primary['subject']}'" if primary.get("subject") else ""
        facts.append(f"{e['distinct_users']} users produced {primary['value']:,.0f} events with it"
                     if e.get("distinct_users") else "No users recorded")
        return f"{primary['entity']}: new {label}{subject} seen for the first time ({_plural(action)}).", facts
    if primary["entity_dim"] == "feed":
        what = "receipt delay" if primary["measure"] == "receipt_delay_s" else "volume"
        facts.append("Findings that depend on this feed during this time are marked as 'cannot see'")
        return (f"{primary['entity']} {what} {'rose' if primary['kind'] != 'drop' else 'fell'}: {primary['value']:,.0f} against ~"
                f"{(primary['expected'] or 0):,.0f} expected."), facts
    if e["shape"] == "broad":
        facts.append(f"{e['distinct_users']:,} distinct users; the largest single contributor is "
                     f"{e['top_share']:.1%} of the activity")
        ratio = f" ({primary['value'] / primary['expected']:.1f}x normal)" if primary.get("expected") else ""
        return (f"{primary['entity']}: {primary['value']:,.0f} {_measure(primary['measure'])} against ~"
                f"{(primary['expected'] or 0):,.0f} expected{ratio}."), facts
    facts.append(f"{e['distinct_users']} users involved; the busiest is {e['top_share']:.0%} of the activity")
    return (f"{primary['entity']}: {primary['kind'].replace('_', ' ')} in {_plural(action)} "
            f"({primary['value']:,.0f} against ~{(primary['expected'] or 0):,.0f})."), facts


_PLURAL = {"Search": "searches", "Authenticate": "logons", "Create": "creates", "View": "views",
           "Export": "exports", "Update": "updates", "Delete": "deletes", "*": "actions", "activity": "actions",
           "Network": "connections", "Process": "commands", "Install": "installs", "Alert": "alerts"}
_PAST = {"Create": "created", "Export": "exported", "Update": "updated", "View": "viewed", "Search": "searched",
         "Delete": "deleted", "Authenticate": "authenticated"}


def _plural(action: str, count: float = 2) -> str:
    """The plural of an action for a headline; a count of exactly one gets the singular ("1 logon", not "1 logons")."""
    plural = _PLURAL.get(action, action.lower() + "s")
    return plural[:-1] if count == 1 and plural.endswith("s") and not plural.endswith("ss") else plural


def _past(action: str) -> str:
    return _PAST.get(action, action.lower() + "ed")


def _hours(hours: list[int]) -> str:
    return f"{min(hours):02d}:00-{max(hours) + 1:02d}:00" if hours else "?"


def _measure(measure: str) -> str:
    return {"count": "events", "distinct_user": "distinct users", "distinct_device": "distinct devices",
            "distinct_object": "distinct objects"}.get(measure, measure.replace("_", " "))


# --------------------------------------------------------------------------------------------- build

NEAR_CHANGE = timedelta(hours=6)


def change_records(con: duckdb.DuckDBPyConnection, entity_map: EntityMap, systems: list[str],
                   active_start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Change records (configuration, install, authorise) on the involved systems in the 24 hours before the activity
    started, or during it. Each is marked ``near`` when it is within six hours before the activity began, because
    routine changes happen every day and a distant one explains nothing."""
    if not systems:
        return []
    marks = ", ".join("?" for _ in systems)
    actions = ", ".join("?" for _ in entity_map.change_actions)
    rows = con.execute(f"""
        SELECT event_time, user_id, system_name, description FROM events
        WHERE system_name IN ({marks}) AND action IN ({actions}) AND event_time >= ? AND event_time < ?
        ORDER BY event_time DESC LIMIT 3""",
                       [*systems, *entity_map.change_actions, active_start - timedelta(hours=24), end]).fetchall()
    return [{"time": str(t), "user": u, "system": s, "description": d,
             "near": active_start - NEAR_CHANGE <= t < end} for t, u, s, d in rows]


def drivers_of(indexes: list[int], drivers: list[str | None]) -> list[str | None]:
    """The driver systems of the findings at the given indexes."""
    return [drivers[i] for i in indexes]


def build_incidents(con: duckdb.DuckDBPyConnection, entity_map: EntityMap, findings: list[dict[str, Any]],
                    groupings: list[dict[str, Any]] | None = None
                    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Enrich, group and score findings. Returns (incidents ordered by concern, finding_id -> incident_id).

    ``groupings`` are the analyst's groups ({group_id, title, finding_ids, user, created}); a group keeps its own
    incident id across re-trawls, whatever its members, and a finding that has since gone just drops out of it."""
    enrich = [enrich_finding(con, f) for f in findings]
    drivers = [driver_system(con, f) for f in findings]
    chains = [chain_keys(con, f) for f in findings]
    incidents: list[dict[str, Any]] = []
    index_of = {f["finding_id"]: i for i, f in enumerate(findings)}
    pinned, group_at = [], {}
    for grouping in groupings or []:
        idxs = [index_of[f] for f in grouping["finding_ids"] if f in index_of and index_of[f] not in group_at]
        if idxs:
            pinned.append(idxs)
            for i in idxs:
                group_at[i] = grouping
    for indexes in group_findings(findings, enrich, drivers, chains, pinned):
        members = [findings[i] for i in indexes]
        member_enrich = [enrich[i] for i in indexes]
        p = choose_primary(members, member_enrich)
        primary, e = members[p], member_enrich[p]
        # The event itself is the core (see statpivot.background); findings far from it that are here only through the
        # actor rule are background. The time range and the story describe the core.
        core = set(core_ids(members, primary["finding_id"])) if not group_at.get(indexes[0]) else {m["finding_id"] for m in members}
        core_members = [m for m in members if m["finding_id"] in core]
        start = min(finding_window(m)[0] for m in core_members)
        end = max(finding_window(m)[1] for m in core_members)
        # Systems the incident is about: the systems named by its findings, or (for an actor) the ones they used.
        # A broad finding's contributors use many systems, which says nothing about where the change happened.
        named = {m["entity"] for m in members if m["entity_dim"] == "system"} | {d for d in drivers_of(indexes, drivers) if d}
        touched = sorted(named or {s["system"] for s in e.get("systems", [])[:2]})
        active_start = datetime.fromisoformat(e["active_start"]) if e.get("active_start") else start
        changes = (change_records(con, entity_map, touched, active_start, end)
                   if primary["entity_dim"] != "feed" else [])
        change = next((c for c in changes if c["near"]), None)   # only a close change counts as a candidate cause
        category, secondary = categorise(primary, e, members, change is not None)
        crit = max((entity_map.criticality_of(m["entity_dim"], m["entity"]) for m in members), default=0.5)
        crit = max(crit, max((entity_map.criticality_of("system", s) for s in touched), default=0.0))
        score = concern_score(primary, e, members, crit, category, has_change=change is not None)
        text, facts = headline(primary, e, category)
        chain = chain_summary(con, members)
        if chain:
            text, facts = chain_headline(chain)
            score = chain_concern(chain, crit, score)
        health = health_summary(con, members)
        if health and not chain:
            text, facts = health_headline(health)
            start = min(start, datetime.fromisoformat(health["items"][0]["start"]))
            end = max(end, max(datetime.fromisoformat(i["end"]) for i in health["items"]))
        feeds = sorted({m["entity"] for m in members if m["entity_dim"] == "feed"})
        periods = feed_periods(con, feeds, start, end) if feeds and not chain else []
        story = period_story(primary, periods) if periods else None
        if story:
            text, facts = story[0], story[1] + [f for f in facts if "cannot see" not in f]
        if change:
            facts.append(f"Change shortly before: {change['user']} on {change['system']} at {change['time'][:16]}"
                         + (f" - {change['description']}" if change["description"] else ""))
        elif changes:
            facts.append(f"No change within 6 hours before; the latest was {changes[0]['time'][:16]} "
                         f"({changes[0]['description'] or changes[0]['user']})")
        key = "|".join(sorted(m["finding_id"] for m in members))
        grouping = group_at.get(indexes[0])
        auto_text = text
        if grouping and grouping.get("title"):
            text = grouping["title"]
        incidents.append({
            "incident_id": grouping["group_id"] if grouping else hashlib.sha256(key.encode()).hexdigest()[:12],
            "group": ({"group_id": grouping["group_id"], "title": grouping.get("title"), "user": grouping["user"],
                       "created": grouping["created"], "auto_headline": auto_text,
                       "members": len(grouping["finding_ids"]), "present": len(members)} if grouping else None),
            "primary_finding_id": primary["finding_id"], "finding_ids": [m["finding_id"] for m in members],
            "finding_count": len(members), "category": category, "secondary_categories": secondary,
            "core_finding_ids": [m["finding_id"] for m in core_members],
            "background": background_groups(members, [m["finding_id"] for m in core_members], e.get("actor")),
            "concern_score": score, "concern_level": concern_level(score), "headline": text, "facts": facts,
            "shape": e["shape"], "actor": e.get("actor"), "actor_department": e.get("actor_department"),
            "distinct_users": e["distinct_users"], "top_share": e["top_share"], "systems": touched,
            "start": str(start), "end": str(end), "change_record": change, "recent_changes": changes,
            "source_degraded": any(m["source_health"] == "degraded" for m in members),
            "status": "open" if any(m["status"] != "suppressed" for m in members) else "suppressed",
            "evidence": {k: v for k, v in e.items() if k != "systems"}, "chain": chain, "event_health": health,
            "source_periods": periods,
            "primary": {k: primary[k] for k in ("kind", "entity_dim", "entity", "action", "measure", "bucket",
                                                "grain", "value", "expected", "score")},
        })
    incidents.sort(key=lambda i: (-i["concern_score"], i["incident_id"]))
    for rank, incident in enumerate(incidents, start=1):
        incident["rank"] = rank
    by_finding = {fid: {"incident_id": i["incident_id"], "primary": fid == i["primary_finding_id"]}
                  for i in incidents for fid in i["finding_ids"]}
    return incidents, by_finding


def incident_json(incident: dict[str, Any]) -> str:
    """Stable JSON for storing an incident in a Parquet string column."""
    return json.dumps(incident, sort_keys=True, default=str)
