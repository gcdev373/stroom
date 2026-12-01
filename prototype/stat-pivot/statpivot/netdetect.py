"""Cyber-security detectors that are about a *source* and its relationships, not about a system's volume.

A port scan, a password spray and a failed-then-success logon are all statements about one source (a host or an
address) and how many distinct things it touched or how often it failed. They are invisible as a volume change on the
system that logged them, and a system-level finding would hide the actor. These detectors therefore attribute to the
source (``src_host`` or ``src_ip``) and use distinct counts across a relationship:

* **fan-out**: distinct destination ports, and distinct destination hosts, per source per hour, against that
  source's own history (zero for most sources);
* **spray**: distinct accounts failed per source address per hour;
* **compromise**: an account's success after a run of failures, or from an external address it has never used;
* **rare command**: a command never seen on that host before the evaluation window.

Each writes a table that :mod:`statpivot.trawl` turns into candidate findings, so they flow into incidents and
ranking like every other kind.
"""

from __future__ import annotations

from dataclasses import dataclass

import duckdb


@dataclass
class NetSettings:
    """Thresholds. Background workstations touch a handful of ports an hour, so these sit well above that."""

    min_ports: int = 25               # distinct destination ports from one source in an hour
    min_hosts: int = 15               # distinct destination hosts from one source in an hour
    min_accounts: int = 10            # distinct accounts failed from one address in an hour
    min_failures: int = 3             # failures before a success is suspicious
    fanout_multiple: float = 5.0      # ... and at least this multiple of the source's own previous hourly maximum
    new_command_learning_days: int = 14


def build_fanout(con: duckdb.DuckDBPyConnection, eval_days: int, s: NetSettings) -> None:
    """Sources touching many distinct ports or hosts in an hour: scans and sweeps."""
    prior = "OVER (PARTITION BY src_host ORDER BY hour ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)"
    con.execute(f"""
        CREATE OR REPLACE TABLE fanout AS
        WITH hourly AS (
          SELECT src_host, date_trunc('hour', event_time) AS hour, count(*) AS events,
                 count(DISTINCT dest_port) AS ports, count(DISTINCT dest_host) AS hosts,
                 count(*) FILTER (WHERE NOT outcome_success) AS denied
          FROM events WHERE action = 'Network' AND src_host IS NOT NULL GROUP BY ALL),
        scored AS (
          SELECT *, coalesce(max(ports) {prior}, 0) AS prior_max_ports,
                    coalesce(max(hosts) {prior}, 0) AS prior_max_hosts
          FROM hourly)
        SELECT src_host, hour, events, ports, hosts, denied, prior_max_ports, prior_max_hosts,
               CASE WHEN ports >= {s.min_ports} AND ports >= {s.fanout_multiple} * greatest(prior_max_ports, 1)
                    THEN 'port_scan' ELSE 'host_sweep' END AS pattern
        FROM scored
        WHERE hour >= getvariable('data_end') - INTERVAL {eval_days - 1} DAY
          AND ((ports >= {s.min_ports} AND ports >= {s.fanout_multiple} * greatest(prior_max_ports, 1))
            OR (hosts >= {s.min_hosts} AND hosts >= {s.fanout_multiple} * greatest(prior_max_hosts, 1)))""")


def build_spray(con: duckdb.DuckDBPyConnection, eval_days: int, s: NetSettings) -> None:
    """Addresses failing logons against many accounts in an hour: password spraying."""
    con.execute(f"""
        CREATE OR REPLACE TABLE spray AS
        SELECT src_ip, date_trunc('hour', event_time) AS hour, count(*) AS failures,
               count(DISTINCT user_id) AS accounts
        FROM events
        WHERE action = 'Authenticate' AND NOT outcome_success AND src_ip IS NOT NULL
          AND date_trunc('hour', event_time) >= getvariable('data_end') - INTERVAL {eval_days - 1} DAY
        GROUP BY ALL HAVING count(DISTINCT user_id) >= {s.min_accounts}""")


def build_compromise(con: duckdb.DuckDBPyConnection, eval_days: int, s: NetSettings) -> None:
    """A success after a run of failures from the same address, or from an external address never used before."""
    con.execute(f"""
        CREATE OR REPLACE TABLE compromise AS
        WITH logons AS (
          SELECT user_id, src_ip, event_time, outcome_success,
                 count(*) FILTER (WHERE NOT outcome_success) OVER (
                     PARTITION BY user_id, src_ip ORDER BY event_time
                     RANGE BETWEEN INTERVAL 30 MINUTE PRECEDING AND CURRENT ROW) AS recent_failures,
                 min(event_time) FILTER (WHERE outcome_success) OVER (PARTITION BY user_id, src_ip) AS first_seen_src,
                 min(event_time) OVER (PARTITION BY user_id) AS first_seen_user
          FROM events WHERE action = 'Authenticate' AND src_ip IS NOT NULL AND user_id IS NOT NULL
            AND type_id IN ('Logon', 'LogonFailed'))
        SELECT user_id, src_ip, event_time, recent_failures, first_seen_src,
               src_ip NOT LIKE '10.%' AND src_ip NOT LIKE 'wks-%' AS external
        FROM logons
        WHERE outcome_success
          AND date_trunc('day', event_time) >= getvariable('data_end') - INTERVAL {eval_days - 1} DAY
          AND (recent_failures >= {s.min_failures}
               OR (first_seen_src = event_time AND first_seen_user < event_time - INTERVAL 7 DAY
                   AND src_ip NOT LIKE '10.%' AND src_ip NOT LIKE 'wks-%'))""")


def build_rare_commands(con: duckdb.DuckDBPyConnection, eval_days: int, s: NetSettings) -> None:
    """Commands executed on a host that had never been seen there, after the learning period."""
    con.execute(f"""
        CREATE OR REPLACE TABLE rare_commands AS
        SELECT dest_host, command, min(event_time) AS first_seen, count(*) AS runs,
               count(DISTINCT user_id) AS accounts, any_value(user_id) AS account
        FROM events WHERE action = 'Process' AND command IS NOT NULL AND dest_host IS NOT NULL
        GROUP BY dest_host, command
        HAVING min(event_time) >= (SELECT min(event_time) FROM events) + INTERVAL {s.new_command_learning_days} DAY
           AND min(event_time) >= getvariable('data_end') - INTERVAL {eval_days - 1} DAY""")


def build_all(con: duckdb.DuckDBPyConnection, eval_days: int, s: NetSettings | None = None) -> NetSettings:
    """Build every network and authentication detector table."""
    s = s or NetSettings()
    build_fanout(con, eval_days, s)
    build_spray(con, eval_days, s)
    build_compromise(con, eval_days, s)
    build_rare_commands(con, eval_days, s)
    return s
