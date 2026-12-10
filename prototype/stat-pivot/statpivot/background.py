"""Splitting an incident into what happened and what led up to it.

The grouping rule "the same person doing the same kind of thing, however far apart" is useful: u0117's overnight bulk export
is far more worrying beside the seven earlier hours in which they exported things nobody had exported before. But those
earlier findings are *history*, not part of the event, and presenting them as the event (with a time range of two weeks and
a headline about one night) is confusing.

So an incident is one incident, in two parts:

* the **core**: the findings that overlap in time, or sit within the grouping gap of one another, starting from the primary
  finding (the story the headline tells);
* the **background**: findings that belong to the incident only through the actor rule, further away than that. They are
  gathered into **activity groups** of the same kind of thing ("u0117 has a history of exporting things nobody has
  exported before"), each of which the analyst can add to the incident with one tick.

Nothing about *which findings are in the incident* changes (so incident ids and closures are untouched); this only says how
they are presented, what the headline and time range describe, and what is ticked by default (the core).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

GAP = timedelta(hours=6)             # the same gap the grouping uses: findings further apart than this are not one burst
KIND_PHRASE = {
    ("new_value", "new_object"): "exporting things nobody has exported before",
    ("new_value", "new_event_type"): "producing event types never seen before",
    ("drift", "count"): "steadily increasing their activity",
    ("off_hours", "count"): "working at hours they almost never do",
    ("spike", "count"): "doing much more than usual",
    ("spike", "distinct_object"): "touching many more things than usual",
}
VERB = {"Export": "exporting", "Create": "creating", "Update": "updating", "View": "viewing", "Search": "searching",
        "Delete": "deleting", "Authenticate": "logging on"}


def _window(f: dict[str, Any]) -> tuple[datetime, datetime]:
    start = datetime.fromisoformat(str(f["bucket"]))
    long = f["grain"] == "day" or f["kind"] in ("drift", "off_hours")
    return start, start + (timedelta(days=1) if long else timedelta(hours=1))


def core_ids(members: list[dict[str, Any]], primary_id: str) -> list[str]:
    """The findings that belong to the event itself: the primary's cluster, where each finding overlaps or is within
    ``GAP`` of the cluster so far. Grown outwards from the primary in both directions."""
    ordered = sorted(members, key=lambda f: _window(f)[0])
    by_id = {f["finding_id"]: f for f in ordered}
    if primary_id not in by_id:
        return [f["finding_id"] for f in ordered]
    start, end = _window(by_id[primary_id])
    chosen = {primary_id}
    grew = True
    while grew:
        grew = False
        for f in ordered:
            if f["finding_id"] in chosen:
                continue
            s, e = _window(f)
            if s < end + GAP and e + GAP > start:
                chosen.add(f["finding_id"])
                start, end = min(start, s), max(end, e)
                grew = True
    return [f["finding_id"] for f in ordered if f["finding_id"] in chosen]


def _label(actor: str | None, kind: str, measure: str, action: str, entity: str) -> str:
    who = actor or entity
    phrase = KIND_PHRASE.get((kind, measure))
    if not phrase:
        verb = VERB.get(action)
        phrase = f"{verb} unusually" if verb else f"unusual {kind.replace('_', ' ')} in {measure.replace('_', ' ')}"
    return f"{who} has a history of {phrase}"


def background_groups(members: list[dict[str, Any]], core: list[str], actor: str | None) -> list[dict[str, Any]]:
    """The findings outside the core, grouped by the kind of thing they are (kind, measure, action), each with a plain
    label, how many, and the span they cover. Most recent group first."""
    inside = set(core)
    buckets: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for f in members:
        if f["finding_id"] not in inside:
            buckets.setdefault((f["kind"], f["measure"], f["action"]), []).append(f)
    out = []
    for (kind, measure, action), found in buckets.items():
        found.sort(key=lambda f: _window(f)[0])
        first, last = _window(found[0])[0], _window(found[-1])[0]
        # Everything in a group is about the same thing; name the entity when it is not the actor.
        entity = found[0]["entity"]
        out.append({
            "key": f"{kind}|{measure}|{action}", "label": _label(actor, kind, measure, action, entity),
            "kind": kind, "measure": measure, "action": action, "count": len(found),
            "first": str(first), "last": str(last), "finding_ids": [f["finding_id"] for f in found]})
    out.sort(key=lambda g: g["last"], reverse=True)
    return out
