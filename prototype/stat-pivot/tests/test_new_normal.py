"""Declaring a "new normal": what it is about, a declared level, working hours by default, and closing the incident."""

import shutil
from datetime import datetime

import pytest

from incident_helpers import USER, make_client
from statpivot.generate import Generator
from statpivot.mock_engine import MockEngine
from statpivot.newnormal import candidates, default_level, rule_applies
from statpivot.scopeadvice import rule_based_advice, validate_advice
from statpivot.scopes import ScopeError, clean_scope, is_people_scope, primary_entity, window_sql
from statpivot.state import StateError, StateStore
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


def _incident_of(store, actor):
    return next(i for i in store.list_incidents(limit=300) if i["actor"] == actor)


# ---------------------------------------------------------------- the vocabulary

def test_scopes_are_validated_and_people_scopes_are_recognised():
    scope = clean_scope([{"column": "user_id", "value": "u1"}, {"column": "client_ip", "value": "10.0.0.1"}])
    assert is_people_scope(scope) and primary_entity(scope) == ("user", "u1")
    assert not is_people_scope(clean_scope([{"column": "system", "value": "Payroll"}]))
    for bad in ([], [{"column": "password", "value": "x"}], [{"column": "user_id", "value": ""}],
                [{"column": "user_id", "value": "a"}, {"column": "user_id", "value": "b"}]):
        with pytest.raises(ScopeError):
            clean_scope(bad)
    # Any combination of the activity's dimensions is allowed: the user, their machine and the application together.
    assert len(clean_scope([{"column": "user_id", "value": "a"}, {"column": "client_ip", "value": "b"},
                            {"column": "system", "value": "c"}])) == 3
    assert window_sql([1, 2], [8, 17]) == "isodow(hour) IN (1, 2) AND hour(hour) BETWEEN 8 AND 17"


def test_the_default_level_is_the_busiest_day_plus_twenty_percent():
    assert default_level(10) == 12 and default_level(9) == 11 and default_level(0) == 1


# ---------------------------------------------------------------- candidates and defaults

@pytest.mark.slow
def test_a_working_hours_user_gets_working_hours_and_the_narrowest_scope(store, entity_map):
    incident = _incident_of(store, "u0712")
    finding = store.get_finding(incident["primary_finding_id"])
    with store.cursor() as con:
        options = candidates(con, finding, entity_map.working_hours)
    assert options[0]["kind"] == "pair" and options[0]["window"] == "working_hours"
    assert {o["kind"] for o in options} >= {"pair", "user_id", "department"}
    assert options[0]["level"] == default_level(finding["value"])      # observed plus 20%
    advice = rule_based_advice(options)
    assert options[advice["choice"]]["kind"] == "pair" and advice["window"] == "working_hours"
    assert advice["question"] is None                                  # nothing is ambiguous


@pytest.mark.slow
def test_night_activity_is_not_called_working_hours_and_the_analyst_is_asked(store, entity_map):
    incident = _incident_of(store, "u0117")
    finding = store.get_finding(incident["primary_finding_id"])
    with store.cursor() as con:
        options = candidates(con, finding, entity_map.working_hours)
    assert options[0]["window"] == "observed" and options[0]["outside_working_hours"]
    advice = rule_based_advice(options)
    assert "rota" in advice["question"]
    department = next(o for o in options if o["kind"] == "department")
    assert "broader than the evidence supports" in department["why"]  # one person: not a department behaviour
    assert next(o for o in options if o["kind"] == "system")["window"] == "all"   # applications: any time


def test_the_model_can_only_choose_among_the_offered_candidates():
    offered = [{"label": "a"}, {"label": "b"}]
    assert validate_advice({"choice": 1, "window": "all", "reason": "r", "question": None, "rationale": "x"}, offered)
    for bad in ({"choice": 5, "window": "all"}, {"choice": -1, "window": "all"}, {"choice": 0, "window": "weekends"},
                {"choice": "0", "window": "all"}, None, "text"):
        assert validate_advice(bad, offered) is None


# ---------------------------------------------------------------- the rule

def test_a_new_normal_needs_a_scope_and_a_level_and_does_not_wipe_history(tmp_path):
    state = StateStore(tmp_path / "s.sqlite")
    scope = [{"column": "user_id", "value": "u1"}]
    anchor = datetime(2026, 11, 13)
    with pytest.raises(StateError):
        state.add_rule("new_normal", {"scope": scope}, "a", anchor)                       # no level
    with pytest.raises(StateError):
        state.add_rule("new_normal", {"scope": scope, "level": 0}, "a", anchor)
    with pytest.raises(StateError):
        state.add_rule("new_normal", {"scope": [], "level": 5}, "a", anchor)
    rule = state.add_rule("new_normal", {"scope": scope, "level": 12, "weekdays": [1, 2, 3, 4, 5], "hours": [8, 17]},
                          "a", anchor, reason="rota")
    assert rule["body"]["entity_dim"] == "user" and rule["body"]["expires"] and rule["body"]["level"] == 12
    known, exclusions = state.trawl_inputs()
    assert known == [] and exclusions == []                 # unlike a baseline reset, it removes no history
    assert [r["rule_id"] for r in state.new_normal_rules()] == [rule["rule_id"]]


def test_working_days_and_hours_are_the_default_wherever_the_activity_was_in_them():
    from statpivot.newnormal import default_window

    inside = {"working_hours": {"covers": 0.95}}
    outside = {"working_hours": {"covers": 0.1}}
    app, person = [{"column": "system", "value": "Payroll"}], [{"column": "user_id", "value": "u1"}]
    assert default_window(app, inside) == "working_hours" and default_window(person, inside) == "working_hours"
    assert default_window(app, outside) == "all" and default_window(person, outside) == "observed"
