"""A late or quiet feed is a baseline of the feed, not of the people whose events it carried.

For a finding about a feed's receipt delay or volume, the "new normal" candidates are the feed itself or, when the
lateness is confined to one server or machine while the feed also carries on-time events from elsewhere, that
endpoint. The user and their machine are never offered: the people are incidental to a delay in the pipe.

The declared level is a *delay* (seconds, the longest seen plus the margin) or a *floor* (events, the lowest seen less
the margin), not a per-day maximum, and the window is the weekdays and hours the feed has actually been this way (so
"late on Mondays" becomes a Monday window).
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

import duckdb

from statpivot.newnormal import CLOSE_SHARE, LEVEL_MARGIN, PREVIEW_DAYS, _in_window
from statpivot.scopes import COLUMN_DIM, scope_kind, scope_label

FEED_KINDS = ("latency", "drop")
LATE_FACTOR = 3.0             # a feed hour is "late" when its delay is this many times its normal ...
MIN_LATE_S = 60               # ... and at least this many seconds
LOW_FRACTION = 0.5            # a feed bucket is "low" at or under this share of its normal volume


def is_feed_finding(finding: dict[str, Any]) -> bool:
    """A finding about the feed itself being late or quiet (not about the activity the feed carries)."""
    return finding.get("entity_dim") == "feed" and finding.get("kind") in FEED_KINDS


def _unusual(kind: str, value: float | None, expected: float | None) -> bool:
    if value is None or expected is None:
        return False
    if kind == "latency":
        return value >= max(LATE_FACTOR * expected, MIN_LATE_S)
    return value <= expected * LOW_FRACTION


def history(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], inclusive: bool = True) -> list[dict[str, Any]]:
    """The buckets in which the feed was this unusual over the weeks up to the finding: what a baseline must cover."""
    until = datetime.fromisoformat(str(finding["bucket"]))
    rows = con.execute(
        "SELECT bucket, value, expected FROM stats WHERE entity_dim = 'feed' AND entity = ? AND action = '*' "
        f"AND measure = ? AND grain = ? AND bucket > ? AND bucket {'<=' if inclusive else '<'} ? ORDER BY bucket",
        [finding["entity"], finding["measure"], finding["grain"], until - timedelta(days=PREVIEW_DAYS), until]).fetchall()
    found = [{"hour": b, "value": float(v), "expected": e} for b, v, e in rows if _unusual(finding["kind"], v, e)]
    if inclusive and not any(h["hour"] == until for h in found):
        found.append({"hour": until, "value": float(finding["value"] or 0), "expected": finding.get("expected")})
    return found


def level_for(kind: str, inside: list[dict[str, Any]]) -> int:
    """The longest delay seen plus the margin (seconds), or the lowest volume seen less it (events)."""
    values = [h["value"] for h in inside] or [0.0]
    if kind == "latency":
        return max(1, math.ceil(max(values) * LEVEL_MARGIN))
    return max(1, math.floor(min(values) * (2 - LEVEL_MARGIN)))


def windows(past: list[dict[str, Any]], working: dict[str, Any], finding: dict[str, Any]) -> dict[str, Any]:
    """The three windows; "observed" is the weekdays and hours the feed has actually been this way."""
    hourly = finding["grain"] == "hour"
    days = sorted({h["hour"].isoweekday() for h in past})
    hours = sorted({h["hour"].hour for h in past})
    options: dict[str, dict[str, Any]] = {
        "working_hours": {"weekdays": working["weekdays"], "hours": working["hours"] if hourly else None},
        "observed": {"weekdays": days or None, "hours": [hours[0], hours[-1]] if hourly and hours else None},
        "all": {"weekdays": None, "hours": None}}
    for option in options.values():
        inside = [h for h in past if _in_window(h, option["weekdays"], option["hours"])]
        option["covers"] = round(len(inside) / len(past), 3) if past else 0.0
        option["level"] = level_for(finding["kind"], inside or past)
    return options


def late_sources(con: duckdb.DuckDBPyConnection, finding: dict[str, Any]) -> list[tuple[Any, ...]]:
    """(server, machine, events, late events) of the feed in the finding's hour, from the events themselves."""
    threshold = max(LATE_FACTOR * float(finding.get("expected") or 0), MIN_LATE_S)
    return con.execute(
        "SELECT device_host, client_ip, count(*), "
        "count(*) FILTER (WHERE epoch(receipt_time) - epoch(event_time) >= ?) "
        "FROM events WHERE feed = ? AND event_time >= ?::TIMESTAMP AND event_time < ?::TIMESTAMP + INTERVAL 1 HOUR "
        "GROUP BY ALL", [threshold, finding["entity"], finding["bucket"], finding["bucket"]]).fetchall()



def endpoints(rows: list[tuple[Any, ...]]) -> list[tuple[str, str, float]]:
    """(column, value, share of the late events) for one server or machine that accounts for the lateness while the
    feed also carries events from elsewhere. Empty when the feed itself is what is late."""
    total, late = sum(r[2] for r in rows), sum(r[3] for r in rows)
    found: list[tuple[str, str, float]] = []
    if not late:
        return found
    for column, at in (("device", 0), ("client_ip", 1)):
        mine: Counter[str] = Counter()
        everything: Counter[str] = Counter()
        for row in rows:
            if row[at]:
                mine[row[at]] += row[3]
                everything[row[at]] += row[2]
        if mine:
            value, n = mine.most_common(1)[0]
            if n / late >= CLOSE_SHARE and everything[value] / total < CLOSE_SHARE:
                found.append((column, value, n / late))
    return found


def late_share(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], item: dict[str, str]) -> float:
    """How much of the feed's lateness in the finding's hour comes from this server or machine."""
    rows = late_sources(con, finding)
    late = sum(r[3] for r in rows)
    at = {"device": 0, "client_ip": 1}.get(item["column"])
    if not late or at is None:
        return 0.0
    return sum(r[3] for r in rows if r[at] == item["value"]) / late


def _why(finding: dict[str, Any], rows: list[tuple[Any, ...]], endpoint: tuple[str, str, float] | None,
         past: list[dict[str, Any]]) -> str:
    often = f" It has been like this in {len(past)} hours over the last {PREVIEW_DAYS} days." if len(past) > 1 else ""
    if finding["kind"] == "drop":
        return "The whole feed sent less than it normally does, so the baseline belongs to the feed." + often
    if endpoint:
        what = "server" if endpoint[0] == "device" else "machine"
        return (f"{endpoint[2]:.0%} of the late events came from this one {what}, while the feed also carries "
                f"events from elsewhere that were on time.") + often
    late = sum(r[3] for r in rows)
    sources = len({r[0] for r in rows if r[0]})
    spread = f" ({late:,} late events from {sources} source{'s' if sources != 1 else ''})" if late else ""
    return f"The delay is the feed's: it is not confined to one server or machine{spread}." + often


def _candidate(finding: dict[str, Any], rows: list[tuple[Any, ...]], past: list[dict[str, Any]],
               options: dict[str, Any], items: list[dict[str, str]], share: float,
               endpoint: tuple[str, str, float] | None, window: str, offered: list[str]) -> dict[str, Any]:
    from statpivot.words import explain

    latency = finding["kind"] == "latency"
    worst = (max if latency else min)((h["value"] for h in past), default=0)
    kind, per = ("delay" if latency else "floor"), ("hour" if finding["grain"] == "hour" else "day")
    chosen = options[window]
    return {
        "scope": items, "label": scope_label(items), "kind": scope_kind(items), "share": round(share, 3),
        "other_users": 0, "why": _why(finding, rows, endpoint, past), "window": window, "windows": options,
        "observed_per_day": worst, "outside_working_hours": False, "level": chosen["level"],
        "dimension": COLUMN_DIM[items[0]["column"]], "unit": "seconds" if latency else "events",
        "level_kind": kind, "per": per,
        **explain(items, offered, "events", chosen["level"], kind, per, chosen["weekdays"], chosen["hours"])}


def _setup(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], working: dict[str, Any]):
    rows = late_sources(con, finding) if finding["kind"] == "latency" else []
    past = history(con, finding)
    options = windows(past, working, finding)
    days = {h["hour"].isoweekday() for h in past}
    window = "observed" if len(past) >= 3 and len(days) <= 2 else "all"     # recurring on a day or two: a rota
    return rows, past, options, window, [e for e in endpoints(rows)]


def candidates(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], working: dict[str, Any]) -> list[dict[str, Any]]:
    """The feed, and the one server or machine the delay is confined to (if any). Narrowest first."""
    rows, past, options, window, found = _setup(con, finding, working)
    offered = ["feed"] + [c for c, _, _ in found]
    shapes: list[tuple[list[dict[str, str]], float, tuple[str, str, float] | None]] = [
        ([{"column": c, "value": v}], s, (c, v, s)) for c, v, s in found]
    shapes.append(([{"column": "feed", "value": finding["entity"]}], 1.0, None))
    return [_candidate(finding, rows, past, options, items, share, endpoint, window, offered)
            for items, share, endpoint in shapes]


def dimensions(con: duckdb.DuckDBPyConnection, finding: dict[str, Any]) -> list[dict[str, Any]]:
    """The tick boxes for a feed finding: the feed, and the server or machine the lateness is confined to."""
    from statpivot.scopes import DIMENSION_WORDS

    rows = late_sources(con, finding) if finding["kind"] == "latency" else []
    out = [{"column": "feed", "name": "feed", "value": finding["entity"], "share": 1.0, "values": 1}]
    out += [{"column": c, "name": DIMENSION_WORDS[c]["name"], "value": v, "share": round(s, 3), "values": 1}
            for c, v, s in endpoints(rows)]
    return out


def evaluate(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], working: dict[str, Any],
             items: list[dict[str, str]], window: str | None = None, custom: dict[str, Any] | None = None) -> dict[str, Any]:
    """The feed baseline for any combination of the feed and its endpoint, with the analyst's own level and window."""
    from statpivot.words import explain

    rows, past, options, default, found = _setup(con, finding, working)
    offered = ["feed"] + [c for c, _, _ in found]
    chosen_columns = {i["column"] for i in items}
    endpoint = next(((c, v, s) for c, v, s in found if c in chosen_columns), None)
    share = endpoint[2] if endpoint else 1.0
    cand = _candidate(finding, rows, past, options, items, share, endpoint, default, offered)
    name = window if window in options else default
    level, days, hours = options[name]["level"], options[name]["weekdays"], options[name]["hours"]
    if custom:
        level, days, hours = float(custom["level"]), custom.get("weekdays"), custom.get("hours")
    cand.update(explain(items, offered, "events", level, cand["level_kind"], cand["per"], days, hours))
    from statpivot.words import outcomes_for

    cand.update({"outcomes": outcomes_for(finding, items, offered, {"tolerated": cand["tolerated"],
                                                                        "still_alerts": cand["still_alerts"]},
                                             "events", True)})
    cand.update({"window": name, "level": level, "covers_incident": True,
                 "chosen": {"window": name, "level": level, "weekdays": days, "hours": hours},
                 "preview": preview(con, finding, days, hours, level)})
    return cand


def preview(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], weekdays: list[int] | None,
            hours: list[int] | None, level: int) -> dict[str, Any]:
    """What the rule would have covered in the weeks before: the times the feed was this way inside the window."""
    latency = finding["kind"] == "latency"
    inside = [h for h in history(con, finding, inclusive=False) if _in_window(h, weekdays, hours)]
    worst = (max if latency else min)((h["value"] for h in inside), default=0)
    beyond = sum(1 for h in inside if (h["value"] > level if latency else h["value"] < level))
    return {"days": PREVIEW_DAYS, "active_days": len({h["hour"].date() for h in inside}), "events": len(inside),
            "busiest_day": worst, "days_over_level": beyond, "feed": finding["kind"]}


def rule_applies(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], rule: dict[str, Any]) -> str | None:
    """A feed baseline covers a finding of the same feed (or of the one server or machine that caused it) inside its
    window; a delay beyond the declared level (or a volume under the declared floor) still alerts."""
    scope = rule.get("scope") or []
    if len(scope) != 1:
        return None
    item = scope[0]
    if item["column"] == "feed":
        if item["value"] != finding["entity"]:
            return None
    elif finding["kind"] != "latency" or late_share(con, finding, item) < CLOSE_SHARE:
        return None
    bucket = str(finding["bucket"]).replace("T", " ")
    if rule.get("valid_from") and bucket < rule["valid_from"].replace("T", " "):
        return None
    if rule.get("expires") and bucket >= rule["expires"].replace("T", " "):
        return None
    at = datetime.fromisoformat(str(finding["bucket"]))
    if not _in_window({"hour": at}, rule.get("weekdays"), rule.get("hours") if finding["grain"] == "hour" else None):
        return None
    value = float(finding["value"] or 0)
    within = value <= float(rule["level"]) if finding["kind"] == "latency" else value >= float(rule["level"])
    return "suppressed" if within else "rule_exceeded"

