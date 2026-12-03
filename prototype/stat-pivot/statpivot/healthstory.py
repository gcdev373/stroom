"""The story of an event-type health incident, worked out from the events themselves (no model call)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import duckdb

from statpivot.healthdetect import EVENT_HEALTH_KINDS


def _weekday_normal(con: duckdb.DuckDBPyConnection, system: str, action: str, before: Any) -> float:
    """What this event type normally runs at on a weekday, from the daily series before the incident."""
    row = con.execute(
        "SELECT median(value) FROM scored WHERE grain = 'day' AND entity_dim = 'system' AND entity = ? AND action = ? "
        "AND measure = 'count' AND bucket < ?::TIMESTAMP AND isodow(bucket) < 6 AND NOT excluded",
        [system, action, str(before)]).fetchone()
    return float(row[0] or 0)


def health_summary(con: duckdb.DuckDBPyConnection, members: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Facts about an event-type health incident: what went missing, since when, what is normal, what still flows.

    Returns None when the incident has no event-health finding.
    """
    keyed = [m for m in members if m["kind"] in EVENT_HEALTH_KINDS]
    if not keyed:
        return None
    system = keyed[0]["entity"]
    items: list[dict[str, Any]] = []
    for member in sorted(keyed, key=lambda m: str(m["bucket"])):
        if member["entity"] != system:
            continue
        row = con.execute(
            "SELECT kind, start, \"end\", hours, actual_events, expected_events, system_events, system_expected, "
            "ongoing FROM event_health WHERE system = ? AND action = ? AND start = ?::TIMESTAMP AND kind = ?",
            [system, member["action"], str(member["bucket"]), member["kind"]]).fetchone()
        if not row:
            continue
        kind, start, end, hours, actual, expected, sys_events, sys_expected, ongoing = row
        last = con.execute("SELECT max(event_time) FROM events WHERE system_name = ? AND action = ? AND event_time < ?",
                           [system, member["action"], start]).fetchone()[0]
        items.append({
            "kind": kind, "action": member["action"], "start": str(start), "end": str(end), "hours": int(hours),
            "actual_events": float(actual), "expected_events": round(float(expected), 1), "ongoing": bool(ongoing),
            "last_seen": str(last) if last else None,
            "normal_per_weekday": round(_weekday_normal(con, system, member["action"], start)),
            "share_of_normal": round(float(actual) / float(expected), 2) if expected else None,
            "system_share_of_normal": round(float(sys_events) / max(float(sys_expected), 1.0), 2),
        })
    if not items:
        return None
    first, last_end = items[0]["start"], max(item["end"] for item in items)
    still = [a for (a,) in con.execute(
        "SELECT action FROM events WHERE system_name = ? AND event_time >= ?::TIMESTAMP AND event_time < ?::TIMESTAMP "
        "GROUP BY action ORDER BY count(*) DESC", [system, first, last_end]).fetchall()
        if a not in {item["action"] for item in items}]
    return {"system": system, "items": items, "still_sending": still,
            "feed": (con.execute("SELECT any_value(feed) FROM events WHERE system_name = ?", [system]).fetchone() or [None])[0]}


def _names(items: list[dict[str, Any]]) -> str:
    """The distinct actions of some items, in order, joined for a sentence."""
    return " and ".join(dict.fromkeys(i["action"] for i in items))


def _when(text: str) -> str:
    return datetime.fromisoformat(text).strftime("%a %d %b %H:%M")


def health_headline(summary: dict[str, Any]) -> tuple[str, list[str]]:
    """A plain-language story and the supporting facts."""
    system, items = summary["system"], summary["items"]
    quiet = [i for i in items if i["kind"] == "event_quiet"]
    low = [i for i in items if i["kind"] == "event_drop"]
    facts: list[str] = []
    parts = []
    if quiet:
        names = _names(quiet)
        since = _when(quiet[0]["start"])
        normal = quiet[0]["normal_per_weekday"]
        usual = f" (normally about {normal:,} on a weekday)" if normal else ""
        verb = "has sent no" if quiet[0]["ongoing"] else "sent no"
        parts.append(f"{system} {verb} {names} events since {since}{usual}")
    if low:
        item = low[0]
        names = _names(low)
        parts.append(f"{system} is sending far fewer {names} events: {item['actual_events']:,.0f} on "
                     f"{datetime.fromisoformat(item['start']):%a %d %b} against about {item['expected_events']:,.0f}")
    text = ". ".join(parts) + "."
    for item in quiet:
        facts.append(f"{item['action']}: expected about {item['expected_events']:,.0f} events in "
                     f"{item['hours']} hours, saw none"
                     + (f"; last seen {_when(item['last_seen'])}" if item["last_seen"] else ""))
    for item in low:
        share = f"{item['share_of_normal']:.0%}" if item["share_of_normal"] is not None else "?"
        facts.append(f"{item['action']}: {share} of normal ({item['actual_events']:,.0f} against about "
                     f"{item['expected_events']:,.0f})")
    if summary["still_sending"]:
        share = items[0]["system_share_of_normal"]
        facts.append(f"{system} is still sending {', '.join(summary['still_sending'][:4])} "
                     f"(the system overall is at {share:.0%} of normal), so it and its feed look healthy")
    facts.append("Absence of events is not absence of activity: anything that depends on these events from "
                 f"{system} may be incomplete.")
    if any(i["ongoing"] for i in items):
        facts.append("Still missing at the end of the data.")
    return text, facts
