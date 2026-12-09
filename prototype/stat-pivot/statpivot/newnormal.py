"""Declaring behaviour "the new normal": candidate scopes, defaults, a preview, and how a rule covers findings.

Everything here reads the sparse ``contrib`` table, so it works for "this user on this machine" without a dense
series for every pair. Given an incident's activity it works out *who or what the behaviour belongs to* (the user, the
user's machine, both, the department, the server, the application), how much of the activity each explains, and a
default declared level and time window. The model only chooses between these candidates; it cannot invent a scope.

Defaults:

* **level**: the busiest day observed in the window, plus 20%, in events per day, so something much bigger still
  alerts and the rule is never an open-ended blind spot;
* **window**: working hours for behaviour that people initiate (a user, their machine, a department) when the activity
  happened in working hours, otherwise the hours actually observed (flagged, because that is a question for the
  analyst: is it a rota?), and all times for a server or application.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

import duckdb

from statpivot.contrib import _scope as finding_activity_sql
from statpivot.scopes import (COLUMN_DIM, SPECIFICITY, is_people_scope, scope_kind, scope_label, scope_sql,
                              window_sql)

LEVEL_MARGIN = 1.2            # declared level = busiest observed day x 1.2
MIN_SHARE = 0.6               # a candidate must explain at least this share of the activity
CLOSE_SHARE = 0.9             # a rule covers a finding when its scope explains at least this share
PREVIEW_DAYS = 28
ACTIVITY_COLUMNS = ("user_id", "client_ip", "department", "device", "system", "src_host", "src_ip")
WINDOW_CHOICES = ("working_hours", "observed", "all")


def _own_column(entity_dim: str) -> str | None:
    from statpivot.contrib import _SCOPE_COLUMN
    return _SCOPE_COLUMN.get(entity_dim)


def combine(primary: dict[str, Any], findings: list[dict[str, Any]]) -> dict[str, Any]:
    """One finding standing for a selection of them: the primary's identity, the earliest bucket (so previews look back
    from before all of them), and ``*`` for anything the members do not share (a rule over several findings must not be
    limited to one finding's action, measure or kind). ``_union`` carries the members for :func:`activity`."""
    from statpivot.feednormal import is_feed_finding

    if len(findings) <= 1 or all(is_feed_finding(f) for f in findings):
        return primary
    same = lambda key: len({f[key] for f in findings}) == 1          # noqa: E731
    return {**primary, "_union": list(findings), "bucket": min(str(f["bucket"]) for f in findings),
            **{key: (primary[key] if same(key) else "*") for key in ("action", "measure", "kind")}}


def activity(con: duckdb.DuckDBPyConnection, finding: dict[str, Any]) -> list[dict[str, Any]]:
    """The events behind a finding (or a selection: see :func:`combine`), one row per (hour, user, machine, department,
    server, application, ...). A selection's activity is the union of its members' events; those that are about a
    feed's delay or volume have no activity of their own to add."""
    from statpivot.feednormal import is_feed_finding

    members = [m for m in finding.get("_union") or [finding] if not is_feed_finding(m)] or [finding]
    cols = ", ".join(ACTIVITY_COLUMNS)
    if len(members) == 1:
        where, params = finding_activity_sql(members[0])
        sql = f"SELECT hour, {cols}, sum(events) FROM contrib WHERE {where} GROUP BY ALL"
    else:
        parts = [finding_activity_sql(m) for m in members]
        params = [p for _, ps in parts for p in ps]
        union = " UNION ".join(f"SELECT rowid FROM contrib WHERE {w}" for w, _ in parts)
        sql = f"SELECT hour, {cols}, sum(events) FROM contrib WHERE rowid IN ({union}) GROUP BY ALL"
    rows = con.execute(sql, params).fetchall()
    return [{"hour": r[0], **dict(zip(ACTIVITY_COLUMNS, r[1:-1])), "events": int(r[-1])} for r in rows]


def _matches(row: dict[str, Any], items: list[dict[str, str]]) -> bool:
    return all(row.get(i["column"]) == i["value"] for i in items)


def _in_window(row: dict[str, Any], weekdays: list[int] | None, hours: list[int] | None) -> bool:
    when: datetime = row["hour"]
    return ((not weekdays or when.isoweekday() in weekdays)
            and (not hours or hours[0] <= when.hour <= hours[1]))


def per_day_max(rows: list[dict[str, Any]]) -> int:
    """The busiest day's events."""
    days: Counter[str] = Counter()
    for row in rows:
        days[row["hour"].strftime("%Y-%m-%d")] += row["events"]
    return max(days.values(), default=0)


def default_level(busiest_day: int) -> int:
    """Observed plus the margin, rounded up; never below 1."""
    return max(1, math.ceil(busiest_day * LEVEL_MARGIN))


def window_options(rows: list[dict[str, Any]], items: list[dict[str, str]],
                   working: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The three windows a new normal could cover, each with the share of this scope's activity it covers."""
    mine = [r for r in rows if _matches(r, items)]
    total = sum(r["events"] for r in mine) or 1
    seen_hours = sorted({r["hour"].hour for r in mine})
    seen_days = sorted({r["hour"].isoweekday() for r in mine})
    options = {
        "working_hours": {"weekdays": working["weekdays"], "hours": working["hours"]},
        "observed": {"weekdays": seen_days or None, "hours": [seen_hours[0], seen_hours[-1]] if seen_hours else None},
        "all": {"weekdays": None, "hours": None},
    }
    for option in options.values():
        inside = [r for r in mine if _in_window(r, option["weekdays"], option["hours"])]
        option["covers"] = round(sum(r["events"] for r in inside) / total, 3)
        option["level"] = default_level(per_day_max(inside))
    return options


def default_window(items: list[dict[str, str]], options: dict[str, dict[str, Any]]) -> str:
    """Working days and hours when the activity happened in them; otherwise the observed hours for people's behaviour
    (the analyst is asked about that) and all times for servers and applications."""
    if options["working_hours"]["covers"] >= 0.8:
        return "working_hours"                  # the default for everything that happened in working days and hours
    return "observed" if is_people_scope(items) else "all"


def preview(con: duckdb.DuckDBPyConnection, items: list[dict[str, str]], weekdays: list[int] | None,
            hours: list[int] | None, level: int, before: datetime,
            finding: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the rule would have covered over the weeks before the incident: a check that it is not too broad."""
    from statpivot import feednormal

    if finding is not None and feednormal.is_feed_finding(finding):
        return feednormal.preview(con, finding, weekdays, hours, level)
    where, params = scope_sql(items)
    window = window_sql(weekdays, hours)
    action = (finding or {}).get("action")
    if action not in (None, "", "*"):             # the level is "updates a day", so count updates, not everything
        where, params = f"{where} AND action = ?", params + [action]
    rows = con.execute(
        f"SELECT date_trunc('day', hour) d, sum(events) FROM contrib WHERE {where}"
        f"{' AND ' + window if window else ''} AND hour < ? AND hour >= ? GROUP BY 1",
        params + [before, before - timedelta(days=PREVIEW_DAYS)]).fetchall()
    counts = [int(n) for _, n in rows]
    return {"days": PREVIEW_DAYS, "active_days": len(counts), "events": sum(counts), "busiest_day": max(counts, default=0),
            "days_over_level": sum(1 for n in counts if n > level)}


def _unit(finding: dict[str, Any]) -> str:
    from statpivot.scopes import things

    return things(finding.get("action"))


def dimensions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the activity was by, from and against: for each dimension the value that accounts for most of it, with its
    share (however small: the page says how much of the incident a ticked combination covers). These are the tick boxes:
    any combination of them is a scope the analyst can choose."""
    from statpivot.scopes import DIMENSION_WORDS

    out = []
    for column in ACTIVITY_COLUMNS:
        values: Counter[str] = Counter()
        for r in rows:
            if r[column]:
                values[r[column]] += r["events"]
        if not values:
            continue
        value, n = values.most_common(1)[0]
        share = n / (sum(values.values()) or 1)
        out.append({"column": column, "name": DIMENSION_WORDS[column]["name"], "value": value,
                    "share": round(share, 3), "values": len(values)})
    return out


def _share_of(rows: list[dict[str, Any]], items: list[dict[str, str]]) -> float:
    total = sum(r["events"] for r in rows) or 1
    return sum(r["events"] for r in rows if _matches(r, items)) / total


def _explain(items: list[dict[str, str]], share: float, rows: list[dict[str, Any]], others: int) -> str:
    who = scope_label(items)
    first = f"{share:.0%} of this activity is {who}"
    if len(items) > 1:
        return first + ": only this combination, so the same user from another machine would still alert"
    column = items[0]["column"]
    if column in ("user_id", "client_ip"):
        extra = f"; {others} other user{'s' if others != 1 else ''} share it" if column == "client_ip" and others else ""
        return first + extra
    if column == "department":
        if others == 0:
            return (first + ", but only one person in it did this: a rule about the department would also cover "
                    "everyone else in it, which is broader than the evidence supports")
        return first + f", and {others + 1} of its people did it, so it looks like something the department does"
    return first + (f"; {others} different users are involved" if others > 1 else "")


def candidates(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], working: dict[str, Any]) -> list[dict[str, Any]]:
    """Every scope that explains most of the activity, narrowest first, each with facts for choosing between them.

    A candidate is a single column value, or a pair (user and the machine they used) when the two together explain
    the activity but neither is the only thing that does.
    """
    from statpivot import feednormal

    if feednormal.is_feed_finding(finding):          # a late or quiet feed is the feed's baseline, not a person's
        return feednormal.candidates(con, finding, working)
    rows = activity(con, finding)
    if not rows:
        return []
    users = Counter()
    for r in rows:
        users[r["user_id"]] += r["events"]
    found: list[tuple[list[dict[str, str]], float]] = []
    for column in ACTIVITY_COLUMNS:
        values = Counter()
        for r in rows:
            if r[column]:
                values[r[column]] += r["events"]
        total = sum(values.values()) or 1
        for value, n in values.items():
            if n / total >= MIN_SHARE:
                found.append(([{"column": column, "value": value}], n / total))
    top_user = users.most_common(1)[0][0] if users else None
    machines = Counter(r["client_ip"] for r in rows if r["user_id"] == top_user and r["client_ip"])
    if top_user and machines and users[top_user] / (sum(users.values()) or 1) >= MIN_SHARE:
        machine = machines.most_common(1)[0][0]
        pair = [{"column": "user_id", "value": top_user}, {"column": "client_ip", "value": machine}]
        share = _share_of(rows, pair)
        if share >= MIN_SHARE and len(machines) == 1 or share >= CLOSE_SHARE:
            found.append((pair, share))
    offered = [d["column"] for d in dimensions(rows)]
    out = [candidate_for(rows, items, share, finding, working, offered) for items, share in found]
    out.sort(key=lambda c: (SPECIFICITY[c["kind"]], -c["share"], c["label"]))
    return _dedupe(out)


def candidate_for(rows: list[dict[str, Any]], items: list[dict[str, str]], share: float, finding: dict[str, Any],
                  working: dict[str, Any], offered: list[str]) -> dict[str, Any]:
    """One scope with everything the form needs: its share, windows, default level and what it tolerates."""
    from statpivot.words import explain

    others = len({r["user_id"] for r in rows if _matches(r, items[:1]) and r["user_id"]}) - 1
    options = window_options(rows, items, working)
    window = default_window(items, options)
    chosen = options[window]
    mine = [r for r in rows if _matches(r, items) and _in_window(r, chosen["weekdays"], chosen["hours"])]
    return {
        "scope": items, "label": scope_label(items), "kind": scope_kind(items), "share": round(share, 3),
        "other_users": max(others, 0), "why": _explain(items, share, rows, max(others, 0)),
        "window": window, "windows": options, "observed_per_day": per_day_max(mine),
        "outside_working_hours": is_people_scope(items) and window != "working_hours",
        "level": chosen["level"], "dimension": COLUMN_DIM[items[0]["column"]] if len(items) == 1 else "pair",
        "unit": _unit(finding), "level_kind": "daily", "per": "day",
        **explain(items, offered, _unit(finding), chosen["level"], "daily", "day", chosen["weekdays"], chosen["hours"])}


def evaluate(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], working: dict[str, Any],
             items: list[dict[str, str]], window: str | None = None, custom: dict[str, Any] | None = None) -> dict[str, Any]:
    """Any combination of the activity's dimensions, worked out afresh: the defaults for it, or (``custom``) the
    analyst's own level, days and hours, with the sentences saying what it tolerates and what would still alert."""
    from statpivot import feednormal
    from statpivot.words import explain

    if feednormal.is_feed_finding(finding):
        return feednormal.evaluate(con, finding, working, items, window, custom)
    rows = activity(con, finding)
    offered = [d["column"] for d in dimensions(rows)]
    share = _share_of(rows, items) if rows else 0.0
    cand = candidate_for(rows, items, share, finding, working, offered)
    name = window if window in cand["windows"] else cand["window"]
    chosen = cand["windows"][name]
    level, days, hours = chosen["level"], chosen["weekdays"], chosen["hours"]
    if custom:
        level, days, hours = float(custom["level"]), custom.get("weekdays"), custom.get("hours")
    cand.update(explain(items, offered, cand["unit"], level, "daily", "day", days, hours))
    from statpivot.words import outcomes_for

    cand.update({"outcomes": outcomes_for(finding, items, offered, {"tolerated": cand["tolerated"],
                                                                        "still_alerts": cand["still_alerts"]},
                                             cand["unit"], bool(rows))})
    cand.update({"window": name, "level": level, "covers_incident": share >= CLOSE_SHARE,
                 "chosen": {"window": name, "level": level, "weekdays": days, "hours": hours},
                 "preview": preview(con, items, days, hours, level, datetime.fromisoformat(str(finding["bucket"])))})
    return cand


def _dedupe(options: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop a candidate that adds nothing over a narrower one with the same share (one user on one machine is the
    user and the machine alike: keep the pair and the user, not three equivalent lines)."""
    kept: list[dict[str, Any]] = []
    for option in options:
        if any(k["share"] >= option["share"] - 0.02 and k["kind"] == "pair"
               and option["kind"] in ("client_ip",) and option["other_users"] == 0 for k in kept):
            continue
        kept.append(option)
    return kept



def rule_applies(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], rule: dict[str, Any]) -> str | None:
    """How a new-normal rule treats a finding: None (not covered), 'suppressed' or 'rule_exceeded'.

    A finding is covered when the rule's scope, inside the rule's time window, explains at least 90% of the finding's
    activity (so a user's 3am export is not covered by a rule about their working hours, and the same user on another
    machine is not covered by a rule about one machine). A covered finding stays suppressed only while the activity in
    scope is within the declared level per day; anything above it resurfaces as ``rule_exceeded``.
    """
    bucket = str(finding["bucket"]).replace("T", " ")
    if rule.get("valid_from") and bucket < rule["valid_from"].replace("T", " "):
        return None
    if rule.get("expires") and bucket >= rule["expires"].replace("T", " "):
        return None
    for key in ("measure", "kind"):
        if rule.get(key) and finding[key] != rule[key]:
            return None
    if rule.get("action") and finding["action"] not in (rule["action"], "*"):
        return None
    if finding["entity_dim"] not in ("user", "host", "address", "device", "system", "feed"):
        return None
    from statpivot import feednormal

    if feednormal.is_feed_finding(finding):
        return feednormal.rule_applies(con, finding, rule) if rule.get("level_kind") in ("delay", "floor") else None
    if rule.get("level_kind") in ("delay", "floor"):
        return None
    rows = activity(con, finding)
    total = sum(r["events"] for r in rows)
    if not total:
        return None
    inside = [r for r in rows if _matches(r, rule["scope"]) and _in_window(r, rule.get("weekdays"), rule.get("hours"))]
    if sum(r["events"] for r in inside) / total < CLOSE_SHARE:
        return None
    return "suppressed" if per_day_max(inside) <= float(rule["level"]) else "rule_exceeded"
