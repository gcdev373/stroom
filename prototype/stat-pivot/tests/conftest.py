import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpivot.config import load_config  # noqa: E402

CURATION = ROOT / "curation" / "entity-curation.yaml"


@pytest.fixture(autouse=True)
def _never_touch_real_data(monkeypatch, tmp_path_factory):
    """Point every runtime path at a temporary sandbox and clear LLM settings for each test.

    A test that forgets to pass its own paths then gets an empty sandbox instead of the real data, state and audit
    folders, and can never reach a configured endpoint. Tests that need paths or LLM settings pass them explicitly
    to ``load_config``, which takes precedence over nothing here because it is given its own mapping.
    """
    sandbox = tmp_path_factory.mktemp("sandbox")
    monkeypatch.setenv("STATPIVOT_DATA_DIR", str(sandbox / "data"))
    monkeypatch.setenv("STATPIVOT_STATE_DB", str(sandbox / "state" / "state.sqlite"))
    monkeypatch.setenv("STATPIVOT_AUDIT_DIR", str(sandbox / "audit"))
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_API_KEY_FILE", "LLM_MODEL", "LLM_CA_BUNDLE", "STATPIVOT_CONFIG"):
        monkeypatch.delenv(name, raising=False)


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
