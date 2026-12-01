"""Attack chains: findings tied together by the hosts, addresses and accounts they share.

A scan, a failed-then-successful logon, a rare command and an alert are four findings about four different entities
(a workstation, an account, a server, an alert system). What makes them one incident is the relationships: the logon
came *from* the scanner, the command ran *on* the scanned server, the alert names both. This module derives those
relationship keys for a finding, so grouping can join them, and orders a chain's stages in time with a stage name.

Stages follow the usual kill chain: reconnaissance, credential access, execution, exfiltration, detection.
"""

from __future__ import annotations

from typing import Any

import duckdb

SECURITY_SYSTEMS = ("Identity", "Firewall", "Server OS Audit", "Endpoint Protection")
NET_KINDS = ("port_scan", "host_sweep", "spray", "compromise", "rare_command")
STAGE = {"port_scan": "Reconnaissance", "host_sweep": "Reconnaissance", "spray": "Credential access",
         "compromise": "Credential access", "rare_command": "Execution"}
STAGE_WHAT = {"port_scan": "port scan", "host_sweep": "host sweep", "spray": "password spray",
              "compromise": "logon after failures", "rare_command": "commands never seen on this server"}
STAGE_ORDER = ["Reconnaissance", "Credential access", "Execution", "Exfiltration", "Detection"]


def chain_keys(con: duckdb.DuckDBPyConnection, f: dict[str, Any]) -> set[str]:
    """Hosts, addresses and accounts a finding is about or came from. Two findings sharing a key are linked.

    Keys are prefixed by kind so a host named like a user never collides.
    """
    kind, entity, bucket = f["kind"], f["entity"], f["bucket"]
    keys: set[str] = set()
    if f["entity_dim"] == "user" and kind not in NET_KINDS:
        return {f"acct:{entity}"}          # an account's own activity joins a chain that names the account
    if kind == "spike" and f["action"] in ("Network", "*") and (
            entity in ("Firewall", "FEED-NET") or str(entity).startswith("fw-")):
        # A volume spike on the firewall, its device or its feed is the *symptom* of whatever fanned out in that hour:
        # tie it to the scanning source so it is part of that incident, not a separate "feed volume rose" one.
        scanners = con.execute("SELECT src_host FROM fanout WHERE hour <= ?::TIMESTAMP + INTERVAL 1 DAY "
                               "AND hour >= ?::TIMESTAMP", [bucket, bucket]).fetchall()
        if scanners:
            return {f"host:{h}" for (h,) in scanners}
    if kind in ("port_scan", "host_sweep"):
        keys.add(f"host:{entity}")
        keys |= {f"host:{h}" for (h,) in con.execute(
            "SELECT DISTINCT dest_host FROM events WHERE action = 'Network' AND src_host = ? "
            "AND date_trunc('hour', event_time) = ?::TIMESTAMP AND NOT outcome_success AND dest_host LIKE 'srv-%'",
            [entity, bucket]).fetchall()}
    elif kind == "spray":
        keys.add(f"addr:{entity}")
    elif kind == "compromise":
        keys |= {f"acct:{entity}", f"addr:{f.get('subject')}", f"host:{f.get('subject')}"}
        keys |= {f"host:{h}" for (h,) in con.execute(
            "SELECT DISTINCT dest_host FROM events WHERE user_id = ? AND src_ip = ? AND action = 'Authenticate' "
            "AND date_trunc('hour', event_time) = ?::TIMESTAMP AND dest_host IS NOT NULL",
            [entity, f.get("subject"), bucket]).fetchall()}
    elif kind == "rare_command":
        keys.add(f"host:{entity}")
        keys |= {f"acct:{a}" for (a,) in con.execute(
            "SELECT DISTINCT user_id FROM events WHERE action = 'Process' AND dest_host = ? AND command = ? "
            "AND date_trunc('hour', event_time) = ?::TIMESTAMP", [entity, f.get("subject"), bucket]).fetchall()}
        keys |= {f"host:{s}" for (s,) in con.execute(
            "SELECT DISTINCT src_host FROM events WHERE action = 'Process' AND dest_host = ? AND command = ? "
            "AND src_host IS NOT NULL", [entity, f.get("subject")]).fetchall()}
    elif kind == "new_value" and f["entity_dim"] == "system" and entity in SECURITY_SYSTEMS and f.get("subject"):
        column = "object_name" if f["measure"] == "new_object" else "type_id"
        for user, src, dest in con.execute(
                f"SELECT DISTINCT user_id, src_host, dest_host FROM events WHERE system_name = ? AND {column} = ? "
                "AND date_trunc('hour', event_time) = ?::TIMESTAMP", [entity, f["subject"], bucket]).fetchall():
            keys |= {f"acct:{user}"} if user else set()
            keys |= {f"host:{h}" for h in (src, dest) if h}
    elif f["entity_dim"] == "system" and entity in ("Endpoint Protection", "Server OS Audit"):
        keys |= {f"host:{h}" for (h,) in con.execute(
            "SELECT DISTINCT dest_host FROM events WHERE system_name = ? AND date_trunc('hour', event_time) = ?::TIMESTAMP "
            "AND dest_host IS NOT NULL UNION SELECT DISTINCT src_host FROM events WHERE system_name = ? "
            "AND date_trunc('hour', event_time) = ?::TIMESTAMP AND src_host IS NOT NULL",
            [entity, bucket, entity, bucket]).fetchall()}
    return keys


def is_chain_finding(f: dict[str, Any]) -> bool:
    """A finding that belongs to the network/authentication view and so joins incidents only through its
    relationship keys. Business findings (a user's exports, a system's volume) keep their ordinary grouping and
    additionally gain their account key, so that they can still join a chain that names the account."""
    return f["kind"] in NET_KINDS or (f["entity_dim"] == "system" and f["entity"] in SECURITY_SYSTEMS)


def stage_of(f: dict[str, Any]) -> str | None:
    """The kill-chain stage a finding represents, if any."""
    if f["kind"] in STAGE:
        return STAGE[f["kind"]]
    if f["entity_dim"] == "system" and f["entity"] == "Endpoint Protection":
        return "Detection"
    return None


def describe_chain(members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The incident's stages in kill-chain order, each with when it started and what it was."""
    stages: dict[str, dict[str, Any]] = {}
    for m in sorted(members, key=lambda item: str(item["bucket"])):
        stage = stage_of(m)
        if stage and stage not in stages:
            stages[stage] = {"stage": stage, "time": str(m["bucket"]), "finding_id": m["finding_id"],
                             "kind": m["kind"], "entity": m["entity"],
                             "what": STAGE_WHAT.get(m["kind"], "security alert")}
    return sorted(stages.values(), key=lambda item: STAGE_ORDER.index(item["stage"]))


def chain_summary(con: duckdb.DuckDBPyConnection, members: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Facts about an attack chain, worked out from the events themselves: who scanned what, what the account did
    next, which commands ran, where the data went. Returns None when the incident is not a network chain."""
    scans = [m for m in members if m["kind"] in ("port_scan", "host_sweep")]
    logons = [m for m in members if m["kind"] == "compromise"]
    sprays = [m for m in members if m["kind"] == "spray"]
    commands = [m for m in members if m["kind"] == "rare_command"]
    if not (scans or logons or sprays or commands):
        return None
    # Findings are one per host per day, so read every rare command from the detector's table.
    hosts = sorted({m["entity"] for m in commands})
    all_commands = sorted({c for (c,) in con.execute(
        "SELECT command FROM rare_commands WHERE dest_host IN (SELECT unnest(?::VARCHAR[]))", [hosts]).fetchall()}
    ) if hosts else []
    summary: dict[str, Any] = {"stages": describe_chain(members), "scanner": None, "targets": [], "account": None,
                               "spray": None, "exfil": None, "alert": None, "commands": all_commands}
    if scans:
        top = max(scans, key=lambda m: float(m["value"]))
        summary["scanner"] = {"host": top["entity"], "ports": int(top["value"]) if top["kind"] == "port_scan" else None,
                              "hosts": int(top["value"]) if top["kind"] == "host_sweep" else None}
        # The scan's target is where most of the denied connections went; ordinary background denials elsewhere are not.
        summary["targets"] = [h for (h,) in con.execute(
            "SELECT dest_host FROM events WHERE action = 'Network' AND src_host = ? AND NOT outcome_success "
            "AND date_trunc('hour', event_time) = ?::TIMESTAMP AND dest_host LIKE 'srv-%' "
            "GROUP BY 1 HAVING count(*) >= 10 ORDER BY count(*) DESC", [top["entity"], top["bucket"]]).fetchall()]
    if logons:
        top = max(logons, key=lambda m: float(m["score"]))
        summary["account"] = {"user": top["entity"], "from": top.get("subject"), "failures": int(top["value"]) - 1,
                              "time": str(top["bucket"])}
    if sprays:
        top = max(sprays, key=lambda m: float(m["value"]))
        summary["spray"] = {"address": top["entity"], "accounts": int(top["value"])}
    target = (summary["targets"] or [None])[0]
    if target:
        row = con.execute(
            "SELECT dest_host, count(*) FROM events WHERE action = 'Network' AND src_host = ? AND outcome_success "
            "AND dest_host NOT LIKE 'srv-%' AND dest_host NOT LIKE '10.%' GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            [target]).fetchone()
        if row:
            summary["exfil"] = {"from": target, "to": row[0], "connections": int(row[1])}
        alert = con.execute(
            "SELECT event_time, receipt_time, description FROM events WHERE action = 'Alert' AND dest_host = ? "
            "ORDER BY event_time DESC LIMIT 1", [target]).fetchone()
        if alert:
            summary["alert"] = {"time": str(alert[0]), "received": str(alert[1]), "what": alert[2],
                                "late_minutes": round((alert[1] - alert[0]).total_seconds() / 60)}
    return summary


def chain_concern(summary: dict[str, Any], criticality: float, base: float) -> float:
    """Concern for an attack chain. Each distinct stage that is evidenced adds to it, because the sequence is the
    signal: a scan alone is noisy, a scan followed by a credential success and rare commands is a compromise.
    Reaching a critical target, and data leaving, add more.
    """
    stages = len(summary["stages"])
    score = 30 + 14 * max(stages - 1, 0) + 14 * criticality
    if summary.get("account") and summary["account"]["failures"] >= 1:
        score += 8                               # a success after failures
    if summary.get("exfil"):
        score += 12                              # data left the estate
    if summary.get("spray") and summary.get("account"):
        score += 10                              # spraying followed by a success
    return round(min(max(score, base), 100.0), 1)


def chain_headline(summary: dict[str, Any]) -> tuple[str, list[str]]:
    """A plain-language story of the chain, and the supporting facts in kill-chain order."""
    parts, facts = [], []
    scanner, account = summary.get("scanner"), summary.get("account")
    target = (summary["targets"] or ["a server"])[0]
    if scanner:
        what = f"{scanner['ports']:,} ports on {target}" if scanner.get("ports") else f"{scanner['hosts']:,} hosts"
        parts.append(f"{scanner['host']} scanned {what}")
    if summary.get("spray"):
        parts.append(f"{summary['spray']['address']} tried {summary['spray']['accounts']} accounts")
    if account:
        n_failed = account["failures"]
        failed = f" after {n_failed} failed attempt{'s' if n_failed != 1 else ''}" if n_failed else ""
        origin = f" from {account['from']}" if account.get("from") else ""
        parts.append(f"{account['user']} then logged on{origin}{failed}")
    if summary["commands"]:
        n = len(summary["commands"])
        parts.append(f"ran {n} command{'s' if n != 1 else ''} never seen on that server")
    text = (", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]) if parts else "Attack chain"
    for stage in summary["stages"]:
        facts.append(f"{stage['stage']}: {stage['what']} at {stage['time'][11:16]}")
    if summary["commands"]:
        facts.append("Commands never seen there before: " + ", ".join(summary["commands"]))
    if summary.get("exfil"):
        exfil = summary["exfil"]
        facts.append(f"Then {exfil['connections']} outbound connections from {exfil['from']} to {exfil['to']}, "
                     "outside the estate")
    if summary.get("alert"):
        alert = summary["alert"]
        late = f" - reached the log {alert['late_minutes']} minutes late" if alert["late_minutes"] >= 5 else ""
        facts.append(f"The IDS alerted at {alert['time'][11:16]}{late}")
    return text + ".", facts

