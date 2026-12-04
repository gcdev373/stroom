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


def _spread_takeaway(rows, _overlay) -> str:
    if not rows:
        return "No connections recorded."
    by_dest: dict[str, float] = {}
    for row in rows:
        by_dest[str(row.get("dest_host"))] = by_dest.get(str(row.get("dest_host")), 0.0) + _num(row)
    top = max(by_dest, key=lambda name: by_dest[name])
    ports = len({row.get("dest_port") for row in rows if row.get("dest_host") == top})
    return (f"{sum(by_dest.values()):,.0f} connection attempts to {len(by_dest)} destinations; "
            f"{by_dest[top]:,.0f} of them to {top} across {ports} different ports.")


def _commands_takeaway(rows, _overlay) -> str:
    totals: dict[str, float] = {}
    for row in rows:
        totals[str(row.get("command"))] = totals.get(str(row.get("command")), 0.0) + _num(row)
    if not totals:
        return "No commands recorded in the window."
    names = ", ".join(sorted(totals, key=lambda name: (totals[name], name))[:8])
    return f"{len(totals)} distinct commands ran: {names}."


def usual_source_takeaway(address: str | None) -> Callable:
    def make(rows, _overlay):
        totals = {str(r.get("src_ip")): _num(r) for r in rows}
        if not totals:
            return "No earlier logons."
        total = sum(totals.values())
        usual, usual_n = max(totals.items(), key=lambda item: item[1])
        if address and address not in totals:
            return f"Always from {usual} ({usual_n / total:.0%}); {address} has never been used before."
        mine = totals.get(address or "", 0)
        # The window includes the incident's own logons, so a new address can already hold a few percent of it.
        if address and mine / total < 0.2:
            return (f"Usually {usual} ({usual_n / total:.0%}); {address} is unusual for them "
                    f"({mine:,.0f} of {total:,.0f} events, all in this incident).")
        return f"{len(totals)} sources; the usual is {usual} ({usual_n / total:.0%})."
    return make


def tried_takeaway(rows, _overlay) -> str:
    users = {str(r.get("user")) for r in rows}
    failed = sum(_num(r) for r in rows if str(r.get("event_type")) == "LogonFailed")
    succeeded = sum(_num(r) for r in rows if str(r.get("event_type")) == "Logon")
    if not rows:
        return "No attempts recorded."
    return (f"{len(users)} accounts tried, {failed:,.0f} failures and {succeeded:,.0f} success"
            f"{'es' if succeeded != 1 else ''}.")


def _outbound_takeaway(rows, _overlay) -> str:
    series = _series(rows)
    if not series:
        return "Nothing left the estate in the window."
    label, total = series[0]
    return f"{total:,.0f} connections to {label}, an address outside the estate."


def gone_takeaway(rows, overlay) -> str:
    """When an event type was last at a normal level, and for how many days since it has been (nearly) absent.

    The rows only hold days that had events; the overlay is the dense, zero-filled series with its baseline, so
    silent days are judged against what each day was expected to bring.
    """
    days = sorted((str(p["bucket"])[:10], _num(p), _num(p, "expected")) for p in (overlay or []))
    if not days:
        return "No baseline for this event type in the window." if not rows else "Events are arriving in the window."
    low = [value <= 0.25 * expected for _, value, expected in days]
    gone = 0
    for flag in reversed(low):
        if not flag:
            break
        gone += 1
    last = next((day for (day, _, _), flag in zip(reversed(days), reversed(low)) if not flag), None)
    if not gone:
        return "It is arriving at a normal level on the latest day."
    since = f"; last at a normal level on {last}" if last else ""
    return f"Absent or far below normal for the latest {gone} day(s){since}."


def _health_plan(incident: dict[str, Any], from_h: float, to_h: float, day: str) -> list[AutoStep]:
    """Pivots for a missing event type: what still arrives, how long it has been gone, which hosts, what changed."""
    health = incident["event_health"]
    system, action = health["system"], health["items"][0]["action"]
    scope = [("system", "eq", [system])]
    return [
        AutoStep("still_arriving", spec(
            f"What is {system} still sending?", "If the other event types are normal, the system is up and only "
            "this one has gone missing.", "breakdown", scope, from_h - 24 * 7, to_h, "count", ["action"], "day",
            view="timeline", limit=8), count_rows_takeaway("event types", "Nothing from this system in the window.")),
        AutoStep("event_history", spec(
            f"How long has {action} been missing?", "The learned normal for this event type, against what arrived.",
            "history", scope + [("action", "eq", [action])], -24 * 21, to_h, "count", [], "day", compare="baseline",
            view="timeline", limit=60), gone_takeaway),
        AutoStep("which_hosts", spec(
            f"Did every host stop sending {action}?", "One host stopping points at a host or its agent; all hosts "
            "stopping points at the application or a release.", "breakdown", scope + [("action", "eq", [action])],
            from_h - 24 * 7, to_h, "count", ["device"], "day", view="timeline", limit=8),
            count_rows_takeaway("hosts", "No host sent it in this window.")),
        AutoStep("what_changed", spec(
            "What changed just before?", "A release or logging change that could have dropped this event type.",
            "what_changed", [("system", "in", [system]), ("action", "in", CHANGE_ACTIONS)], from_h - 48, to_h,
            "count", ["user", "description"], limit=10), changes_takeaway),
    ]


def _chain_plan(incident: dict[str, Any], from_h: float, to_h: float, day: str) -> list[AutoStep]:
    """Pivots for an attack chain: the source's reach, the account's activity, the commands, the outbound traffic."""
    chain = incident["chain"]
    scanner = (chain.get("scanner") or {}).get("host")
    account = (chain.get("account") or {}).get("user")
    target = (chain["targets"] or [None])[0]
    wide = (from_h - 2, to_h + 4)
    steps: list[AutoStep] = []
    if scanner:
        steps.append(AutoStep("reach", spec(
            "What else did the source touch?", f"Everything {scanner} connected to in the incident window.",
            "same_time", [("src_host", "eq", [scanner])], wide[0], wide[1], "count", ["dest_host", "dest_port"],
            view="table", limit=15), _spread_takeaway))
    if account:
        steps.append(AutoStep("account", spec(
            f"What did {account} do?", "Every action by the account, to see what it did after logging on.",
            "same_time", [("user", "eq", [account])], wide[0], wide[1], "count", ["system", "action"],
            view="table", limit=15), count_rows_takeaway("kinds of activity", "Nothing else in this window.")))
    if target:
        steps.append(AutoStep("commands", spec(
            f"What ran on {target}?", "The commands executed on the target, to see which are unusual.", "same_time",
            [("action", "eq", ["Process"]), ("dest_host", "eq", [target])], wide[0], wide[1], "count",
            ["command", "user"], view="table", limit=30), _commands_takeaway))
        steps.append(AutoStep("outbound", spec(
            "Where did data go?", f"Connections from {target} to addresses outside the estate.", "breakdown",
            [("src_host", "eq", [target]), ("action", "eq", ["Network"])], wide[0], wide[1], "count", ["dest_host"],
            view="bar", limit=8), _outbound_takeaway))
    if scanner:
        steps.append(AutoStep("history", spec(
            "Has this host scanned before?", f"Earlier network activity from {scanner}.", "history",
            [("src_host", "eq", [scanner])], -24 * 21, to_h + 24, "distinct:object", [], "day", view="timeline",
            limit=60), precedents_takeaway(day)))
    return steps


def _spray_plan(incident: dict[str, Any], from_h: float, to_h: float, day: str) -> list[AutoStep]:
    """Pivots for a spray followed by a success."""
    chain = incident["chain"]
    address = (chain.get("spray") or {}).get("address") or (chain.get("account") or {}).get("from")
    account = (chain.get("account") or {}).get("user")
    wide = (from_h - 2, to_h + 3)
    steps = []
    if address:
        steps.append(AutoStep("accounts_tried", spec(
            "Which accounts were tried?", f"Logon attempts from {address}.", "who_else",
            [("src_ip", "eq", [address]), ("action", "eq", ["Authenticate"])], wide[0], wide[1], "count",
            ["user", "event_type"], view="table", limit=60), tried_takeaway))
    if account:
        steps.append(AutoStep("account", spec(
            f"What did {account} do afterwards?", "What the account did once the logon succeeded.", "same_time",
            [("user", "eq", [account])], wide[0], wide[1] + 2, "count", ["system", "action"], view="table", limit=12),
            count_rows_takeaway("kinds of activity", "Nothing else in this window.")))
        steps.append(AutoStep("usual_source", spec(
            "Where do they usually log on from?", f"{account}'s logon sources over three weeks, to see whether this "
            "address is new.", "history", [("user", "eq", [account]), ("action", "eq", ["Authenticate"])],
            -24 * 21, to_h + 12, "count", ["src_ip"], view="bar", limit=8), usual_source_takeaway(address)))
    return steps


def plan(incident: dict[str, Any]) -> list[AutoStep]:
    """The pivots to run for an incident, chosen from its shape. At most :data:`MAX_AUTO_PIVOTS`."""
    if incident.get("chain"):
        from_h, to_h = _span_hours(incident)
        day = str(incident["primary"]["bucket"])[:10]
        chain = incident["chain"]
        steps = (_chain_plan(incident, from_h, to_h, day) if chain.get("scanner")
                 else _spray_plan(incident, from_h, to_h, day))
        if steps:
            return steps[:MAX_AUTO_PIVOTS]
    p = incident["primary"]
    action = p["action"] if p["action"] not in ("*", None) else None
    action_filter = [("action", "eq", [action])] if action else []
    from_h, to_h = _span_hours(incident)
    day = str(p["bucket"])[:10]
    if incident.get("event_health"):
        steps = _health_plan(incident, from_h, to_h, day)
    elif p["entity_dim"] == "feed":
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
    return run_steps(store, plan(incident), finding)


def run_steps(store, steps: list[AutoStep], finding: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Run some planned pivots, keeping a compact result and a one-line takeaway for each."""
    from statpivot.pivot import PivotSpec

    results = []
    for step in steps:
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
