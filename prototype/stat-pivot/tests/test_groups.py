"""An analyst can say "these findings are one incident" (or "this one is not part of that"). The grouping is exact,
survives a re-trawl, keeps a title the analyst can change, can be dissolved, closes nothing, and leaves the automatic
grouping of everything else alone."""

import shutil

import pytest

from incident_helpers import USER, make_client
from statpivot.generate import Generator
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


def _incident(client, text):
    return next(i for i in client.get("/api/incidents").json() if text in i["headline"])


def _full(client, incident_id):
    return client.get(f"/api/incidents/{incident_id}").json()["incident"]


def _group(client, ids, title=None):
    return client.post("/api/groups", headers=USER, json={"finding_ids": ids, "title": title})


@slow
def test_findings_from_two_incidents_become_one_incident_with_the_analysts_title(client):
    attack, payroll = _incident(client, "scanned"), _incident(client, "Payroll is sending far fewer")
    ids = [attack["primary_finding_id"], payroll["primary_finding_id"]]
    made = _group(client, ids, "Attack on wks-0412 and the payroll dip")
    assert made.status_code == 200 and made.json()["incident_id"] == made.json()["group_id"]
    joined = _full(client, made.json()["group_id"])
    assert set(ids) <= set(joined["finding_ids"]) and joined["headline"] == "Attack on wks-0412 and the payroll dip"
    assert joined["group"]["members"] == 2 and joined["group"]["user"] == "analyst1"
    assert joined["group"]["auto_headline"]                       # the system's own headline is kept for reference


@slow
def test_the_grouping_is_exact_so_the_findings_left_behind_do_not_come_with_it(client):
    attack = _incident(client, "scanned")
    assert attack["finding_count"] > 10
    one = attack["finding_ids"][3]
    made = _group(client, [one], "Just this one").json()
    alone = _full(client, made["group_id"])
    assert alone["finding_ids"] == [one] and alone["finding_count"] == 1
    rest = next(i for i in client.get("/api/incidents").json() if one not in i["finding_ids"] and "scanned" in i["headline"])
    assert rest["finding_count"] == attack["finding_count"] - 1


@slow
def test_a_grouping_survives_a_retrawl_and_keeps_its_id(client):
    attack, payroll = _incident(client, "scanned"), _incident(client, "Payroll is sending far fewer")
    ids = [attack["primary_finding_id"], payroll["primary_finding_id"]]
    group_id = _group(client, ids, "Kept across trawls").json()["group_id"]
    assert client.post("/api/retrawl", headers=USER).status_code == 200
    again = _full(client, group_id)
    assert set(ids) <= set(again["finding_ids"]) and again["headline"] == "Kept across trawls"


@slow
def test_the_title_can_be_changed_and_the_group_dissolved(client):
    attack = _incident(client, "scanned")
    ids = attack["finding_ids"][:2]
    group_id = _group(client, ids, "First name").json()["group_id"]
    assert client.patch(f"/api/groups/{group_id}", headers=USER, json={"title": "Second name"}).status_code == 200
    assert _full(client, group_id)["headline"] == "Second name"
    client.patch(f"/api/groups/{group_id}", headers=USER, json={"title": ""})
    assert _full(client, group_id)["headline"] == _full(client, group_id)["group"]["auto_headline"]
    assert client.delete(f"/api/groups/{group_id}", headers=USER).status_code == 200
    assert client.get(f"/api/incidents/{group_id}").status_code == 404
    assert any(i["finding_count"] == attack["finding_count"] for i in client.get("/api/incidents").json()
               if "scanned" in i["headline"])                     # back to the automatic grouping


@slow
def test_grouping_moves_a_finding_out_of_an_earlier_group_and_drops_one_left_empty(client):
    ids = _incident(client, "scanned")["finding_ids"]
    first = _group(client, ids[:2], "A").json()
    second = _group(client, ids[1:3], "B").json()
    assert first["group_id"] in second["changed"]
    assert _full(client, first["group_id"])["finding_ids"] == [ids[0]] or ids[0] in _full(client, first["group_id"])["finding_ids"]
    only = _group(client, [ids[0]], "C").json()
    assert first["group_id"] in only["changed"] and client.get(f"/api/incidents/{first['group_id']}").status_code == 404


@slow
def test_grouping_closes_nothing_and_unknown_or_closed_findings_are_refused(client):
    attack = _incident(client, "scanned")
    _group(client, attack["finding_ids"][:2], "Not closed")
    assert client.get("/api/closed").json() == []
    assert _group(client, ["no-such-finding"]).status_code == 404
    assert client.post("/api/groups", headers=USER, json={"finding_ids": []}).status_code == 422
    assert client.post("/api/groups", json={"finding_ids": ["x"]}).status_code == 401


@slow
def test_the_entity_page_marks_a_grouped_incident_so_grouping_again_can_warn(client):
    attack = _incident(client, "scanned")
    made = _group(client, attack["finding_ids"][:3], "Marked").json()
    page = client.get("/api/entity-views/machine/wks-0412").json()
    grouped = [g for g in page["groups"] if g["grouped"]]
    assert [g["grouped"]["group_id"] for g in grouped] == [made["group_id"]]
    assert grouped[0]["headline"] == "Marked" and grouped[0]["grouped"]["user"] == "analyst1"
    assert any(g["grouped"] is None for g in page["groups"])       # the rest of the attack is still automatic

