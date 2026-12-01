"""Shared helpers for the incident tests."""

import time

from fastapi.testclient import TestClient

from statpivot.config import load_config
from statpivot.service import TriageService

USER = {"X-Statpivot-User": "analyst1"}


def make_client(world, entity_map, tmp_path, engine):
    """An API client over the trawled ``world`` with its own state database and the given AI engine."""
    from statpivot.api import create_app

    config = load_config({"STATPIVOT_DATA_DIR": str(world), "STATPIVOT_STATE_DB": str(tmp_path / "s.sqlite"),
                          "STATPIVOT_AUDIT_DIR": str(tmp_path / "audit")})
    return TestClient(create_app(config, entity_map, TriageService(config, entity_map, engine=engine)))


def find_incident(client, **match):
    """The first incident whose fields match."""
    return next(i for i in client.get("/api/incidents").json() if all(i.get(k) == v for k, v in match.items()))


def wait_for_assessment(client, incident_id, timeout=10):
    """Poll an incident's assessment until it is done or has failed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = client.get(f"/api/incidents/{incident_id}/assessment").json()
        if status["status"] in ("done", "error"):
            return status
        time.sleep(0.05)
    raise AssertionError("assessment did not finish")
