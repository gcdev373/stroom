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
MAX_SCOPE_ITEMS = len(COLUMN_DIM)        # any combination of the dimensions of the activity: user, machine, application...

# How each dimension reads in a sentence about activity ("up to 6 searches a day by u0018 against HR Portal"): the
# value is what the activity is *by*, *from* or *against*; it is never what "does" the activity. ``any`` is said of a
# dimension that is left unrestricted, ``else`` of everything outside the chosen value.
DIMENSION_WORDS = {
    "user_id": {"name": "user", "is": "by {v}", "else": "by anyone else", "any": "by anyone"},
    "department": {"name": "department", "is": "by people in {v}", "else": "by people in other departments",
                   "any": "by people in any department"},
    "client_ip": {"name": "machine", "is": "from the machine {v}", "else": "from any other machine",
                  "any": "from any machine"},
    "src_host": {"name": "source host", "is": "from the host {v}", "else": "from any other host", "any": "from any host"},
    "src_ip": {"name": "source address", "is": "from the address {v}", "else": "from any other address",
               "any": "from any address"},
    "system": {"name": "application", "is": "against {v}", "else": "against any other application",
               "any": "against any application"},
    "device": {"name": "server", "is": "logged by the server {v}", "else": "logged by any other server",
               "any": "logged by any server"},
    "feed": {"name": "feed", "is": "from the feed {v}", "else": "from any other feed", "any": "from any feed"},
}
# The contrib column a finding's entity dimension corresponds to.
ENTITY_COLUMN = {"user": "user_id", "user_department": "department", "client_ip": "client_ip", "host": "src_host",
                 "address": "src_ip", "system": "system", "device": "device", "feed": "feed"}
MEASURE_NOUN = {"distinct_user": "distinct users", "distinct_device": "distinct devices",
                "distinct_object": "distinct objects", "distinct_port": "distinct ports",
                "distinct_host": "distinct hosts", "distinct_account": "distinct accounts",
                "receipt_delay_s": "seconds of receipt delay", "new_command": "new commands",
                "new_event_type": "new event types", "new_object": "new objects"}


def phrases(items: list[dict[str, str]]) -> list[str]:
    """The restrictions a scope puts on the activity, in reading order: ['by u0018', 'against HR Portal']."""
    chosen = {i["column"]: i["value"] for i in items}
    return [words["is"].format(v=chosen[column]) for column, words in DIMENSION_WORDS.items() if column in chosen]


def things(action: str | None, measure: str = "count") -> str:
    """What is being counted: 'searches' for a count of Search events, 'distinct users' for a distinct-user measure."""
    if measure in MEASURE_NOUN:
        return MEASURE_NOUN[measure]
    if action in (None, "", "*"):
        return "events"
    from statpivot.incidents import _plural

    return _plural(action, 2)


def vocabulary() -> dict[str, Any]:
    """The wording tables the UI uses to say what a rule tolerates (so that the page and the records agree)."""
    from statpivot.incidents import _PLURAL

    return {"words": DIMENSION_WORDS, "entity_column": ENTITY_COLUMN, "plurals": _PLURAL, "measure_nouns": MEASURE_NOUN}


class ScopeError(ValueError):
    """The scope is not one the model can express."""


# Baselines are kept for these (the entity map's stat entities); a machine or a department has none to leave anything out of.
BASELINED_COLUMNS = ("user_id", "system", "device", "feed")


def baseline_items(items: list[dict[str, str]]) -> list[dict[str, str]]:
    """The parts of a scope that have a baseline, in the order a one-off is filed under (the person first)."""
    return sorted((i for i in items if i["column"] in BASELINED_COLUMNS),
                  key=lambda i: BASELINED_COLUMNS.index(i["column"]))


def clean_scope(items: Any) -> list[dict[str, str]]:
    """Validate a scope: one or two distinct, known columns with non-empty values."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_SCOPE_ITEMS:
        raise ScopeError(f"A scope names between one and {MAX_SCOPE_ITEMS} things, for example a user, their machine "
                         "and an application")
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
    """Plain words: 'the user u0117 and the user's machine 10.1.2.3'."""
    parts = [f"{COLUMN_LABEL[i['column']]} {i['value']}" for i in items]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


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
