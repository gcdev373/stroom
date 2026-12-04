"""Kill-chain stages one at a time, and the fixes for what an analyst hit: the graph's centre parameter, a baseline
requested for a measure that has none, a finding's host matching only one role, and charts with nothing to draw."""

import shutil
from datetime import datetime

import pytest

from incident_helpers import make_client
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine, spec
from statpivot.pivot import PivotSpec, compile_pivot
from statpivot.trawl import Trawler

slow = pytest.mark.slow
STAGES = ("Reconnaissance", "Credential access", "Execution", "Exfiltration", "Detection")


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


def chain_incident(client, key, sub, value):
    for incident in client.get("/api/incidents").json():
        if ((incident.get("chain") or {}).get(key) or {}).get(sub) == value:
            return incident
    raise AssertionError(f"no chain with {key}.{sub} == {value}")


def scan(client):
    return chain_incident(client, "scanner", "host", "wks-0412")


def spray(client):
    return chain_incident(client, "spray", "address", "203.0.113.77")


@slow
def test_five_stages_are_listed_and_only_those_with_something_to_show_are_selectable(client):
    view = client.get(f"/api/incidents/{scan(client)['incident_id']}").json()
    assert [s["stage"] for s in view["stages"]] == list(STAGES)
    assert all(s["seen"] and s["selectable"] for s in view["stages"])
    sprayed = spray(client)
    state = {s["stage"]: (s["seen"], s["selectable"])
             for s in client.get(f"/api/incidents/{sprayed['incident_id']}").json()["stages"]}
    assert state["Credential access"] == (True, True)
    # A spray names no scanner or server: there is nothing to look at, so those stages cannot be opened.
    assert state["Reconnaissance"] == state["Execution"] == state["Exfiltration"] == state["Detection"] == (False, False)
    assert client.get(f"/api/incidents/{sprayed['incident_id']}/stages/Execution").status_code == 404


@slow
def test_every_stage_shows_what_was_seen_why_checks_with_data_and_raw_events(client):
    incident_id = scan(client)["incident_id"]
    for stage in STAGES:
        view = client.get(f"/api/incidents/{incident_id}/stages/{stage}").json()
        assert view["saw"] and view["why"] and view["events"] and view["pivots"], stage
        assert all(not p["error"] and p["row_count"] > 0 for p in view["pivots"]), stage
    recon = client.get(f"/api/incidents/{incident_id}/stages/Reconnaissance").json()
    ports = next(p for p in recon["pivots"] if p["key"] == "recon_ports")
    assert "596 denied" in ports["takeaway"] and "6 allowed" in ports["takeaway"]       # mostly denied: a scan
    assert client.get(f"/api/incidents/{incident_id}/stages/Nonsense").status_code == 404


@slow
def test_the_spray_s_credential_stage_has_its_own_evidence(client):
    sprayed = spray(client)
    view = client.get(f"/api/incidents/{sprayed['incident_id']}/stages/Credential access").json()
    assert view["seen"] and view["checked"] is None and view["saw"] and view["pivots"] and view["events"]
    assert {p["key"] for p in view["pivots"]} >= {"cred_spray", "cred_logons"}


@slow
def test_centre_on_a_node_works_with_one_centre_or_several(client):
    one = client.get("/api/graph", params={"centre": "user:u0117", "depth": 2})
    assert one.status_code == 200 and "user:u0117" in one.json()["centres"]
    many = client.get("/api/graph?centre=user:u0117&centre=system:Payroll&rels=uses&rels=uses_machine")
    assert many.status_code == 200 and {"user:u0117", "system:Payroll"} <= set(many.json()["centres"])
    assert client.get("/api/graph").status_code == 422


@slow
def test_a_baseline_for_distinct_ports_runs_and_says_none_is_kept(client):
    store = client.app.state.service.store
    finding = store.get_finding(scan(client)["primary_finding_id"])
    ask = spec("Distinct ports per hour", "r", "history", [("host", "eq", ["wks-0412"])], -24, 6, "distinct:dest_port",
               [], "hour", compare="baseline", view="timeline")
    run = store.run_pivot(PivotSpec.from_dict(ask), finding)
    assert run["row_count"] > 0 and run["overlay"] is None
    assert "no learned normal is kept" in run["description"]
    # A structural mistake is still refused.
    bad = spec("t", "r", "history", [("host", "eq", ["x"])], -1, 1, "count", ["user"], "hour", compare="baseline")
    with pytest.raises(Exception, match="compare needs no group_by"):
        compile_pivot(PivotSpec.from_dict(bad), client.app.state.service.entity_map, datetime(2026, 11, 12))


@slow
def test_a_finding_s_host_matches_a_machine_whether_it_sent_or_received(client):
    store = client.app.state.service.store
    finding = store.get_finding(scan(client)["primary_finding_id"])
    either = spec("t", "r", "same_time", [("host", "eq", ["srv-fin-01"])], -2, 2, "count", [], "none")
    as_source = spec("t", "r", "same_time", [("src_host", "eq", ["srv-fin-01"])], -2, 2, "count", [], "none")
    both = store.run_pivot(PivotSpec.from_dict(either), finding)["rows"][0]["value"]
    source_only = store.run_pivot(PivotSpec.from_dict(as_source), finding)["rows"][0]["value"]
    assert both > source_only > 0                      # the scan's own connections arrive *at* srv-fin-01
    compiled = compile_pivot(PivotSpec.from_dict(either), client.app.state.service.entity_map, datetime(2026, 11, 12))
    assert "src_host IN" in compiled.sql and "dest_host IN" in compiled.sql
    assert compiled.params.count("srv-fin-01") == 2 and "srv-fin-01" not in compiled.sql      # bound, never inlined


@slow
def test_every_detector_finding_has_a_series_to_draw(client):
    store = client.app.state.service.store
    drawn = 0
    for finding in store.list_findings(include_suppressed=True, limit=300):
        if finding["kind"] in ("port_scan", "spray", "compromise", "rare_command"):
            series = store.series_for_finding(finding)
            assert series["points"] and any(p["value"] for p in series["points"]), finding["kind"]
            drawn += 1
    assert drawn >= 5


@slow
def test_no_automatic_pivot_errors_and_every_charted_one_has_something_to_draw(client):
    for incident in client.get("/api/incidents").json():
        view = client.get(f"/api/incidents/{incident['incident_id']}").json()
        for pivot in view["auto_pivots"]:
            assert not pivot["error"], (incident["headline"], pivot["key"], pivot["error"])
            if pivot["spec"]["view"] != "table":
                assert pivot["rows"] or pivot["overlay"], (incident["headline"], pivot["key"])


@slow
def test_each_stage_has_one_combined_chart_with_the_new_things_flagged(client):
    incident_id = scan(client)["incident_id"]
    charts = {stage: client.get(f"/api/incidents/{incident_id}/stages/{stage}").json()["chart"] for stage in STAGES}
    assert charts["Detection"] is None                      # a single alert: its table says when, a chart would not
    for stage in STAGES[:4]:
        chart = charts[stage]
        assert chart["rows"] and chart["series"] and chart["flag"] and chart["takeaway"], stage
        assert set(chart["flag"]) <= set(chart["series"])
        assert {row["series"] for row in chart["rows"]} == set(chart["series"])
    # Execution: one chart over one window; the five commands never run there before are the flagged ones.
    execution = charts["Execution"]
    assert set(execution["flag"]) == {"certutil", "net", "powershell", "sc", "whoami"}
    # The chart covers only the incident's day, so it shows the two ordinary commands that ran then (the others had run
    # in the weeks before, which the takeaway says) next to the five new ones.
    assert set(execution["series"]) - set(execution["flag"]) == {"nslookup", "systeminfo"}
    assert "5 command(s) had never run on srv-fin-01" in execution["takeaway"]
    # Reconnaissance: a spike of denials in one hour against a quiet background.
    recon = charts["Reconnaissance"]
    assert recon["flag"] == ["denied"] and "636 of them denied" in recon["takeaway"]
    # Exfiltration: the outside address is the flagged series, and there was none in the weeks before.
    exfil = charts["Exfiltration"]
    assert exfil["flag"] == ["203.0.113.200"] and "0 connections outside the estate" in exfil["takeaway"]
    # Credential access: the new source stands out against the usual.
    spray_chart = client.get(f"/api/incidents/{spray(client)['incident_id']}/stages/Credential access").json()["chart"]
    assert "203.0.113.77" in spray_chart["flag"] and "Usually from 10.20.232.113" in spray_chart["takeaway"]
    assert all(row["series"] in spray_chart["series"] for row in spray_chart["rows"])


@slow
def test_the_incident_graph_centres_on_everything_the_chain_is_about_including_where_data_went(client):
    incident = scan(client)
    graph = client.get("/api/graph", params={"incident": incident["incident_id"], "depth": 1, "cap": 30}).json()
    centres = set(graph["centres"])
    assert {"machine:wks-0412", "machine:srv-fin-01", "user:svc-backup", "machine:203.0.113.200"} <= centres
    assert len(graph["nodes"]) <= 30
    assert {n["id"] for n in graph["nodes"] if n["centre"]} == centres      # the UI draws these in full, the rest dimmed


@slow
def test_every_stage_chart_covers_the_same_window_so_the_stages_line_up(client):
    incident = scan(client)
    charts = {stage: client.get(f"/api/incidents/{incident['incident_id']}/stages/{stage}").json()["chart"]
              for stage in STAGES[:4]}
    first = charts["Reconnaissance"]
    # The incident's own window, in whole hours (it is under two days long), and identical for every stage.
    assert first["window"] == {"start": incident["start"].replace(" ", "T"), "end": incident["end"].replace(" ", "T")} \
        or first["window"]["start"].startswith(incident["start"][:10])
    assert first["grain"] == "hour" and len(first["buckets"]) == 24
    for stage, chart in charts.items():
        assert chart["buckets"] == first["buckets"] and chart["grain"] == first["grain"] and chart["window"] == first["window"], stage
        assert {row["bucket"] for row in chart["rows"]} <= set(chart["buckets"]), stage      # nothing outside the axis
    # What happened when is now readable across the charts: the scan, then the logon, then the commands.
    def peak(chart, series=None):
        by_hour = {}
        for row in chart["rows"]:
            if series is None or row["series"] in series:
                by_hour[row["bucket"]] = by_hour.get(row["bucket"], 0) + row["value"]
        return max(by_hour, key=by_hour.get)
    assert peak(first, ["denied"]).endswith("T21:00:00")
    assert peak(charts["Credential access"], ["wks-0412 (failed)"]).endswith("T22:00:00")
    assert peak(charts["Execution"], charts["Execution"]["flag"]).endswith("T22:00:00")
    # The history that used to stretch the axis is still used, but only for the sentence.
    assert "5 others had run there before" in charts["Execution"]["takeaway"]
    assert "In the 21 days before it made 0 connections" in charts["Exfiltration"]["takeaway"]
