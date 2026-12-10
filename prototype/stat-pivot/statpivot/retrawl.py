"""Re-running the trawl with what analysts have recorded.

One function, used by the app's "Re-trawl now" and by the reset script, so the two cannot disagree about what a trawl
takes in: the known-behaviour rules, baseline exclusions, new normals, systems declared live and the analysts' groupings.
"""

from __future__ import annotations

from typing import Any

from statpivot.config import AppConfig
from statpivot.ontology import EntityMap
from statpivot.state import StateStore
from statpivot.trawl import Trawler, TrawlResult, exclusions_from_rules


def run_trawl(config: AppConfig, entity_map: EntityMap, state: StateStore) -> TrawlResult:
    """Trawl ``events.parquet`` into the data directory, applying everything recorded in ``state``."""
    known, exclusions = state.trawl_inputs()
    trawler = Trawler(entity_map, exclusions=exclusions_from_rules(exclusions), system_live=state.live_systems())
    return trawler.run(config.data_dir / "events.parquet", config.data_dir, rules=known,
                       new_normals=state.new_normal_rules(), groupings=state.groups())


def report_of(result: TrawlResult) -> dict[str, Any]:
    return result.report
