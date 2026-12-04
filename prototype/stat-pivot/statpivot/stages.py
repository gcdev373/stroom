"""The evidence behind each stage of an attack chain, so an analyst can walk the kill chain one stage at a time.

A chain incident names five stages (reconnaissance, credential access, execution, exfiltration, detection). Each
stage here gets: what was seen (in words, from the events), why that stage matters, a few purpose-built pivots (run
the same way as every other pivot), and a handful of raw events. A stage the statistics did not flag can still be
opened when there is something specific to check (a named scanner, account or server): the page then says what was
looked for and shows what the check found, because "no outbound connections from the server" is evidence. A stage with
nothing specific to check is not selectable: there would be nothing to show.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from statpivot.autopivot import AutoStep, _span_hours, count_rows_takeaway, run_steps
from statpivot.chain import STAGE_ORDER
from statpivot.mock_engine import spec
from statpivot.stagecharts import stage_chart

WHY = {
    "Reconnaissance": "A source that suddenly touches many ports or hosts is mapping what is listening. Ordinary "
                      "workstations touch a handful.",
    "Credential access": "Repeated failures followed by a success, or a success from an address the account has never "
                         "used, is how stolen or guessed credentials are used.",
    "Execution": "Commands that have never run on this server are what someone does once they have a foothold: "
                 "discovery, persistence, tooling.",
    "Exfiltration": "Connections from an internal server to an address outside the estate are how data leaves.",
    "Detection": "An alert from a security product, and how long it took to reach the log: a late alert means a quiet "
                 "period before it may only be a gap in what we could see.",
}
LOOKED_FOR = {
    "Reconnaissance": "scanning: many distinct ports or hosts from one source",
    "Credential access": "failed then successful logons, or a logon from a new address",
    "Execution": "commands never seen before on the server",
    "Exfiltration": "connections from the server to addresses outside the estate",
    "Detection": "an alert from a security product about the server",
}


def _subjects(chain: dict[str, Any]) -> dict[str, Any]:
    """The specific things a chain names, which the stage checks are about."""
    scanner = (chain.get("scanner") or {}).get("host")
    account = (chain.get("account") or {}).get("user")
    origin = (chain.get("account") or {}).get("from")
    return {"scanner": scanner, "target": (chain.get("targets") or [None])[0], "account": account,
            "origin": origin, "spray": (chain.get("spray") or {}).get("address"),
            "exfil": (chain.get("exfil") or {}).get("to")}


def _check_subject(stage: str, s: dict[str, Any]) -> str | None:
    """The thing a stage's checks are about, or None when there is nothing specific to check."""
    return {"Reconnaissance": s["scanner"], "Credential access": s["account"] or s["spray"],
            "Execution": s["target"], "Exfiltration": s["target"], "Detection": s["target"]}[stage]


def stage_list(incident: dict[str, Any]) -> list[dict[str, Any]]:
    """All five stages in kill-chain order, with whether each was seen and whether it can be opened."""
    chain = incident.get("chain") or {}
    seen = {s["stage"]: s for s in chain.get("stages", [])}
    subjects = _subjects(chain)
    if chain.get("exfil"):
        seen["Exfiltration"] = {"stage": "Exfiltration", "time": "", "what": f"{chain['exfil']['connections']} outbound "
                                f"connections to {chain['exfil']['to']}", "finding_id": None}
    out = []
    for name in STAGE_ORDER:
        found = seen.get(name)
        out.append({"stage": name, "seen": found is not None, "time": (found or {}).get("time") or None,
                    "what": (found or {}).get("what"), "finding_id": (found or {}).get("finding_id"),
                    "selectable": found is not None or _check_subject(name, subjects) is not None})
    return out


def _saw(stage: str, chain: dict[str, Any]) -> str | None:
    """What the events say about a stage, in words (None when the stage was not seen)."""
    scanner, account, spray = chain.get("scanner"), chain.get("account"), chain.get("spray")
    target = (chain.get("targets") or ["a server"])[0]
    if stage == "Reconnaissance" and scanner:
        what = f"{scanner['ports']:,} different ports on {target}" if scanner.get("ports") else f"{scanner['hosts']:,} hosts"
        return f"{scanner['host']} connected to {what} within an hour."
    if stage == "Credential access" and (account or spray):
        parts = []
        if spray:
            parts.append(f"{spray['address']} tried {spray['accounts']} different accounts.")
        if account:
            n = account["failures"]
            parts.append(f"{account['user']} logged on{' from ' + account['from'] if account.get('from') else ''}"
                         + (f" after {n} failed attempt{'s' if n != 1 else ''}" if n else "") + f" at {account['time'][11:16]}.")
        return " ".join(parts)
    if stage == "Execution" and chain.get("commands"):
        return f"{', '.join(chain['commands'])} ran on {target}, none of them seen there before."
    if stage == "Exfiltration" and chain.get("exfil"):
        e = chain["exfil"]
        return f"{e['connections']} connections from {e['from']} to {e['to']}, outside the estate."
    if stage == "Detection" and chain.get("alert"):
        a = chain["alert"]
        late = f" It reached the log {a['late_minutes']} minutes after it happened." if a["late_minutes"] >= 5 else ""
        return f"{a['what']} (alerted at {a['time'][11:16]}).{late}"
    return None


def _takeaway(found: str, none: str):
    """A one-line takeaway: ``found`` (with the row count) when there are rows, ``none`` when there are not."""
    def make(rows, _overlay):
        return found.format(n=len(rows), total=f"{sum(float(r.get('value') or 0) for r in rows):,.0f}") if rows else none
    return make


def _ports_takeaway(rows, _overlay) -> str:
    if not rows:
        return "No port-level connections recorded."
    parts = [f"{float(r.get('value') or 0):,.0f} {'denied' if str(r.get('outcome_success')).lower() == 'false' else 'allowed'}"
             for r in rows]
    return "Different ports tried: " + ", ".join(parts) + "."


def _steps(stage: str, s: dict[str, Any], from_h: float, to_h: float) -> list[AutoStep]:
    """The pivots for a stage. Each is a plain pivot spec (validated and compiled like any other)."""
    wide, tight = (from_h - 6, to_h + 6), (from_h - 1, to_h + 2)
    scanner, target, account = s["scanner"], s["target"], s["account"]
    if stage == "Reconnaissance" and scanner:
        who = scanner
        return [
            AutoStep("recon_reach", spec(f"What did {who} connect to, by hour?", "A scan shows as one source reaching many "
                     "destinations in a short time.", "same_time", [("src_host", "eq", [who]), ("action", "eq", ["Network"])],
                     wide[0], wide[1], "distinct:dest_host", [], "hour", view="timeline", limit=60),
                     _takeaway("{n} hour(s) with connections; the busiest reached the most destinations.", "No connections from it.")),
            AutoStep("recon_ports", spec(f"How many different ports on {target or 'the target'} were tried?", "A scan walks "
                     "through ports one by one; ordinary traffic uses a few.", "breakdown",
                     [("src_host", "eq", [who]), ("dest_host", "eq", [target or who])], tight[0], tight[1],
                     "distinct:dest_port", ["outcome_success"], view="bar", limit=5), _ports_takeaway),
            AutoStep("recon_outcome", spec("Were the connections allowed or denied?", "A scan mostly hits closed or filtered "
                     "ports, so most attempts are denied.", "breakdown", [("src_host", "eq", [who]), ("action", "eq", ["Network"])],
                     tight[0], tight[1], "count", ["outcome_success"], view="bar", limit=5),
                     _takeaway("Outcome of {total} connection attempts (False = denied).", "Nothing recorded.")),
        ]
    if stage == "Credential access" and (account or s["spray"]):
        steps: list[AutoStep] = []
        if s["spray"]:
            steps.append(AutoStep("cred_spray", spec(f"Which accounts did {s['spray']} try?", "A spray tries a few passwords against "
                         "many accounts.", "breakdown", [("src_ip", "eq", [s["spray"]])], wide[0], wide[1], "count",
                         ["user", "event_type"], view="table", limit=40),
                         _takeaway("{n} account/outcome combinations, {total} attempts.", "No attempts recorded.")))
        if account:
            steps += [
                AutoStep("cred_logons", spec(f"What were {account}'s logons, by source and outcome?", "Failures then a success, "
                         "from a source never used before, is the signature.", "same_time", [("user", "eq", [account]),
                         ("action", "eq", ["Authenticate"])], tight[0] - 1, tight[1], "count", ["src_ip", "event_type"],
                         view="table", limit=20), _takeaway("{total} logon events from {n} source/outcome combinations.", "No logons recorded.")),
                AutoStep("cred_usual", spec(f"Where does {account} usually log on from?", "Over three weeks: is this source new?",
                         "history", [("user", "eq", [account]), ("action", "eq", ["Authenticate"])], -24 * 21, to_h + 12,
                         "count", ["src_ip"], view="bar", limit=8),
                         _takeaway("{n} source(s) in three weeks.", "No earlier logons.")),
            ]
        return steps
    if stage == "Execution" and target:
        return [
            AutoStep("exec_commands", spec(f"What ran on {target}, and who ran it?", "The commands, to see which are discovery or "
                     "persistence tools.", "same_time", [("action", "eq", ["Process"]), ("dest_host", "eq", [target])],
                     wide[0], wide[1], "count", ["command", "user"], view="table", limit=30),
                     _takeaway("{n} command/account combinations ran.", "No commands recorded in the window.")),
            AutoStep("exec_history", spec(f"What had run on {target} before?", "Over three weeks: which of these are new?",
                     "history", [("action", "eq", ["Process"]), ("dest_host", "eq", [target])], -24 * 21, from_h - 1,
                     "count", ["command"], view="bar", limit=15),
                     _takeaway("{n} commands had run before, {total} runs in all.", "Nothing had ever run before: every command is new.")),
            AutoStep("exec_when", spec("When did they run?", "Commands in quick succession from one account are scripted.", "same_time",
                     [("action", "eq", ["Process"]), ("dest_host", "eq", [target])], wide[0], wide[1], "count", ["command"],
                     "hour", view="timeline", limit=10), _takeaway("Activity in {n} hour/command slots.", "Nothing ran in the window.")),
        ]
    if stage == "Exfiltration" and target:
        return [
            AutoStep("exfil_where", spec(f"Where did {target} send data outside the estate?", "Internal servers do not normally "
                     "talk to arbitrary outside addresses.", "breakdown", [("src_host", "eq", [target]), ("action", "eq", ["Network"])], wide[0], wide[1] + 4, "count", ["dest_host"], view="bar", limit=12),
                     _takeaway("{total} connections to {n} destinations; the outside address stands out among internal ones.", "No connections from it.")),
            AutoStep("exfil_history", spec(f"Has {s['exfil'] or 'that address'} been contacted before?", "A destination never used "
                     "before is more suspicious than a regular one.", "history", [("dest_host", "eq", [s["exfil"] or target])],
                     -24 * 21, to_h + 4, "count", [], "day", view="timeline", limit=60),
                     _takeaway("Contacted on {n} day(s) in three weeks.", "Never contacted before: a new destination.")),
        ]
    if stage == "Detection" and target:
        return [AutoStep("detect_alerts", spec(f"What alerts mention {target}?", "The alert's wording and its delay.", "same_time",
                 [("action", "eq", ["Alert"]), ("dest_host", "eq", [target])], from_h - 2, to_h + 6, "count", ["description", "alert_severity"],
                 view="table", limit=10), _takeaway("{n} alert(s): {total} event(s).", "No alert was recorded for this host."))]
    return []


def _events(store, stage: str, s: dict[str, Any], start: datetime, end: datetime) -> list[dict[str, Any]]:
    """A handful of the raw events behind a stage (untrusted content, shown as data)."""
    where = {"Reconnaissance": [("src_host", s["scanner"] or s["origin"])], "Credential access": [("user", s["account"])]
             if s["account"] else [("src_ip", s["spray"])], "Execution": [("dest_host", s["target"])],
             "Exfiltration": [("src_host", s["target"])], "Detection": [("dest_host", s["target"])]}[stage]
    extra = {"Reconnaissance": "action = 'Network' AND NOT outcome_success", "Credential access": "action = 'Authenticate'",
             "Execution": "action = 'Process'", "Exfiltration": "action = 'Network' AND dest_host NOT LIKE 'srv-%' "
             "AND dest_host NOT LIKE '10.%'", "Detection": "action = 'Alert'"}[stage]
    columns = store.entity_map.columns()
    clauses, params = [f"{columns[dim]} = ?" for dim, value in where if value], [value for _, value in where if value]
    if not clauses:
        return []
    return store.query(
        f"SELECT event_time, receipt_time, {columns['system']} AS system, action, {columns['event_type']} AS type_id, "
        f"{columns['user']} AS user_id, src_host, dest_host, dest_port, src_ip, command, outcome_success, description "
        f"FROM events WHERE {' AND '.join(clauses)} AND {extra} AND event_time >= ? AND event_time < ? "
        "ORDER BY event_time LIMIT 8", params + [start, end])


def stage_view(store, incident: dict[str, Any], stage: str, finding: dict[str, Any] | None) -> dict[str, Any] | None:
    """Everything the stage panel shows, or None when the stage is not one the chain can speak about."""
    listing = {item["stage"]: item for item in stage_list(incident)}
    if stage not in listing or not listing[stage]["selectable"]:
        return None
    chain = incident["chain"]
    subjects = _subjects(chain)
    from_h, to_h = _span_hours(incident)
    anchor = datetime.fromisoformat(str(incident["primary"]["bucket"]))
    steps = _steps(stage, subjects, from_h, to_h)
    pivots = run_steps(store, steps, finding)
    events = _events(store, stage, subjects, anchor + timedelta(hours=from_h - 6), anchor + timedelta(hours=to_h + 6))
    saw = _saw(stage, chain)
    seen = listing[stage]["seen"]
    return {
        "stage": stage, "seen": seen, "time": listing[stage]["time"], "why": WHY[stage],
        "saw": saw, "looked_for": None if seen else LOOKED_FOR[stage],
        "checked": None if seen else f"The statistics did not flag this stage. These checks look at {_check_subject(stage, subjects)} "
                                     "directly, so a quiet result here is evidence that it did not happen, not a gap.",
        "chart": stage_chart(store, stage, subjects, incident),
        "pivots": pivots, "events": events, "finding_id": listing[stage]["finding_id"],
        "index": STAGE_ORDER.index(stage),
    }
