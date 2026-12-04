"""Pivot specs: the structured, validated description of a triage step.

The AI never writes SQL. It writes a :class:`PivotSpec`, which is validated against the entity map and compiled by
fixed code into parameterised, read-only DuckDB SQL. The same spec is shown to the analyst in plain English and is
the contract we expect Stroom dashboards to implement later.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from statpivot.ontology import EntityMap

INTENTS = ["who_else", "history", "peers", "same_time", "what_changed", "breakdown", "custom"]
OPS = ["eq", "in", "ne"]
GRAINS = ["hour", "day", "none"]
COMPARES = ["none", "baseline", "peers"]
VIEWS = ["timeline", "bar", "table"]
MAX_LIMIT = 200
MAX_GROUP_BY = 2
MAX_WINDOW_DAYS = 45
MAX_FILTER_VALUES = 50
TOP_SERIES = 8
STAT_MEASURES = {"count": "count", "distinct:user": "distinct_user", "distinct:device": "distinct_device",
                 "distinct:object": "distinct_object", "delay": "receipt_delay_s"}

# JSON Schema used for strict tool calling. Every property is required; optional ones are nullable.
SPEC_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "rationale", "intent", "filters", "window", "measure", "group_by", "time_grain",
                 "compare", "view", "limit"],
    "properties": {
        "title": {"type": "string", "description": "Short question this step answers, e.g. 'Who else does this?'"},
        "rationale": {"type": "string", "description": "One sentence: why this step, which hypothesis it tests."},
        "intent": {"type": "string", "enum": INTENTS},
        "filters": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False, "required": ["dim", "op", "values"],
                "properties": {"dim": {"type": "string"}, "op": {"type": "string", "enum": OPS},
                               "values": {"type": "array", "items": {"type": "string"}}},
            },
        },
        "window": {
            "type": "object", "additionalProperties": False,
            "required": ["anchor", "from_hours", "to_hours", "start", "end"],
            "properties": {
                "anchor": {"type": "string", "enum": ["finding", "absolute"]},
                "from_hours": {"type": "number", "description": "Offset from the finding time, e.g. -24"},
                "to_hours": {"type": "number", "description": "Offset from the finding time, e.g. 24"},
                "start": {"type": ["string", "null"], "description": "ISO time, only for anchor=absolute"},
                "end": {"type": ["string", "null"], "description": "ISO time, only for anchor=absolute"},
            },
        },
        "measure": {"type": "string",
                    "description": "'count', 'delay' (median receipt delay, seconds) or 'distinct:<dimension>'"},
        "group_by": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_GROUP_BY},
        "time_grain": {"type": "string", "enum": GRAINS},
        "compare": {"type": "string", "enum": COMPARES,
                    "description": "baseline/peers overlay the learned normal; needs one entity filter, no group_by"},
        "view": {"type": "string", "enum": VIEWS},
        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
    },
}


# A finding names the kind of thing it is about ("host", "address"); the entity map names the dimension that holds it
# ("src_host", "src_ip"). The model and the UI naturally reuse the finding's word as a filter, so both spellings are
# accepted and translated here, once, for every spec however it was made.
DIMENSION_ALIASES = {"host": "src_host", "address": "src_ip"}


def filter_dimension(name: str) -> str:
    """The dimension a *filter* uses. ``host`` stays ``host`` and matches a machine in either role (source or
    destination): a scanned server is the destination of the scan and the source of what it sends out, and the
    finding says only "host". Everything else is as :func:`canonical_dimension`."""
    return "host" if name == "host" else canonical_dimension(name)


def canonical_dimension(name: str) -> str:
    """The entity-map dimension for a name that may be a finding's entity dimension (e.g. 'address' -> 'src_ip')."""
    return DIMENSION_ALIASES.get(name, name)


def _canonical_measure(measure: str) -> str:
    """'distinct:address' -> 'distinct:src_ip'."""
    head, sep, tail = measure.partition(":")
    return f"{head}:{canonical_dimension(tail)}" if sep else measure


class PivotError(ValueError):
    """The spec is invalid. The message is written for the AI (or analyst) to repair it."""


@dataclass
class Filter:
    dim: str
    op: str
    values: list[str]


@dataclass
class Window:
    anchor: str = "finding"
    from_hours: float = -24
    to_hours: float = 24
    start: str | None = None
    end: str | None = None


@dataclass
class PivotSpec:
    """A triage step. See SPEC_JSON_SCHEMA for field meanings."""

    title: str
    rationale: str = ""
    intent: str = "custom"
    filters: list[Filter] = field(default_factory=list)
    window: Window = field(default_factory=Window)
    measure: str = "count"
    group_by: list[str] = field(default_factory=list)
    time_grain: str = "hour"
    compare: str = "none"
    view: str = "timeline"
    limit: int = 50

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PivotSpec":
        """Build a spec from JSON (as produced by the model or the UI). Does not validate; call validate()."""
        if not isinstance(data, dict):
            raise PivotError("A pivot spec must be a JSON object")
        try:
            window = data.get("window") or {}
            return cls(
                title=str(data.get("title") or "Untitled step")[:120],
                rationale=str(data.get("rationale") or "")[:400],
                intent=str(data.get("intent") or "custom"),
                filters=[Filter(filter_dimension(str(item["dim"])), str(item.get("op", "eq")),
                                [str(v) for v in item["values"]])
                         for item in data.get("filters") or []],
                window=Window(anchor=str(window.get("anchor", "finding")),
                              from_hours=float(window.get("from_hours", -24) or 0),
                              to_hours=float(window.get("to_hours", 24) or 0),
                              start=window.get("start"), end=window.get("end")),
                measure=_canonical_measure(str(data.get("measure") or "count")),
                group_by=[canonical_dimension(str(item)) for item in data.get("group_by") or []],
                time_grain=str(data.get("time_grain") or "none"),
                compare=str(data.get("compare") or "none"),
                view=str(data.get("view") or "table"),
                limit=int(data.get("limit") or 50),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise PivotError(f"Malformed pivot spec: {exc}") from exc

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly form, round-trippable through from_dict."""
        return asdict(self)


@dataclass
class ResolvedWindow:
    start: datetime
    end: datetime


@dataclass
class CompiledPivot:
    """SQL plus bound parameters, the shape of the result and a plain-English description."""

    sql: str
    params: list[Any]
    columns_hint: list[str]
    description: str
    window: ResolvedWindow
    overlay: str  # none | baseline | peers
    stats_series: dict[str, str] | None = None


def _parse_time(value: str | None, label: str) -> datetime:
    if not value:
        raise PivotError(f"window.{label} is required when window.anchor is 'absolute'")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError as exc:
        raise PivotError(f"window.{label} must be an ISO date-time, got {value!r}") from exc


def resolve_window(window: Window, finding_time: datetime | None) -> ResolvedWindow:
    """Turn a relative or absolute window into concrete bounds, enforcing the maximum span."""
    if window.anchor == "finding":
        if finding_time is None:
            raise PivotError("window.anchor 'finding' needs a finding; use 'absolute' with start/end instead")
        start = finding_time + timedelta(hours=window.from_hours)
        end = finding_time + timedelta(hours=window.to_hours)
    elif window.anchor == "absolute":
        start, end = _parse_time(window.start, "start"), _parse_time(window.end, "end")
    else:
        raise PivotError("window.anchor must be 'finding' or 'absolute'")
    if end <= start:
        raise PivotError("window end must be after window start")
    if end - start > timedelta(days=MAX_WINDOW_DAYS):
        raise PivotError(f"window may span at most {MAX_WINDOW_DAYS} days")
    return ResolvedWindow(start, end)


def validate(spec: PivotSpec, entity_map: EntityMap) -> None:
    """Reject anything the entity map does not allow. Messages say how to fix the spec."""
    dims = entity_map.dimensions
    known = ", ".join(sorted(dims))
    if spec.intent not in INTENTS:
        raise PivotError(f"intent must be one of {INTENTS}")
    if spec.time_grain not in GRAINS:
        raise PivotError(f"time_grain must be one of {GRAINS}")
    if spec.compare not in COMPARES:
        raise PivotError(f"compare must be one of {COMPARES}")
    if spec.view not in VIEWS:
        raise PivotError(f"view must be one of {VIEWS}")
    if not 1 <= spec.limit <= MAX_LIMIT:
        raise PivotError(f"limit must be between 1 and {MAX_LIMIT}")
    if len(spec.group_by) > MAX_GROUP_BY:
        raise PivotError(f"group_by may name at most {MAX_GROUP_BY} dimensions")
    for name in spec.group_by:
        if name not in dims:
            raise PivotError(f"Unknown group_by dimension '{name}'. Known dimensions: {known}")
    for item in spec.filters:
        if item.dim not in dims and item.dim != "host":
            raise PivotError(f"Unknown filter dimension '{item.dim}'. Known dimensions: {known}")
        if item.op not in OPS:
            raise PivotError(f"filter op must be one of {OPS}")
        if not item.values or len(item.values) > MAX_FILTER_VALUES:
            raise PivotError(f"each filter needs 1 to {MAX_FILTER_VALUES} values")
        if item.op in ("eq", "ne") and len(item.values) != 1:
            raise PivotError(f"op '{item.op}' takes exactly one value; use 'in' for several")
    if spec.measure not in ("count", "delay"):
        if not spec.measure.startswith("distinct:") or spec.measure.split(":", 1)[1] not in dims:
            raise PivotError(f"measure must be 'count', 'delay' or 'distinct:<dimension>' ({known})")
    if spec.compare != "none":
        _stats_target(spec, entity_map)  # raises with a helpful message if not expressible


def _stats_target(spec: PivotSpec, entity_map: EntityMap) -> dict[str, str] | None:
    """The precomputed series a baseline/peer overlay reads from, or None when none is kept for this pivot.

    A structural mistake (a group_by, or no hour/day grain) still raises: the step cannot be what was meant. Asking
    to compare a measure or a scope that has no learned normal (distinct ports from one host, say) is not a mistake:
    the step runs and shows the observed values, and says so.
    """
    if spec.group_by:
        raise PivotError("compare needs no group_by: it overlays one series on its learned normal")
    if spec.time_grain not in ("hour", "day"):
        raise PivotError("compare needs time_grain 'hour' or 'day'")
    if spec.measure not in STAT_MEASURES:
        return None
    entity_filters = [item for item in spec.filters
                      if item.dim in entity_map.stat_entities and item.op == "eq"]
    action_filters = [item for item in spec.filters if item.dim == "action" and item.op == "eq"]
    others = [item for item in spec.filters if item not in entity_filters and item not in action_filters]
    if len(entity_filters) != 1 or others or len(action_filters) > 1:
        return None
    return {"entity_dim": entity_filters[0].dim, "entity": entity_filters[0].values[0],
            "action": action_filters[0].values[0] if action_filters else "*",
            "measure": STAT_MEASURES[spec.measure], "grain": spec.time_grain}


def _measure_sql(spec: PivotSpec, entity_map: EntityMap) -> str:
    if spec.measure == "count":
        return "count(*)"
    if spec.measure == "delay":
        return "round(median(epoch(receipt_time) - epoch(event_time)), 1)"
    dim = spec.measure.split(":", 1)[1]
    return f"count(DISTINCT {entity_map.dimensions[dim].column})"


def _filters_sql(spec: PivotSpec, entity_map: EntityMap) -> tuple[list[str], list[Any]]:
    clauses, params = [], []
    for item in spec.filters:
        if item.dim == "host":
            both = [entity_map.dimensions[name].column for name in ("src_host", "dest_host")]
            marks = ", ".join("?" for _ in item.values)
            if item.op == "ne":
                clauses.append("(" + " AND ".join(f"({c} IS NULL OR {c} <> ?)" for c in both) + ")")
            else:
                clauses.append("(" + " OR ".join(f"{c} IN ({marks})" for c in both) + ")")
            params.extend(item.values * len(both))
            continue
        column = entity_map.dimensions[item.dim].column
        if item.op == "eq":
            clauses.append(f"{column} = ?")
            params.append(item.values[0])
        elif item.op == "ne":
            clauses.append(f"({column} IS NULL OR {column} <> ?)")
            params.append(item.values[0])
        else:
            clauses.append(f"{column} IN ({', '.join('?' for _ in item.values)})")
            params.extend(item.values)
    return clauses, params


def describe(spec: PivotSpec, window: ResolvedWindow, has_baseline: bool = True) -> str:
    """Plain-English description shown on the step card, so the analyst sees exactly what will run."""
    measure = {"count": "number of events", "delay": "median receipt delay"}.get(
        spec.measure, f"number of distinct {spec.measure.split(':', 1)[-1]}s")
    parts = [measure.capitalize()]
    if spec.filters:
        parts.append("where " + " and ".join(
            f"{item.dim} {'is' if item.op == 'eq' else 'is not' if item.op == 'ne' else 'is one of'} "
            f"{', '.join(item.values)}" for item in spec.filters))
    if spec.group_by:
        parts.append("by " + " and ".join(spec.group_by))
    if spec.time_grain != "none":
        parts.append(f"per {spec.time_grain}")
    parts.append(f"from {window.start:%a %d %b %H:%M} to {window.end:%a %d %b %H:%M}")
    if spec.compare != "none" and not has_baseline:
        parts.append("(no learned normal is kept for this, so only the observed values are shown)")
    elif spec.compare == "baseline":
        parts.append("against its learned normal")
    elif spec.compare == "peers":
        parts.append("against its peers")
    return " ".join(parts) + "."


def compile_pivot(spec: PivotSpec, entity_map: EntityMap, finding_time: datetime | None) -> CompiledPivot:
    """Validate and compile a spec into read-only SQL over the ``events`` view.

    Column names come only from the entity map; values are bound parameters; the result is capped by ``limit``
    (and, for time series with a group_by, by the top series). Nothing in the spec reaches SQL as text.
    """
    validate(spec, entity_map)
    window = resolve_window(spec.window, finding_time)
    clauses, params = _filters_sql(spec, entity_map)
    clauses = ["event_time >= ?", "event_time < ?"] + clauses
    params = [window.start, window.end] + params
    where = " AND ".join(clauses)
    measure = _measure_sql(spec, entity_map)
    groups = [(name, entity_map.dimensions[name].column) for name in spec.group_by]
    # Aliases are quoted: dimension names such as "user" are SQL keywords.
    group_select = ", ".join(f'{column} AS "{name}"' for name, column in groups)
    group_names = [name for name, _ in groups]
    quoted = [f'"{name}"' for name in group_names]

    if spec.time_grain == "none":
        select = ", ".join(filter(None, [group_select, f"{measure} AS value"]))
        sql = (f"SELECT {select} FROM events WHERE {where}"
               + (f" GROUP BY ALL ORDER BY value DESC, {', '.join(quoted)}" if groups else "")
               + f" LIMIT {spec.limit}")
        columns = group_names + ["value"]
    elif not groups:
        sql = (f"SELECT date_trunc('{spec.time_grain}', event_time) AS bucket, {measure} AS value "
               f"FROM events WHERE {where} GROUP BY ALL ORDER BY bucket LIMIT 2000")
        columns = ["bucket", "value"]
    else:
        # Keep the chart readable: only the top series by total volume within the window.
        keys = ", ".join(quoted)
        sql = f"""
            WITH base AS (
              SELECT date_trunc('{spec.time_grain}', event_time) AS bucket, {group_select}, {measure} AS value
              FROM events WHERE {where} GROUP BY ALL),
            top AS (
              SELECT {keys} FROM base GROUP BY ALL ORDER BY sum(value) DESC, {keys} LIMIT {min(spec.limit, TOP_SERIES)})
            SELECT base.* FROM base JOIN top USING ({keys}) ORDER BY bucket, {keys} LIMIT 4000"""
        columns = ["bucket"] + group_names + ["value"]

    stats = _stats_target(spec, entity_map) if spec.compare != "none" else None
    return CompiledPivot(
        sql=sql, params=params, columns_hint=columns,
        description=describe(spec, window, stats is not None or spec.compare == "none"),
        window=window, overlay=spec.compare if stats else "none", stats_series=stats)
