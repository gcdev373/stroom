"""One combined chart per kill-chain stage, all on the same time axis: the incident's own window.

Every stage chart covers exactly the incident's start to end, in the same buckets (hourly for an incident of up to two
days, daily beyond that), so the stages line up and can be compared at a glance: when the scan happened against when
the logon did, when the commands ran, when the data left. A stage with nothing in some hours still has those hours on
its axis.

What was *normal before* is not drawn (it would stretch the axis); it is flagged by colour and said in the takeaway,
worked out from the weeks of history before the window:

* Reconnaissance: the scanner's connections, allowed and denied (a scan is a spike of denials);
* Credential access: the account's logons by source and outcome (a source never seen before stands out);
* Execution: the server's commands (those never run there before are red);
* Exfiltration: the server's connections by destination (an outside address is red);
* Detection: no chart (an alert is a single event; its table says when it happened and when it reached the log).

Every number comes from the events with bound parameters.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

INTERNAL = "internal destinations"
HISTORY_DAYS = 21
MAX_SERIES = 12
HOURLY_UP_TO = timedelta(hours=48)
_OUTSIDE = ("CASE WHEN dest_host IS NULL THEN 'unknown' WHEN dest_host LIKE 'srv-%' OR dest_host LIKE 'wks-%' "
            f"OR dest_host LIKE '10.%' THEN '{INTERNAL}' ELSE dest_host END")


def chart_window(incident: dict[str, Any]) -> tuple[datetime, datetime, str, list[str]]:
    """The shared window: (start, end, grain, every bucket in it). Same for every stage of an incident."""
    start, end = datetime.fromisoformat(str(incident["start"])), datetime.fromisoformat(str(incident["end"]))
    grain = "hour" if end - start <= HOURLY_UP_TO else "day"
    step = timedelta(hours=1) if grain == "hour" else timedelta(days=1)
    start = start.replace(minute=0, second=0, microsecond=0, **({} if grain == "hour" else {"hour": 0}))
    buckets, at = [], start
    while at < end:
        buckets.append(at.isoformat())
        at += step
    return start, end, grain, buckets


def _plan(stage: str, s: dict[str, Any], user_col: str) -> dict[str, Any] | None:
    """What to draw for a stage: the events, the series label and which series to flag."""
    if stage == "Reconnaissance" and s["scanner"]:
        return {"kind": "spike", "title": f"Connections from {s['scanner']}", "where": "action = 'Network' AND src_host = ?",
                "params": [s["scanner"]], "label": "CASE WHEN outcome_success THEN 'allowed' ELSE 'denied' END",
                "flag": "denied", "flag_label": "denied connections", "what": f"connections from {s['scanner']}"}
    if stage == "Credential access" and s["account"]:
        return {"kind": "usual", "title": f"{s['account']}'s logons, by where from", "flag": "new",
                "where": f"action = 'Authenticate' AND {user_col} = ?", "params": [s["account"]],
                "label": "coalesce(src_ip, 'unknown') || CASE WHEN outcome_success THEN '' ELSE ' (failed)' END",
                "flag_label": "first seen in this incident", "what": f"logons by {s['account']}"}
    if stage == "Credential access" and s["spray"]:
        return {"kind": "spike", "title": f"Logons from {s['spray']}", "where": "action = 'Authenticate' AND src_ip = ?",
                "params": [s["spray"]], "label": "CASE WHEN outcome_success THEN 'succeeded' ELSE 'failed' END",
                "flag": "failed", "flag_label": "failed logons", "what": f"logons from {s['spray']}"}
    if stage == "Execution" and s["target"]:
        return {"kind": "commands", "title": f"Commands run on {s['target']}", "flag": "new", "label": "command",
                "where": "action = 'Process' AND dest_host = ?", "params": [s["target"]],
                "flag_label": "never run on this server before", "what": f"commands run on {s['target']}"}
    if stage == "Exfiltration" and s["target"]:
        return {"kind": "outside", "title": f"Connections from {s['target']}, by destination", "flag": "outside",
                "where": "action = 'Network' AND src_host = ?", "params": [s["target"]], "label": _OUTSIDE,
                "flag_label": "outside the estate", "what": f"connections from {s['target']}"}
    return None


def _flagged(plan: dict[str, Any], labels: list[str], first: dict[str, datetime], since: datetime) -> list[str]:
    if plan["flag"] == "new":
        return [l for l in labels if first.get(l) and first[l] >= since - timedelta(hours=1)]
    if plan["flag"] == "outside":
        return [l for l in labels if l not in (INTERNAL, "unknown")]
    return [l for l in labels if l == plan["flag"]]


def _merge_small(rows: list[dict[str, Any]], flagged: list[str]) -> list[dict[str, Any]]:
    """Keep the flagged series and the busiest others; fold the rest into one "other" series."""
    totals: dict[str, float] = {}
    for r in rows:
        totals[r["series"]] = totals.get(r["series"], 0.0) + float(r["value"])
    if len(totals) <= MAX_SERIES:
        return rows
    keep = set(flagged) | set(sorted(totals, key=lambda k: -totals[k])[:MAX_SERIES - len(flagged) - 1])
    merged: dict[tuple[str, str], float] = {}
    for r in rows:
        key = (r["bucket"], r["series"] if r["series"] in keep else "other")
        merged[key] = merged.get(key, 0.0) + float(r["value"])
    return [{"bucket": b, "series": k, "value": v} for (b, k), v in sorted(merged.items())]


def _takeaway(plan: dict[str, Any], rows: list[dict[str, Any]], flagged: list[str], since: datetime, s: dict[str, Any],
              first: dict[str, datetime], history: dict[str, float]) -> str:
    """One sentence saying what to look at. ``history`` is the weeks before the window, by series."""
    kind = plan["kind"]
    if kind == "spike":
        by_bucket: dict[str, float] = {}
        for r in rows:
            by_bucket[r["bucket"]] = by_bucket.get(r["bucket"], 0.0) + float(r["value"])
        peak = max(by_bucket, key=lambda b: by_bucket[b])
        in_peak = sum(float(r["value"]) for r in rows if r["bucket"] == peak and r["series"] in flagged)
        rest = max((v for b, v in by_bucket.items() if b != peak), default=0.0)
        return (f"At {peak[11:16]} there were {by_bucket[peak]:,.0f} events, {in_peak:,.0f} of them {plan['flag_label']}. "
                f"In every other period shown there were at most {rest:,.0f}.")
    if kind == "usual":
        usual = {k: v for k, v in history.items() if k not in flagged}
        before = (f"Usually from {max(usual, key=lambda k: usual[k])} ({usual[max(usual, key=lambda k: usual[k])]:,.0f} "
                  f"events in the {HISTORY_DAYS} days before). ") if usual else "No earlier logons. "
        return before + (f"New in this incident: {', '.join(flagged)}." if flagged else "Nothing new in this incident.")
    if kind == "commands":
        known = sorted((k for k, t in first.items() if t < since - timedelta(hours=1)),
                       key=lambda k: (-history.get(k, 0.0), k))
        old = (f" {len(known)} others had run there before ({', '.join(known[:5])})." if known
               else " Nothing had run there before.")
        return (f"{len(flagged)} command(s) had never run on {s['target']}: {', '.join(flagged)}." if flagged
                else "No command here is new.") + old
    outside_before = sum(v for k, v in history.items() if k not in (INTERNAL, "unknown"))
    now = sum(float(r["value"]) for r in rows if r["series"] in flagged)
    return (f"{now:,.0f} connections to {', '.join(flagged)}. In the {HISTORY_DAYS} days before it made "
            f"{outside_before:,.0f} connections outside the estate.") if flagged else \
        f"No connection left the estate in this incident (nor in the {HISTORY_DAYS} days before)."


def stage_chart(store, stage: str, subjects: dict[str, Any], incident: dict[str, Any]) -> dict[str, Any] | None:
    """The stage's chart over the shared window (rows of bucket, series, value, plus which series are flagged)."""
    plan = _plan(stage, subjects, store.entity_map.columns()["user"])
    if plan is None:
        return None
    start, end, grain, buckets = chart_window(incident)
    base = f"SELECT event_time, {plan['label']} AS label FROM events WHERE {plan['where']}"
    rows = store.query(f"WITH e AS ({base}) SELECT date_trunc('{grain}', event_time) AS bucket, label AS series, "
                       "count(*) AS value FROM e WHERE event_time >= ? AND event_time < ? GROUP BY ALL ORDER BY 1, 2",
                       plan["params"] + [start, end])
    if not rows:
        return None
    first = {r["label"]: datetime.fromisoformat(r["first"]) for r in store.query(
        f"WITH e AS ({base}) SELECT label, min(event_time) AS first FROM e GROUP BY label", plan["params"])}
    history = {r["label"]: float(r["n"]) for r in store.query(
        f"WITH e AS ({base}) SELECT label, count(*) AS n FROM e WHERE event_time >= ? AND event_time < ? GROUP BY label",
        plan["params"] + [start - timedelta(days=HISTORY_DAYS), start])}
    flagged = _flagged(plan, sorted({r["series"] for r in rows}), first, start)
    rows = _merge_small(rows, flagged)
    order = sorted({r["series"] for r in rows}, key=lambda k: (k in flagged, k))
    return {"title": plan["title"], "grain": grain, "buckets": buckets, "window": {"start": start.isoformat(),
            "end": end.isoformat()}, "rows": rows, "series": order, "flag": flagged, "flag_label": plan["flag_label"],
            "takeaway": _takeaway(plan, rows, flagged, start, subjects, first, history),
            "description": f"Number of {plan['what']} per {grain}, from {start:%a %d %b %H:%M} to {end:%a %d %b %H:%M}: "
                           "the incident's window, the same for every stage."}
