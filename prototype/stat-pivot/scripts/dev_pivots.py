"""Developer helper: exercise the store and a few pivots against data/ and print results.

Usage: python scripts/dev_pivots.py
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpivot.config import load_config  # noqa: E402
from statpivot.ontology import load_entity_map  # noqa: E402
from statpivot.pivot import PivotSpec  # noqa: E402
from statpivot.store import Store  # noqa: E402

SPECS = [
    {"title": "What changed just before?", "intent": "what_changed",
     "filters": [{"dim": "system", "op": "eq", "values": ["Reporting"]},
                 {"dim": "action", "op": "in", "values": ["Update", "Install", "Authorise"]}],
     "window": {"anchor": "finding", "from_hours": -24, "to_hours": 12},
     "measure": "count", "group_by": ["user", "description"], "time_grain": "none", "compare": "none",
     "view": "table", "limit": 20},
    {"title": "Who else?", "intent": "who_else", "filters": [{"dim": "action", "op": "eq", "values": ["View"]}],
     "window": {"anchor": "finding", "from_hours": 0, "to_hours": 24}, "measure": "distinct:user",
     "group_by": ["system"], "time_grain": "hour", "compare": "none", "view": "timeline", "limit": 8},
    {"title": "Has this happened before?", "intent": "history",
     "filters": [{"dim": "system", "op": "eq", "values": ["Reporting"]},
                 {"dim": "action", "op": "eq", "values": ["View"]}],
     "window": {"anchor": "finding", "from_hours": -504, "to_hours": 72}, "measure": "distinct:user",
     "group_by": [], "time_grain": "day", "compare": "baseline", "view": "timeline", "limit": 50},
]
BAD = [
    {"title": "x", "filters": [{"dim": "password", "op": "eq", "values": ["a"]}]},
    {"title": "x", "group_by": ["user; DROP TABLE events"]},
    {"title": "x", "measure": "sum:value"},
]


def main() -> None:
    config = load_config()
    entity_map = load_entity_map(config.schema_dir, ROOT / "curation" / "entity-curation.yaml")
    started = time.monotonic()
    store = Store(config.data_dir, entity_map)
    print("load", round(time.monotonic() - started, 2), "s")
    print([(f["rank"], f["entity"], f["measure"]) for f in store.list_findings(limit=3)])
    finding = next(f for f in store.list_findings() if f["entity"] == "Reporting")
    print("series points", len(store.series_for_finding(finding)["points"]))
    print("health", store.health_summary())
    for spec in SPECS:
        result = store.run_pivot(PivotSpec.from_dict(spec), finding)
        print(result["description"], result["row_count"], "rows", result["ms"], "ms")
        print("   ", result["rows"][:4])
        print("    overlay", (result["overlay"] or [])[:1])
    for spec in BAD:
        try:
            store.run_pivot(PivotSpec.from_dict(spec), finding)
            print("NOT REJECTED", spec)
        except Exception as exc:  # noqa: BLE001
            print("rejected:", type(exc).__name__, str(exc)[:90])
    try:
        store.query("SELECT * FROM read_csv('/etc/passwd')")
        print("EXTERNAL ACCESS NOT BLOCKED")
    except Exception as exc:  # noqa: BLE001
        print("external access blocked:", type(exc).__name__)


if __name__ == "__main__":
    main()
