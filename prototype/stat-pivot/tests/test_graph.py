"""The entity graph: bounded, thinned, honest about what it left out, and joined up with the findings' vocabulary."""

import shutil

import pytest

from incident_helpers import make_client
from statpivot import graph
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.store import Store
from statpivot.trawl import Trawler


@pytest.fixture(scope="module")
def world(tmp_path_factory, entity_map):
    data_dir = tmp_path_factory.mktemp("data")
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(data_dir / "events.parquet")
    Trawler(entity_map).run(data_dir / "events.parquet", data_dir)
    return data_dir


@pytest.fixture(scope="module")
def store(world, entity_map):
    return Store(world, entity_map)


def _kinds(g):
    out = {}
    for node in g["nodes"]:
        out[node["kind"]] = out.get(node["kind"], 0) + 1
    return out


def test_finding_names_map_onto_graph_kinds_so_nodes_join_up():
    assert graph.finding_node("host", "wks-0412") == graph.finding_node("address", "wks-0412") == "machine:wks-0412"
    assert graph.finding_node("device", "idp-01") == "server:idp-01"
    assert graph.finding_node("user", "u1") == "user:u1" and graph.finding_node("nonsense", "x") is None


@pytest.mark.slow
def test_a_busy_application_never_returns_its_thousands_of_users(store):
    g = store.graph(["system:Identity"], depth=1, cap=60, days=None, rels=None)
    assert len(g["nodes"]) <= 60 and len(g["nodes"]) < 15            # the 2,200 users fold into one node
    assert any(n["kind"] == "group" and n["count"] > 1000 for n in g["nodes"])
    assert g["omitted"]["nodes"] > 0 or any(n["kind"] == "group" for n in g["nodes"])
    assert {"feed", "server"} <= set(_kinds(g))                      # the few, important neighbours are kept


@pytest.mark.slow
def test_the_cap_is_a_hard_limit_and_what_was_left_out_is_reported(store):
    g = store.graph(["system:Document Store"], depth=2, cap=12, days=None, rels=["uses", "runs_on", "arrives_via"])
    assert len(g["nodes"]) <= 12
    assert g["note"] is None or "left out" in g["note"]
    assert store.graph(["system:Document Store"], depth=2, cap=5000, days=None, rels=None)["cap"] <= graph.MAX_CAP


@pytest.mark.slow
def test_hubs_are_shown_but_not_expanded_through(store):
    g = store.graph(["user:u0712"], depth=2, cap=60, days=None, rels=None)
    hubs = {n["id"] for n in g["nodes"] if n.get("hub")}
    assert {"system:Identity", "department:Finance"} <= hubs
    # Two steps from one user through Identity would reach every user; none of those appear.
    assert sum(1 for n in g["nodes"] if n["kind"] == "user") == 1 and len(g["nodes"]) < 15


@pytest.mark.slow
def test_a_new_connection_is_highlighted_and_a_chain_is_one_readable_picture(store):
    chain = next(i for i in store.list_incidents(limit=50) if (i["chain"] or {}).get("scanner"))
    centres = graph.incident_centres(chain)
    assert {"machine:wks-0412", "user:svc-backup"} <= set(centres)
    g = store.graph(centres, depth=2, cap=60, days=None, rels=None)
    assert len(g["nodes"]) <= 60
    assert any(e["recent"] for e in g["edges"])                        # a first-ever connection stands out
    ids = {n["id"] for n in g["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in g["edges"])      # no dangling edges


@pytest.mark.slow
def test_the_estate_view_is_a_few_dozen_nodes(store):
    g = store.estate()
    assert 10 <= len(g["nodes"]) <= 80 and all(n["kind"] != "user" for n in g["nodes"])
    assert {"department", "system", "feed", "server"} <= {n["kind"] for n in g["nodes"]}


@pytest.mark.slow
def test_the_api_serves_graphs_entities_and_search(world, entity_map, tmp_path):
    copy = tmp_path / "data"
    shutil.copytree(world, copy)
    client = make_client(copy, entity_map, tmp_path, MockEngine())
    incident = next(i for i in client.get("/api/incidents").json() if i["actor"] == "u0117")
    g = client.get("/api/graph", params={"incident": incident["incident_id"]}).json()
    assert "user:u0117" in g["centres"] and g["nodes"][0]["open_incidents"] >= 0
    assert next(n for n in g["nodes"] if n["id"] == "user:u0117")["open_incidents"] >= 1     # badge for open incident
    assert client.get("/api/graph").status_code == 422
    assert client.get("/api/graph/estate").json()["nodes"]
    found = client.get("/api/entities", params={"q": "u0117"}).json()
    assert found and found[0]["id"] == "u0117"
    page = client.get("/api/entities/user/u0117").json()
    assert {r["rel"] for r in page["relationships"]} >= {"uses", "uses_machine", "member_of"}
    assert page["incidents"] and client.get("/api/entities/user/nobody").status_code == 404
