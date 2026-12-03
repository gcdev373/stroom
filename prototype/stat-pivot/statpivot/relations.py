"""Entities and the relationships between them, for browsing and for the network graph.

Built by the trawler from the sparse ``contrib`` table (never from dense series), so it is cheap and exact:

* ``relationships``: one row per pair, with the number of events, the days it was active (``active_days``), and when it was first and
  last seen. Objects are left out (there are far too many); they are a drill-down, not a node.
* ``entities``: one row per node, with its own totals and its number of distinct neighbours (its *degree*).

Node ids are ``kind:name``. The kinds are the ones an analyst thinks in, and each is named for its *role*, because
"host" is ambiguous: a ``machine`` is a person's own computer or the address a logon came from (the same namespace, so
an attacker's address, a user's workstation and a host reached over the network are all machines), and a
``server`` is what ran the application.
"""

from __future__ import annotations

import duckdb

KINDS = ("user", "machine", "department", "system", "server", "feed", "site")
KIND_LABEL = {"user": "User", "machine": "Machine", "department": "Department", "system": "Application",
              "server": "Server", "feed": "Feed", "site": "Site"}

# (relationship, from kind, to kind, SQL over contrib giving columns a, b, events, hour)
_EDGES = [
    ("uses", "user", "system", "SELECT user_id a, system b, events, hour FROM contrib WHERE user_id IS NOT NULL"),
    ("uses_machine", "user", "machine",
     "SELECT user_id a, client_ip b, events, hour FROM contrib WHERE user_id IS NOT NULL AND client_ip <> ''"),
    ("member_of", "user", "department",
     "SELECT user_id a, department b, events, hour FROM contrib WHERE user_id IS NOT NULL AND department IS NOT NULL"),
    ("runs_on", "system", "server", "SELECT system a, device b, events, hour FROM contrib"),
    ("arrives_via", "system", "feed", "SELECT system a, feed b, events, hour FROM contrib"),
    ("connects_to", "machine", "machine",
     "SELECT src_host a, dest_host b, events, hour FROM contrib WHERE src_host <> '' AND dest_host <> ''"),
    ("logs_on_as", "machine", "user",
     "SELECT src_ip a, user_id b, events, hour FROM contrib WHERE src_ip <> '' AND user_id IS NOT NULL"),
]


def build_relationships(con: duckdb.DuckDBPyConnection, site_sql: str, new_days: int) -> dict[str, int]:
    """Create ``relationships`` and ``entities``. ``site_sql`` yields (server, site) pairs from the events.

    ``recent`` marks an edge first seen in the last ``new_days`` days of the data: a first-ever logon from a machine
    is one of the most useful things to see on a graph.
    """
    parts = []
    for rel, a_kind, b_kind, sql in _EDGES:
        parts.append(f"""
            SELECT '{rel}' rel, '{a_kind}' a_kind, a, '{b_kind}' b_kind, b, sum(events)::BIGINT events,
                   count(DISTINCT date_trunc('day', hour))::INTEGER active_days, min(hour) first_seen, max(hour) last_seen
            FROM ({sql}) WHERE a IS NOT NULL AND b IS NOT NULL AND a <> '' AND b <> '' GROUP BY a, b""")
    parts.append(f"""
        SELECT 'located_at' rel, 'server' a_kind, server a, 'site' b_kind, site b, 0::BIGINT events, 0::INTEGER active_days,
               NULL::TIMESTAMP first_seen, NULL::TIMESTAMP last_seen
        FROM ({site_sql}) WHERE server IS NOT NULL AND site IS NOT NULL""")
    con.execute("CREATE OR REPLACE TABLE relationships AS " + " UNION ALL ".join(parts))
    con.execute(f"""
        ALTER TABLE relationships ADD COLUMN recent BOOLEAN;
        UPDATE relationships SET recent = first_seen >= (SELECT max(hour) FROM contrib) - INTERVAL {int(new_days)} DAY""")
    con.execute("""
        CREATE OR REPLACE TABLE entities AS
        WITH ends AS (
          SELECT a_kind kind, a id, b other, events, first_seen, last_seen FROM relationships
          UNION ALL SELECT b_kind, b, a, events, first_seen, last_seen FROM relationships)
        SELECT kind, id, sum(events)::BIGINT events, count(DISTINCT other)::INTEGER degree,
               min(first_seen) first_seen, max(last_seen) last_seen
        FROM ends GROUP BY kind, id""")
    edges = con.execute("SELECT count(*) FROM relationships").fetchone()[0]
    nodes = con.execute("SELECT count(*) FROM entities").fetchone()[0]
    return {"relationships": edges, "entities": nodes}
