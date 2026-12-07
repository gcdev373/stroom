"""Graphs of entities and their relationships, thinned to something a person can read.

With 2,400 users and 9,000 user-system pairs a whole-estate graph is a hairball, so this module never returns one:

* **Neighbourhood** of one or more centres (an entity, or everything an incident is about). It grows outwards by
  *relevance*, not by hop count. An edge is kept only if it matters to at least one end: it is among that end's
  strongest few edges of its kind (the "backbone"), or it is a large share of that end's activity (a workstation whose
  events are all one user's), or it is new. A *hub* (an application everyone uses, a department) is drawn but never
  expanded through, since everything is two steps from everything via a hub. The result is capped at ``cap`` nodes;
  what was left out is reported, per kind, so the view says "+305 more users" instead of silently dropping them.
* **Estate view**: departments, applications, feeds, servers and sites, with edges aggregated (how many people of a
  department use an application). A few dozen nodes; click one to open its neighbourhood.

Node ids are ``kind:name`` (see :mod:`statpivot.relations`). Findings name entities with an older vocabulary
(``host``, ``address``, ``device``); :data:`FINDING_KIND` maps them onto the graph's kinds so that they join up.
"""

from __future__ import annotations

from typing import Any

import duckdb

HUB_DEGREE = 40            # an entity with more neighbours than this is a hub: shown, never expanded through
TOP_K = 8                  # per node and relationship kind, the strongest edges always kept
MIN_SHARE = 0.25           # ... and any edge that is at least this share of one end's activity of that kind
DEFAULT_CAP = 60
MAX_CAP = 150
EXPAND_PER = 15            # a click on a node adds at most this many of its neighbours
MAX_EXPANDED = 12          # ... and at most this many nodes can be expanded at once
MAX_DEPTH = 2
COLLAPSE_MIN = 6           # this many leaves of one kind on one node become one "N users" node
FINDING_KIND = {"user": "user", "host": "machine", "address": "machine", "client_ip": "machine", "device": "server",
                "system": "system", "feed": "feed", "user_department": "department"}


# The graph kind of each ``contrib`` column a rule's scope can name (see :mod:`statpivot.scopes`).
COLUMN_KIND = {"user_id": "user", "client_ip": "machine", "src_host": "machine", "src_ip": "machine",
               "department": "department", "device": "server", "system": "system", "feed": "feed"}


def rule_nodes(rule: dict[str, Any]) -> list[str]:
    """The graph nodes a rule is about, as ``kind:name`` ids: a scoped new normal names one or two things, every other
    kind of rule names the entity it was recorded against."""
    body = rule.get("body") or {}
    nodes: list[str] = []
    for item in body.get("scope") or []:
        kind = COLUMN_KIND.get(item.get("column", ""))
        if kind:
            nodes.append(node_id(kind, str(item["value"])))
    if not nodes and body.get("entity"):
        node = finding_node(str(body.get("entity_dim", "")), str(body["entity"]))
        if node:
            nodes.append(node)
    return nodes


def prepare(con: duckdb.DuckDBPyConnection) -> None:
    """Rank every edge from each end's point of view (per relationship kind) once, when the data is loaded."""
    con.execute("""
        CREATE OR REPLACE TABLE edge_stats AS
        SELECT r.*,
          row_number() OVER (PARTITION BY rel, a ORDER BY events DESC, b) AS rk_a,
          events / nullif(sum(events) OVER (PARTITION BY rel, a), 0) AS share_a,
          row_number() OVER (PARTITION BY rel, b ORDER BY events DESC, a) AS rk_b,
          events / nullif(sum(events) OVER (PARTITION BY rel, b), 0) AS share_b
        FROM relationships r""")


def node_id(kind: str, name: str) -> str:
    return f"{kind}:{name}"


def split_id(nid: str) -> tuple[str, str]:
    kind, _, name = nid.partition(":")
    return kind, name


def finding_node(entity_dim: str, entity: str) -> str | None:
    """The graph node for a finding's entity, or None when it has no node (a department finding names a group)."""
    kind = FINDING_KIND.get(entity_dim)
    return node_id(kind, entity) if kind else None


def incident_centres(incident: dict[str, Any]) -> list[str]:
    """Everything an incident is about, as node ids: the actor, the systems, and the hosts and accounts of a chain."""
    nodes: list[str] = []

    def add(kind: str, name: Any) -> None:
        if name and node_id(kind, str(name)) not in nodes:
            nodes.append(node_id(kind, str(name)))

    add("user", incident.get("actor"))
    chain = incident.get("chain") or {}
    add("machine", (chain.get("scanner") or {}).get("host"))
    for target in chain.get("targets") or []:
        add("machine", target)
    add("user", (chain.get("account") or {}).get("user"))
    add("machine", (chain.get("spray") or {}).get("address") or (chain.get("account") or {}).get("from"))
    add("machine", (chain.get("exfil") or {}).get("to"))
    health = incident.get("event_health") or {}
    add("system", health.get("system"))
    primary_ = incident.get("primary") or {}
    if primary_.get("entity_dim") == "feed":
        add("feed", primary_.get("entity"))
    if not nodes:
        # Systems are context for a person or a chain (they arrive as neighbours); they are the centre only when nothing
        # more specific names the incident, because a busy application would otherwise drag in its busiest users.
        for system in incident.get("systems") or []:
            add("system", system)
    primary = incident.get("primary") or {}
    if not nodes and finding_node(primary.get("entity_dim", ""), primary.get("entity", "")):
        nodes.append(finding_node(primary["entity_dim"], primary["entity"]))
    return nodes


def _other_end(edge: dict[str, Any], nid: str) -> str:
    a, b = node_id(edge["a_kind"], edge["a"]), node_id(edge["b_kind"], edge["b"])
    return b if a == nid else a


def _edges_of(con: duckdb.DuckDBPyConnection, nid: str, window_days: int | None,
              rels: list[str] | None) -> list[dict[str, Any]]:
    """Every edge touching a node, with the rank and share at both ends."""
    kind, name = split_id(nid)
    params: list[Any] = [kind, name, kind, name]
    where = ""
    if rels:
        where += f" AND rel IN ({', '.join('?' for _ in rels)})"
        params += rels
    if window_days:
        where += f" AND last_seen >= (SELECT max(hour) FROM contrib) - INTERVAL {int(window_days)} DAY"
    cursor = con.execute(f"""
        SELECT rel, a_kind, a, b_kind, b, events, active_days, first_seen, last_seen, recent, rk_a, share_a, rk_b, share_b
        FROM edge_stats WHERE ((a_kind = ? AND a = ?) OR (b_kind = ? AND b = ?)){where}""", params)
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _matters(edge: dict[str, Any], nid: str) -> bool:
    """Does this edge matter to the end at ``nid``: among its strongest, a large share of it, or new?"""
    own_end = node_id(edge["a_kind"], edge["a"]) == nid
    rank, share = (edge["rk_a"], edge["share_a"]) if own_end else (edge["rk_b"], edge["share_b"])
    return bool(edge["recent"]) or rank <= TOP_K or (share or 0) >= MIN_SHARE


def _degrees(con: duckdb.DuckDBPyConnection, ids: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for nid in ids:
        kind, name = split_id(nid)
        row = con.execute("SELECT degree FROM entities WHERE kind = ? AND id = ?", [kind, name]).fetchone()
        out[nid] = int(row[0]) if row else 0
    return out


def _interleave(ids: list[str], weight: dict[str, float]) -> list[str]:
    """Strongest first *within each kind*, then one from each kind in turn (the rare kinds first).

    Without this the thousands of users of an application would fill the whole cap and push out its feed and servers,
    which are few but are exactly what an analyst needs to see next to it.
    """
    by_kind: dict[str, list[str]] = {}
    for nid in sorted(ids, key=lambda n: (-weight[n], n)):
        by_kind.setdefault(split_id(nid)[0], []).append(nid)
    queues = sorted(by_kind.values(), key=len)
    out: list[str] = []
    while any(queues):
        for queue in queues:
            if queue:
                out.append(queue.pop(0))
    return out


def _expand(con: duckdb.DuckDBPyConnection, nodes: dict[str, dict[str, Any]],
            edges: dict[tuple[str, str, str], dict[str, Any]], omitted: dict[str, Any], expand: list[str],
            window_days: int | None, rels: list[str] | None) -> None:
    """Add the neighbours of the nodes the analyst clicked, a few at a time, without moving the rest of the picture.

    Same thinning as everywhere: only an edge that matters to one of its ends, the kinds interleaved, and at most
    :data:`EXPAND_PER` new nodes per click (many similar leaves fold into one "N users" node afterwards).
    A node that is not in the picture (it was dropped by a later change of reach or filters) is ignored.
    """
    for x in expand[:MAX_EXPANDED]:
        if x not in nodes or nodes[x].get("group"):
            continue
        weight: dict[str, float] = {}
        found: list[dict[str, Any]] = []
        for e in _edges_of(con, x, window_days, rels):
            other = _other_end(e, x)
            if other in nodes:
                found.append(e)                            # already drawn: just join them
                continue
            if not (_matters(e, x) or _matters(e, other)):
                omitted["edges"] += 1
                continue
            found.append(e)
            weight[other] = max(weight.get(other, 0.0), float(e["events"] or 0) + (1e9 if e["recent"] else 0))
        ranked = _interleave(list(weight), weight)
        for dropped in ranked[EXPAND_PER:]:
            kind = split_id(dropped)[0]
            omitted["nodes_by_kind"][kind] = omitted["nodes_by_kind"].get(kind, 0) + 1
            key = f"{x}|{kind}"
            omitted["by_hub"][key] = omitted["by_hub"].get(key, 0) + 1
        for nid in ranked[:EXPAND_PER]:
            nodes[nid] = {"id": nid, "centre": False, "depth": nodes[x]["depth"] + 1}
        nodes[x]["expanded"] = True
        for e in found:
            a, b = node_id(e["a_kind"], e["a"]), node_id(e["b_kind"], e["b"])
            if a in nodes and b in nodes:
                edges[(e["rel"], a, b)] = e


def neighbourhood(con: duckdb.DuckDBPyConnection, centres: list[str], depth: int = 1, cap: int = DEFAULT_CAP,
                  window_days: int | None = None, rels: list[str] | None = None,
                  expand: list[str] | None = None) -> dict[str, Any]:
    """The thinned neighbourhood of one or more centres: at most ``cap`` nodes, centres always included.

    ``expand`` lists nodes whose neighbours the analyst has asked to see (a click); they are added on top of ``cap``.
    """
    cap = max(len(centres), min(cap, MAX_CAP))
    depth = max(1, min(depth, MAX_DEPTH))
    nodes: dict[str, dict[str, Any]] = {c: {"id": c, "centre": True, "depth": 0} for c in centres}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    omitted: dict[str, Any] = {"edges": 0, "nodes_by_kind": {}, "by_hub": {}}
    frontier = list(centres)
    for level in range(1, depth + 1):
        weight: dict[str, float] = {}
        via: dict[str, str] = {}
        found: list[dict[str, Any]] = []
        degree = _degrees(con, frontier)
        for source in frontier:
            if level > 1 and degree.get(source, 0) > HUB_DEGREE:
                continue                                   # a hub is shown, not expanded through
            for e in _edges_of(con, source, window_days, rels):
                other = _other_end(e, source)
                if other in centres and source in centres:
                    found.append(e)                        # two centres are always joined, if they are related
                    continue
                if not (_matters(e, source) or _matters(e, other)):
                    omitted["edges"] += 1
                    continue
                found.append(e)
                weight[other] = max(weight.get(other, 0.0), float(e["events"] or 0) + (1e9 if e["recent"] else 0))
                via.setdefault(other, source)
        ranked = _interleave([n for n in weight if n not in nodes], weight)
        room = max(cap - len(nodes), 0)
        for dropped in ranked[room:]:
            kind = split_id(dropped)[0]
            omitted["nodes_by_kind"][kind] = omitted["nodes_by_kind"].get(kind, 0) + 1
            key = f"{via[dropped]}|{kind}"
            omitted["by_hub"][key] = omitted["by_hub"].get(key, 0) + 1
        for nid in ranked[:room]:
            nodes[nid] = {"id": nid, "centre": False, "depth": level}
        for e in found:
            a, b = node_id(e["a_kind"], e["a"]), node_id(e["b_kind"], e["b"])
            if a in nodes and b in nodes:
                edges[(e["rel"], a, b)] = e
        frontier = [n for n in ranked[:room]]
    if expand:
        _expand(con, nodes, edges, omitted, expand, window_days, rels)
    return finish(con, nodes, edges, omitted, centres, cap)



def _collapse(nodes: dict[str, dict[str, Any]], edges: dict[tuple[str, str, str], dict[str, Any]],
              omitted: dict[str, Any]) -> list[dict[str, Any]]:
    """Fold many similar leaves of one kind on one node into a single "N users" node (click to expand).

    A leaf is a non-centre node with a single edge in the picture. Leaves are only folded when there are at least
    ``COLLAPSE_MIN`` of the same kind on the same neighbour, so a handful stay individually visible.
    """
    degree: dict[str, int] = {}
    for _, a, b in edges:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    groups: dict[tuple[str, str, str], list[str]] = {}
    for rel, a, b in edges:
        for leaf, hub in ((a, b), (b, a)):
            if not nodes[leaf]["centre"] and not nodes[leaf].get("expanded") and degree[leaf] == 1:
                groups.setdefault((hub, split_id(leaf)[0], rel), []).append(leaf)
    folded: list[dict[str, Any]] = []
    for (hub, kind, rel), leaves in groups.items():
        if len(leaves) < COLLAPSE_MIN:
            continue
        members = sorted(leaves)
        gid = f"group:{hub}|{kind}|{rel}"
        # Users that did not fit in the cap but hang from the same node belong to the same group: say how many there are.
        hidden = omitted.get("by_hub", {}).pop(f"{hub}|{kind}", 0)
        if hidden:
            omitted["nodes_by_kind"][kind] -= hidden
            if omitted["nodes_by_kind"][kind] <= 0:
                omitted["nodes_by_kind"].pop(kind, None)
        folded.append({"id": gid, "kind": "group", "of": kind, "count": len(members) + hidden, "shown": len(members),
                       "members": members[:12],
                       "hub": hub, "rel": rel, "events": sum(int(edges[k]["events"] or 0) for k in edges
                                                          if k[0] == rel and (k[1] in members or k[2] in members)),
                       "recent": any(edges[k]["recent"] for k in edges
                                     if k[0] == rel and (k[1] in members or k[2] in members))})
        for rel_, a, b in list(edges):
            if rel_ == rel and (a in members or b in members):
                del edges[(rel_, a, b)]
        for member in members:
            nodes.pop(member, None)
        nodes[gid] = {"id": gid, "centre": False, "depth": nodes[hub]["depth"] + 1, "group": True}
        a, b = (gid, hub) if rel in ("uses", "member_of") else (hub, gid)
        edges[(rel, a, b)] = {"rel": rel, "a_kind": "group", "a": gid.partition(":")[2], "b_kind": split_id(b)[0],
                              "b": split_id(b)[1], "events": folded[-1]["events"], "recent": folded[-1]["recent"],
                              "active_days": None, "first_seen": None, "last_seen": None, "_a": a, "_b": b}
    return folded


def _details(con: duckdb.DuckDBPyConnection, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Totals and first/last seen for each plain node, from the entities table."""
    out: dict[str, dict[str, Any]] = {}
    for nid in ids:
        kind, name = split_id(nid)
        row = con.execute("SELECT events, degree, first_seen, last_seen FROM entities WHERE kind = ? AND id = ?",
                          [kind, name]).fetchone()
        out[nid] = ({"events": int(row[0]), "degree": int(row[1]), "first_seen": str(row[2]) if row[2] else None,
                     "last_seen": str(row[3]) if row[3] else None} if row else
                    {"events": 0, "degree": 0, "first_seen": None, "last_seen": None})
    return out


def finish(con: duckdb.DuckDBPyConnection, nodes: dict[str, dict[str, Any]], edges: dict[tuple[str, str, str], dict[str, Any]],
           omitted: dict[str, Any], centres: list[str], cap: int) -> dict[str, Any]:
    """Collapse leaves, attach details, and describe what was left out."""
    folded = _collapse(nodes, edges, omitted)
    plain = [n for n in nodes if not nodes[n].get("group")]
    details = _details(con, plain)
    out_nodes = []
    for nid, node in nodes.items():
        if node.get("group"):
            g = next(f for f in folded if f["id"] == nid)
            out_nodes.append({**node, "kind": "group", "of": g["of"], "count": g["count"], "shown": g["shown"],
                              "members": g["members"],
                              "name": f"{g['count']} {g['of']}s", "events": g["events"], "hub": g["hub"]})
        else:
            kind, name = split_id(nid)
            out_nodes.append({**node, "kind": kind, "name": name, "expanded": bool(node.get("expanded")), **details[nid],
                              "hub": details[nid]["degree"] > HUB_DEGREE and not node["centre"]})
    out_edges = []
    for (rel, a, b), e in edges.items():
        out_edges.append({"rel": rel, "source": e.get("_a", a), "target": e.get("_b", b), "events": int(e["events"] or 0),
                          "active_days": e["active_days"], "first_seen": str(e["first_seen"]) if e["first_seen"] else None,
                          "last_seen": str(e["last_seen"]) if e["last_seen"] else None, "recent": bool(e["recent"])})
    left = sum(omitted["nodes_by_kind"].values())
    return {"nodes": out_nodes, "edges": out_edges, "centres": centres, "cap": cap,
            "omitted": {"nodes": left, "nodes_by_kind": omitted["nodes_by_kind"], "edges": omitted["edges"]},
            "note": (f"Showing {len(out_nodes)} nodes. {left} more connected to these were left out, keeping each "
                     "one's strongest and newest connections." if left else None)}


def badges(nodes: list[dict[str, Any]], open_by_entity: dict[str, int], rules: dict[str, int],
           notes: dict[str, int] | None = None) -> None:
    """Mark nodes that have open incidents, recorded rules (known behaviours, new normals...) or notes (an analyst is
    watching it, or it has a source-quality note) in place."""
    for node in nodes:
        node["open_incidents"] = open_by_entity.get(node["id"], 0)
        node["rules"] = rules.get(node["id"], 0)
        node["notes"] = (notes or {}).get(node["id"], 0)



def estate(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """The whole estate at a coarse level: departments, applications, feeds, servers and sites.

    People and machines are aggregated away (a department-to-application edge counts how many of its people use the
    application), so it is a few dozen nodes however many users there are. Click a node for its neighbourhood.
    """
    rows = con.execute("""
        SELECT m.b department, u.b system, count(DISTINCT u.a) people, sum(u.events)::BIGINT events,
               max(u.recent::INT) recent
        FROM relationships u JOIN relationships m ON m.rel = 'member_of' AND m.a = u.a
        WHERE u.rel = 'uses' GROUP BY 1, 2""").fetchall()
    people = dict(con.execute("SELECT b, count(*) FROM relationships WHERE rel = 'member_of' GROUP BY 1").fetchall())
    other = con.execute("""
        SELECT rel, a_kind, a, b_kind, b, events, recent FROM relationships
        WHERE rel IN ('runs_on', 'arrives_via', 'located_at')""").fetchall()
    nodes: dict[str, dict[str, Any]] = {}
    edges = []

    def node(kind: str, name: str, **extra: Any) -> str:
        nid = node_id(kind, name)
        nodes.setdefault(nid, {"id": nid, "kind": kind, "name": name, "centre": False, "depth": 0, **extra})
        return nid

    for dept, system, n, events, recent in rows:
        a = node("department", dept, people=int(people.get(dept, 0)))
        b = node("system", system)
        edges.append({"rel": "uses", "source": a, "target": b, "events": int(events), "people": int(n),
                      "recent": bool(recent), "active_days": None, "first_seen": None, "last_seen": None})
    for rel, a_kind, a_name, b_kind, b_name, events, recent in other:
        a, b = node(a_kind, a_name), node(b_kind, b_name)
        edges.append({"rel": rel, "source": a, "target": b, "events": int(events or 0), "people": None,
                      "recent": bool(recent), "active_days": None, "first_seen": None, "last_seen": None})
    # A department-to-application edge is only worth drawing when a good share of the department uses it.
    keep = [e for e in edges if e["rel"] != "uses" or e["people"] >= 0.1 * max(nodes[e["source"]].get("people", 1), 1)]
    return {"nodes": list(nodes.values()), "edges": keep, "centres": [], "cap": len(nodes),
            "omitted": {"nodes": 0, "nodes_by_kind": {}, "edges": len(edges) - len(keep)},
            "note": "Departments and applications, with edges where at least a tenth of a department uses an "
                    "application. Click any node to see its neighbourhood."}
