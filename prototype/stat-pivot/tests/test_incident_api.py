"""Automatic pivots and the instant incident page: no model call is needed to render the answers."""

import time

import pytest

from incident_helpers import USER, find_incident, make_client
from statpivot.autopivot import plan
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.pivot import PivotSpec, validate
from statpivot.trawl import Trawler


@pytest.fixture(scope="module")
def world(tmp_path_factory, entity_map):
    data_dir = tmp_path_factory.mktemp("data")
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(data_dir / "events.parquet")
    Trawler(entity_map).run(data_dir / "events.parquet", data_dir)
    return data_dir


@pytest.fixture()
def client(world, entity_map, tmp_path):
    return make_client(world, entity_map, tmp_path, MockEngine())


@pytest.mark.slow
def test_every_incident_plan_is_valid_and_bounded(client, entity_map):
    for incident in client.get("/api/incidents").json():
        steps = plan(incident)
        assert 3 <= len(steps) <= 5
        for step in steps:
            validate(PivotSpec.from_dict(step.spec), entity_map)


@pytest.mark.slow
def test_pivots_are_chosen_from_the_shape(client):
    assert {s.key for s in plan(find_incident(client, actor="u0117"))} == {
        "precedents", "same_time", "what_touched", "peers"}
    assert {s.key for s in plan(find_incident(client, shape="broad", category="service_usage"))} == {
        "what_changed", "departments", "history"}
    assert {s.key for s in plan(find_incident(client, category="data_source"))} == {
        "feed_systems", "other_feeds", "feed_history"}


def test_overview_groups_by_category_and_orders_by_concern(client):
    overview = client.get("/api/overview").json()
    cards = {card["category"]: card for card in overview["categories"]}
    assert set(cards) == {"security", "service_usage", "operational_change", "data_source"}
    security = [i["headline"] for i in cards["security"]["top"]]
    assert security[0].startswith("wks-0412 scanned") and any(h.startswith("u0117") for h in security)
    assert cards["data_source"]["high"] >= 1 and overview["source_health"]
    scores = [i["concern_score"] for i in client.get("/api/incidents").json()]
    assert scores == sorted(scores, reverse=True)
    assert client.get("/api/incidents?category=nonsense").status_code == 422


@pytest.mark.slow
def test_incident_view_needs_no_model_call_and_has_the_answers(world, entity_map, tmp_path):
    class Exploding(MockEngine):
        def assess(self, context, tools):
            raise AssertionError("the model must not be called to render the page")

    client = make_client(world, entity_map, tmp_path, Exploding())
    incident = find_incident(client, actor="u0117")
    started = time.monotonic()
    view = client.get(f"/api/incidents/{incident['incident_id']}").json()
    assert time.monotonic() - started < 2.0
    assert view["incident"]["headline"].startswith("u0117") and view["assessment"]["status"] == "pending"
    by_key = {p["key"]: p for p in view["auto_pivots"]}
    assert "earlier" in by_key["precedents"]["takeaway"]
    assert "nobody else in the top ten" in by_key["peers"]["takeaway"]
    assert all(p["auto"] and not p["error"] for p in view["auto_pivots"])
    assert len(view["series"]["points"]) > 5


@pytest.mark.slow
def test_reporting_incident_already_shows_what_changed(client):
    incident = find_incident(client, shape="broad", category="service_usage")
    view = client.get(f"/api/incidents/{incident['incident_id']}").json()
    changed = next(p for p in view["auto_pivots"] if p["key"] == "what_changed")
    assert "Sales KPI" in changed["takeaway"]
    departments = {row["user_department"] for row in
                   next(p for p in view["auto_pivots"] if p["key"] == "departments")["rows"]}
    assert len(departments - {"IT"}) == 8                       # every business department, plus the admin who changed it


@pytest.mark.slow
def test_incident_session_seeds_the_trail_with_automatic_steps(client):
    session = client.post(f"/api/incidents/{find_incident(client, actor='u0117')['incident_id']}/sessions",
                          headers=USER).json()
    steps = [e for e in session["trail"] if e["type"] == "step"]
    assert len(steps) == 4 and all(s["proposed_by"] == "auto" for s in steps)
    assert session["assessment"] is None                       # no blocking model call to open a session
