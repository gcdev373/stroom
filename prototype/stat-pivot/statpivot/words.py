"""Plain-words sentences about what a rule tolerates and what still alerts.

One grammar for every place that says it (the decision panel's live text, the Rules page, the Closed view, the graph's
hover), so they cannot disagree. Activity is always described by what it is *by*, *from* or *against*, never as
something an application or machine "does": "up to 6 searches a day by u0018, from any machine, against HR Portal".
A dimension the rule does not restrict is said as "any ...", so what is left open is never implied.
"""

from __future__ import annotations

from typing import Any, Iterable

from statpivot.scopes import DIMENSION_WORDS, ENTITY_COLUMN, things

# An unrestricted dimension is spelled out ("from any machine") only for these: who, from where, against what.
SAID_WHEN_OPEN = ("user_id", "client_ip", "system", "feed")
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def number(value: float) -> str:
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.1f}"


def duration_words(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:g} seconds"
    if seconds < 5400:
        return f"{seconds / 60:.0f} minutes"
    return f"{seconds / 3600:.1f} hours"


def days_words(weekdays: Iterable[int]) -> str:
    days = sorted(set(weekdays))
    if len(days) >= 3 and days == list(range(days[0], days[-1] + 1)):
        return f"{DAY_NAMES[days[0] - 1]} to {DAY_NAMES[days[-1] - 1]}"
    return ", ".join(f"{DAY_NAMES[d - 1]}s" for d in days)


def when_words(weekdays: list[int] | None, hours: list[int] | None) -> str:
    """'on Wednesdays, 07:00-15:59', 'on Monday to Friday', or 'at any time'."""
    parts = []
    if weekdays and len(set(weekdays)) < 7:
        parts.append("on " + days_words(weekdays))
    if hours:
        parts.append(f"{int(hours[0]):02d}:00-{int(hours[1]):02d}:59")
    return ", ".join(parts) or "at any time"


def where_words(items: list[dict[str, str]], offered: Iterable[str] = ()) -> tuple[list[str], list[str]]:
    """(the restrictions, what lies outside them): ['by u0018', 'from any machine'], ['by anyone else']."""
    chosen = {i["column"]: str(i["value"]) for i in items}
    open_ = {c for c in offered if c in SAID_WHEN_OPEN}
    if "department" in chosen:
        open_.discard("user_id")          # "by people in Sales" already says who; "by anyone" as well would contradict it
    columns = [c for c in DIMENSION_WORDS if c in chosen or c in open_]
    inside = [DIMENSION_WORDS[c]["is"].format(v=chosen[c]) if c in chosen else DIMENSION_WORDS[c]["any"] for c in columns]
    outside = [DIMENSION_WORDS[c]["else"] for c in columns if c in chosen]
    return inside, outside


def explain(items: list[dict[str, str]], offered: Iterable[str], unit: str, level: float, level_kind: str = "daily",
            per: str = "day", weekdays: list[int] | None = None, hours: list[int] | None = None) -> dict[str, str]:
    """What a new normal tolerates and what still alerts, as two sentences."""
    inside, outside = where_words(items, offered)
    where, when, rate = ", ".join(inside), when_words(weekdays, hours), "an hour" if per == "hour" else "a day"
    if level_kind == "delay":
        tolerated = f"events {where} arriving up to {duration_words(level)} late, {when}"
        alert = "anything arriving later than that"
    elif level_kind == "floor":
        tolerated = f"at least {number(level)} events {rate} {where}, {when}"
        alert = "anything fewer than that"
    else:
        tolerated = f"up to {number(level)} {unit} {rate} {where}, {when}"
        alert = "anything more than that"
    if outside:
        alert += "; and the same activity " + ", or ".join(outside)
    return {"tolerated": tolerated, "still_alerts": alert}


def explain_rule(kind: str, body: dict[str, Any]) -> str:
    """One line saying what a stored rule is (Rules page, Closed view, graph hover)."""
    when = when_words(body.get("weekdays"), body.get("hours"))
    if kind == "new_normal":
        feed = body.get("level_kind", "daily")
        said = explain(body["scope"], (), things(body.get("action"), body.get("measure") or "count"),
                       float(body["level"]), feed, body.get("per") or "day", body.get("weekdays"), body.get("hours"))
        return f"{'Expected behaviour' if body.get('basis') == 'expected' else 'New normal'}: {said['tolerated']}"
    if kind == "known_behaviour":
        column = ENTITY_COLUMN.get(str(body.get("entity_dim")))
        where = DIMENSION_WORDS[column]["is"].format(v=body.get("entity")) if column else str(body.get("entity"))
        cap = ""
        if body.get("ceiling") is not None:
            rate = {"hour": " an hour", "day": " a day"}.get(str(body.get("grain")), "")
            cap = f"up to {number(float(body['ceiling']))} {things(body.get('action'), body.get('measure') or 'count')}{rate} "
        return f"Known behaviour: {cap}{where}, {when}"
    if kind == "baseline_exclusion":
        if body.get("scope"):
            from statpivot.scopes import baseline_items

            names = " and ".join(f"{DIMENSION_WORDS[i['column']]['name']} {i['value']}"
                                 for i in baseline_items(body["scope"]))
            return f"One-off left out of the baseline of {names}: {str(body.get('start', ''))[:10]}"
        return (f"Left out of the baseline: {body.get('entity_dim', '')} {body.get('entity', '')}, "
                f"{str(body.get('start', ''))[:16]} to {str(body.get('end', ''))[:16]}")
    if kind == "system_live":
        return f"{body.get('entity', '')} declared live from {str(body.get('start', ''))[:16]}"
    return kind



def explain_outcome(finding: dict[str, Any], decision: str, rule: dict[str, Any]) -> dict[str, str]:
    """What each outcome other than the new normal would record, what it tolerates and what would still alert.

    The new normal has its own tick boxes (:func:`explain`); the others are about the finding's own entity, which the
    sentence names the same way ("by u0018", "against HR Portal"), so every outcome reads alike.
    """
    column = ENTITY_COLUMN.get(str(finding.get("entity_dim")))
    entity = str(finding.get("entity"))
    where = DIMENSION_WORDS[column]["is"].format(v=entity) if column else entity
    elsewhere = DIMENSION_WORDS[column]["else"] if column else "elsewhere"
    unit = things(rule.get("action", finding.get("action")), rule.get("measure") or finding.get("measure") or "count")
    rate = "an hour" if finding.get("grain") == "hour" else "a day"
    when = when_words(rule.get("weekdays"), rule.get("hours"))
    if decision == "benign_expected":
        ceiling = rule.get("ceiling")
        cap = f"up to {number(float(ceiling))} {unit} {rate}" if ceiling not in (None, "") else f"any number of {unit}"
        return {"tolerated": f"{cap} {where}, {when}",
                "still_alerts": f"anything more than that; and {unit} {elsewhere}"}
    if decision == "benign_one_off":
        start, end = str(rule.get("start") or finding.get("bucket"))[:16], str(rule.get("end") or "")[:16]
        span = f"from {start} to {end}" if end else f"on {start[:10]}"
        return {"tolerated": f"nothing from now on: {unit} {where} {span} are left out of what 'normal' is learned "
                             "from, so this one event does not distort the baseline",
                "still_alerts": f"the same again, and everything else {where}"}
    if decision == "data_quality":
        feed = rule.get("feed") or (entity if finding.get("entity_dim") == "feed" else None)
        return data_quality_said(feed)
    if decision == "escalate":
        return escalate_said([{"column": column, "value": entity}] if column else [])
    return {"tolerated": "nothing is recorded", "still_alerts": "the incident stays open"}


NO_ACTIVITY = ("There was no activity behind this finding (it is about something that stopped), so there is nothing "
               "to tolerate.")
NO_BASELINE = ("Tick a user, application, server or feed: baselines are kept for those, not for a machine or a "
               "department.")


def benign_outcomes(finding: dict[str, Any], items: list[dict[str, str]], offered: Iterable[str], said: dict[str, str],
                    unit: str, has_activity: bool) -> dict[str, dict[str, Any]]:
    """The three benign outcomes for the dimensions ticked: the new normal and expected behaviour say what they
    tolerate (``said``); a one-off says which baselines it leaves the day out of. ``problem`` is why one cannot be
    recorded (None when it can)."""
    from statpivot.scopes import baseline_items

    problem = None if has_activity else NO_ACTIVITY
    out: dict[str, dict[str, Any]] = {
        "benign_new_normal": {**said, "problem": problem},
        "benign_expected": {**said, "problem": problem}}
    keep = baseline_items(items)
    inside, _ = where_words(items, offered)
    day = str(finding.get("bucket"))[:10]
    names = " and ".join(f"{DIMENSION_WORDS[i['column']]['name']} {i['value']}" for i in keep)
    out["benign_one_off"] = {
        "tolerated": (f"nothing from now on: {unit} {', '.join(inside)} on {day} are left out of what 'normal' is "
                      f"learned from for {names}, so this one day does not distort their baselines") if keep else
        "nothing: no baseline to leave it out of",
        "still_alerts": "the same activity on any other day",
        "problem": None if keep else NO_BASELINE}
    return out


def names_of(items: list[dict[str, str]]) -> str:
    """'user u0018, application HR Portal and machine 10.1.2.3'."""
    parts = [f"{DIMENSION_WORDS[i['column']]['name']} {i['value']}" for i in items]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def escalate_said(items: list[dict[str, str]]) -> dict[str, str]:
    """A watch note on each ticked entity. It is a note: it shows on the entity's page and in the graph and is given to
    the assistant as context; it does not raise concern or alert by itself."""
    if not items:
        return {"tolerated": "nothing is tolerated", "still_alerts": "everything, as before",
                "problem": "Tick the entities you want a watch note on."}
    each = "each of these gets" if len(items) > 1 else "this gets"
    return {"tolerated": "nothing is tolerated",
            "still_alerts": (f"everything, as before. A watch note with your reason is put on {names_of(items)} ({each} "
                             "its own): it shows on the page and in the graph, and the assistant reads it as context, "
                             "but it does not raise an alert by itself")}


def data_quality_said(feed: str | None) -> dict[str, str]:
    named = f"the feed {feed}" if feed else "the feed ticked or named"
    return {"tolerated": (f"nothing is tolerated: the problem is recorded against {named}, and findings that depend on "
                          "it are marked 'cannot see' instead of being read as quiet"),
            "still_alerts": "the same behaviour once the feed is healthy again",
            "problem": None if feed else "Tick the feed, or name it, so the problem is recorded against it."}


def outcomes_for(finding: dict[str, Any], items: list[dict[str, str]], offered: Iterable[str], said: dict[str, str],
                 unit: str, has_activity: bool) -> dict[str, dict[str, Any]]:
    """What each outcome would record for the ticked dimensions: the benign three, the watch notes and the feed."""
    out = benign_outcomes(finding, items, offered, said, unit, has_activity)
    out["escalate"] = {**escalate_said(items)}
    feed = next((i["value"] for i in items if i["column"] == "feed"), None) or (
        str(finding["entity"]) if finding.get("entity_dim") == "feed" else None)
    out["data_quality"] = data_quality_said(feed)
    out["unsure"] = {"tolerated": "nothing is recorded", "still_alerts": "the incident stays open", "problem": None}
    return out
