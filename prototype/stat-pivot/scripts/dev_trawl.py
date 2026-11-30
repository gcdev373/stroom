"""Developer helper: trawl a generated data dir and print the report and top findings.

Usage: python scripts/dev_trawl.py <data_dir> [top_n]
"""

import json
import sys
import time
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpivot.config import load_config  # noqa: E402
from statpivot.ontology import load_entity_map  # noqa: E402
from statpivot.trawl import Trawler  # noqa: E402


class _VerboseTrawler(Trawler):
    def _timed(self, name, sql):
        print(f"  stage {name} ...", flush=True)
        super()._timed(name, sql)
        print(f"  stage {name} done in {self.timings[name]}s", flush=True)


def main() -> None:
    data_dir = Path(sys.argv[1])
    top = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    config = load_config()
    entity_map = load_entity_map(config.schema_dir, ROOT / "curation" / "entity-curation.yaml")
    started = time.monotonic()
    result = _VerboseTrawler(entity_map).run(data_dir / "events.parquet", data_dir)
    print(f"trawl took {time.monotonic() - started:.1f}s")
    keys = ["series", "dense_points", "candidates", "findings", "findings_by_kind", "findings_per_eval_day",
            "unhealthy_feed_hours"]
    print(json.dumps({key: result.report[key] for key in keys}, default=str))
    con = duckdb.connect()
    rows = con.execute(
        "SELECT rank, kind, grain, entity_dim, entity, action, measure, bucket, round(value, 1), "
        "round(expected, 1), round(z, 1), round(peer_z, 1), source_health, degraded_feeds, score "
        f"FROM '{data_dir / 'findings.parquet'}' ORDER BY rank LIMIT {top}").fetchall()
    for row in rows:
        print(row)


if __name__ == "__main__":
    main()
