"""Data-source health at the level of *event types*: a system that is running but has stopped (or mostly stopped)
sending one kind of event.

A feed or a whole system going silent is already caught by the feed and system series. This catches the quieter, more
dangerous case where the system and its feed look healthy because other events keep arriving, yet one action has
gone missing, so anything that depends on it is blind. "No Search events" must be read as "we cannot see searches",
not "nobody searched".

It reads the dense, zero-filled system x action series the trawler already holds (``scored``), so it is weekly
seasonal: a run of silent hours only counts when the baseline *expected* a meaningful number of events in those very
hours. That makes it indifferent to nights and weekends and blind to rare event types (a type that normally appears
once a day can never be proved missing), which is stated, not hidden.

Two findings:

* ``event_quiet``: a run of zero hours where the baseline expected at least ``min_expected_events``;
* ``event_drop``: a day well below its baseline (default under a quarter), for an event type that is normally busy.

Both are raised only when **the rest of the system is still sending**. If everything from the system went quiet that is
a system or feed finding, and listing each of its actions separately would be noise.
"""

from __future__ import annotations

from dataclasses import dataclass

import duckdb

EVENT_HEALTH_KINDS = ("event_quiet", "event_drop")


@dataclass
class HealthSettings:
    """Thresholds. Chosen so ordinary nights, weekends and Poisson noise stay well clear of them."""

    min_quiet_hours: int = 6           # a quiet run must last at least this long ...
    min_expected_events: float = 20.0  # ... and the baseline must have expected at least this many events in it
    drop_ratio: float = 0.25           # a day under this share of its baseline is a sharp fall
    drop_min_expected: float = 15.0    # ... for an event type that is normally at least this busy per day
    drop_min_deficit: float = 12.0     # ... and short of its baseline by at least this many events
    rest_ratio_hour: float = 0.5       # the system's other events must be at least this share of normal (hourly)
    rest_ratio_day: float = 0.6         # ... and this share (daily)
    min_history: int = 3


def build_event_health(con: duckdb.DuckDBPyConnection, eval_days: int, s: HealthSettings | None = None) -> HealthSettings:
    """Create ``event_health``: one row per quiet run or sharply low day, with what the rest of the system did."""
    s = s or HealthSettings()
    con.execute(f"""
        CREATE OR REPLACE TABLE event_health AS
        WITH hourly AS (
          SELECT entity AS system, action, bucket, value, expected, n_hist FROM scored
          WHERE grain = 'hour' AND entity_dim = 'system' AND action <> '*' AND measure = 'count' AND NOT excluded),
        islands AS (
          SELECT *, count(*) FILTER (WHERE value > 0) OVER (PARTITION BY system, action ORDER BY bucket) AS island
          FROM hourly),
        runs AS (
          SELECT system, action, island, min(bucket) AS start, max(bucket) + INTERVAL 1 HOUR AS run_end,
                 count(*) AS hours, sum(expected) AS expected_events, min(n_hist) AS min_hist
          FROM islands WHERE value = 0 GROUP BY system, action, island),
        quiet AS (
          SELECT r.system, r.action, r.start, r.run_end, r.hours, r.expected_events, r.min_hist,
                 sum(t.value) AS system_events, sum(t.expected) AS system_expected
          FROM runs r JOIN scored t ON t.grain = 'hour' AND t.entity_dim = 'system' AND t.action = '*'
               AND t.measure = 'count' AND t.entity = r.system AND t.bucket >= r.start AND t.bucket < r.run_end
          GROUP BY r.system, r.action, r.start, r.run_end, r.hours, r.expected_events, r.min_hist)
        SELECT 'event_quiet' AS kind, 'hour' AS grain, system, action, start, run_end AS "end", hours,
               CAST(0 AS DOUBLE) AS actual_events, expected_events, system_events, system_expected,
               run_end >= getvariable('data_end') + INTERVAL 1 DAY AS ongoing
        FROM quiet
        WHERE hours >= {s.min_quiet_hours} AND expected_events >= {s.min_expected_events} AND min_hist >= {s.min_history}
          AND run_end > getvariable('data_end') - INTERVAL {eval_days - 1} DAY
          AND system_events >= {s.rest_ratio_hour} * greatest(system_expected, 1)
        UNION ALL
        SELECT 'event_drop', 'day', a.entity, a.action, a.bucket, a.bucket + INTERVAL 1 DAY, 24, a.value, a.expected,
               t.value, t.expected, a.bucket + INTERVAL 1 DAY > getvariable('data_end') + INTERVAL 1 DAY - INTERVAL 1 HOUR
        FROM scored a JOIN scored t ON t.grain = 'day' AND t.entity_dim = 'system' AND t.action = '*'
             AND t.measure = 'count' AND t.entity = a.entity AND t.bucket = a.bucket
        WHERE a.grain = 'day' AND a.entity_dim = 'system' AND a.action <> '*' AND a.measure = 'count'
          AND a.bucket >= getvariable('data_end') - INTERVAL {eval_days - 1} DAY AND NOT a.excluded
          AND a.n_hist >= {s.min_history} AND a.expected >= {s.drop_min_expected} AND a.value > 0
          AND a.value <= {s.drop_ratio} * a.expected AND a.expected - a.value >= {s.drop_min_deficit}
          AND t.value >= {s.rest_ratio_day} * greatest(t.expected, 1)""")
    return s
