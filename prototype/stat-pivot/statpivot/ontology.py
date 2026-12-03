"""Derive the world-model ontology from the event-logging JSON Schema.

The schema is walked from ``Events.json`` to find every path at which an *entity* appears (a property whose
type is User, Device, System, Location, Group, or one of the object types allowed in a MultiObject) and every
*action* (the choice of element under EventDetail). Each entity type is mapped to a role. A small, explicit
curation file then binds roles to the flattened columns the statistics are computed over and adds dimensions
that are not in the schema (e.g. the feed). The size of that curation is reported, as evidence for how much
can be inferred and how much needs a human.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Referenced schema type -> world-model role. Everything reachable via a MultiObject is an "object".
TYPE_ROLES = {
    "User": "user",
    "Device": "device",
    "System": "system",
    "Location": "location",
    "Group": "group",
    "NetworkLocation": "network_location",
}
NOT_ACTIONS = {"TypeId", "Description", "Purpose"}
MAX_DEPTH = 7


@dataclass
class Ontology:
    """What the schema says exists: entity roles (with the paths they appear at), actions and object types."""

    roles: dict[str, list[str]] = field(default_factory=dict)
    actions: dict[str, list[str]] = field(default_factory=dict)
    object_types: list[str] = field(default_factory=list)
    enumerations: dict[str, list[str]] = field(default_factory=dict)
    property_paths: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        """A JSON-friendly summary (property paths are omitted as there are thousands)."""
        return {
            "roles": {role: sorted(paths) for role, paths in sorted(self.roles.items())},
            "actions": {action: sorted(roles) for action, roles in sorted(self.actions.items())},
            "object_types": sorted(self.object_types),
            "enumerations": self.enumerations,
            "property_path_count": len(self.property_paths),
        }


class _SchemaReader:
    def __init__(self, schema_dir: Path):
        self.schema_dir = schema_dir
        self._cache: dict[Path, dict[str, Any]] = {}

    def load(self, path: Path) -> dict[str, Any]:
        path = path.resolve()
        if path not in self._cache:
            with path.open(encoding="utf-8") as handle:
                self._cache[path] = json.load(handle)
        return self._cache[path]

    def deref(self, node: dict[str, Any], base: Path) -> tuple[dict[str, Any], Path, str | None]:
        """Follow a $ref (if any); return the target node, its file and the referenced type's title."""
        ref = node.get("$ref")
        if not ref:
            return node, base, None
        target = (base.parent / ref).resolve()
        loaded = self.load(target)
        return loaded, target, loaded.get("title")


def build_ontology(schema_dir: Path) -> Ontology:
    """Walk the event-logging JSON Schema from Events.json and collect roles, actions and object types."""
    reader = _SchemaReader(schema_dir)
    events_path = (schema_dir / "Events.json").resolve()
    events = reader.load(events_path)
    event_node = events["properties"]["Event"]["contains"]
    ontology = Ontology()

    multi_object = reader.load((schema_dir / "complex" / "MultiObject.json").resolve())
    ontology.object_types = sorted(multi_object["items"]["properties"].keys())

    detail = reader.load((schema_dir / "complex" / "EventDetail.json").resolve())
    for name in detail["properties"]:
        if name not in NOT_ACTIONS:
            ontology.actions[name] = []

    def walk(node: dict[str, Any], base: Path, path: str, depth: int, stack: tuple[str, ...]) -> None:
        node, base, title = reader.deref(node, base)
        if title and title in stack:
            return  # recursive type (e.g. Query/Criteria); one level is enough to learn its shape
        if title:
            stack = stack + (title,)
        ontology.property_paths.add(path)
        role = TYPE_ROLES.get(title or "")
        if role:
            ontology.roles.setdefault(role, []).append(path)
            _note_action_role(ontology, path, role)
        if depth >= MAX_DEPTH:
            return
        for container_key in ("items", "contains"):
            if isinstance(node.get(container_key), dict):
                walk(node[container_key], base, path, depth, stack)
        for prop, child in (node.get("properties") or {}).items():
            child_path = f"{path}.{prop}" if path else prop
            if title == "MultiObject" or path.endswith("MultiObject"):
                if prop in ontology.object_types:
                    ontology.roles.setdefault("object", []).append(child_path)
                    _note_action_role(ontology, child_path, "object")
            walk(child, base, child_path, depth + 1, stack)

    walk(event_node, events_path, "", 0, ())

    for enum_name in ("AuthenticateAction", "ChangeAction", "ProcessAction"):
        enum_path = schema_dir / "simple" / f"{enum_name}.json"
        if enum_path.is_file():
            ontology.enumerations[enum_name] = reader.load(enum_path.resolve()).get("enum", [])

    ontology.roles = {role: sorted(set(paths)) for role, paths in ontology.roles.items()}
    ontology.actions = {action: sorted(set(roles)) for action, roles in ontology.actions.items()}
    return ontology


def _note_action_role(ontology: Ontology, path: str, role: str) -> None:
    parts = path.split(".")
    if len(parts) > 1 and parts[0] == "EventDetail" and parts[1] in ontology.actions:
        ontology.actions[parts[1]].append(role)


@dataclass
class Dimension:
    """A pivotable dimension: a flattened column bound to a role and (where possible) a schema path."""

    name: str
    column: str
    kind: str  # entity | action | attribute | source
    role: str | None = None
    paths: list[str] = field(default_factory=list)
    curated_only: bool = False
    peer_attribute: str | None = None
    description: str = ""


@dataclass
class EntityMap:
    """The ontology bound to columns: what the statistics, pivots and the AI are allowed to refer to."""

    dimensions: dict[str, Dimension]
    stat_entities: list[str]
    distinct_of: list[str]
    change_actions: list[str]
    actions: list[str]
    curation_report: dict[str, Any]
    categories: dict[str, dict[str, str]] = field(default_factory=dict)
    criticality: dict[str, Any] = field(default_factory=dict)
    # What counts as normal working time: the default window for benign behaviour that people initiate.
    working_hours: dict[str, Any] = field(default_factory=lambda: {"weekdays": [1, 2, 3, 4, 5], "hours": [8, 17]})

    def criticality_of(self, entity_dim: str, entity: str) -> float:
        """How much an entity matters, 0-1, from the curation file."""
        by_dim = self.criticality.get(entity_dim) or {}
        return float(by_dim.get(entity, self.criticality.get("default", 0.5)))

    def columns(self) -> dict[str, str]:
        """Dimension name -> flattened column name."""
        return {name: dim.column for name, dim in self.dimensions.items()}

    def to_dict(self) -> dict[str, Any]:
        """A JSON-friendly representation, written to data/entity-map.json and given to the AI."""
        return {
            "dimensions": {
                name: {
                    "column": dim.column,
                    "kind": dim.kind,
                    "role": dim.role,
                    "schema_paths": dim.paths,
                    "curated_only": dim.curated_only,
                    "peer_attribute": dim.peer_attribute,
                    "description": dim.description,
                }
                for name, dim in self.dimensions.items()
            },
            "stat_entities": self.stat_entities,
            "distinct_of": self.distinct_of,
            "change_actions": self.change_actions,
            "actions": self.actions,
            "curation_report": self.curation_report,
            "categories": self.categories,
            "working_hours": self.working_hours,
        }


class CurationError(ValueError):
    """Raised when the curation file refers to something the schema does not contain."""


def _working_hours(spec: dict[str, Any] | None) -> dict[str, Any]:
    """Validated working hours: ISO weekdays 1-7 and an inclusive [from, to] hour range (08:00-17:59 is [8, 17])."""
    spec = spec or {}
    weekdays = sorted({int(d) for d in spec.get("weekdays", [1, 2, 3, 4, 5])})
    lo, hi = (int(h) for h in spec.get("hours", [8, 17]))
    if not weekdays or not all(1 <= d <= 7 for d in weekdays) or not 0 <= lo <= hi <= 23:
        raise CurationError("working_hours needs ISO weekdays 1-7 and hours [from, to] within 0-23")
    return {"weekdays": weekdays, "hours": [lo, hi]}


def build_entity_map(ontology: Ontology, curation_path: Path) -> EntityMap:
    """Bind the inferred ontology to columns using the curation file, validating every reference against it."""
    with curation_path.open(encoding="utf-8") as handle:
        curation = yaml.safe_load(handle)

    dimensions: dict[str, Dimension] = {}
    inferred = 0
    curated_only = 0
    for name, spec in curation["dimensions"].items():
        kind = spec["kind"]
        role = spec.get("role")
        paths = list(spec.get("paths", []))
        if role and role not in ontology.roles and kind == "entity":
            raise CurationError(f"Dimension '{name}' names role '{role}' which the schema does not define")
        for path in paths:
            if path not in ontology.property_paths:
                raise CurationError(f"Dimension '{name}' names schema path '{path}' which does not exist")
        if spec.get("curated_only"):
            curated_only += 1
        else:
            inferred += 1
        dimensions[name] = Dimension(
            name=name,
            column=spec.get("column", name),
            kind=kind,
            role=role,
            paths=paths,
            curated_only=bool(spec.get("curated_only")),
            peer_attribute=spec.get("peer_attribute"),
            description=spec.get("description", ""),
        )

    for action in curation.get("change_actions", []):
        if action not in ontology.actions:
            raise CurationError(f"Change action '{action}' is not an EventDetail action in the schema")
    for name in curation["stat_entities"] + curation["distinct_of"]:
        if name not in dimensions:
            raise CurationError(f"'{name}' is used for statistics but is not a declared dimension")

    curation_lines = sum(1 for line in curation_path.read_text(encoding="utf-8").splitlines()
                         if line.strip() and not line.strip().startswith("#"))
    report = {
        "schema_roles_inferred": sorted(ontology.roles),
        "schema_actions_inferred": len(ontology.actions),
        "schema_object_types_inferred": len(ontology.object_types),
        "schema_property_paths": len(ontology.property_paths),
        "dimensions_bound_to_schema": inferred,
        "dimensions_curated_only": curated_only,
        "curation_file_lines": curation_lines,
    }
    return EntityMap(
        dimensions=dimensions,
        stat_entities=list(curation["stat_entities"]),
        distinct_of=list(curation["distinct_of"]),
        change_actions=list(curation.get("change_actions", [])),
        actions=sorted(ontology.actions),
        curation_report=report,
        categories=dict(curation.get("categories") or {}),
        criticality=dict(curation.get("criticality") or {}),
        working_hours=_working_hours(curation.get("working_hours")),
    )


def load_entity_map(schema_dir: Path, curation_path: Path) -> EntityMap:
    """Convenience wrapper: build the ontology from the schema and bind it with the curation file."""
    if not (schema_dir / "Events.json").is_file():
        raise FileNotFoundError(
            f"Event-logging JSON Schema not found at {schema_dir}. Set STATPIVOT_SCHEMA_DIR to the "
            "event-json/schema directory.")
    return build_entity_map(build_ontology(schema_dir), curation_path)
