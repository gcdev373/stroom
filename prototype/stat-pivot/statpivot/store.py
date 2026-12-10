"""Read-only access to the trawled world model (Parquet files produced by the trawler).

All analytical reads go through here: findings, series with baselines, source health, entity profiles and pivots.
DuckDB runs in-process over Parquet; each request uses its own cursor so concurrent requests are safe.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from statpivot.ontology import EntityMap
from statpivot.pivot import CompiledPivot, PivotSpec, canonical_dimension, compile_pivot

TABLES = ["events", "stats", "findings", "source_health", "peer_groups", "new_values", "incidents",
          "finding_incident", "new_systems", "contrib", "relationships",
          "entities"]
MAX_ROWS = 4000
TIER_SHOWN = {1: 10, 2: 10}      # incidents shown on an overview tile (both rows)
TILE_ITEMS = 10                  # ... and gaps or new systems on theirs
EVAL_DAYS = 14                   # data-source gaps older than this have no findings (see TrawlSettings.eval_days)


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float):
        return None if value != value else round(value, 3)  # NaN -> null
    return value


def rows_to_dicts(cursor) -> list[dict[str, Any]]:
    """Fetch a cursor into JSON-friendly dicts, capped at MAX_ROWS."""
    names = [column[0] for column in cursor.description]
    return [{name: _jsonable(value) for name, value in zip(names, row)} for row in cursor.fetchmany(MAX_ROWS)]


class Store:
    """Views over the Parquet outputs in ``data_dir``. Call :meth:`reload` after a re-trawl."""

    def __init__(self, data_dir: Path, entity_map: EntityMap):
        self.data_dir = data_dir
        self.entity_map = entity_map
        self._lock = threading.Lock()
        self._con: duckdb.DuckDBPyConnection | None = None
        # Findings closed by an analyst's decision (set by the service from the state store). A closure stops
        # holding when its finding exceeds the declared level, so a bigger event still shows.
        self.closed_provider: Callable[[], set[str]] = lambda: set()
        self.rules_provider: Callable[[], dict[str, int]] = lambda: {}
        self.notes_provider: Callable[[], dict[str, list[dict[str, Any]]]] = lambda: {}
        self.groups_provider: Callable[[], list[dict[str, Any]]] = lambda: []
        self.added_provider: Callable[[], set[str]] = lambda: set()
        self.reload()

    def reload(self) -> None:
        """(Re)create views over the current Parquet files, materialising the small tables."""
        missing = [name for name in TABLES if not (self.data_dir / f"{name}.parquet").is_file()]
        if missing:
            raise FileNotFoundError(f"Missing {missing} in {self.data_dir}; run `python -m statpivot build`")
        con = duckdb.connect()
        for name in TABLES:
            path = str(self.data_dir / f"{name}.parquet").replace("'", "''")
            con.execute(f"CREATE TABLE {name} AS SELECT * FROM read_parquet('{path}')")
        from statpivot.graph import prepare as prepare_graph

        prepare_graph(con)
        # Everything needed is now in memory: refuse any further file or network access from SQL.
        con.execute("SET enable_external_access = false")
        # A version that changes whenever the trawl output does, so caches keyed on it go stale after a re-trawl.
        marker = self.data_dir / "incidents.parquet"
        self.version = str(marker.stat().st_mtime_ns)
        with self._lock:
            old, self._con = self._con, con
        if old is not None:
            old.close()

    @contextmanager
    def cursor(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """A read-only cursor over the loaded tables, for analysis code that needs more than ``query``."""
        with self._lock:
            cursor = self._con.cursor()
        try:
            yield cursor
        finally:
            cursor.close()

    def query(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        """Run internally generated SQL on a fresh cursor."""
        with self._lock:
            cursor = self._con.cursor()
        try:
            return rows_to_dicts(cursor.execute(sql, params or []))
        finally:
            cursor.close()

    # ------------------------------------------------------------------ findings and series

    def data_bounds(self) -> dict[str, Any]:
        """First and last event times."""
        return self.query("SELECT min(event_time) AS start, max(event_time) AS end FROM events")[0]

    def list_findings(self, include_suppressed: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        """Ranked findings; suppressed ones only on request."""
        where = "" if include_suppressed else "WHERE status <> 'suppressed'"
        rows = self.query(f"SELECT * FROM findings {where} ORDER BY rank LIMIT ?", [limit])
        if include_suppressed:
            return rows
        closed = self.closed_ids()
        return [row for row in rows if row["finding_id"] not in closed or row["status"] == "rule_exceeded"]

    # ------------------------------------------------------------------ incidents

    def closed_ids(self) -> set[str]:
        """Findings an analyst has closed that are still closed: a finding that has since exceeded its declared
        level (``rule_exceeded``) is not."""
        closed = self.closed_provider()
        if not closed:
            return set()
        exceeded = {row["finding_id"] for row in self.query("SELECT finding_id FROM findings WHERE status = 'rule_exceeded'")}
        return closed - exceeded

    def effective_ids(self, doc: dict[str, Any]) -> list[str]:
        """What a decision on the incident covers: its core, plus any background groups the analyst added. Older
        incidents (built before the core was recorded) are covered whole."""
        core = doc.get("core_finding_ids")
        if core is None:
            return list(doc["finding_ids"])
        added = self.added_provider()
        later = [f for g in doc.get("background") or [] for f in g["finding_ids"] if f in added]
        return list(dict.fromkeys(core + later))

    def _incident(self, row: dict[str, Any]) -> dict[str, Any]:
        doc = json.loads(row["doc"])
        status = row["status"]
        closed_ids_now = self.closed_ids()
        doc = {**doc, "effective_finding_ids": self.effective_ids(doc)}
        if status != "suppressed" and doc["effective_finding_ids"] and set(doc["effective_finding_ids"]) <= closed_ids_now:
            status = "closed"                      # everything the incident is (its core and what was added) is closed
        group = doc.get("group")
        if group:
            # The title can be edited without re-trawling: show the group's current one.
            current = next((g for g in self.groups_provider() if g["group_id"] == group["group_id"]), None)
            if current is not None:
                title = current.get("title")
                doc = {**doc, "group": {**group, "title": title},
                       "headline": title or group.get("auto_headline") or doc["headline"]}
        closed_now = closed_ids_now & set(doc["effective_finding_ids"])
        return {**doc, "status": status, "rank": row["rank"], "closed_count": len(closed_now)}

    def list_incidents(self, category: str | None = None, include_suppressed: bool = False,
                       limit: int = 200) -> list[dict[str, Any]]:
        """Incidents ordered by concern (highest first), optionally for one category."""
        clauses, params = [], []
        if category:
            clauses.append("category = ?")
            params.append(category)
        if not include_suppressed:
            clauses.append("status <> 'suppressed'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.query(f"SELECT * FROM incidents {where} ORDER BY concern_score DESC, incident_id LIMIT ?",
                          params + [limit])
        incidents = [self._incident(row) for row in rows]
        return incidents if include_suppressed else [i for i in incidents if i["status"] == "open"]

    def closed_incidents(self) -> list[dict[str, Any]]:
        """Incidents closed by a decision, newest concern first."""
        rows = self.query("SELECT * FROM incidents ORDER BY concern_score DESC, incident_id")
        return [i for i in (self._incident(row) for row in rows) if i["status"] == "closed"]

    def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        """One incident by id."""
        rows = self.query("SELECT * FROM incidents WHERE incident_id = ?", [incident_id])
        return self._incident(rows[0]) if rows else None

    def incident_id_for_finding(self, finding_id: str) -> str | None:
        """The incident a finding belongs to (every finding belongs to exactly one)."""
        rows = self.query("SELECT incident_id FROM finding_incident WHERE finding_id = ?", [finding_id])
        return rows[0]["incident_id"] if rows else None

    def overview(self) -> dict[str, Any]:
        """Per-category summary for the landing page, plus the feeds that are currently unhealthy."""
        cards = []
        for key, meta in self.entity_map.categories.items():
            items = self.list_incidents(category=key, limit=500)
            tier = int(meta.get("tier", 1))
            shown = TIER_SHOWN.get(tier, TILE_ITEMS)
            cards.append({"category": key, "title": meta.get("title", key), "description": meta.get("description", ""),
                          "tier": tier, "open": len(items), "high": sum(1 for i in items if i["concern_level"] >= 4),
                          "degraded": sum(1 for i in items if i["source_degraded"]),
                          "top": [{k: i[k] for k in ("incident_id", "headline", "concern_level", "concern_score",
                                                      "source_degraded", "actor", "shape", "finding_count")}
                                  for i in items[:shown]]})
        cards.sort(key=lambda c: (c["tier"], -c["high"], -c["open"], c["category"]))
        gaps = self.health_periods(recent_only=True)
        return {"categories": cards, "source_health": self.health_summary(),
                "data_gaps": {"count": len(gaps), "feeds": len({p["feed"] for p in gaps}), "periods": gaps[:TILE_ITEMS]},
                "new_systems": [{"system": s["system"], "first_seen": s["first_seen"], "events": s["events"],
                                 "actions": [a["action"] for a in s["actions"]], "status": s["status"]}
                                for s in self.new_systems() if s["status"] == "new"]}

    def graph(self, centres: list[str], depth: int, cap: int, days: int | None, rels: list[str] | None,
              expand: list[str] | None = None) -> dict[str, Any]:
        """The thinned neighbourhood of some centres, with badges for open incidents and recorded new normals."""
        from statpivot import graph as g

        with self.cursor() as con:
            result = g.neighbourhood(con, centres, depth=depth, cap=cap, window_days=days, rels=rels, expand=expand)
        return self._badged(result)

    def estate(self) -> dict[str, Any]:
        """The coarse whole-estate graph."""
        from statpivot import graph as g

        with self.cursor() as con:
            return self._badged(g.estate(con))

    def _badged(self, result: dict[str, Any]) -> dict[str, Any]:
        from statpivot import graph as g

        open_by: dict[str, int] = {}
        for incident in self.list_incidents(limit=500):
            for nid in g.incident_centres(incident):
                open_by[nid] = open_by.get(nid, 0) + 1
        g.badges(result["nodes"], open_by, self.rules_provider(), {n: len(v) for n, v in self.notes_provider().items()})
        return result

    def entities(self, query: str, kind: str | None, limit: int = 20) -> list[dict[str, Any]]:
        """Entities whose name contains ``query``, busiest first."""
        clauses, params = ["lower(id) LIKE ?"], [f"%{query.lower()}%"]
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        return self.query(f"SELECT kind, id, events, degree, first_seen, last_seen FROM entities WHERE "
                          f"{' AND '.join(clauses)} ORDER BY events DESC, id LIMIT ?", params + [min(limit, 50)])

    def entity(self, kind: str, name: str) -> dict[str, Any] | None:
        """One entity with its relationships grouped by type (the strongest 25 of each) and its open incidents."""
        row = self.query("SELECT * FROM entities WHERE kind = ? AND id = ?", [kind, name])
        if not row:
            return None
        rels = self.query("""
            SELECT rel, CASE WHEN a_kind = ? AND a = ? THEN b_kind ELSE a_kind END other_kind,
                   CASE WHEN a_kind = ? AND a = ? THEN b ELSE a END other, events, active_days, first_seen,
                   last_seen, recent
            FROM relationships WHERE (a_kind = ? AND a = ?) OR (b_kind = ? AND b = ?)
            ORDER BY events DESC""", [kind, name] * 4)
        grouped: dict[str, dict[str, Any]] = {}
        for r in rels:
            slot = grouped.setdefault(f"{r['rel']}:{r['other_kind']}",
                                      {"rel": r["rel"], "other_kind": r["other_kind"], "total": 0, "items": []})
            slot["total"] += 1
            if len(slot["items"]) < 25:
                slot["items"].append({k: r[k] for k in ("other", "events", "active_days", "first_seen", "last_seen",
                                                        "recent")})
        from statpivot.graph import incident_centres

        node = f"{kind}:{name}"
        incidents = [{k: i[k] for k in ("incident_id", "headline", "concern_level", "category")}
                     for i in self.list_incidents(limit=500) if node in incident_centres(i)]
        return {**row[0], "relationships": list(grouped.values()), "incidents": incidents}

    def new_system(self, name: str) -> dict[str, Any] | None:
        """One new system with its profile."""
        return next((s for s in self.new_systems() if s["system"] == name), None)

    def health_periods(self, recent_only: bool = False) -> list[dict[str, Any]]:
        """Unhealthy feed periods, newest first, each with the incident page that investigates it (if there is one).

        ``recent_only`` keeps those inside the evaluation window, which are the ones the trawler raised findings for.
        """
        periods = self.health_summary()
        if recent_only:
            last = datetime.fromisoformat(self.data_bounds()["end"]).replace(hour=0, minute=0, second=0, microsecond=0)
            cutoff = last - timedelta(days=EVAL_DAYS - 1)
            periods = [p for p in periods if datetime.fromisoformat(p["end"]) > cutoff]
        about = {"latency": ("late",), "drop": ("silent", "low")}
        links: dict[tuple[str, str], str] = {}
        for incident in self.list_incidents(category="data_source", include_suppressed=True, limit=500):
            for period in incident.get("source_periods") or []:
                if period["status"] in about.get(incident["primary"]["kind"], ()) and period["feed"] == incident["primary"]["entity"]:
                    links.setdefault((period["feed"], period["start"]), incident["incident_id"])
        out = [{**p, "incident_id": links.get((p["feed"], p["start"]))} for p in periods]
        out.sort(key=lambda p: p["start"], reverse=True)
        return out

    def findings_blinded_by(self, period: dict[str, Any], limit: int = 8) -> dict[str, Any]:
        """Findings marked "cannot see" because of a feed gap: how many, and the strongest few. A finding about the feed
        itself is the gap, not something it blinds."""
        rows = self.query("""
            SELECT finding_id, entity_dim, entity, action, measure, kind, bucket FROM findings
            WHERE source_health = 'degraded' AND degraded_feeds LIKE ? AND entity_dim <> 'feed'
              AND bucket < ?::TIMESTAMP
              AND bucket + CASE WHEN grain = 'day' THEN INTERVAL 1 DAY ELSE INTERVAL 1 HOUR END > ?::TIMESTAMP
            ORDER BY score DESC""", [f"%{period['feed']}:%", period["end"], period["start"]])
        return {"count": len(rows), "items": rows[:limit]}

    def period_series(self, period: dict[str, Any]) -> dict[str, Any]:
        """The feed's hourly series around an unhealthy period, with its learned normal: events, or receipt delay if late."""
        measure = "receipt_delay_s" if period["status"] == "late" else "count"
        start, end = datetime.fromisoformat(period["start"]), datetime.fromisoformat(period["end"])
        points = self.series("feed", period["feed"], "*", measure, "hour", start - timedelta(hours=36),
                             end + timedelta(hours=12))
        return {"entity_dim": "feed", "entity": period["feed"], "action": "*", "measure": measure, "grain": "hour",
                "highlight": period["start"], "points": points}

    def new_systems(self) -> list[dict[str, Any]]:
        """Systems first seen recently, newest first, each with its profile."""
        return [{**json.loads(row["doc"]), "status": row["status"]}
                for row in self.query("SELECT * FROM new_systems ORDER BY first_seen DESC")]

    def get_finding(self, finding_id: str) -> dict[str, Any] | None:
        """One finding by id."""
        rows = self.query("SELECT * FROM findings WHERE finding_id = ?", [finding_id])
        return rows[0] if rows else None

    def series(self, entity_dim: str, entity: str, action: str, measure: str, grain: str,
               start: datetime, end: datetime) -> list[dict[str, Any]]:
        """A precomputed series with its learned baseline band and peer median."""
        return self.query("""
            SELECT bucket, value, expected, lower, upper, z, peer_median, peer_z, excluded
            FROM stats WHERE entity_dim = ? AND entity = ? AND action = ? AND measure = ? AND grain = ?
              AND bucket >= ? AND bucket < ? ORDER BY bucket""",
                          [entity_dim, entity, action, measure, grain, start, end])

    # What each detector finding measures per hour, and over which events: (SQL measure, WHERE over events, parameter).
    # These findings come from detector tables, not from the dense statistics, so there is no stored series; this is
    # the same quantity computed from the events. The "normal" drawn is the source's own previous hourly maximum,
    # which is exactly what the detector compares against.
    _DETECTOR_SERIES = {
        "port_scan": ("count(DISTINCT dest_port)", "action = 'Network' AND src_host = ?"),
        "host_sweep": ("count(DISTINCT dest_host)", "action = 'Network' AND src_host = ?"),
        "spray": ("count(DISTINCT user_id)", "action = 'Authenticate' AND NOT outcome_success AND src_ip = ?"),
        "compromise": ("count(*)", "action = 'Authenticate' AND user_id = ?"),
        "rare_command": ("count(*)", "action = 'Process' AND dest_host = ?"),
    }

    def detector_series(self, finding: dict[str, Any]) -> dict[str, Any] | None:
        """An hourly series for a detector finding (scan, sweep, spray, compromise, rare command), or None."""
        spec = self._DETECTOR_SERIES.get(finding["kind"])
        if not spec:
            return None
        measure_sql, where = spec
        bucket = datetime.fromisoformat(finding["bucket"]).replace(minute=0, second=0, microsecond=0)
        start, end = bucket - timedelta(hours=48), bucket + timedelta(hours=12)
        rows = self.query(f"""
            WITH hourly AS (SELECT date_trunc('hour', event_time) AS b, {measure_sql} AS v FROM events
                            WHERE {where} GROUP BY 1)
            SELECT h.range AS bucket, coalesce(a.v, 0) AS value,
                   (SELECT max(v) FROM hourly WHERE b < ?) AS prior_max
            FROM range(?::TIMESTAMP, ?::TIMESTAMP, INTERVAL 1 HOUR) h LEFT JOIN hourly a ON a.b = h.range
            ORDER BY 1""", [finding["entity"], start, start, end])
        prior = float(rows[0]["prior_max"] or 0) if rows else 0.0
        points = [{"bucket": r["bucket"], "value": r["value"], "expected": prior / 2 if prior else None,
                   "lower": 0.0 if prior else None, "upper": prior if prior else None, "z": None,
                   "peer_median": None, "peer_z": None, "excluded": False} for r in rows]
        return {"entity_dim": finding["entity_dim"], "entity": finding["entity"], "action": finding["action"],
                "measure": finding["measure"], "grain": "hour", "highlight": finding["bucket"], "points": points,
                "normal_is": "its own previous hourly maximum"}

    def series_for_finding(self, finding: dict[str, Any], days_before: int = 21,
                           days_after: int = 3) -> dict[str, Any]:
        """The finding's own series around it, for the ghosted-baseline chart."""
        detector = self.detector_series(finding)
        if detector:
            return detector
        bucket = datetime.fromisoformat(finding["bucket"])
        if finding["kind"] == "new_value":
            measure, action, grain = "count", finding["action"], "day"
        else:
            measure, action = finding["measure"], finding["action"]
            grain = "day" if finding["kind"] == "drift" else finding["grain"]
        before = timedelta(days=days_before if grain == "day" else 7)
        after = timedelta(days=days_after if grain == "day" else 2)
        points = self.series(finding["entity_dim"], finding["entity"], action, measure, grain,
                             bucket - before, bucket + after)
        return {"entity_dim": finding["entity_dim"], "entity": finding["entity"], "action": action,
                "measure": measure, "grain": grain, "highlight": finding["bucket"], "points": points}

    # ------------------------------------------------------------------ context

    def source_health(self, feeds: list[str] | None = None, start: datetime | None = None,
                      end: datetime | None = None) -> list[dict[str, Any]]:
        """Hourly feed health rows, optionally filtered by feed and time."""
        clauses, params = ["TRUE"], []
        if feeds:
            clauses.append(f"feed IN ({', '.join('?' for _ in feeds)})")
            params.extend(feeds)
        if start:
            clauses.append("bucket >= ?")
            params.append(start)
        if end:
            clauses.append("bucket < ?")
            params.append(end)
        return self.query(f"SELECT * FROM source_health WHERE {' AND '.join(clauses)} ORDER BY feed, bucket",
                          params)

    def health_summary(self) -> list[dict[str, Any]]:
        """Unhealthy feed periods merged into contiguous runs."""
        return self.query("""
            WITH bad AS (
              SELECT feed, status, bucket,
                     bucket - to_hours(row_number() OVER (PARTITION BY feed, status ORDER BY bucket)) AS grp
              FROM source_health WHERE status <> 'ok')
            SELECT feed, status, min(bucket) AS start, max(bucket) + INTERVAL 1 HOUR AS "end", count(*) AS hours
            FROM bad GROUP BY feed, status, grp ORDER BY start""")

    def _entity_column(self, entity_dim: str) -> str:
        """The events column for a finding's entity dimension (a scanning host is ``src_host``, an address ``src_ip``)."""
        return self.entity_map.dimensions[canonical_dimension(entity_dim)].column

    def entity_profile(self, entity_dim: str, entity: str) -> dict[str, Any]:
        """What the model knows about an entity: volumes, actions, peer group, first and last seen."""
        column = self._entity_column(entity_dim)
        summary = self.query(f"""
            SELECT count(*) AS events, min(event_time) AS first_seen, max(event_time) AS last_seen,
                   count(DISTINCT action) AS actions, count(DISTINCT feed) AS feeds
            FROM events WHERE {column} = ?""", [entity])[0]
        actions = self.query(f"""
            SELECT action, count(*) AS events FROM events WHERE {column} = ?
            GROUP BY 1 ORDER BY 2 DESC LIMIT 10""", [entity])
        peer = self.query("SELECT peer_group FROM peer_groups WHERE entity_dim = ? AND entity = ?",
                          [entity_dim, entity])
        return {"entity_dim": entity_dim, "entity": entity, **summary, "top_actions": actions,
                "peer_group": peer[0]["peer_group"] if peer else None}

    def sample_events(self, filters: dict[str, str], start: datetime, end: datetime,
                      limit: int = 20) -> list[dict[str, Any]]:
        """A handful of raw events, using entity-map columns only."""
        clauses, params = ["event_time >= ?", "event_time < ?"], [start, end]
        for dim, value in filters.items():
            clauses.append(f"{self._entity_column(dim)} = ?")
            params.append(value)
        return self.query(f"""
            SELECT event_time, receipt_time, feed, system_name, device_host, user_id, user_department, action,
                   type_id, object_name, description
            FROM events WHERE {' AND '.join(clauses)} ORDER BY event_time LIMIT ?""", params + [min(limit, 50)])

    # ------------------------------------------------------------------ pivots

    def run_pivot(self, spec: PivotSpec, finding: dict[str, Any] | None) -> dict[str, Any]:
        """Compile and run a pivot, attaching the learned baseline when the spec asks to compare."""
        finding_time = datetime.fromisoformat(finding["bucket"]) if finding else None
        compiled: CompiledPivot = compile_pivot(spec, self.entity_map, finding_time)
        started = time.monotonic()
        rows = self.query(compiled.sql, compiled.params)
        overlay = None
        if compiled.stats_series:
            target = compiled.stats_series
            overlay = self.series(target["entity_dim"], target["entity"], target["action"], target["measure"],
                                  target["grain"], compiled.window.start, compiled.window.end)
        return {
            "spec": spec.to_dict(),
            "description": compiled.description,
            "window": {"start": compiled.window.start.isoformat(), "end": compiled.window.end.isoformat()},
            "columns": compiled.columns_hint,
            "rows": rows,
            "overlay": overlay,
            "overlay_kind": compiled.overlay,
            "row_count": len(rows),
            "truncated": len(rows) >= MAX_ROWS,
            "ms": round((time.monotonic() - started) * 1000, 1),
        }
