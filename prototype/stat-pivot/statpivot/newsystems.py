"""New systems: applications that first appear after the learning period, profiled for review.

A system that has only just started sending events has no history, so statistics about it are meaningless: its first
day is a "spike", its first event types are "new", and it distorts the baselines of the feed and hosts it shares. It is
information to review, not a problem. So until an analyst declares it live:

* its events are kept out of the statistics (so it raises no findings and does not disturb its feed's baseline);
* it is **profiled** here from the unfiltered events: what it sends, how much, from whom, on which feed.

Declaring it live (a ``system_live`` rule) starts its statistics at a chosen date, so the ramp-up is not mistaken for
an anomaly, and from then on it is monitored like any other system, including for event types that go missing.

Security sources (the ones that form attack chains) are listed but never held back: their few events are the evidence.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import duckdb

from statpivot.chain import SECURITY_SYSTEMS
from statpivot.ontology import EntityMap

BASELINE_DAYS = 21          # three weeks of history are needed before hour-of-week baselines mean anything
SUGGEST_LIVE_AFTER_DAYS = 7  # the suggested go-live date: after a week of ramp-up
SAMPLE_EVENTS = 6
FAR_FUTURE = datetime(9999, 12, 31)


def _notes(system: str, actions: list, users: int, top: tuple | None, total: int, devices: list,
           history_days: int) -> list[str]:
    """Plain observations that help an analyst judge whether the system is ready."""
    notes: list[str] = []
    top_share = (top[1] / total) if top and total else 0.0
    if len(actions) == 1:
        notes.append(f"Only one kind of action so far ({actions[0][0]}): probably still being set up")
    if users <= 3:
        notes.append(f"Only {users} distinct user{'s' if users != 1 else ''}")
    elif top_share >= 0.5:
        notes.append(f"{top_share:.0%} of the events are from one user ({top[0]})")
    if len(devices) == 1:
        notes.append(f"All events come from one device ({devices[0]})")
    if history_days < BASELINE_DAYS:
        notes.append(f"{history_days} days of history: not enough for a baseline yet "
                     f"(about {BASELINE_DAYS} are needed), so nothing is flagged for it")
    if system in SECURITY_SYSTEMS:
        notes.append("A security source: its findings are still raised, because they are evidence in attack chains")
    return notes


def _profile(con: duckdb.DuckDBPyConnection, entity_map: EntityMap, system: str, first_seen: datetime,
             last_seen: datetime, data_end: datetime, live_from: datetime | None) -> dict[str, Any]:
    """Everything an analyst needs to judge a new system, from the unfiltered events."""
    dims = entity_map.dimensions
    sys_col, user_col = dims["system"].column, dims["user"].column
    dev_col, feed_col = dims["device"].column, dims["feed"].column

    def rows(sql: str) -> list[tuple]:
        return con.execute(sql.replace("{W}", f"{sys_col} = ?"), [system]).fetchall()

    total, users = rows(f"SELECT count(*), count(DISTINCT {user_col}) FROM events_all WHERE {{W}}")[0]
    actions = rows(f"SELECT action, count(*), min(event_time), count(DISTINCT {user_col}) FROM events_all "
                   "WHERE {W} GROUP BY action ORDER BY count(*) DESC")
    types = rows("SELECT type_id, any_value(action), count(*), min(event_time) FROM events_all WHERE {W} "
                 "GROUP BY type_id ORDER BY count(*) DESC")
    objects = rows("SELECT object_type, count(*), count(DISTINCT object_name) FROM events_all WHERE {W} "
                   "AND object_type IS NOT NULL GROUP BY object_type ORDER BY count(*) DESC")
    devices = [d for (d,) in rows(f"SELECT {dev_col} FROM events_all WHERE {{W}} GROUP BY 1 ORDER BY count(*) DESC")]
    feeds = [f for (f,) in rows(f"SELECT {feed_col} FROM events_all WHERE {{W}} GROUP BY 1 ORDER BY count(*) DESC")]
    daily = rows(f"SELECT date_trunc('day', event_time), count(*), count(DISTINCT {user_col}) FROM events_all "
                 "WHERE {W} GROUP BY 1 ORDER BY 1")
    top = rows(f"SELECT {user_col}, count(*) FROM events_all WHERE {{W}} AND {user_col} IS NOT NULL "
               "GROUP BY 1 ORDER BY 2 DESC LIMIT 1")
    sample = rows(f"SELECT event_time, {user_col}, action, type_id, object_type, object_name, {dev_col} "
                  f"FROM events_all WHERE {{W}} ORDER BY event_time DESC LIMIT {SAMPLE_EVENTS}")
    history_days = max((data_end + timedelta(days=1) - first_seen).days, 0)
    suggested = min(first_seen.replace(hour=0, minute=0, second=0, microsecond=0)
                    + timedelta(days=SUGGEST_LIVE_AFTER_DAYS), data_end + timedelta(days=1))
    return {
        "system": system, "first_seen": str(first_seen), "last_seen": str(last_seen), "events": int(total),
        "users": int(users), "history_days": history_days, "baseline_ready": history_days >= BASELINE_DAYS,
        "per_day": round(total / max(history_days, 1), 1), "feeds": feeds, "devices": devices[:6],
        "device_count": len(devices),
        "actions": [{"action": a, "events": int(n), "share": round(n / total, 3), "first_seen": str(first),
                     "users": int(u)} for a, n, first, u in actions],
        "type_ids": [{"type_id": t, "action": a, "events": int(n), "first_seen": str(first)}
                     for t, a, n, first in types],
        "object_types": [{"object_type": o, "events": int(n), "distinct_objects": int(d)} for o, n, d in objects],
        "daily": [{"day": str(day), "events": int(n), "users": int(u)} for day, n, u in daily],
        "top_user": {"user": top[0][0], "share": round(top[0][1] / total, 3)} if top else None,
        "sample": [{"time": str(t), "user": u, "action": a, "type_id": ty, "object_type": ot, "object_name": on,
                    "device": d} for t, u, a, ty, ot, on, d in sample],
        "notes": _notes(system, actions, users, top[0] if top else None, total, devices, history_days),
        "suggested_live_from": suggested.isoformat(),
        "live_from": live_from.isoformat() if live_from else None,
        "held_back": system not in SECURITY_SYSTEMS and live_from is None,
    }


def build_new_systems(con: duckdb.DuckDBPyConnection, entity_map: EntityMap, data_start: datetime,
                      data_end: datetime, learning_days: int, window_days: int,
                      live: dict[str, datetime]) -> dict[str, datetime]:
    """Create the ``new_systems`` table and return the gate: system -> the time its statistics start.

    ``live`` holds the systems an analyst has declared live and the time they go live. The gate holds back every
    other new system entirely (a far-future start), and starts a live system at its declared time.
    """
    sys_col = entity_map.dimensions["system"].column
    window_start = data_end + timedelta(days=1) - timedelta(days=window_days)
    found = con.execute(
        f"SELECT {sys_col}, min(event_time), max(event_time) FROM events_all WHERE {sys_col} IS NOT NULL "
        "GROUP BY 1 HAVING min(event_time) >= ? AND min(event_time) >= ? ORDER BY min(event_time)",
        [data_start + timedelta(days=learning_days), window_start]).fetchall()
    con.execute("CREATE OR REPLACE TABLE new_systems (system VARCHAR, first_seen TIMESTAMP, events BIGINT, "
                "status VARCHAR, live_from TIMESTAMP, doc VARCHAR)")
    gate: dict[str, datetime] = {}
    for system, first_seen, last_seen in found:
        live_from = live.get(system)
        profile = _profile(con, entity_map, system, first_seen, last_seen, data_end, live_from)
        con.execute("INSERT INTO new_systems VALUES (?, ?, ?, ?, ?, ?)",
                    [system, first_seen, profile["events"], "live" if live_from else "new", live_from,
                     json.dumps(profile)])
        if profile["held_back"]:
            gate[system] = FAR_FUTURE
    gate.update(live)
    return gate
