"""One combined chart per kill-chain stage: a stacked bar over a single time axis, the new or suspect things in red.

The stage page used to show a chart per pivot, each over a different window and with a different story, which read as
three unrelated pictures. A single chart tells it: *what was normal, and what is different now*.

* Reconnaissance: the scanner's connections per hour, allowed and denied (a scan is a spike of denials);
* Credential access: the account's logons per day by source and outcome (a new source, and failures, stand out);
* Execution: the server's commands per day (commands never run there before are red);
* Exfiltration: the server's connections per day by destination (an outside address is red);
* Detection: no chart (an alert is a single event; its table says when it happened and when it reached the log).

Every number comes from the events with bound parameters, over a window that is the same for the whole chart.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

INTERNAL = "internal destinations"
HISTORY_DAYS = 21
MAX_SERIES = 12
_OUTSIDE = ("CASE WHEN dest_host IS NULL THEN 'unknown' WHEN dest_host LIKE 'srv-%' OR dest_host LIKE 'wks-%' "
            f"OR dest_host LIKE '10.%' THEN '{INTERNAL}' ELSE dest_host END")


def _plan(stage: str, s: dict[str, Any], user_col: str) -> dict[str, Any] | None:
    """What to draw for a stage: the events, the series label, the grain and which series to flag."""
    if stage == "Reconnaissance" and s["scanner"]:
        return {"title": f"Connections from {s['scanner']} per hour", "where": "action = 'Network' AND src_host = ?",
                "params": [s["scanner"]], "label": "CASE WHEN outcome_success THEN 'allowed' ELSE 'denied' END",
                "grain": "hour", "history": 1, "flag": "denied", "flag_label": "denied connections",
                "what": f"connections from {s['scanner']}"}
    if stage == "Credential access" and s["account"]:
        return {"title": f"{s['account']}'s logons per day, by where from", "flag": "new",
                "where": f"action = 'Authenticate' AND {user_col} = ?", "params": [s["account"]], "grain": "day",
                "label": "coalesce(src_ip, 'unknown') || CASE WHEN outcome_success THEN '' ELSE ' (failed)' END",
                "history": HISTORY_DAYS, "flag_label": "first seen in this incident",
                "what": f"logons by {s['account']}"}
    if stage == "Credential access" and s["spray"]:
        return {"title": f"Logons from {s['spray']} per hour", "where": "action = 'Authenticate' AND src_ip = ?",
                "params": [s["spray"]], "label": "CASE WHEN outcome_success THEN 'succeeded' ELSE 'failed' END",
                "grain": "hour", "history": 1, "flag": "failed", "flag_label": "failed logons",
                "what": f"logons from {s['spray']}"}
    if stage == "Execution" and s["target"]:
        return {"title": f"Commands run on {s['target']} per day", "flag": "new", "grain": "day", "label": "command",
                "where": "action = 'Process' AND dest_host = ?", "params": [s["target"]], "history": HISTORY_DAYS,
                "flag_label": "never run on this server before", "what": f"commands run on {s['target']}"}
    if stage == "Exfiltration" and s["target"]:
        return {"title": f"Connections from {s['target']} per day, by destination", "flag": "outside", "grain": "day",
                "where": "action = 'Network' AND src_host = ?", "params": [s["target"]], "label": _OUTSIDE,
                "history": HISTORY_DAYS, "flag_label": "outside the estate", "what": f"connections from {s['target']}"}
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


def _takeaway(stage: str, plan: dict[str, Any], rows: list[dict[str, Any]], flagged: list[str], since: datetime,
              s: dict[str, Any]) -> str:
    total: dict[str, float] = {}
    for r in rows:
        total[r["series"]] = total.get(r["series"], 0.0) + float(r["value"])
    ordinary = sorted((k for k in total if k not in flagged), key=lambda k: -total[k])
    if stage in ("Reconnaissance", "Credential access") and plan["grain"] == "hour":
        by_hour: dict[str, float] = {}
        for r in rows:
            by_hour[r["bucket"]] = by_hour.get(r["bucket"], 0.0) + float(r["value"])
        peak = max(by_hour, key=lambda b: by_hour[b])
        flagged_peak = sum(float(r["value"]) for r in rows if r["bucket"] == peak and r["series"] in flagged)
        rest = max((v for b, v in by_hour.items() if b != peak), default=0.0)
        return (f"At {peak[11:16]} there were {by_hour[peak]:,.0f} events, {flagged_peak:,.0f} of them "
                f"{plan['flag_label']}. In every other hour shown there were at most {rest:,.0f}.")
    if stage == "Credential access":
        usual = f"Usually from {ordinary[0]} ({total[ordinary[0]]:,.0f} events). " if ordinary else "No earlier logons. "
        return usual + (f"New in this incident: {', '.join(flagged)}." if flagged else "Nothing new in this incident.")
    if stage == "Execution":
        before = f" {len(ordinary)} others had run there before ({', '.join(ordinary[:5])})." if ordinary else " Nothing had run there before."
        return (f"{len(flagged)} command(s) had never run on {s['target']}: {', '.join(flagged)}." if flagged
                else "No command here is new.") + before
    earlier = sum(float(r["value"]) for r in rows if r["series"] in flagged and datetime.fromisoformat(r["bucket"]) < since.replace(hour=0, minute=0, second=0))
    now = sum(total[k] for k in flagged)
    return (f"{now:,.0f} connections to {', '.join(flagged)}. In the {HISTORY_DAYS} days before it made {earlier:,.0f} "
            "connections outside the estate.") if flagged else f"No connection left the estate in the {HISTORY_DAYS} days shown."


def stage_chart(store, stage: str, subjects: dict[str, Any], incident: dict[str, Any]) -> dict[str, Any] | None:
    """The stage's chart (rows of bucket, series, value, plus which series are flagged), or None if it has none."""
    plan = _plan(stage, subjects, store.entity_map.columns()["user"])
    if plan is None:
        return None
    since = datetime.fromisoformat(str(incident["start"]))
    until = datetime.fromisoformat(str(incident["end"])) + timedelta(hours=6)
    start = since - (timedelta(hours=24) if plan["grain"] == "hour" else timedelta(days=plan["history"]))
    grain, base = plan["grain"], f"SELECT event_time, {plan['label']} AS label FROM events WHERE {plan['where']}"
    rows = store.query(f"WITH e AS ({base}) SELECT date_trunc('{grain}', event_time) AS bucket, label AS series, "
                       "count(*) AS value FROM e WHERE event_time >= ? AND event_time < ? GROUP BY ALL ORDER BY 1, 2",
                       plan["params"] + [start, until])
    if not rows:
        return None
    first = {r["label"]: datetime.fromisoformat(r["first"]) for r in store.query(
        f"WITH e AS ({base}) SELECT label, min(event_time) AS first FROM e GROUP BY label", plan["params"])}
    flagged = _flagged(plan, sorted({r["series"] for r in rows}), first, since)
    rows = _merge_small(rows, flagged)
    order = sorted({r["series"] for r in rows}, key=lambda k: (k in flagged, k))
    return {"title": plan["title"], "grain": grain, "rows": rows, "series": order, "flag": flagged,
            "flag_label": plan["flag_label"], "takeaway": _takeaway(stage, plan, rows, flagged, since, subjects),
            "description": f"Number of {plan['what']} per {grain} from {start:%a %d %b %H:%M} to {until:%a %d %b %H:%M}."}
