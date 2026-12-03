"""Sparse contribution facts and per-finding contributors.

The dense, zero-filled series answer "is something that should be active quiet?" for feeds, systems and devices.
Below that level zero-filling explodes (a system x action x user x object x day cube is hundreds of millions of
cells), and it is not needed: "how much did user X export at 03:00" is just a row, or no row. So the contribution
table is sparse: one row per non-zero (system, action, user, object, hour) with counts. Everything that asks who,
how many and what share reads it, with no scan of raw events and no pivot.

For each finding this module derives:
* contributors: the top users by events, their shares, and the number of distinct users;
* shape: one actor, a few, or broad;
* off-hours: how unusual the hour of day is for the actor;
* novelty: the objects the actor touched that they never touched before;
* a precedent count for the actor and action.
"""

from __future__ import annotations

from typing import Any

import duckdb

from statpivot.ontology import EntityMap

CONTRIB_MAX_ROWS = 5_000_000          # guard against a high-cardinality object dimension
ONE_ACTOR_SHARE = 0.6                  # the top user has at least this share ...
ONE_ACTOR_MAX_USERS = 3                # ... or there are at most this many users
FEW_ACTORS_MAX = 15                    # up to this many distinct users is "a few"
TOP_CONTRIBUTORS = 5
MIN_EVENTS_FOR_SHAPE = 3
MIN_HISTORY_DAYS = 10                  # active days an actor needs before "new to them" is meaningful


def build_contributions(con: duckdb.DuckDBPyConnection, entity_map: EntityMap) -> dict[str, Any]:
    """Create the sparse ``contrib`` table and return a small report (rows, and whether the cap was hit)."""
    col = entity_map.columns()
    con.execute(f"""
        CREATE OR REPLACE TABLE contrib AS
        SELECT {col['feed']} AS feed, {col['system']} AS system, {col['device']} AS device,
               action, coalesce({col['event_type']}, '') AS type_id, {col['user']} AS user_id, {col['user_department']} AS department,
               coalesce({col['object']}, '') AS object, date_trunc('hour', event_time) AS hour,
               coalesce({col['client_ip']}, '') AS client_ip, coalesce(src_host, '') AS src_host, coalesce(dest_host, '') AS dest_host,
               coalesce(src_ip, '') AS src_ip, coalesce(command, '') AS command, count(*) AS events
        FROM events GROUP BY ALL""")
    rows = con.execute("SELECT count(*) FROM contrib").fetchone()[0]
    if rows > CONTRIB_MAX_ROWS:
        raise ValueError(f"contribution table has {rows:,} rows, over the {CONTRIB_MAX_ROWS:,} cap; "
                         "reduce the cardinality of the object dimension")
    return {"contrib_rows": rows, "contrib_cap": CONTRIB_MAX_ROWS}


# Columns of ``contrib`` that scope a finding of each entity dimension.
_SCOPE_COLUMN = {"system": "system", "feed": "feed", "device": "device", "user": "user_id", "host": "src_host",
                 "address": "src_ip"}


def _window(grain: str, kind: str) -> str:
    """Evidence window length. A new value is followed for the whole day it first appeared."""
    return "INTERVAL 1 DAY" if grain == "day" or kind in ("drift", "new_value") else "INTERVAL 1 HOUR"


def finding_scope_sql(entity_dim: str) -> str:
    """The contrib column to filter on for an entity dimension."""
    return _SCOPE_COLUMN[entity_dim]


def shape_of(users: int, top_share: float, events: int) -> str:
    """Classify who is involved: one actor, a few, or broad (many users, nobody dominant)."""
    if users == 1:
        return "one_actor"
    if events < MIN_EVENTS_FOR_SHAPE:
        return "minor"
    if users <= ONE_ACTOR_MAX_USERS or top_share >= ONE_ACTOR_SHARE:
        return "one_actor"
    if users <= FEW_ACTORS_MAX:
        return "few_actors"
    return "broad"


def _scope(f: dict[str, Any]) -> tuple[str, list[Any]]:
    """WHERE clause (and params) selecting a finding's scope and time window from ``contrib``."""
    clauses = [f"{finding_scope_sql(f['entity_dim'])} = ?", "hour >= ?::TIMESTAMP",
               "hour < ?::TIMESTAMP + " + _window(f["grain"], f["kind"])]
    params: list[Any] = [f["entity"], f["bucket"], f["bucket"]]
    if f["action"] not in ("*", None):
        clauses.append("action = ?")
        params.append(f["action"])
    if f["kind"] == "off_hours":
        clauses.append("hour(hour) < 6")
    if f["kind"] == "new_value" and f.get("subject"):
        clauses.append("object = ?" if f["measure"] == "new_object" else "type_id = ?")
        params.append(f["subject"])
    return " AND ".join(clauses), params


def off_hours_score(profile: dict[int, int], hours_in_window: list[int]) -> float:
    """0-1: how rarely the actor has been active at the hours of the window. 1 = never active at those hours.

    A profile with too little history gives 0, because we cannot say it is unusual.
    """
    total = sum(profile.values())
    hours = set(hours_in_window)
    if total < 20 or not hours:
        return 0.0
    seen = sum(profile.get(h, 0) for h in hours) / total
    expected = len(hours) / 24
    return round(max(0.0, min(1.0, 1 - seen / expected)), 3)


def enrich_finding(con: duckdb.DuckDBPyConnection, finding: dict[str, Any]) -> dict[str, Any]:
    """Contributors, shape and (for an actor) behavioural features for one finding, from the sparse table."""
    where, params = _scope(finding)
    totals = con.execute(
        f"SELECT coalesce(sum(events), 0), count(DISTINCT user_id), count(DISTINCT object), count(DISTINCT device), "
        f"min(hour), max(hour) FROM contrib WHERE {where}", params).fetchone()
    events, users, objects, devices = (int(v) for v in totals[:4])
    top = con.execute(f"""
        SELECT user_id, any_value(department), sum(events) AS n, count(DISTINCT object) AS objs,
               min(hour), max(hour)
        FROM contrib WHERE {where} GROUP BY user_id ORDER BY n DESC, user_id LIMIT {TOP_CONTRIBUTORS}""",
                      params).fetchall()
    contributors = [{"user": user, "department": dept, "events": int(n), "objects": int(objs),
                     "share": round(n / events, 3) if events else 0.0, "first": str(first), "last": str(last)}
                    for user, dept, n, objs, first, last in top]
    top_share = contributors[0]["share"] if contributors else 0.0
    shape = shape_of(users, top_share, events)
    # A feed, or a source host or address, is not attributed to a user: the finding is already about the actor.
    actor = finding["entity"] if finding["entity_dim"] == "user" else (
        contributors[0]["user"] if contributors and shape == "one_actor"
        and finding["entity_dim"] in ("system", "device") else None)
    result: dict[str, Any] = {
        "events_in_window": events, "distinct_users": users, "distinct_objects": objects,
        "distinct_devices": devices, "active_start": str(totals[4]) if totals[4] else None,
        "active_end": str(totals[5]) if totals[5] else None, "top_share": top_share, "shape": shape, "contributors": contributors,
        "systems": [{"system": s, "events": int(n)} for s, n in con.execute(
            f"SELECT system, sum(events) n FROM contrib WHERE {where} GROUP BY 1 ORDER BY 2 DESC LIMIT 3", params
        ).fetchall()],
        "actor": actor, "actor_department": next((c["department"] for c in contributors if c["user"] == actor), None),
    }
    if actor:
        result.update(actor_features(con, finding, actor, where, params))
    return result


def actor_features(con: duckdb.DuckDBPyConnection, finding: dict[str, Any], actor: str, where: str,
                   params: list[Any]) -> dict[str, Any]:
    """The actor's behaviour in the window compared with their own history and their department peers."""
    action = finding["action"] if finding["action"] not in ("*", None) else None
    act_sql, act_params = (" AND action = ?", [action]) if action else ("", [])
    mine = params + [actor]
    hours = [int(h) for (h,) in con.execute(
        f"SELECT DISTINCT hour(hour) FROM contrib WHERE {where} AND user_id = ?", mine).fetchall()]
    profile = {int(h): int(n) for h, n in con.execute(
        f"SELECT hour(hour), sum(events) FROM contrib WHERE user_id = ? AND hour < ?::TIMESTAMP{act_sql} GROUP BY 1",
        [actor, finding["bucket"]] + act_params).fetchall()}
    in_window = con.execute(f"SELECT coalesce(sum(events), 0) FROM contrib WHERE {where} AND user_id = ?",
                            mine).fetchone()[0]
    touched = [o for (o,) in con.execute(
        f"SELECT DISTINCT object FROM contrib WHERE {where} AND user_id = ? AND object <> ''", mine).fetchall()]
    seen_before = {o for (o,) in con.execute(
        f"SELECT DISTINCT object FROM contrib WHERE user_id = ? AND hour < ?::TIMESTAMP{act_sql} AND object <> ''",
        [actor, finding["bucket"]] + act_params).fetchall()}
    peer_objects = {o for (o,) in con.execute(
        f"""SELECT DISTINCT object FROM contrib WHERE user_id <> ? AND hour < ?::TIMESTAMP{act_sql} AND object <> ''
              AND department = (SELECT any_value(department) FROM contrib WHERE user_id = ?)""",
        [actor, finding["bucket"]] + act_params + [actor]).fetchall()}
    prior_days = con.execute(
        f"SELECT count(DISTINCT date_trunc('day', hour)) FROM contrib WHERE user_id = ? AND hour < ?::TIMESTAMP{act_sql}",
        [actor, finding["bucket"]] + act_params).fetchone()[0]
    # Novelty only means something against a real history: someone seen on three days has nothing to be new against.
    new_objects = [o for o in touched if o not in seen_before] if prior_days >= MIN_HISTORY_DAYS else []
    return {
        "actor_events_in_window": int(in_window),
        "off_hours_score": off_hours_score(profile, hours),
        "window_hours": sorted(set(hours)),
        "objects_touched": len(touched),
        "new_objects_for_actor": len(new_objects), "new_object_examples": sorted(new_objects)[:5],
        "objects_peers_never_touch": len([o for o in touched if o not in peer_objects]),
        "actor_active_days_before": int(prior_days),
    }
