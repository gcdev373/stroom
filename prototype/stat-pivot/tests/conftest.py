import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpivot.config import load_config  # noqa: E402

CURATION = ROOT / "curation" / "entity-curation.yaml"


@pytest.fixture(scope="session")
def schema_dir() -> Path:
    path = load_config({}).schema_dir
    if not (path / "Events.json").is_file():
        pytest.skip(f"event-logging JSON Schema not found at {path}; set STATPIVOT_SCHEMA_DIR")
    return path


@pytest.fixture(scope="session")
def entity_map(schema_dir):
    from statpivot.ontology import load_entity_map

    return load_entity_map(schema_dir, CURATION)
