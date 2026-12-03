"""Event-type health: a system that keeps running but stops (or mostly stops) sending one kind of event."""

import json
from datetime import timedelta

import duckdb
import pytest

from statpivot import world as planted
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.trawl import Trawler


@pytest.fixture(scope="module")
def trawled(tmp_path_factory, entity_map):
    data_dir = tmp_path_factory.mktemp("data")
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(data_dir / "events.parquet")
    Trawler(entity_map).run(data_dir / "events.parquet", data_dir)
    return data_dir


def _rows(data_dir, sql, params=None):
    return duckdb.connect().execute(sql.replace("{D}", str(data_dir)), params or []).fetchall()


def _incidents(data_dir):
    return [json.loads(doc) for (doc,) in _rows(data_dir, "SELECT doc FROM '{D}/incidents.parquet' ORDER BY rank")]


@pytest.mark.slow
def test_a_missing_event_type_is_found_even_though_the_system_and_feed_look_healthy(trawled):
    story = next(s for s in planted.stories() if s.key == "search_gone_quiet")
    found = _rows(trawled, "SELECT bucket, value, expected FROM '{D}/findings.parquet' WHERE kind = 'event_quiet' "
                           "AND entity = 'HR Portal' AND action = 'Search'")
    assert len(found) == 1
    bucket, value, expected = found[0]
    assert abs(bucket - story.start) <= timedelta(hours=2)        # the run starts when the events stopped
    assert value == 0 and expected >= 100                         # it is the baseline that makes it significant
    # The system and its feed kept sending, so neither is reported as unhealthy.
    assert not _rows(trawled, "SELECT 1 FROM '{D}/source_health.parquet' WHERE status = 'silent' AND "
                              "feed = 'FEED-APPS'")


@pytest.mark.slow
def test_the_incident_says_what_we_cannot_see_and_what_is_still_arriving(trawled):
    doc = next(d for d in _incidents(trawled) if d["primary"]["kind"] == "event_quiet"
               and d["primary"]["entity"] == "HR Portal")
    assert doc["category"] == "data_source"
    assert "no Search events" in doc["headline"] and "HR Portal" in doc["headline"]
    health = doc["event_health"]
    assert "View" in health["still_sending"]                       # the rest of the system is fine
    assert health["items"][0]["ongoing"] and health["items"][0]["last_seen"]
    assert any("not absence of activity" in fact for fact in doc["facts"])
    assert doc["finding_count"] == 1                               # the system, device and feed drops are folded in


@pytest.mark.slow
def test_a_collapsed_but_not_silent_event_type_is_found_and_stays_one_incident(trawled):
    docs = [d for d in _incidents(trawled) if d["primary"]["entity"] == "Payroll"
            and d["primary"]["kind"] in ("event_drop", "event_quiet")]
    assert len(docs) == 1 and docs[0]["category"] == "data_source"
    assert "Export" in docs[0]["headline"]


@pytest.mark.slow
def test_quiet_nights_weekends_and_rare_event_types_raise_nothing(trawled):
    flagged = {(entity, action) for entity, action in _rows(
        trawled, "SELECT entity, action FROM '{D}/findings.parquet' WHERE kind IN ('event_quiet', 'event_drop')")}
    assert flagged == {("HR Portal", "Search"), ("Payroll", "Export")}, flagged


@pytest.mark.slow
def test_the_automatic_pivots_show_what_still_arrives_and_when_the_event_type_went(trawled, entity_map, tmp_path):
    from incident_helpers import make_client

    client = make_client(trawled, entity_map, tmp_path, MockEngine())
    incident = next(i for i in client.get("/api/incidents").json() if "no Search events" in i["headline"])
    view = client.get(f"/api/incidents/{incident['incident_id']}").json()
    pivots = {p["key"]: p for p in view["auto_pivots"]}
    assert list(pivots) == ["still_arriving", "event_history", "which_hosts", "what_changed"]
    assert all(not p["error"] for p in pivots.values())
    # What still arrives: the other event types of the system, not Search.
    assert {"View"} <= {row.get("action") for row in pivots["still_arriving"]["rows"]}
    # How long it has been gone: the takeaway counts the missing days and names the last normal day.
    assert "Absent or far below normal" in pivots["event_history"]["takeaway"]
    assert "2026-11-11" in pivots["event_history"]["takeaway"]
    assert view["incident"]["event_health"]["system"] == "HR Portal"


@pytest.mark.slow
def test_no_event_health_finding_for_a_system_that_went_wholly_quiet(trawled):
    """Identity's feed outage is a feed finding; its action series must not also be reported one by one."""
    assert not _rows(trawled, "SELECT 1 FROM '{D}/findings.parquet' WHERE kind IN ('event_quiet', 'event_drop') "
                              "AND entity = 'Identity'")
