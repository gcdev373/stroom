"""The overview as a 3 x 2 grid, one page per new system and per data gap, click-to-expand in the graph, and rules that
link to the entities they are about."""

import shutil

import pytest

from incident_helpers import USER, make_client, wait_for_assessment
from statpivot.generate import Generator
from statpivot.graph import rule_nodes
from statpivot.mock_engine import MockEngine
from statpivot.trawl import Trawler

slow = pytest.mark.slow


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
    copy = tmp_path / "data"
    shutil.copytree(world, copy)
    return make_client(copy, entity_map, tmp_path, MockEngine())


@slow
def test_the_overview_has_three_top_tiles_with_five_each_then_three_second_row_tiles(client):
    overview = client.get("/api/overview").json()
    tiers = {c["category"]: c["tier"] for c in overview["categories"]}
    assert [c["tier"] for c in overview["categories"]] == sorted(c["tier"] for c in overview["categories"])
    assert tiers["operational_change"] == 2 and {tiers[k] for k in ("security", "service_usage", "data_source")} == {1}
    for card in overview["categories"]:
        assert len(card["top"]) == min(card["open"], 5 if card["tier"] == 1 else 3), card["category"]
    # The new-systems and data-gap tiles fill the second row beside operational change.
    assert overview["data_gaps"]["count"] == 3 and overview["data_gaps"]["feeds"] == 3
    assert len(overview["data_gaps"]["periods"]) == 3 and overview["new_systems"]


@slow
def test_each_new_system_has_a_page_of_its_own(client):
    page = client.get("/api/new-systems/Expenses")
    assert page.status_code == 200 and page.json()["system"] == "Expenses" and page.json()["actions"]
    assert client.get("/api/new-systems/Payroll").status_code == 404


@slow
def test_each_data_gap_leads_to_an_incident_about_it_told_from_the_gap(client):
    gaps = client.get("/api/overview").json()["data_gaps"]["periods"]
    by_feed = {g["feed"]: g for g in gaps}
    assert set(by_feed) == {"FEED-IDP", "FEED-NET", "FEED-APPS"} and all(g["incident_id"] for g in gaps)
    idp = client.get(f"/api/incidents/{by_feed['FEED-IDP']['incident_id']}").json()
    assert idp["incident"]["headline"].startswith("FEED-IDP sent nothing from Thu 12 Nov 06:00 to 12:00 (6 hours)")
    assert "730" in idp["incident"]["headline"]                       # what was expected, from the baseline
    (gap,) = idp["gaps"]
    assert gap["status"] == "silent" and gap["hours"] == 6 and gap["series"]["points"]
    assert any(p["expected"] for p in gap["series"]["points"])         # the learned normal is there to compare with
    assert gap["dependent"]["count"] > 0 and gap["dependent"]["items"]  # the findings it left us unable to judge
    late = client.get(f"/api/incidents/{by_feed['FEED-NET']['incident_id']}").json()
    assert "late" in late["incident"]["headline"] and late["gaps"][0]["status"] == "late"
    assert late["gaps"][0]["peak_delay_s"] > late["gaps"][0]["expected_delay_s"]


@slow
def test_a_data_gap_incident_has_automatic_pivots_and_an_assessment_like_any_other(client):
    gap = next(g for g in client.get("/api/overview").json()["data_gaps"]["periods"] if g["feed"] == "FEED-IDP")
    view = client.get(f"/api/incidents/{gap['incident_id']}").json()
    assert view["auto_pivots"] and all(not p["error"] for p in view["auto_pivots"])
    assert {p["key"] for p in view["auto_pivots"]} >= {"feed_systems", "other_feeds"}
    client.post(f"/api/incidents/{gap['incident_id']}/assessment", headers=USER)
    status = wait_for_assessment(client, gap["incident_id"])
    assert status["status"] == "done" and status["assessment"]["hypotheses"]
    assert view["incident"]["category"] == "data_source"


@slow
def test_clicking_a_node_adds_its_neighbours_without_removing_anything(client):
    store = client.app.state.service.store
    base = store.graph(["user:u0712"], 1, 30, None, None)
    ids = {n["id"] for n in base["nodes"]}
    grown = store.graph(["user:u0712"], 1, 30, None, None, ["system:Payroll"])
    grown_ids = {n["id"] for n in grown["nodes"]}
    assert ids < grown_ids                                              # everything is still there, and more
    assert next(n for n in grown["nodes"] if n["id"] == "system:Payroll")["expanded"]
    assert not next(n for n in base["nodes"] if n["id"] == "system:Payroll")["expanded"]
    # Every node the click added hangs off the clicked node, and the picture stays thinned.
    added = grown_ids - ids
    assert 0 < len(added) <= 15
    assert all(e["source"] in grown_ids and e["target"] in grown_ids for e in grown["edges"])
    # Hubs can be expanded on request (one click) but are capped, so a busy application never floods the picture.
    busy = store.graph(["user:u0712"], 1, 30, None, None, ["system:Identity"])
    assert len(busy["nodes"]) - len(base["nodes"]) <= 15
    # A node that is not in the picture, or is not a node at all, is ignored rather than failing.
    assert len(store.graph(["user:u0712"], 1, 30, None, None, ["user:nobody", "nonsense"])["nodes"]) == len(base["nodes"])


@slow
def test_expansion_works_over_the_api_with_several_nodes(client):
    plain = client.get("/api/graph", params={"centre": "user:u0712", "depth": 1, "cap": 30}).json()
    more = client.get("/api/graph?centre=user:u0712&depth=1&cap=30&expand=system:Payroll&expand=department:Finance").json()
    assert len(more["nodes"]) > len(plain["nodes"])
    assert sum(bool(n.get("expanded")) for n in more["nodes"]) == 2


@slow
def test_known_behaviours_link_to_the_entities_they_are_about(client):
    from incident_helpers import USER

    incident = next(i for i in client.get("/api/incidents").json() if i["actor"] == "u0712")
    sid = client.post(f"/api/incidents/{incident['incident_id']}/sessions", headers=USER).json()["session_id"]
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    pair = options["candidates"][options["advice"]["choice"]]
    window = pair["windows"][pair["window"]]
    rule = client.post(f"/api/sessions/{sid}/decision", headers=USER, json={
        "decision": "benign_new_normal", "rationale": "Month-end work",
        "rule": {"scope": pair["scope"], "level": pair["level"], "weekdays": window["weekdays"], "hours": window["hours"]}}).json()
    listed = next(r for r in client.get("/api/rules").json() if r["rule_id"] == rule["artefact"]["rule_id"])
    assert set(listed["nodes"]) == {"user:u0712", f"machine:{pair['scope'][1]['value']}"}      # both parts of the scope
    # The entity's own page lists the rule, and the graph rings the node.
    page = client.get("/api/entities/user/u0712").json()
    assert [r["rule_id"] for r in page["rules"]] == [rule["artefact"]["rule_id"]]
    graph = client.get("/api/graph", params={"centre": "user:u0712"}).json()
    assert next(n for n in graph["nodes"] if n["id"] == "user:u0712")["rules"] == 1
    assert client.get("/api/entities/user/u0001").json()["rules"] == []


def test_rule_nodes_cover_every_kind_of_rule():
    scoped = {"body": {"scope": [{"column": "user_id", "value": "u1"}, {"column": "client_ip", "value": "10.0.0.1"}]}}
    assert rule_nodes(scoped) == ["user:u1", "machine:10.0.0.1"]
    assert rule_nodes({"body": {"entity_dim": "system", "entity": "Reporting"}}) == ["system:Reporting"]    # known behaviour
    assert rule_nodes({"body": {"entity_dim": "host", "entity": "wks-1"}}) == ["machine:wks-1"]            # finding vocabulary
    assert rule_nodes({"body": {"entity_dim": "feed", "entity": "FEED-IDP"}}) == ["feed:FEED-IDP"]
    assert rule_nodes({"body": {}}) == []
