"""The trawler: dense statistics, baselines, peer bands, scoring, source health and ranked findings.

Everything is DuckDB SQL generated from the entity map, so adding a dimension to the curation file adds its
statistics without code changes. Statistics are *dense* (zero-filled) so that absence is measurable.

Pipeline::

    events.parquet
      -> obs          sparse observed statistics per (granularity, entity dim, entity, action, measure, bucket)
      -> dense        zero-filled over every bucket for every series that exists
      -> scored       + own-history baseline (expected, band, z) and, for daily series, a peer band
      -> health       per-feed hourly source health (silent / low / late / ok)
      -> findings     spikes, drops, drifts and never-seen values, de-duplicated, qualified by source health,
                      ranked; known-behaviour rules from triage feedback are applied last
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from statpivot.contrib import build_contributions
from statpivot.healthdetect import build_event_health
from statpivot.newnormal import rule_applies
from statpivot.relations import build_relationships
from statpivot.newsystems import build_new_systems as profile_new_systems
from statpivot.incidents import build_incidents, incident_json
from statpivot.netdetect import NetSettings, build_all as build_net_detectors
from statpivot.ontology import EntityMap

GRANULARITIES = ("hour", "day")
HOURLY_MAX_CARDINALITY = 50   # entity dims with more members than this get daily statistics only
DELAY_MEASURE = "receipt_delay_s"
DIM_WEIGHT = {"feed": 1.0, "system": 1.0, "user": 0.9, "device": 0.6, "host": 1.0, "address": 1.0}
DOWN_DIMS = ("feed", "system", "device")   # a drop is only interesting for these; users simply have quiet days


@dataclass
class TrawlSettings:
    """Tunable thresholds. Defaults are deliberately simple; the evaluation reports how noisy they are."""

    eval_days: int = 14              # findings are only raised for the most recent N days
    z_threshold: float = 4.0
    peer_z_threshold: float = 3.0
    min_delta: float = 5.0
    min_delay_delta_s: float = 300.0
    hist_hour: int = 4               # same hour-of-week, previous N weeks
    hist_day: int = 15               # same day type (weekday/weekend), previous N such days
    drift_reference: tuple[int, int] = (35, 14)  # reference window: days t-35 .. t-14
    drift_recent_days: int = 7
    drift_z_threshold: float = 3.0
    drift_min_recent: float = 3.0
    new_value_learning_days: int = 14
    new_system_window_days: int = 28  # a system first seen within this many days of the end of the data is "new"
    night_end_hour: int = 6          # hours 00:00-05:59 are "night" for the off-hours statistic
    night_min_events: int = 5        # an actor needs at least this many events at night in a day to be flagged
    night_multiple: float = 3.0      # ... and at least this multiple of their own previous nightly maximum
    night_min_history: int = 20
    spike_max_ratio: float = 1.5     # a spike must also exceed the recent maximum by this factor ...
    user_spike_max_ratio: float = 2.5  # ... and by more for users, whose activity is naturally bursty
    max_lookback_days: int = 28
    drift_peer_ratio: float = 2.0
    user_peer_p90_ratio: float = 3.0  # a user's spike must also be well above what busy peers do that day


@dataclass
class Exclusion:
    """A baseline exclusion from triage feedback: values in this window are ignored when learning 'normal'."""

    entity_dim: str
    entity: str
    start: datetime
    end: datetime
    action: str | None = None
    measure: str | None = None


@dataclass
class TrawlResult:
    """Paths written and the run report."""

    outputs: dict[str, str] = field(default_factory=dict)
    report: dict[str, Any] = field(default_factory=dict)


def _q(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _ident(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise ValueError(f"Unsafe identifier: {name}")
    return name


class Trawler:
    """Computes statistics, baselines and findings over ``events.parquet`` for one entity map."""

    def __init__(self, entity_map: EntityMap, settings: TrawlSettings | None = None,
                 exclusions: list[Exclusion] | None = None, system_live: dict[str, datetime] | None = None):
        self.entity_map = entity_map
        self.settings = settings or TrawlSettings()
        self.exclusions = exclusions or []
        self.system_live = system_live or {}          # systems declared live -> when their statistics start
        self.con = duckdb.connect()
        self.timings: dict[str, float] = {}

    def _timed(self, name: str, sql: str) -> None:
        started = time.monotonic()
        self.con.execute(sql)
        self.timings[name] = round(time.monotonic() - started, 3)

    def _col(self, dim: str) -> str:
        return _ident(self.entity_map.dimensions[dim].column)

    # ------------------------------------------------------------------ statistics

    def load_events(self, events_path: Path) -> None:
        """Expose the events and fix the evaluation window from the data."""
        self.con.execute(f"CREATE OR REPLACE VIEW events_all AS SELECT * FROM read_parquet({_q(str(events_path))})")
        lo, hi = self.con.execute("SELECT min(event_time), max(event_time) FROM events_all").fetchone()
        self.data_start = lo.replace(hour=0, minute=0, second=0, microsecond=0)
        self.data_end_day = hi.replace(hour=0, minute=0, second=0, microsecond=0)
        self.con.execute(f"SET VARIABLE data_end = TIMESTAMP {_q(str(self.data_end_day))}")
        self.build_new_systems()

    def build_new_systems(self) -> None:
        """Profile the systems that first appeared recently, then hide the ones not yet live from the statistics.

        ``events`` is what every statistic reads. It is ``events_all`` without the events of a system that is still new
        (and without a live system's events from before it went live), so a system finding its feet neither raises
        findings nor disturbs the baselines of its feed and hosts.
        """
        s = self.settings
        gate = profile_new_systems(self.con, self.entity_map, self.data_start, self.data_end_day,
                                   s.new_value_learning_days, s.new_system_window_days, self.system_live)
        self.gate = gate
        self.con.execute("CREATE OR REPLACE TABLE system_gate (system VARCHAR, live_from TIMESTAMP)")
        if gate:
            self.con.executemany("INSERT INTO system_gate VALUES (?, ?)", list(gate.items()))
        self.con.execute(f"""
            CREATE OR REPLACE VIEW events AS
            SELECT e.* FROM events_all e LEFT JOIN system_gate g ON g.system = e.{self._col('system')}
            WHERE g.system IS NULL OR e.event_time >= g.live_from""")

    def _hourly_dims(self) -> list[str]:
        hourly = []
        for dim in self.entity_map.stat_entities:
            col = self._col(dim)
            cardinality = self.con.execute(f"SELECT count(DISTINCT {col}) FROM events").fetchone()[0]
            if cardinality <= HOURLY_MAX_CARDINALITY:
                hourly.append(dim)
        return hourly

    def build_observed(self) -> None:
        """Sparse observed statistics for every (granularity, entity dim, action incl. '*') combination."""
        hourly_dims = self._hourly_dims()
        selects = []
        for grain in GRANULARITIES:
            for dim in self.entity_map.stat_entities:
                if grain == "hour" and dim not in hourly_dims:
                    continue
                col = self._col(dim)
                for by_action in (True, False):
                    action_expr = "action" if by_action else "'*'"
                    measures = ["count(*) AS m_count"]
                    for distinct in self.entity_map.distinct_of:
                        if distinct != dim:
                            measures.append(f"count(DISTINCT {self._col(distinct)}) AS m_distinct_{distinct}")
                    if dim == "feed":
                        measures.append(
                            "median(epoch(receipt_time) - epoch(event_time)) AS m_receipt_delay_s")
                    selects.append(f"""
                        SELECT '{grain}' AS grain, '{dim}' AS entity_dim, {col} AS entity,
                               {action_expr} AS action, date_trunc('{grain}', event_time) AS bucket,
                               {', '.join(measures)}
                        FROM events WHERE {col} IS NOT NULL GROUP BY ALL""")
        union = " UNION ALL BY NAME ".join(f"({select})" for select in selects)
        self._timed("observed_wide", f"CREATE OR REPLACE TABLE obs_wide AS {union}")
        self._timed("observed", """
            CREATE OR REPLACE TABLE obs AS
            SELECT grain, entity_dim, entity, action, bucket,
                   replace(measure, 'm_', '') AS measure, value::DOUBLE AS value
            FROM obs_wide UNPIVOT (value FOR measure IN (COLUMNS('^m_')))""")

    def build_dense(self) -> None:
        """Zero-fill every series over every bucket in the data range, so silence is a measurable zero."""
        self._timed("dense", f"""
            CREATE OR REPLACE TABLE buckets AS
              SELECT 'hour' AS grain, range AS bucket
              FROM range(TIMESTAMP {_q(str(self.data_start))}, getvariable('data_end') + INTERVAL 1 DAY,
                         INTERVAL 1 HOUR)
              UNION ALL
              SELECT 'day', range FROM range(TIMESTAMP {_q(str(self.data_start))},
                                             getvariable('data_end') + INTERVAL 1 DAY, INTERVAL 1 DAY);
            CREATE OR REPLACE TABLE series AS
              SELECT DISTINCT grain, entity_dim, entity, action, measure FROM obs;
            CREATE OR REPLACE TABLE dense AS
              SELECT s.grain, s.entity_dim, s.entity, s.action, s.measure, b.bucket,
                     CASE WHEN s.measure = '{DELAY_MEASURE}' THEN o.value ELSE coalesce(o.value, 0) END AS value
              FROM series s JOIN buckets b USING (grain)
              LEFT JOIN obs o USING (grain, entity_dim, entity, action, measure, bucket);""")
        self.con.execute(f"""
            CREATE OR REPLACE TABLE dense AS
            SELECT d.*, {self._excluded_expr('d')} AS excluded FROM dense d""")

    def _excluded_expr(self, alias: str) -> str:
        if not self.exclusions:
            return "FALSE"
        clauses = []
        for exclusion in self.exclusions:
            parts = [f"{alias}.entity_dim = {_q(exclusion.entity_dim)}", f"{alias}.entity = {_q(exclusion.entity)}",
                     f"{alias}.bucket >= TIMESTAMP {_q(str(exclusion.start))}",
                     f"{alias}.bucket < TIMESTAMP {_q(str(exclusion.end))}"]
            if exclusion.action:
                parts.append(f"{alias}.action = {_q(exclusion.action)}")
            if exclusion.measure:
                parts.append(f"{alias}.measure = {_q(exclusion.measure)}")
            clauses.append("(" + " AND ".join(parts) + ")")
        return "(" + " OR ".join(clauses) + ")"

    # ------------------------------------------------------------------ baselines

    def build_baselines(self) -> None:
        """Own-history baseline per point: median/MAD of comparable earlier buckets, ignoring excluded points.

        Hourly series compare with the same hour-of-week over the previous ``hist_hour`` weeks; daily series
        with the previous ``hist_day`` days of the same type (weekday or weekend). Sigma has a Poisson-style
        floor so sparse counts do not produce absurd z-scores.
        """
        s = self.settings
        self._timed("baselines", f"""
            CREATE OR REPLACE TABLE scored AS
            WITH keyed AS (
              SELECT *, CASE WHEN excluded THEN NULL ELSE value END AS learn_value,
                     CASE WHEN grain = 'hour' THEN isodow(bucket) * 100 + hour(bucket)
                          ELSE CASE WHEN isodow(bucket) >= 6 THEN 1 ELSE 0 END END AS season
              FROM dense),
            hist AS (
              SELECT *,
                CASE WHEN grain = 'hour'
                  THEN median(learn_value) OVER w_hour ELSE median(learn_value) OVER w_day END AS expected,
                CASE WHEN grain = 'hour'
                  THEN mad(learn_value) OVER w_hour ELSE mad(learn_value) OVER w_day END AS mad,
                CASE WHEN grain = 'hour'
                  THEN count(learn_value) OVER w_hour ELSE count(learn_value) OVER w_day END AS n_hist,
                CASE WHEN grain = 'hour'
                  THEN quantile_cont(learn_value, 0.9) OVER w_hour
                  ELSE quantile_cont(learn_value, 0.9) OVER w_day END AS p90,
                CASE WHEN grain = 'hour'
                  THEN max(learn_value) OVER w_any_hour ELSE max(learn_value) OVER w_any_day END AS hist_max
              FROM keyed
              WINDOW w_hour AS (PARTITION BY grain, entity_dim, entity, action, measure, season ORDER BY bucket
                                ROWS BETWEEN {s.hist_hour} PRECEDING AND 1 PRECEDING),
                     w_day AS (PARTITION BY grain, entity_dim, entity, action, measure, season ORDER BY bucket
                               ROWS BETWEEN {s.hist_day} PRECEDING AND 1 PRECEDING),
                     w_any_hour AS (PARTITION BY grain, entity_dim, entity, action, measure ORDER BY bucket
                                    ROWS BETWEEN {s.max_lookback_days * 24} PRECEDING AND 1 PRECEDING),
                     w_any_day AS (PARTITION BY grain, entity_dim, entity, action, measure ORDER BY bucket
                                   ROWS BETWEEN {s.max_lookback_days} PRECEDING AND 1 PRECEDING))
            SELECT grain, entity_dim, entity, action, measure, bucket, value, excluded, expected, n_hist, hist_max,
                   CASE WHEN measure = '{DELAY_MEASURE}'
                        THEN greatest(1.4826 * mad, 0.25 * expected, 10)
                        ELSE greatest(1.4826 * mad, (p90 - expected) / 1.2816, sqrt(greatest(expected, 1)), 1)
                        END AS sigma
            FROM hist""")
        self.con.execute("""
            CREATE OR REPLACE TABLE scored AS
            SELECT *, (value - expected) / sigma AS z,
                   greatest(expected - 3 * sigma, 0) AS lower, expected + 3 * sigma AS upper
            FROM scored""")

    def build_peers(self) -> None:
        """Peer band for daily series: the same action/measure for entities sharing the dim's peer attribute."""
        rows = []
        for dim in self.entity_map.stat_entities:
            peer_dim = self.entity_map.dimensions[dim].peer_attribute
            if not peer_dim:
                continue
            col, peer_col = self._col(dim), self._col(peer_dim)
            rows.append(f"""SELECT '{dim}' AS entity_dim, {col} AS entity, mode({peer_col}) AS peer_group
                            FROM events WHERE {col} IS NOT NULL GROUP BY ALL""")
        if rows:
            self.con.execute("CREATE OR REPLACE TABLE peer_groups AS " + " UNION ALL ".join(rows))
        else:
            self.con.execute("CREATE OR REPLACE TABLE peer_groups "
                             "(entity_dim VARCHAR, entity VARCHAR, peer_group VARCHAR)")
        self._timed("peers", """
            CREATE OR REPLACE TABLE peer_bands AS
            SELECT s.entity_dim, s.action, s.measure, s.bucket, p.peer_group,
                   median(s.value) AS peer_median, mad(s.value) AS peer_mad,
                   quantile_cont(s.value, 0.9) AS peer_p90, count(*) AS peer_n
            FROM scored s JOIN peer_groups p USING (entity_dim, entity)
            WHERE s.grain = 'day'
            GROUP BY ALL HAVING count(*) >= 5;
            CREATE OR REPLACE TABLE scored AS
            SELECT s.*, p.peer_group, b.peer_median, b.peer_p90, b.peer_n,
                   CASE WHEN b.peer_n IS NULL THEN NULL
                        ELSE (s.value - b.peer_median) / greatest(1.4826 * b.peer_mad,
                                                                  sqrt(greatest(b.peer_median, 1)), 1) END AS peer_z
            FROM scored s
            LEFT JOIN peer_groups p USING (entity_dim, entity)
            LEFT JOIN peer_bands b ON s.grain = 'day' AND b.entity_dim = s.entity_dim AND b.action = s.action
                 AND b.measure = s.measure AND b.bucket = s.bucket AND b.peer_group = p.peer_group""")

    def build_drift(self) -> None:
        """Slow drift: mean of the last ``drift_recent_days`` days against a reference window ending two weeks earlier."""
        s = self.settings
        ref_far, ref_near = s.drift_reference
        part = "PARTITION BY entity_dim, entity, action, measure ORDER BY bucket"
        ref = f"ROWS BETWEEN {ref_far} PRECEDING AND {ref_near} PRECEDING"
        self._timed("drift", f"""
            CREATE OR REPLACE TABLE drift AS
            WITH w AS (
              SELECT entity_dim, entity, action, measure, bucket, value,
                     avg(value) OVER ({part} ROWS BETWEEN {s.drift_recent_days - 1} PRECEDING AND CURRENT ROW)
                       AS recent,
                     avg(value) OVER ({part} {ref}) AS ref_mean,
                     stddev_pop(value) OVER ({part} {ref}) AS ref_sd,
                     count(value) OVER ({part} {ref}) AS ref_n,
                     median(value) OVER ({part} ROWS BETWEEN {s.drift_recent_days - 1} PRECEDING AND CURRENT ROW)
                       AS recent_median,
                     avg(peer_p90) OVER ({part} ROWS BETWEEN {s.drift_recent_days - 1} PRECEDING AND CURRENT ROW)
                       AS peer_p90_recent
              FROM scored WHERE grain = 'day' AND measure <> '{DELAY_MEASURE}')
            SELECT *, (recent - ref_mean) / greatest(ref_sd / sqrt({s.drift_recent_days}), 0.5) AS drift_z
            FROM w WHERE ref_n >= 14""")

    def build_new_values(self) -> None:
        """Values never seen before for a system - new event types and new objects - after a learning period."""
        s = self.settings
        system_col = self._col("system")
        targets = [("event_type", self._col("event_type")), ("object", self._col("object"))]
        selects = [f"""
            SELECT '{name}' AS value_dim, {system_col} AS entity, {col} AS new_value,
                   min(event_time) AS first_seen, count(*) AS events,
                   count(DISTINCT {self._col('user')}) AS users, any_value(action) AS action
            FROM events_all WHERE {col} IS NOT NULL GROUP BY ALL""" for name, col in targets]
        self._timed("new_values", f"""
            CREATE OR REPLACE TABLE new_values AS
            SELECT * FROM ({' UNION ALL '.join(selects)})
            WHERE first_seen >= TIMESTAMP {_q(str(self.data_start))} + INTERVAL {s.new_value_learning_days} DAY
              -- a value a system was already sending before it went live (or while held back) is not "new"
              AND NOT EXISTS (SELECT 1 FROM system_gate g WHERE g.system = entity AND first_seen < g.live_from)""")

    def build_source_health(self) -> None:
        """Hourly health per feed: silent, low, late or ok - whether we *cannot see*, not whether nothing happened."""
        s = self.settings
        self._timed("source_health", f"""
            CREATE OR REPLACE TABLE source_health AS
            WITH c AS (SELECT entity AS feed, bucket, value, expected, z FROM scored
                       WHERE grain = 'hour' AND entity_dim = 'feed' AND action = '*' AND measure = 'count'),
                 d AS (SELECT entity AS feed, bucket, value AS delay_s, expected AS expected_delay_s,
                              z AS delay_z
                       FROM scored WHERE grain = 'hour' AND entity_dim = 'feed' AND action = '*'
                       AND measure = '{DELAY_MEASURE}')
            SELECT c.feed, c.bucket, c.value AS events, c.expected AS expected_events, d.delay_s,
                   d.expected_delay_s,
                   CASE WHEN c.value = 0 AND c.expected >= 10 THEN 'silent'
                        WHEN c.z <= -{s.z_threshold} THEN 'low'
                        WHEN d.delay_z >= {s.z_threshold}
                             AND d.delay_s - d.expected_delay_s >= {s.min_delay_delta_s} THEN 'late'
                        ELSE 'ok' END AS status
            FROM c LEFT JOIN d USING (feed, bucket)""")
        selects = [f"SELECT DISTINCT '{dim}' AS entity_dim, {self._col(dim)} AS entity, feed FROM events "
                   f"WHERE {self._col(dim)} IS NOT NULL" for dim in self.entity_map.stat_entities]
        self.con.execute("CREATE OR REPLACE TABLE entity_feeds AS " + " UNION ALL ".join(selects))

    # ------------------------------------------------------------------ findings

    def build_off_hours(self) -> None:
        """Actors doing bulk activity at hours they have (almost) never been active: the middle-of-the-night case.

        A day qualifies when the actor has at least ``night_min_events`` events between midnight and
        ``night_end_hour`` and that is several times the most they have ever done at night in a day. A share-of-history
        test does not work here: ordinary people have a few percent of their activity at odd hours, so volume against
        their own previous maximum is what separates a bulk night-time run from background.
        """
        s = self.settings
        self._timed("off_hours", f"""
            CREATE OR REPLACE TABLE off_hours AS
            WITH nightly AS (
              SELECT user_id, action, date_trunc('day', hour) AS day, sum(events) AS n FROM contrib
              WHERE hour(hour) < {s.night_end_hour} GROUP BY ALL),
            with_prior AS (
              SELECT *, coalesce(max(n) OVER (PARTITION BY user_id, action ORDER BY day
                                              ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS prior_max
              FROM nightly),
            history AS (
              SELECT user_id, action, sum(events) AS total, min(hour) AS first_hour FROM contrib GROUP BY ALL)
            SELECT w.user_id, w.action, w.day, w.n, w.prior_max
            FROM with_prior w JOIN history h USING (user_id, action)
            WHERE w.day >= getvariable('data_end') - INTERVAL {s.eval_days - 1} DAY
              AND w.n >= {s.night_min_events} AND w.n >= {s.night_multiple} * greatest(w.prior_max, 1)
              AND h.total >= {s.night_min_history}""")

    def build_candidates(self) -> None:
        """Raw outlier candidates of four kinds, all restricted to the evaluation window."""
        s = self.settings
        window = f"bucket >= getvariable('data_end') - INTERVAL {s.eval_days - 1} DAY"
        down_dims = ", ".join(_q(dim) for dim in DOWN_DIMS)
        self._timed("candidates", f"""
            CREATE OR REPLACE TABLE candidates AS
            SELECT CASE WHEN measure = '{DELAY_MEASURE}' THEN 'latency'
                        WHEN z > 0 THEN 'spike' ELSE 'drop' END AS kind,
                   grain, entity_dim, entity, action, measure, bucket, value, expected, lower, upper, z,
                   peer_group, peer_median, peer_z,
                   abs(z) + 0.5 * greatest(coalesce(peer_z, 0), 0) AS raw_score,
                   CAST(NULL AS VARCHAR) AS subject
            FROM scored
            WHERE {window} AND n_hist >= 3 AND NOT excluded
              AND (
                (measure <> '{DELAY_MEASURE}' AND z >= {s.z_threshold} AND value - expected >= {s.min_delta}
                   AND (peer_z IS NULL OR peer_z >= {s.peer_z_threshold})
                   AND value >= coalesce(hist_max, 0) * CASE WHEN entity_dim = 'user'
                                 THEN {s.user_spike_max_ratio} ELSE {s.spike_max_ratio} END
                   AND value - coalesce(hist_max, 0) >= {s.min_delta}
                   AND (entity_dim <> 'user' OR peer_p90 IS NULL
                        OR value >= {s.user_peer_p90_ratio} * greatest(peer_p90, 1)))
                OR (measure <> '{DELAY_MEASURE}' AND z <= -{s.z_threshold} AND expected - value >= {s.min_delta}
                   AND entity_dim IN ({down_dims}))
                OR (measure = '{DELAY_MEASURE}' AND action = '*' AND z >= {s.z_threshold}
                   AND value - expected >= {s.min_delay_delta_s}))
            UNION ALL
            SELECT 'drift', 'day', entity_dim, entity, action, measure, bucket, recent, ref_mean,
                   NULL, NULL, drift_z, NULL, NULL, NULL, drift_z, CAST(NULL AS VARCHAR)
            FROM drift
            WHERE {window} AND drift_z >= {s.drift_z_threshold} AND recent >= {s.drift_min_recent}
              AND recent >= 2 * ref_mean
              AND recent_median >= greatest(2 * ref_mean, {s.drift_min_recent} / 2)
              AND (peer_p90_recent IS NULL OR recent >= {s.drift_peer_ratio} * greatest(peer_p90_recent, 1))
            UNION ALL
            SELECT 'off_hours', 'day', 'user', user_id, action, 'count', day, n, 0, NULL, NULL, NULL, NULL, NULL,
                   NULL, least(4 + 2 * ln(1 + n), 14), CAST(NULL AS VARCHAR)
            FROM off_hours
            UNION ALL
            SELECT pattern, 'hour', 'host', src_host, 'Network', CASE WHEN pattern = 'port_scan' THEN 'distinct_port'
                                                                       ELSE 'distinct_host' END,
                   hour, CASE WHEN pattern = 'port_scan' THEN ports ELSE hosts END, 0, NULL, NULL, NULL, NULL, NULL,
                   NULL, least(8 + 2 * ln(1 + CASE WHEN pattern = 'port_scan' THEN ports ELSE hosts END), 24),
                   CAST(NULL AS VARCHAR)
            FROM fanout
            UNION ALL
            SELECT 'spray', 'hour', 'address', src_ip, 'Authenticate', 'distinct_account', hour, accounts, 0, NULL,
                   NULL, NULL, NULL, NULL, NULL, least(10 + 2 * ln(1 + accounts), 26), CAST(NULL AS VARCHAR)
            FROM spray
            UNION ALL
            SELECT 'compromise', 'hour', 'user', user_id, 'Authenticate', 'count', date_trunc('hour', event_time),
                   recent_failures + 1, 0, NULL, NULL, NULL, NULL, NULL, NULL,
                   CASE WHEN external THEN 22 ELSE 14 END + least(recent_failures, 6), src_ip
            FROM compromise
            UNION ALL
            SELECT kind, grain, 'system', system, action, 'count', start, actual_events, expected_events, NULL, NULL,
                   NULL, NULL, NULL, NULL,
                   CASE WHEN kind = 'event_quiet' THEN least(14 + 2 * ln(1 + expected_events), 26)
                        ELSE least(11 + 2 * ln(1 + expected_events - actual_events), 20) END,
                   CAST(NULL AS VARCHAR)
            FROM event_health
            UNION ALL
            SELECT 'rare_command', 'hour', 'host', dest_host, 'Process', 'new_command',
                   date_trunc('hour', first_seen), runs, 0, NULL, NULL, NULL, NULL, NULL, NULL,
                   least(9 + 3 * ln(1 + runs), 18), command
            FROM rare_commands
            UNION ALL
            SELECT 'new_value', 'hour', 'system', entity, action, 'new_' || value_dim,
                   date_trunc('hour', first_seen), events, 0, NULL, NULL, NULL, NULL, NULL, NULL,
                   least(4 + ln(1 + events) + ln(1 + users), 12), new_value
            FROM new_values
            WHERE first_seen >= getvariable('data_end') - INTERVAL {s.eval_days - 1} DAY""")

    def subsume_event_health(self) -> None:
        """Drop the plain drops that an event-type finding already explains.

        When HR Portal stops sending Search, the statistics also show a Search drop for the system, its host and its
        feed (and for their distinct users). They are one fact, said once, by the event-type finding.
        """
        sys_col, dev_col, feed_col = self._col("system"), self._col("device"), self._col("feed")
        self._timed("subsume", f"""
            CREATE OR REPLACE TABLE system_sources AS
            SELECT DISTINCT {sys_col} AS system, {dev_col} AS device, {feed_col} AS feed FROM events_all;
            DELETE FROM candidates c
            WHERE c.kind = 'drop' AND c.action <> '*' AND EXISTS (
              SELECT 1 FROM event_health h
              WHERE h.action = c.action AND c.bucket < h."end"
                AND c.bucket + CASE WHEN c.grain = 'day' THEN INTERVAL 1 DAY ELSE INTERVAL 1 HOUR END > h.start
                AND ((c.entity_dim = 'system' AND c.entity = h.system)
                  OR (c.entity_dim = 'device' AND c.entity IN (SELECT device FROM system_sources WHERE system = h.system))
                  OR (c.entity_dim = 'feed' AND c.entity IN (SELECT feed FROM system_sources WHERE system = h.system))))""")

    def build_findings(self) -> None:
        """Group candidates into findings, qualify them by source health and rank them."""
        weights = ", ".join(f"('{dim}', {weight})" for dim, weight in DIM_WEIGHT.items())
        self._timed("findings", f"""
            CREATE OR REPLACE TABLE grouped AS
            WITH c AS (
              SELECT *, CASE WHEN kind = 'drift' THEN 'drift'
                             WHEN kind = 'new_value' THEN 'new_value:' || measure
                             ELSE kind || ':' || measure END AS family,
                     date_trunc('day', bucket) AS day
              FROM candidates),
            ranked AS (
              SELECT *,
                row_number() OVER (PARTITION BY entity_dim, entity, family,
                                   CASE WHEN kind = 'drift' THEN NULL ELSE day END
                                   ORDER BY raw_score DESC, grain DESC, action) AS rn,
                count(*) OVER (PARTITION BY entity_dim, entity, family,
                               CASE WHEN kind = 'drift' THEN NULL ELSE day END) AS support
              FROM c)
            SELECT * EXCLUDE (rn) FROM ranked WHERE rn = 1;

            CREATE OR REPLACE TABLE health_flags AS
            SELECT g.entity_dim, g.entity, g.family, g.day,
                   string_agg(DISTINCT h.feed || ':' || h.status, ', ') AS degraded_feeds
            FROM grouped g
            JOIN entity_feeds ef ON ef.entity_dim = g.entity_dim AND ef.entity = g.entity
            JOIN source_health h ON h.feed = ef.feed AND h.status <> 'ok'
                 AND h.bucket >= g.bucket - INTERVAL 1 HOUR
                 AND h.bucket < g.bucket + CASE WHEN g.grain = 'day' THEN INTERVAL 1 DAY ELSE INTERVAL 1 HOUR END
            GROUP BY ALL;

            CREATE OR REPLACE TABLE findings AS
            SELECT md5(g.entity_dim || '|' || g.entity || '|' || g.family || '|' ||
                       CASE WHEN g.kind = 'drift' THEN 'drift' ELSE strftime(g.day, '%Y-%m-%d') END)[:12]
                     AS finding_id,
                   g.kind, g.grain, g.entity_dim, g.entity, g.action, g.measure, g.bucket, g.value, g.expected,
                   g.lower, g.upper, g.z, g.peer_group, g.peer_median, g.peer_z, g.support, g.subject,
                   CASE WHEN g.entity_dim = 'feed' THEN 'source'
                        WHEN f.degraded_feeds IS NOT NULL THEN 'degraded' ELSE 'ok' END AS source_health,
                   f.degraded_feeds,
                   round(g.raw_score * coalesce(w.weight, 0.5)
                         * CASE WHEN f.degraded_feeds IS NOT NULL AND g.entity_dim <> 'feed'
                                     AND g.kind = 'drop' THEN 0.3 ELSE 1 END, 2) AS score
            FROM grouped g
            LEFT JOIN health_flags f USING (entity_dim, entity, family, day)
            LEFT JOIN (SELECT * FROM (VALUES {weights}) t(entity_dim, weight)) w USING (entity_dim)""")
        self.con.execute("""
            CREATE OR REPLACE TABLE findings AS
            SELECT *, row_number() OVER (ORDER BY score DESC, finding_id) AS rank,
                   'open' AS status, CAST(NULL AS VARCHAR) AS suppressed_by
            FROM findings""")

    def apply_known_behaviours(self, rules: list[dict[str, Any]]) -> None:
        """Apply triage-feedback rules *after* scoring, so the raw score is always kept and auditable.

        A rule suppresses a finding only within its scope and up to its ceiling. A matching finding that
        exceeds the ceiling resurfaces as ``rule_exceeded`` so the analyst knows a rule exists but was beaten.
        """
        for rule in rules:
            conditions = [f"entity_dim = {_q(rule['entity_dim'])}", f"entity = {_q(rule['entity'])}"]
            for key in ("action", "measure", "kind"):
                if rule.get(key):
                    conditions.append(f"{key} = {_q(rule[key])}")
            if rule.get("weekdays"):
                days = ", ".join(str(int(day)) for day in rule["weekdays"])
                conditions.append(f"isodow(bucket) IN ({days})")
            if rule.get("hours"):
                lo, hi = rule["hours"]
                conditions.append(f"(grain = 'day' OR hour(bucket) BETWEEN {int(lo)} AND {int(hi)})")
            if rule.get("valid_from"):
                conditions.append(f"bucket >= TIMESTAMP {_q(rule['valid_from'])}")
            if rule.get("expires"):
                conditions.append(f"bucket < TIMESTAMP {_q(rule['expires'])}")
            ceiling = rule.get("ceiling")
            within = f"value <= {float(ceiling)}" if ceiling is not None else "TRUE"
            self.con.execute(f"""
                UPDATE findings
                SET status = CASE WHEN {within} THEN 'suppressed' ELSE 'rule_exceeded' END,
                    suppressed_by = {_q(rule['rule_id'])}
                WHERE status = 'open' AND {' AND '.join(conditions)}""")

    def apply_new_normals(self, rules: list[dict[str, Any]]) -> None:
        """Apply declared new normals (scoped to one or two things, with a level and a window) to open findings."""
        if not rules:
            return
        cursor = self.con.execute("SELECT * FROM findings WHERE status = 'open' ORDER BY rank")
        names = [d[0] for d in cursor.description]
        for row in cursor.fetchall():
            finding = dict(zip(names, row))
            for rule in rules:
                outcome = rule_applies(self.con, finding, rule)
                if outcome:
                    self.con.execute("UPDATE findings SET status = ?, suppressed_by = ? WHERE finding_id = ?",
                                     [outcome, rule["rule_id"], finding["finding_id"]])
                    break

    def build_incident_tables(self) -> None:
        """Group findings into incidents (see :mod:`statpivot.incidents`) and store them with their evidence."""
        started = time.monotonic()
        cursor = self.con.execute("SELECT * FROM findings ORDER BY rank")
        names = [d[0] for d in cursor.description]
        findings = [dict(zip(names, row)) for row in cursor.fetchall()]
        for f in findings:
            f["bucket"] = str(f["bucket"])
        incidents, by_finding = build_incidents(self.con, self.entity_map, findings, getattr(self, "groupings", None))
        self.incidents = incidents
        self.con.execute("CREATE OR REPLACE TABLE incidents (incident_id VARCHAR, rank INTEGER, category VARCHAR, "
                         "concern_score DOUBLE, concern_level INTEGER, headline VARCHAR, status VARCHAR, "
                         "source_degraded BOOLEAN, primary_finding_id VARCHAR, finding_count INTEGER, doc VARCHAR)")
        if incidents:
            self.con.executemany("INSERT INTO incidents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                (i["incident_id"], i["rank"], i["category"], i["concern_score"], i["concern_level"], i["headline"],
                 i["status"], i["source_degraded"], i["primary_finding_id"], i["finding_count"], incident_json(i))
                for i in incidents])
        self.con.execute("CREATE OR REPLACE TABLE finding_incident (finding_id VARCHAR, incident_id VARCHAR, "
                         "is_primary BOOLEAN)")
        if by_finding:
            self.con.executemany("INSERT INTO finding_incident VALUES (?, ?, ?)", [
                (fid, v["incident_id"], v["primary"]) for fid, v in by_finding.items()])
        self.timings["incidents"] = round(time.monotonic() - started, 3)

    # ------------------------------------------------------------------ run

    def run(self, events_path: Path, out_dir: Path, rules: list[dict[str, Any]] | None = None,
            new_normals: list[dict[str, Any]] | None = None,
            groupings: list[dict[str, Any]] | None = None) -> TrawlResult:
        """Run the whole trawl and write Parquet outputs plus a JSON report to ``out_dir``."""
        started = time.monotonic()
        self.load_events(events_path)
        self.build_observed()
        self.build_dense()
        self.build_baselines()
        self.build_peers()
        self.build_drift()
        self.build_new_values()
        self.build_source_health()
        self.contrib_report = build_contributions(self.con, self.entity_map)
        site = self._col("device_site") if "device_site" in self.entity_map.dimensions else None
        self.relations_report = build_relationships(
            self.con, f"SELECT DISTINCT {self._col('device')} AS server, {site or 'NULL'} AS site FROM events",
            self.settings.eval_days)
        self.build_off_hours()
        self.net_settings = build_net_detectors(self.con, self.settings.eval_days, NetSettings())
        self.health_settings = build_event_health(self.con, self.settings.eval_days)
        self.build_candidates()
        self.subsume_event_health()
        self.build_findings()
        self.apply_known_behaviours(rules or [])
        self.apply_new_normals(new_normals or [])
        self.groupings = groupings or []
        self.build_incident_tables()

        out_dir.mkdir(parents=True, exist_ok=True)
        result = TrawlResult()
        exports = {
            "stats": "SELECT * FROM scored ORDER BY grain, entity_dim, entity, action, measure, bucket",
            "findings": "SELECT * FROM findings ORDER BY rank",
            "source_health": "SELECT * FROM source_health ORDER BY feed, bucket",
            "peer_groups": "SELECT * FROM peer_groups",
            "new_values": "SELECT * FROM new_values",
            "new_systems": "SELECT * FROM new_systems ORDER BY first_seen DESC",
            "incidents": "SELECT * FROM incidents ORDER BY rank",
            "finding_incident": "SELECT * FROM finding_incident",
            "contrib": "SELECT * FROM contrib",
            "relationships": "SELECT * FROM relationships",
            "entities": "SELECT * FROM entities",
        }
        for name, sql in exports.items():
            path = out_dir / f"{name}.parquet"
            self.con.execute(f"COPY ({sql}) TO {_q(str(path))} (FORMAT parquet)")
            result.outputs[name] = str(path)

        result.report = self._report(time.monotonic() - started)
        report_path = out_dir / "trawl-report.json"
        report_path.write_text(json.dumps(result.report, indent=2, default=str), encoding="utf-8")
        result.outputs["report"] = str(report_path)
        return result

    def _report(self, seconds: float) -> dict[str, Any]:
        one = lambda sql: self.con.execute(sql).fetchone()[0]  # noqa: E731
        by_status = dict(self.con.execute("SELECT status, count(*) FROM findings GROUP BY 1").fetchall())
        by_kind = dict(self.con.execute("SELECT kind, count(*) FROM findings GROUP BY 1").fetchall())
        series_by_grain = dict(self.con.execute("SELECT grain, count(*) FROM series GROUP BY 1").fetchall())
        return {
            "events": one("SELECT count(*) FROM events"),
            "data_start": str(self.data_start),
            "data_end": str(self.data_end_day),
            "eval_days": self.settings.eval_days,
            "series": one("SELECT count(*) FROM series"),
            "series_by_grain": series_by_grain,
            "dense_points": one("SELECT count(*) FROM dense"),
            "zero_filled_points": one("SELECT count(*) FROM dense WHERE value = 0"),
            "excluded_points": one("SELECT count(*) FROM dense WHERE excluded"),
            "candidates": one("SELECT count(*) FROM candidates"),
            "findings": one("SELECT count(*) FROM findings"),
            "incidents": one("SELECT count(*) FROM incidents"),
            "incidents_by_category": dict(self.con.execute(
                "SELECT category, count(*) FROM incidents GROUP BY 1 ORDER BY 2 DESC").fetchall()),
            "contrib_rows": getattr(self, "contrib_report", {}).get("contrib_rows"),
            "findings_by_status": by_status,
            "findings_by_kind": by_kind,
            "findings_per_eval_day": round(one("SELECT count(*) FROM findings WHERE status <> 'suppressed'")
                                           / self.settings.eval_days, 2),
            "unhealthy_feed_hours": dict(self.con.execute(
                "SELECT status, count(*) FROM source_health WHERE status <> 'ok' GROUP BY 1").fetchall()),
            "seconds": round(seconds, 2),
            "stage_seconds": self.timings,
        }


def exclusions_from_rules(rules: list[dict[str, Any]]) -> list[Exclusion]:
    """Convert baseline-exclusion rule bodies (from the triage state store) into Exclusion objects."""
    from statpivot.scopes import COLUMN_DIM, baseline_items

    out = []
    for rule in rules:
        targets = ([(COLUMN_DIM[i["column"]], i["value"]) for i in baseline_items(rule["scope"])]
                   if rule.get("scope") else [(rule["entity_dim"], rule["entity"])])
        out += [Exclusion(entity_dim=dim, entity=entity, start=datetime.fromisoformat(rule["start"]),
                          end=datetime.fromisoformat(rule["end"]), action=rule.get("action"),
                          measure=rule.get("measure")) for dim, entity in targets]
    return out


def stable_id(*parts: str) -> str:
    """Deterministic short id for anything derived from finding attributes."""
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]
