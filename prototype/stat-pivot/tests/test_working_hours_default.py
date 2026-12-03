"""Working hours are the default window for benign behaviour that people initiate."""

from datetime import datetime

import pytest

from incident_helpers import USER
from statpivot.config import load_config
from statpivot.mock_engine import MockEngine
from statpivot.service import TriageService


@pytest.fixture()
def service(entity_map, tmp_path):
    config = load_config({"STATPIVOT_DATA_DIR": str(tmp_path / "data"), "STATPIVOT_STATE_DB": str(tmp_path / "s.sqlite"),
                          "STATPIVOT_AUDIT_DIR": str(tmp_path / "audit")})
    service = TriageService.__new__(TriageService)          # only the entity map is needed for this default
    service.entity_map = entity_map
    return service


def _draft(decision="benign_expected", **rule):
    return {"decision": decision, "rationale": "x", "rule": {"weekdays": None, "hours": None, **rule}}


def _finding(entity_dim="user", kind="spike", grain="hour"):
    return {"entity_dim": entity_dim, "kind": kind, "grain": grain}


def test_a_person_s_benign_behaviour_defaults_to_working_hours(service, entity_map):
    draft = _draft()
    service._default_working_hours(_finding(), draft)
    assert draft["rule"]["weekdays"] == entity_map.working_hours["weekdays"] == [1, 2, 3, 4, 5]
    assert draft["rule"]["hours"] == [8, 17]


def test_a_daily_finding_gets_weekdays_only_because_a_day_has_no_hour(service):
    draft = _draft()
    service._default_working_hours(_finding(grain="day"), draft)
    assert draft["rule"]["weekdays"] == [1, 2, 3, 4, 5] and draft["rule"]["hours"] is None


@pytest.mark.parametrize("finding, draft", [
    (_finding(entity_dim="system"), _draft()),                       # a server or application is not working hours
    (_finding(entity_dim="feed"), _draft()),
    (_finding(kind="off_hours"), _draft()),                          # a window that would cover nothing
    (_finding(), _draft(weekdays=[6, 7])),                           # the analyst or model already chose a window
    (_finding(), _draft(hours=[0, 5])),
    (_finding(), _draft(decision="benign_one_off")),                 # only a known-behaviour rule has a window
])
def test_it_is_left_alone_when_it_would_be_wrong_or_already_chosen(service, finding, draft):
    before = dict(draft["rule"])
    service._default_working_hours(finding, draft)
    assert draft["rule"] == before
