"""The sentences about what a rule tolerates: activity is *by*, *from* or *against* something, never done *by* an
application, and a dimension left open is said to be open. No generated world is needed."""

from statpivot.words import explain, explain_outcome, explain_rule, when_words

USER = {"column": "user_id", "value": "u0018"}
APP = {"column": "system", "value": "HR Portal"}
MACHINE = {"column": "client_ip", "value": "10.1.2.3"}
OFFERED = ["user_id", "client_ip", "system"]


def test_an_application_is_what_the_activity_is_against_not_what_does_it():
    said = explain([APP], OFFERED, "searches", 6)
    assert "against HR Portal" in said["tolerated"] and "HR Portal doing" not in said["tolerated"]
    assert said["tolerated"] == "up to 6 searches a day by anyone, from any machine, against HR Portal, at any time"
    assert "against any other application" in said["still_alerts"]


def test_a_user_and_the_application_are_both_named_and_the_machine_is_said_to_be_open():
    said = explain([USER, APP], OFFERED, "searches", 6, weekdays=[3], hours=[7, 15])
    assert said["tolerated"] == "up to 6 searches a day by u0018, from any machine, against HR Portal, on Wednesdays, 07:00-15:59"
    assert "by anyone else" in said["still_alerts"] and "against any other application" in said["still_alerts"]


def test_unticking_a_dimension_changes_the_sentence():
    with_app = explain([USER, APP], OFFERED, "searches", 6)["tolerated"]
    without = explain([USER], OFFERED, "searches", 6)["tolerated"]
    assert "against HR Portal" in with_app and "against any application" in without


def test_a_feed_is_said_in_the_same_grammar():
    feed = [{"column": "feed", "value": "FEED-NET"}]
    late = explain(feed, ["feed"], "events", 1800, "delay", "hour", [4], None)
    assert late["tolerated"] == "events from the feed FEED-NET arriving up to 30 minutes late, on Thursdays"
    assert late["still_alerts"].startswith("anything arriving later than that")
    low = explain(feed, ["feed"], "events", 300, "floor", "hour")
    assert low["tolerated"].startswith("at least 300 events an hour from the feed FEED-NET")


def test_days_are_said_as_a_run_when_they_are_one():
    assert when_words([1, 2, 3, 4, 5], [8, 17]) == "on Monday to Friday, 08:00-17:59"
    assert when_words([1, 3], None) == "on Mondays, Wednesdays"
    assert when_words(None, None) == "at any time"


def test_stored_rules_read_the_same_way():
    new_normal = {"scope": [USER, APP], "level": 6, "action": "Search", "weekdays": [3], "hours": [7, 15]}
    assert explain_rule("new_normal", new_normal) == (
        "New normal: up to 6 searches a day by u0018, against HR Portal, on Wednesdays, 07:00-15:59")
    known = {"entity_dim": "system", "entity": "HR Portal", "ceiling": 40, "action": "Search"}
    assert explain_rule("known_behaviour", known) == "Known behaviour: up to 40 searches against HR Portal, at any time"


def test_the_other_outcomes_say_what_they_tolerate_and_what_still_alerts():
    finding = {"entity_dim": "system", "entity": "HR Portal", "action": "Search", "measure": "count", "grain": "day",
               "bucket": "2026-11-11T00:00:00", "value": 30}
    expected = explain_outcome(finding, "benign_expected", {"ceiling": 42, "weekdays": [1, 2, 3, 4, 5]})
    assert expected["tolerated"] == "up to 42 searches a day against HR Portal, on Monday to Friday"
    assert "against any other application" in expected["still_alerts"]
    one_off = explain_outcome(finding, "benign_one_off", {})
    assert "left out of what 'normal' is learned from" in one_off["tolerated"] and "against HR Portal" in one_off["tolerated"]
    quality = explain_outcome({**finding, "entity_dim": "feed", "entity": "FEED-IDP"}, "data_quality", {})
    assert "FEED-IDP" in quality["tolerated"] and "cannot see" in quality["tolerated"]
    watch = explain_outcome(finding, "escalate", {})["still_alerts"]
    assert "watch note" in watch and "application HR Portal" in watch and "does not raise an alert by itself" in watch


def test_a_department_is_who_so_it_is_not_also_by_anyone():
    said = explain([{"column": "department", "value": "Sales"}], OFFERED, "exports", 34)
    assert said["tolerated"] == "up to 34 exports a day by people in Sales, from any machine, against any application, at any time"
