"""A finding's 'host' and 'address' are accepted as filters and translated to the entity map's src_host and src_ip."""

from datetime import datetime

import pytest

from statpivot.pivot import PivotError, PivotSpec, canonical_dimension, compile_pivot


def _spec(**fields):
    base = {"title": "t", "filters": [], "window": {"anchor": "finding", "from_hours": -1, "to_hours": 1},
            "measure": "count", "group_by": [], "time_grain": "none"}
    return PivotSpec.from_dict({**base, **fields})


def test_aliases_translate_in_filters_group_by_and_measures():
    spec = _spec(filters=[{"dim": "address", "op": "eq", "values": ["203.0.113.77"]},
                          {"dim": "host", "op": "in", "values": ["wks-0412"]}],
                 group_by=["address", "host"], measure="distinct:host")
    assert [item.dim for item in spec.filters] == ["src_ip", "host"]      # host matches a machine in either role
    assert spec.group_by == ["src_ip", "src_host"]
    assert spec.measure == "distinct:src_host"


def test_the_real_names_still_work_and_unknown_ones_are_still_rejected(entity_map):
    assert canonical_dimension("src_ip") == "src_ip" and canonical_dimension("user") == "user"
    compile_pivot(_spec(filters=[{"dim": "src_ip", "op": "eq", "values": ["x"]}]), entity_map, datetime(2026, 11, 11))
    with pytest.raises(PivotError, match="Unknown filter dimension 'password'"):
        compile_pivot(_spec(filters=[{"dim": "password", "op": "eq", "values": ["x"]}]), entity_map,
                      datetime(2026, 11, 11))


def test_an_aliased_spec_compiles_to_the_right_column_with_bound_values(entity_map):
    compiled = compile_pivot(_spec(filters=[{"dim": "address", "op": "eq", "values": ["x' OR '1'='1"]}],
                                   group_by=["host"]), entity_map, datetime(2026, 11, 11))
    assert "src_ip = ?" in compiled.sql and "src_host" in compiled.sql
    assert "x' OR '1'='1" not in compiled.sql and "x' OR '1'='1" in compiled.params
