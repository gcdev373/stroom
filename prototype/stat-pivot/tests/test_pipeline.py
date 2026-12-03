"""End to end: generate the synthetic world, trawl it, and check every planted story is found and ranked."""

from datetime import timedelta

import duckdb
import pytest

from statpivot import world
from statpivot.generate import Generator, to_event_logging
from statpivot.trawl import Exclusion, Trawler

INCIDENT_TOP_N = 10


@pytest.fixture(scope="module")
def built(tmp_path_factory, entity_map):
    data_dir = tmp_path_factory.mktemp("data")
    generator = Generator(seed=7)
    generator.run()
    generator.write_parquet(data_dir / "events.parquet")
    result = Trawler(entity_map).run(data_dir / "events.parquet", data_dir)
    return data_dir, result


def _findings(data_dir, where="TRUE"):
    con = duckdb.connect()
    cursor = con.execute(f"SELECT * FROM '{data_dir / 'findings.parquet'}' WHERE {where} ORDER BY rank")
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


@pytest.mark.slow
def test_findings_list_is_short(built):
    _, result = built
    assert result.report["findings_per_eval_day"] <= 5
    assert result.report["dense_points"] > result.report["series"]
    assert result.report["zero_filled_points"] > 0


@pytest.mark.slow
@pytest.mark.parametrize("story", world.stories(), ids=lambda story: story.key)
def test_every_planted_story_is_found_in_the_top_findings(built, story):
    data_dir, _ = built
    expected = story.expected_finding
    if expected["measure"] == "new_system":
        # A brand-new system is not a finding (it has no history to deviate from); it is listed for review.
        listed = duckdb.connect().execute(
            f"SELECT system FROM '{data_dir / 'new_systems.parquet'}' WHERE status = 'new'").fetchall()
        assert {name for (name,) in listed} >= set(story.related), listed
        return
    # A story is found when a finding for its entity sits in an incident that a person would be shown: raw finding
    # ranks are a poor guide once one event produces many findings, so check the incident's concern and rank.
    con = duckdb.connect()
    rows = con.execute(f"""
        SELECT i.rank, i.concern_level, f.bucket FROM '{data_dir / 'findings.parquet'}' f
        JOIN '{data_dir / 'finding_incident.parquet'}' fi USING (finding_id)
        JOIN '{data_dir / 'incidents.parquet'}' i USING (incident_id)
        WHERE f.entity_dim = ? AND f.entity = ?""", [expected["entity_dim"], expected["entity"]]).fetchall()
    matches = [(rank, level) for rank, level, bucket in rows
               if story.start - timedelta(days=1) <= bucket <= story.end + timedelta(days=1)
               and rank <= INCIDENT_TOP_N and level >= 3]
    assert matches, f"{story.key} is not in an incident in the top {INCIDENT_TOP_N} with concern 3 or more: {rows}"


@pytest.mark.slow
def test_feed_outage_qualifies_dependent_findings(built):
    data_dir, _ = built
    identity = _findings(data_dir, "entity = 'Identity' AND kind = 'drop'")
    assert identity and all(finding["source_health"] == "degraded" for finding in identity)
    assert all("FEED-IDP:silent" in finding["degraded_feeds"] for finding in identity)


@pytest.mark.slow
def test_source_health_marks_silent_and_late_hours(built):
    data_dir, _ = built
    con = duckdb.connect()
    statuses = dict(con.execute(
        f"SELECT feed || ':' || status, count(*) FROM '{data_dir / 'source_health.parquet'}' "
        "WHERE status <> 'ok' GROUP BY 1").fetchall())
    assert statuses.get("FEED-IDP:silent") == 6
    assert statuses.get("FEED-APPS:late", 0) >= 3


@pytest.mark.slow
def test_known_behaviour_rule_suppresses_within_ceiling_and_resurfaces_above(entity_map, built, tmp_path):
    data_dir, _ = built
    spike = world.stories()[0]
    rule = {"rule_id": "r1", "entity_dim": "system", "entity": "Reporting",
            "measure": "distinct_user", "kind": "spike", "valid_from": str(spike.start - timedelta(days=1))}
    suppressed = Trawler(entity_map).run(data_dir / "events.parquet", tmp_path / "a",
                                         rules=[dict(rule, ceiling=2500)])
    assert suppressed.report["findings_by_status"].get("suppressed", 0) >= 1
    exceeded = Trawler(entity_map).run(data_dir / "events.parquet", tmp_path / "b",
                                       rules=[dict(rule, ceiling=500)])
    assert exceeded.report["findings_by_status"].get("rule_exceeded", 0) >= 1


@pytest.mark.slow
def test_baseline_exclusion_removes_the_spike_from_normal(entity_map, built, tmp_path):
    data_dir, _ = built
    spike = world.stories()[0]
    day = spike.start.replace(hour=0)
    exclusion = Exclusion("system", "Reporting", day, day + timedelta(days=1))
    Trawler(entity_map, exclusions=[exclusion]).run(data_dir / "events.parquet", tmp_path)
    con = duckdb.connect()
    excluded_point, after = con.execute(f"""
        SELECT max(CASE WHEN bucket = TIMESTAMP '{day}' THEN excluded END),
               max(CASE WHEN bucket = TIMESTAMP '{day + timedelta(days=7)}' THEN expected END)
        FROM '{tmp_path / 'stats.parquet'}'
        WHERE grain = 'day' AND entity = 'Reporting' AND action = 'View' AND measure = 'distinct_user'""").fetchone()
    assert excluded_point is True
    assert after is None or after < 400  # the 1,800 spike day did not leak into the following baseline


def test_rows_render_as_event_logging_events():
    generator = Generator(seed=1, users=40, weeks=1)
    generator.run()
    row = dict(zip(
        ["event_id", "event_time", "receipt_time", "feed", "generator", "system_name", "system_environment",
         "device_host", "device_site", "client_ip", "user_id", "user_department", "action", "type_id",
         "object_type", "object_name", "outcome_success", "description"], generator.rows[0]))
    event = to_event_logging(row)
    assert event["EventSource"]["User"]["Id"] == row["user_id"]
    assert event["EventDetail"]["TypeId"] == row["type_id"]
    assert row["action"] in event["EventDetail"]
    assert event["EventTime"]["TimeCreated"].endswith("Z")


def test_generation_is_repeatable():
    first, second = Generator(seed=3, users=60, weeks=1), Generator(seed=3, users=60, weeks=1)
    first.run()
    second.run()
    assert first.rows == second.rows


def test_generation_is_repeatable_across_processes():
    # Separate interpreters get different string-hash seeds, which catches any iteration over sets.
    import os
    import subprocess
    import sys

    code = ("import hashlib; from statpivot.generate import Generator; g = Generator(seed=3, users=80, weeks=1); "
            "g.run(); print(hashlib.sha256(repr(g.rows).encode()).hexdigest())")
    digests = set()
    for hash_seed in ("1", "2"):
        env = dict(os.environ, PYTHONHASHSEED=hash_seed)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, env=env,
                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        digests.add(out.stdout.strip())
    assert len(digests) == 1, "the same seed must give identical data in every process"
