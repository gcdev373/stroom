"""A finding opened from the "All findings" list is the page for its incident: instant, with the assessment afterwards."""

import time

import pytest

from incident_helpers import USER, make_client, wait_for_assessment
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
def test_every_finding_resolves_to_exactly_one_incident_that_contains_it(world, entity_map, tmp_path):
    client = make_client(world, entity_map, tmp_path, MockEngine())
    for finding in client.get("/api/findings?include_suppressed=true").json():
        incident_id = client.get(f"/api/findings/{finding['finding_id']}/incident").json()["incident_id"]
        view = client.get(f"/api/incidents/{incident_id}?finding={finding['finding_id']}").json()
        assert finding["finding_id"] in view["incident"]["finding_ids"]
        assert view["focus_finding_id"] == finding["finding_id"]          # the page charts the clicked finding
    assert client.get("/api/findings/doesnotexist/incident").status_code == 404


@pytest.mark.slow
def test_the_focused_finding_changes_the_chart_but_not_the_incident(world, entity_map, tmp_path):
    client = make_client(world, entity_map, tmp_path, MockEngine())
    incident = next(i for i in client.get("/api/incidents").json() if i["finding_count"] >= 5)
    plain = client.get(f"/api/incidents/{incident['incident_id']}").json()
    other = next(f for f in incident["finding_ids"] if f != incident["primary_finding_id"])
    focused = client.get(f"/api/incidents/{incident['incident_id']}?finding={other}").json()
    assert plain["focus_finding_id"] == incident["primary_finding_id"]
    assert focused["focus_finding_id"] == other and focused["incident"]["headline"] == plain["incident"]["headline"]
    # A finding from some other incident is ignored rather than trusted.
    stranger = next(i["primary_finding_id"] for i in client.get("/api/incidents").json()
                    if i["incident_id"] != incident["incident_id"])
    assert client.get(f"/api/incidents/{incident['incident_id']}?finding={stranger}").json()[
        "focus_finding_id"] == incident["primary_finding_id"]


@pytest.mark.slow
def test_opening_a_finding_does_not_wait_for_the_model(world, entity_map, tmp_path):
    class Slow(MockEngine):
        name = "llm"

        def assess(self, context, tools):
            time.sleep(1.5)
            return super().assess(context, tools)

    client = make_client(world, entity_map, tmp_path, Slow())
    finding = client.get("/api/findings").json()[0]
    started = time.monotonic()
    incident_id = client.get(f"/api/findings/{finding['finding_id']}/incident").json()["incident_id"]
    view = client.get(f"/api/incidents/{incident_id}?finding={finding['finding_id']}")
    assert view.status_code == 200 and time.monotonic() - started < 1.0       # the slow model is nowhere on this path
    assert view.json()["assessment"]["status"] == "pending"
    client.post(f"/api/incidents/{incident_id}/assessment", headers=USER)
    assert wait_for_assessment(client, incident_id)["status"] == "done"


@pytest.mark.slow
def test_a_session_opened_for_a_focused_finding_is_about_that_finding(world, entity_map, tmp_path):
    client = make_client(world, entity_map, tmp_path, MockEngine())
    incident = next(i for i in client.get("/api/incidents").json() if i["finding_count"] >= 5)
    other = next(f for f in incident["finding_ids"] if f != incident["primary_finding_id"])
    session = client.post(f"/api/incidents/{incident['incident_id']}/sessions?finding={other}", headers=USER).json()
    assert session["finding"]["finding_id"] == other                           # decisions are recorded against it
    assert session["assessment"] is None
    assert [e["proposed_by"] for e in session["trail"] if e["type"] == "step"].count("auto") >= 3
