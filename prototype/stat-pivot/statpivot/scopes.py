"""What a "new normal" can be about: the scope vocabulary shared by the advisor, the rule store and the trawler.

A scope is one or two ``{"column", "value"}`` items over the sparse ``contrib`` table, so "the user", "the user's
machine", "this user on this machine", "the server", "the department" and "the application" are all expressed the
same way, and none of them needs a dense series. The word *host* is ambiguous (the person's own machine, the server
that logged the event, the host that was reached), so the scope names its role explicitly.
"""

from __future__ import annotations

from typing import Any

# contrib column -> the dimension name findings and rules use for that entity.
COLUMN_DIM = {"user_id": "user", "department": "user_department", "client_ip": "client_ip", "device": "device",
              "system": "system", "feed": "feed", "src_host": "host", "src_ip": "address"}
COLUMN_LABEL = {"user_id": "the user", "client_ip": "the user's machine", "department": "the department",
                "device": "the server", "system": "the application", "feed": "the feed",
                "src_host": "the source host", "src_ip": "the source address"}
# People, and the machines and groups they stand for: behaviour initiated by someone at work. For these the
# default window is working hours, so the same thing at 03:00 or on a Sunday still alerts.
PEOPLE_COLUMNS = frozenset({"user_id", "client_ip", "department", "src_host"})
# Narrower is better when two scopes explain the same activity (lower sorts first).
SPECIFICITY = {"pair": 0, "user_id": 1, "client_ip": 2, "src_host": 2, "src_ip": 2, "department": 3, "device": 4,
               "system": 5, "feed": 6}
MAX_SCOPE_ITEMS = 2


class ScopeError(ValueError):
    """The scope is not one the model can express."""


def clean_scope(items: Any) -> list[dict[str, str]]:
    """Validate a scope: one or two distinct, known columns with non-empty values."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_SCOPE_ITEMS:
        raise ScopeError(f"A scope names one or two things (at most {MAX_SCOPE_ITEMS}), for example a user and a machine")
    clean, seen = [], set()
    for item in items:
        column, value = str((item or {}).get("column") or ""), str((item or {}).get("value") or "").strip()
        if column not in COLUMN_DIM:
            raise ScopeError(f"'{column}' is not something a new normal can be about; use one of {sorted(COLUMN_DIM)}")
        if not value or column in seen:
            raise ScopeError(f"The scope needs one distinct value for each of its parts ('{column}')")
        seen.add(column)
        clean.append({"column": column, "value": value})
    return clean


def is_people_scope(items: list[dict[str, str]]) -> bool:
    """True when the behaviour belongs to a person (or their machine or group), so working hours are the default."""
    return any(item["column"] in PEOPLE_COLUMNS for item in items)


def scope_kind(items: list[dict[str, str]]) -> str:
    """'pair' for a two-part scope, otherwise the column."""
    return "pair" if len(items) > 1 else items[0]["column"]


def scope_label(items: list[dict[str, str]]) -> str:
    """Plain words: 'the user u0117 on the user's machine 10.1.2.3'."""
    return " on ".join(f"{COLUMN_LABEL[i['column']]} {i['value']}" for i in items)


def primary_entity(items: list[dict[str, str]]) -> tuple[str, str]:
    """The (entity_dim, entity) a rule is filed under: the person if there is one, else the first part."""
    first = next((i for i in items if i["column"] == "user_id"), items[0])
    return COLUMN_DIM[first["column"]], first["value"]


def scope_sql(items: list[dict[str, str]]) -> tuple[str, list[str]]:
    """WHERE fragments (columns come from the fixed allow-list above; values are bound)."""
    return " AND ".join(f"{i['column']} = ?" for i in items), [i["value"] for i in items]


def window_sql(weekdays: list[int] | None, hours: list[int] | None, column: str = "hour") -> str:
    """A WHERE fragment restricting ``contrib.hour`` to a weekday/hour window ('' for all times)."""
    parts = []
    if weekdays:
        parts.append(f"isodow({column}) IN ({', '.join(str(int(d)) for d in weekdays)})")
    if hours:
        parts.append(f"hour({column}) BETWEEN {int(hours[0])} AND {int(hours[1])}")
    return " AND ".join(parts)
