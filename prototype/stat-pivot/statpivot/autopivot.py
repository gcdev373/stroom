"""Automatic pivots: the first, obvious steps, run for the analyst when an incident is built.

Anything the sparse contribution statistics cannot show directly (precedents, what else the actor did, what changed
just before, what peers do) is answered here by a small, fixed set of pivots chosen from the *shape* of the incident.
They are ordinary pivot specs: validated against the entity map and compiled to parameterised read-only SQL, exactly
like steps the model proposes or the analyst builds. Each runs in milliseconds on DuckDB.

Each result also gets a one-line takeaway (written from the rows, with no model call), so the page reads as findings
rather than tables. Results are cached by incident id plus data version, so a re-trawl only recomputes what changed.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Callable

from statpivot.mock_engine import CHANGE_ACTIONS, spec
from statpivot.pivot import PivotError

MAX_AUTO_PIVOTS = 5
ROWS_KEPT = 15


@dataclass
class AutoStep:
    """A pivot to run automatically and how to summarise its rows."""

    key: str
    spec: dict[str, Any]
    takeaway: Callable[[list[dict[str, Any]], list[dict[str, Any]] | None], str]


def _num(row: dict[str, Any], key: str = "value") -> float:
    value = row.get(key)
    return float(value) if isinstance(value, (int, float)) else 0.0


def _earlier_days(rows: list[dict[str, Any]], overlay: list[dict[str, Any]] | None, now_day: str) -> list[dict[str, Any]]:
    """Days before the incident whose value sat above the learned normal (a precedent)."""
    out = []
    for point in overlay or []:
        upper, value = point.get("upper"), point.get("value")
        if upper is not None and value is not None and value > upper and str(point["bucket"])[:10] < now_day:
            out.append(point)
    return out


def precedents_takeaway(now_day: str) -> Callable:
    def make(rows, overlay):
        earlier = _earlier_days(rows, overlay, now_day)
        if not rows and not overlay:
            return "No earlier activity of this kind at all."
        if earlier:
            last = max(earlier, key=lambda p: str(p["bucket"]))
            return (f"{len(earlier)} earlier day(s) above normal in the window; the latest was "
                    f"{str(last['bucket'])[:10]} ({last['value']:,.0f}).")
        return "Nothing like this in the three weeks before: no precedent."
    return make


def _series(rows: list[dict[str, Any]]) -> list[tuple[str, float]]:
    """Collapse rows to one (label, total) per series. A timeline has a row per bucket per series, so rows are
    summed over time first; otherwise a takeaway would count buckets and call them systems or feeds."""
    totals: dict[str, float] = {}
    for row in rows:
        label = ", ".join(str(row[k]) for k in row if k not in ("value", "bucket") and row[k] is not None) or "all"
        totals[label] = totals.get(label, 0.0) + _num(row)
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


def count_rows_takeaway(noun: str, empty: str) -> Callable:
    def make(rows, _overlay):
        series = _series(rows)
        if not series:
            return empty
        total = sum(value for _, value in series)
        label, top = series[0]
        share = f" ({top / total:.0%})" if total else ""
        return f"{len(series)} {noun}; the largest is {label} with {top:,.0f} of {total:,.0f}{share}."
    return make


def changes_takeaway(rows, _overlay) -> str:
    if not rows:
        return "No change records on this system in the window: nothing obvious changed."
    described = [r for r in rows if r.get("description")]
    total = sum(_num(r) for r in rows)
    if described:
        top = described[0]
        return (f"{total:,.0f} change record(s), {len(described)} with a description; e.g. {top.get('user')}: "
                f"{top['description']}.")
    return f"{total:,.0f} change record(s) but none carry a description, so what changed is not recorded."


def peers_takeaway(actor: str | None) -> Callable:
    def make(rows, _overlay):
        if not rows:
            return "No peer activity of this kind."
        mine = next((r for r in rows if r.get("user") == actor), None)
        others = [r for r in rows if r.get("user") != actor]
        if mine and others:
            ahead = sum(1 for r in others if _num(r) >= _num(mine))
            verdict = "nobody else in the top ten comes close" if ahead == 0 else f"{ahead} others do as much or more"
            return f"{actor} did {_num(mine):,.0f} in two weeks; {verdict}."
        return (f"{len(rows)} users did this; the busiest did {_num(rows[0]):,.0f}"
                + (f", {actor} is not among them." if actor else "."))
    return make


def _span_hours(incident: dict[str, Any]) -> tuple[float, float]:
    """Pivot window (from_hours, to_hours) relative to the primary finding's bucket, covering the whole incident."""
    from datetime import datetime

    anchor = datetime.fromisoformat(str(incident["primary"]["bucket"]))
    start, end = datetime.fromisoformat(incident["start"]), datetime.fromisoformat(incident["end"])
    return (start - anchor).total_seconds() / 3600, max((end - anchor).total_seconds() / 3600, 1)


def _feed_plan(incident: dict[str, Any], from_h: float, to_h: float, day: str) -> list[AutoStep]:
    p = incident["primary"]
    feed, delay = p["entity"], p["measure"] == "receipt_delay_s"
    return [
        AutoStep("feed_systems", spec(
            "Which systems on this feed are affected?", "If every system changed together, the feed is the cause.",
            "breakdown", [("feed", "eq", [feed])], from_h - 6, to_h + 6, "delay" if delay else "count", ["system"],
            "hour", view="timeline", limit=8), count_rows_takeaway("systems", "No events from this feed.")),
        AutoStep("other_feeds", spec(
            "Did the other feeds change at the same time?", "A real change in activity would show elsewhere too.",
            "who_else", [("feed", "ne", [feed])], from_h - 6, to_h + 6, "count", ["feed"], "hour", view="timeline",
            limit=4), count_rows_takeaway("feeds", "No other feed has events in this window.")),
        AutoStep("feed_history", spec(
            "Has this feed done this before?", "Earlier episodes show whether this is recurring.", "history",
            [("feed", "eq", [feed])], -24 * 21, 48, "delay" if delay else "count", [], "day",
            compare="none" if delay else "baseline", view="timeline", limit=60), precedents_takeaway(day)),
    ]


def _actor_plan(incident: dict[str, Any], from_h: float, to_h: float, day: str, action_filter: list) -> list[AutoStep]:
    actor = incident["actor"]
    return [
        AutoStep("precedents", spec(
            "Has this happened before?", f"Earlier episodes of {actor} doing this.", "history",
            [("user", "eq", [actor])] + action_filter, -24 * 21, to_h + 24, "count", [], "day", compare="baseline",
            view="timeline", limit=60), precedents_takeaway(day)),
        AutoStep("same_time", spec(
            "What else was the user doing at this time?", "Everything else this user did around the incident.",
            "same_time", [("user", "eq", [actor])], from_h - 4, to_h + 4, "count", ["system", "action"], view="table",
            limit=12), count_rows_takeaway("kinds of activity", "Nothing else in this window.")),
        AutoStep("what_touched", spec(
            "What was touched, and where?", "The objects involved, and the systems they belong to.", "breakdown",
            [("user", "eq", [actor])] + action_filter, from_h, to_h, "count", ["object", "system"], view="bar",
            limit=15), count_rows_takeaway("objects", "No objects recorded.")),
        AutoStep("peers", spec(
            "What do their peers normally do?", "Whether others do this at this scale.", "peers", action_filter,
            -24 * 14, to_h, "count", ["user"], view="bar", limit=10), peers_takeaway(actor)),
    ]


def _system_plan(incident: dict[str, Any], from_h: float, to_h: float, day: str, action_filter: list) -> list[AutoStep]:
    p, systems, broad = incident["primary"], incident.get("systems") or [], incident["shape"] == "broad"
    changes = AutoStep("what_changed", spec(
        "What changed just before?", "Configuration or release activity that could explain it.", "what_changed",
        [("system", "in", systems or [p["entity"]]), ("action", "in", CHANGE_ACTIONS)], from_h - 24, to_h, "count",
        ["user", "description"], limit=10), changes_takeaway)
    history = AutoStep("history", spec(
        "Has this happened before?", "The learned normal for this series.", "history",
        [("system", "eq", [p["entity"]])] + action_filter, -24 * 21, to_h + 24,
        "distinct:user" if broad else "count", [], "day", compare="baseline", view="timeline", limit=60),
        precedents_takeaway(day))
    if broad:
        who = AutoStep("departments", spec(
            "Who is involved?", "Whether the activity is spread across the organisation.", "who_else",
            [("system", "eq", [p["entity"]])] + action_filter, from_h, to_h, "distinct:user", ["user_department"],
            view="bar", limit=12), count_rows_takeaway("departments", "No users recorded."))
        return [changes, who, history]
    who = AutoStep("who", spec(
        "Who is doing this?", "The people involved and how much each did.", "who_else",
        [("system", "eq", [p["entity"]])] + action_filter, from_h, to_h, "count", ["user", "user_department"],
        limit=10), count_rows_takeaway("users", "No users recorded."))
    return [who, changes, history]


def plan(incident: dict[str, Any]) -> list[AutoStep]:
    """The pivots to run for an incident, chosen from its shape. At most :data:`MAX_AUTO_PIVOTS`."""
    p = incident["primary"]
    action = p["action"] if p["action"] not in ("*", None) else None
    action_filter = [("action", "eq", [action])] if action else []
    from_h, to_h = _span_hours(incident)
    day = str(p["bucket"])[:10]
    if p["entity_dim"] == "feed":
        steps = _feed_plan(incident, from_h, to_h, day)
    elif incident["shape"] == "one_actor" and incident.get("actor"):
        steps = _actor_plan(incident, from_h, to_h, day, action_filter)
    else:
        steps = _system_plan(incident, from_h, to_h, day, action_filter)
    return steps[:MAX_AUTO_PIVOTS]


def cache_key(incident: dict[str, Any], data_version: str) -> str:
    """A key that changes when the incident or the underlying data does, so a re-trawl invalidates the cache."""
    return hashlib.sha256(f"{incident['incident_id']}|{data_version}".encode()).hexdigest()[:16]


def run_auto_pivots(store, incident: dict[str, Any], finding: dict[str, Any]) -> list[dict[str, Any]]:
    """Run the planned pivots for an incident, keeping a compact result and a one-line takeaway for each."""
    from statpivot.pivot import PivotSpec

    results = []
    for step in plan(incident):
        entry: dict[str, Any] = {"key": step.key, "title": step.spec["title"], "spec": step.spec, "auto": True,
                                 "description": "", "columns": [], "rows": [], "overlay": None, "row_count": 0,
                                 "ms": 0, "takeaway": "", "error": None, "window": {}}
        try:
            run = store.run_pivot(PivotSpec.from_dict(step.spec), finding)
            entry.update(spec=run["spec"], description=run["description"], columns=run["columns"],
                         window=run["window"],
                         rows=run["rows"][:ROWS_KEPT], overlay=run["overlay"], row_count=run["row_count"],
                         ms=run["ms"], takeaway=step.takeaway(run["rows"], run["overlay"]))
        except PivotError as exc:
            entry["error"] = str(exc)
        results.append(entry)
    return results
