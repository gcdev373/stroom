"""The assessment runs in the background: the page never waits for the model."""

import time

import pytest

from incident_helpers import USER, find_incident, make_client, wait_for_assessment
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.trawl import Trawler


@pytest.fixture(scope="module")
def world(tmp_path_factory, entity_map):
    data_dir = tmp_path_factory.mktemp("data")
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(data_dir / "events.parquet")
    Trawler(entity_map).run(data_dir / "events.parquet", data_dir)
    return data_dir


@pytest.mark.slow
def test_assessment_runs_in_the_background_and_the_page_does_not_wait(world, entity_map, tmp_path):
    calls = []

    class Slow(MockEngine):
        name = "llm"

        def assess(self, context, tools):
            calls.append(1)
            assert context["incident"]["headline"] and context["automatic_pivots"]   # evidence is in the message
            time.sleep(0.6)
            return super().assess(context, tools)

    client = make_client(world, entity_map, tmp_path, Slow())
    incident_id = find_incident(client, actor="u0117")["incident_id"]
    assert client.post(f"/api/incidents/{incident_id}/assessment", headers=USER).json()["status"] == "running"
    started = time.monotonic()
    assert client.get(f"/api/incidents/{incident_id}").status_code == 200
    assert time.monotonic() - started < 0.5                   # not blocked by the slow model
    done = wait_for_assessment(client, incident_id)
    assert done["status"] == "done" and done["seconds"] >= 0.5
    hypotheses = {h["id"]: h for h in done["assessment"]["hypotheses"]}
    assert hypotheses["h2"]["kind"] == "concerning" and hypotheses["h2"]["status"] == "supported"
    assert hypotheses["h2"]["evidence"]                        # cites the automatic pivots
    assert client.post(f"/api/incidents/{incident_id}/assessment", headers=USER).json()["status"] == "done"
    assert len(calls) == 1                                    # cached: not run a second time


@pytest.mark.slow
def test_a_failing_model_is_reported_not_raised(world, entity_map, tmp_path):
    class Broken(MockEngine):
        def assess(self, context, tools):
            raise ConnectionError("proxy unreachable")

    client = make_client(world, entity_map, tmp_path, Broken())
    incident_id = find_incident(client, actor="u0117")["incident_id"]
    client.post(f"/api/incidents/{incident_id}/assessment", headers=USER)
    status = wait_for_assessment(client, incident_id)
    assert status["status"] == "error" and "unreachable" in status["error"]
    assert client.get(f"/api/incidents/{incident_id}").status_code == 200


@pytest.mark.slow
def test_a_user_is_required_and_unknown_incidents_404(world, entity_map, tmp_path):
    client = make_client(world, entity_map, tmp_path, MockEngine())
    incident_id = find_incident(client, actor="u0117")["incident_id"]
    assert client.post(f"/api/incidents/{incident_id}/assessment").status_code == 401
    assert client.get("/api/incidents/doesnotexist").status_code == 404
    assert client.get("/api/incidents/doesnotexist/assessment").status_code == 404
