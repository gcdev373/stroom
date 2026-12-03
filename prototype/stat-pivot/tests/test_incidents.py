"""Contributors, shape, incident grouping, categories and concern ordering, checked against the planted stories."""

import json
from datetime import datetime

import duckdb
import pytest

from statpivot.contrib import off_hours_score, shape_of
from statpivot.generate import Generator
from statpivot.incidents import concern_level
from statpivot.trawl import Trawler


@pytest.fixture(scope="module")
def trawled(tmp_path_factory, entity_map):
    data_dir = tmp_path_factory.mktemp("data")
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(data_dir / "events.parquet")
    result = Trawler(entity_map).run(data_dir / "events.parquet", data_dir)
    con = duckdb.connect()
    cursor = con.execute(f"SELECT * FROM '{data_dir / 'incidents.parquet'}' ORDER BY rank")
    names = [column[0] for column in cursor.description]
    incidents = []
    for row in cursor.fetchall():
        record = dict(zip(names, row))
        record["doc"] = json.loads(record["doc"])
        incidents.append(record)
    return data_dir, result, incidents


def _find(incidents, **expected):
    return next(i for i in incidents if all(i["doc"].get(k) == v for k, v in expected.items()))


def _reporting(incidents):
    return next(i for i in incidents if i["doc"]["primary"]["entity"] == "Reporting")


# ---------------------------------------------------------------- pure statistics

def test_shape_of_classifies_who_is_involved():
    assert shape_of(1, 1.0, 2) == "one_actor"           # one user is one actor however little they did
    assert shape_of(2, 0.7, 40) == "one_actor"
    assert shape_of(9, 0.12, 40) == "few_actors"
    assert shape_of(1800, 0.004, 3000) == "broad"
    assert shape_of(5, 0.3, 2) == "minor"


def test_off_hours_score_needs_history_and_measures_rarity():
    working = {hour: 10 for hour in range(8, 18)}
    assert off_hours_score(working, [2, 3]) == 1.0       # never active at those hours
    assert off_hours_score(working, [9, 10]) < 0.1       # their normal hours
    assert off_hours_score({9: 3}, [2]) == 0.0           # too little history to say anything


def test_concern_levels_use_a_shared_scale():
    assert [concern_level(s) for s in (0, 11.9, 12, 30, 50, 90)] == [1, 1, 2, 3, 4, 5]


# ---------------------------------------------------------------- the planted stories, with no pivots needed

@pytest.mark.slow
def test_night_exports_are_an_actor_story_with_no_pivot_needed(trawled):
    _, _, incidents = trawled
    doc = _find(incidents, actor="u0117")["doc"]
    assert doc["category"] == "security" and doc["shape"] == "one_actor"
    assert doc["evidence"]["top_share"] == 1.0 and doc["evidence"]["distinct_users"] == 1
    assert doc["evidence"]["off_hours_score"] >= 0.6
    assert doc["evidence"]["objects_peers_never_touch"] >= 10
    assert "u0117" in doc["headline"] and "28 exports" in doc["headline"] and "Document Store" in doc["headline"]
    # the system-level "new object" findings were folded into this incident, not listed separately
    assert doc["finding_count"] >= 5
    assert not any(i["doc"]["primary"]["entity"] == "Document Store" for i in incidents)


@pytest.mark.slow
def test_reporting_spike_is_a_broad_service_usage_incident(trawled):
    _, _, incidents = trawled
    doc = _reporting(incidents)["doc"]
    assert doc["shape"] == "broad" and doc["category"] == "service_usage"
    assert doc["distinct_users"] > 1500 and doc["top_share"] < 0.01
    assert doc["actor"] is None
    assert doc["finding_count"] >= 5                       # system, hosts, feed and new object grouped together


@pytest.mark.slow
def test_feed_problems_are_data_source_incidents_and_other_incidents_are_not_merged_in(trawled):
    _, _, incidents = trawled
    feeds = [i["doc"] for i in incidents if i["doc"]["category"] == "data_source"]
    # The three feed problems, plus the two event-type health stories (a system running but missing an event type).
    assert {d["primary"]["entity"] for d in feeds} == {"FEED-IDP", "FEED-APPS", "FEED-NET", "Payroll", "HR Portal"}
    reporting = _reporting(incidents)["doc"]
    assert not any(e in reporting["systems"] for e in ("Identity",))


@pytest.mark.slow
def test_payroll_new_event_type_is_operational_change(trawled):
    _, _, incidents = trawled
    doc = next(i["doc"] for i in incidents
               if i["doc"]["primary"]["entity"] == "Payroll" and i["doc"]["primary"]["kind"] == "new_value")
    assert doc["category"] == "operational_change"
    assert "BulkAmendPayment" in doc["headline"]


@pytest.mark.slow
def test_ordering_puts_the_concerning_actor_above_noise(trawled):
    _, _, incidents = trawled
    top_two = [i["doc"] for i in incidents[:2]]
    assert any(d["actor"] == "u0117" and d["concern_level"] >= 4 for d in top_two)
    noise = [i for i in incidents if i["concern_level"] <= 2]
    assert noise and all(i["rank"] > 2 for i in noise)
    levels = [i["concern_score"] for i in incidents]
    assert levels == sorted(levels, reverse=True)


@pytest.mark.slow
def test_incidents_are_far_fewer_than_findings_and_categories_are_valid(trawled, entity_map):
    _, result, incidents = trawled
    assert result.report["incidents"] < result.report["findings"] / 3
    assert {i["category"] for i in incidents} <= set(entity_map.categories)
    every = {fid for i in incidents for fid in i["doc"]["finding_ids"]}
    assert len(every) == result.report["findings"]         # every finding belongs to exactly one incident


@pytest.mark.slow
def test_contribution_table_is_sparse_and_bounded(trawled):
    data_dir, result, _ = trawled
    rows = result.report["contrib_rows"]
    assert 100_000 < rows < 400_000                         # non-zero cells only, not a zero-filled cube
    dense = 21 * 2400 * 42 * 179
    assert rows < dense / 1000


def test_night_story_precedes_the_evaluation_window_start():
    # sanity check on the story definition itself
    from statpivot import world
    story = next(s for s in world.stories() if s.key == "night_exports")
    assert story.start.hour == 2 and story.end.hour == 3 and story.start.weekday() == 5
    assert story.start > datetime(2026, 11, 1)
