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


# ---------------------------------------------------------------------------------------------------- feed gaps

def feed_periods(con: duckdb.DuckDBPyConnection, feeds: list[str], start: Any, end: Any) -> list[dict[str, Any]]:
    """Unhealthy runs (silent, low or late) of some feeds that overlap [start, end), with what was expected.

    Contiguous hours of the same status are one period. ``peak_delay_s`` is the worst median receipt delay in a late
    period; ``expected_events`` is what the baseline expected over the period (the sum of the hourly expectations).
    """
    if not feeds:
        return []
    marks = ", ".join("?" for _ in feeds)
    rows = con.execute(f"""
        WITH bad AS (
          SELECT feed, status, bucket, events, expected_events, delay_s, expected_delay_s,
                 bucket - to_hours(row_number() OVER (PARTITION BY feed, status ORDER BY bucket)) AS grp
          FROM source_health WHERE status <> 'ok' AND feed IN ({marks}))
        SELECT feed, status, min(bucket), max(bucket) + INTERVAL 1 HOUR, count(*), sum(events), sum(expected_events),
               max(delay_s), max(expected_delay_s)
        FROM bad GROUP BY feed, status, grp
        HAVING min(bucket) < ?::TIMESTAMP AND max(bucket) + INTERVAL 1 HOUR > ?::TIMESTAMP ORDER BY 3""",
                       list(feeds) + [str(end), str(start)]).fetchall()
    return [{"feed": f, "status": status, "start": str(a).replace(" ", "T"), "end": str(b).replace(" ", "T"),
             "hours": int(n), "events": float(ev or 0), "expected_events": round(float(exp or 0), 1),
             "peak_delay_s": float(delay) if delay is not None else None,
             "expected_delay_s": float(exp_delay) if exp_delay is not None else None}
            for f, status, a, b, n, ev, exp, delay, exp_delay in rows]


def _span(seconds: float) -> str:
    return f"{seconds / 60:,.0f} minutes" if seconds >= 120 else f"{seconds:,.0f} seconds"


def period_story(primary: dict[str, Any], periods: list[dict[str, Any]]) -> tuple[str, list[str]] | None:
    """The headline and facts for a feed incident, told from its unhealthy period rather than from the day's totals.

    Only when the kind of period matches the finding (a silent or low period for a drop, a late one for latency); a
    finding about something else on the feed keeps its own headline and just carries the periods as context.
    """
    wanted = {"latency": ("late",), "drop": ("silent", "low")}.get(primary["kind"])
    match = [p for p in periods if wanted and p["status"] in wanted and p["feed"] == primary["entity"]]
    if not match:
        return None
    p = max(match, key=lambda item: item["hours"])
    a, b = datetime.fromisoformat(p["start"]), datetime.fromisoformat(p["end"])
    span = f"{a:%a %d %b %H:%M} to {b:%H:%M}" if a.date() == b.date() else f"{a:%a %d %b %H:%M} to {b:%a %d %b %H:%M}"
    hours = f"{p['hours']} hour{'s' if p['hours'] != 1 else ''}"
    if p["status"] == "silent":
        text = (f"{p['feed']} sent nothing from {span} ({hours}); about {p['expected_events']:,.0f} events were expected.")
        facts = ["Findings that depend on this feed during this time are marked as 'cannot see': nothing arrived, which "
                 "does not mean nothing happened."]
    elif p["status"] == "low":
        text = (f"{p['feed']} volume was far below normal from {span} ({hours}): {p['events']:,.0f} events against "
                f"about {p['expected_events']:,.0f}.")
        facts = ["Findings that depend on this feed during this time are marked as 'cannot see'."]
    else:
        normal = f", normally about {_span(p['expected_delay_s'])}" if p.get("expected_delay_s") else ""
        text = (f"{p['feed']} events arrived up to {_span(p['peak_delay_s'] or 0)} late from {span} ({hours}){normal}.")
        facts = ["Late events are not missing ones: a quiet period here is a gap in what we could see until they "
                 "arrived. Findings that depend on this feed during this time are marked as 'cannot see'."]
    return text, facts
