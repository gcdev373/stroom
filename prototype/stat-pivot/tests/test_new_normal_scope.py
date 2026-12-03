"""A new normal is narrow: another machine, another person or other hours are not covered, and a bigger event alerts."""

from test_new_normal_flow import client, open_session, world  # noqa: F401 - fixtures

import pytest

from incident_helpers import USER
from statpivot.newnormal import rule_applies

WORKING = {"weekdays": [1, 2, 3, 4, 5], "hours": [8, 17], "valid_from": "2026-01-01T00:00:00",
           "expires": "2027-01-01T00:00:00"}


def _finding_and_pair(client, actor):
    incident, sid = open_session(client, actor)
    options = client.get(f"/api/sessions/{sid}/new-normal", headers=USER).json()
    pair = options["candidates"][options["advice"]["choice"]]
    return options, pair, client.app.state.service.store.get_finding(incident["primary_finding_id"])


@pytest.mark.slow
def test_the_rule_is_narrow_and_a_bigger_event_still_alerts(client):
    _, pair, finding = _finding_and_pair(client, "u0712")
    rule = {"scope": pair["scope"], "level": pair["level"], **WORKING}
    with client.app.state.service.store.cursor() as con:
        assert rule_applies(con, finding, rule) == "suppressed"
        # Above the declared level it resurfaces, marked as exceeding the rule.
        assert rule_applies(con, finding, {**rule, "level": 1}) == "rule_exceeded"
        # The same user from another machine is not covered.
        other = [{"column": "user_id", "value": "u0712"}, {"column": "client_ip", "value": "10.99.99.99"}]
        assert rule_applies(con, finding, {**rule, "scope": other}) is None
        # A different person is not covered either.
        assert rule_applies(con, finding, {**rule, "scope": [{"column": "user_id", "value": "u0001"}]}) is None
        # A window that does not contain the activity does not cover it (this activity was in working hours).
        assert rule_applies(con, finding, {**rule, "hours": [0, 5]}) is None
        # Outside the rule's validity period nothing is covered.
        assert rule_applies(con, finding, {**rule, "expires": "2026-11-01T00:00:00"}) is None


@pytest.mark.slow
def test_night_activity_is_only_covered_by_a_rule_that_names_those_hours(client):
    options, chosen, finding = _finding_and_pair(client, "u0117")
    assert options["advice"]["question"] and "rota" in options["advice"]["question"]
    base = {"scope": chosen["scope"], "level": chosen["level"], "valid_from": "2026-01-01T00:00:00",
            "expires": "2027-01-01T00:00:00"}
    with client.app.state.service.store.cursor() as con:
        assert rule_applies(con, finding, {**base, "weekdays": [1, 2, 3, 4, 5], "hours": [8, 17]}) is None
        seen = chosen["windows"]["observed"]
        assert rule_applies(con, finding, {**base, "weekdays": seen["weekdays"], "hours": seen["hours"]}) == "suppressed"
