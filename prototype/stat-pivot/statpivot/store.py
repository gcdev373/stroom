"""Read-only access to the trawled world model (Parquet files produced by the trawler).

All analytical reads go through here: findings, series with baselines, source health, entity profiles and pivots.
DuckDB runs in-process over Parquet; each request uses its own cursor so concurrent requests are safe.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from statpivot.ontology import EntityMap
from statpivot.pivot import CompiledPivot, PivotSpec, canonical_dimension, compile_pivot

TABLES = ["events", "stats", "findings", "source_health", "peer_groups", "new_values", "incidents",
          "finding_incident", "new_systems"]
MAX_ROWS = 4000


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
        # Everything needed is now in memory: refuse any further file or network access from SQL.
        con.execute("SET enable_external_access = false")
        # A version that changes whenever the trawl output does, so caches keyed on it go stale after a re-trawl.
        marker = self.data_dir / "incidents.parquet"
        self.version = str(marker.stat().st_mtime_ns)
        with self._lock:
            old, self._con = self._con, con
        if old is not None:
            old.close()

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
        return self.query(f"SELECT * FROM findings {where} ORDER BY rank LIMIT ?", [limit])

    # ------------------------------------------------------------------ incidents

    @staticmethod
    def _incident(row: dict[str, Any]) -> dict[str, Any]:
        doc = json.loads(row["doc"])
        return {**doc, "status": row["status"], "rank": row["rank"]}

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
        return [self._incident(row) for row in rows]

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
            cards.append({"category": key, "title": meta.get("title", key), "description": meta.get("description", ""),
                          "open": len(items), "high": sum(1 for i in items if i["concern_level"] >= 4),
                          "degraded": sum(1 for i in items if i["source_degraded"]),
                          "top": [{k: i[k] for k in ("incident_id", "headline", "concern_level", "concern_score",
                                                      "source_degraded", "actor", "shape", "finding_count")}
                                  for i in items[:3]]})
        cards.sort(key=lambda c: (-c["high"], -c["open"], c["category"]))
        return {"categories": cards, "source_health": self.health_summary(),
                "new_systems": [{"system": s["system"], "first_seen": s["first_seen"], "events": s["events"],
                                 "actions": [a["action"] for a in s["actions"]], "status": s["status"]}
                                for s in self.new_systems() if s["status"] == "new"]}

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

    def series_for_finding(self, finding: dict[str, Any], days_before: int = 21,
                           days_after: int = 3) -> dict[str, Any]:
        """The finding's own series around it, for the ghosted-baseline chart."""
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
