"""Shared fixture code for the cyber-security tests."""

import json

import duckdb

from statpivot.generate import Generator
from statpivot.trawl import Trawler


def trawl_world(data_dir, entity_map):
    """Generate the default world, trawl it, and return (result, incidents with parsed docs, findings rows)."""
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(data_dir / "events.parquet")
    result = Trawler(entity_map).run(data_dir / "events.parquet", data_dir)
    con = duckdb.connect()
    cursor = con.execute(f"SELECT * FROM '{data_dir / 'incidents.parquet'}' ORDER BY rank")
    names = [column[0] for column in cursor.description]
    incidents = [{**dict(zip(names, row)), "doc": json.loads(row[names.index("doc")])} for row in cursor.fetchall()]
    findings = con.execute(f"SELECT kind, entity_dim, entity, subject, value FROM '{data_dir / 'findings.parquet'}'"
                           ).fetchall()
    return result, incidents, findings


def find_chain(incidents, scanner=None, spray=None):
    """The chain incident for a scanning host or a spraying address."""
    for incident in incidents:
        chain = incident["doc"].get("chain")
        if chain and ((scanner and (chain.get("scanner") or {}).get("host") == scanner)
                      or (spray and (chain.get("spray") or {}).get("address") == spray)):
            return incident["doc"]
    raise AssertionError("no matching chain incident")
