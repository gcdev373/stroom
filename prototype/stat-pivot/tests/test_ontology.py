"""The ontology is inferred from the schema; curation is small and validated against it."""

import pytest
import yaml

from statpivot.ontology import CurationError, build_entity_map, build_ontology


def test_schema_roles_and_actions_are_inferred(schema_dir):
    ontology = build_ontology(schema_dir)
    assert {"user", "device", "system", "location", "group", "object"} <= set(ontology.roles)
    assert {"Authenticate", "View", "Export", "Update", "Create", "Search"} <= set(ontology.actions)
    assert "EventSource.User" in ontology.roles["user"]
    assert "Document" in ontology.object_types
    assert "Logon" in ontology.enumerations["AuthenticateAction"]


def test_entity_map_binds_every_stat_entity(entity_map):
    for name in entity_map.stat_entities + entity_map.distinct_of:
        assert name in entity_map.dimensions
    assert entity_map.dimensions["feed"].curated_only
    report = entity_map.curation_report
    assert report["dimensions_curated_only"] == 1
    assert report["schema_property_paths"] > 1000


def test_curation_with_a_bad_schema_path_is_rejected(schema_dir, tmp_path):
    curation = {"dimensions": {"user": {"kind": "entity", "role": "user", "paths": ["EventSource.User.Nope"]}},
                "stat_entities": ["user"], "distinct_of": []}
    path = tmp_path / "curation.yaml"
    path.write_text(yaml.safe_dump(curation), encoding="utf-8")
    with pytest.raises(CurationError, match="does not exist"):
        build_entity_map(build_ontology(schema_dir), path)


def test_curation_with_an_unknown_change_action_is_rejected(schema_dir, tmp_path):
    curation = {"dimensions": {"user": {"kind": "entity", "role": "user"}}, "stat_entities": ["user"],
                "distinct_of": [], "change_actions": ["Teleport"]}
    path = tmp_path / "curation.yaml"
    path.write_text(yaml.safe_dump(curation), encoding="utf-8")
    with pytest.raises(CurationError, match="Teleport"):
        build_entity_map(build_ontology(schema_dir), path)
