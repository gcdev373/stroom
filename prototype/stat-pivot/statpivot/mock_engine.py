"""Deterministic, offline stand-in for the model. It is clearly labelled as such in the UI.

It follows the same contract as the LLM: a structured assessment, steps as pivot specs, hypothesis updates from
evidence and rule drafts. It does this with simple rules over the finding and the step results, so the whole
experience can be demonstrated and tested without an endpoint. It is not meant to be clever.
"""

from __future__ import annotations

from typing import Any

from statpivot.pivot import PivotError, PivotSpec, validate

MEASURE_TO_SPEC = {"count": "count", "distinct_user": "distinct:user", "distinct_device": "distinct:device",
                   "distinct_object": "distinct:object", "receipt_delay_s": "delay",
                   # the detector findings' own measures, as pivot measures
                   "distinct_port": "distinct:dest_port", "distinct_host": "distinct:dest_host",
                   "distinct_account": "distinct:user", "new_command": "distinct:command"}
CHANGE_ACTIONS = ["Update", "Install", "Authorise"]


def spec(title: str, rationale: str, intent: str, filters: list[tuple[str, str, list[str]]], from_h: float,
         to_h: float, measure: str = "count", group_by: list[str] | None = None, grain: str = "none",
         compare: str = "none", view: str = "table", limit: int = 20) -> dict[str, Any]:
    """Build a pivot-spec dict in the same shape the model produces."""
    return {"title": title, "rationale": rationale, "intent": intent,
            "filters": [{"dim": dim, "op": op, "values": values} for dim, op, values in filters],
            "window": {"anchor": "finding", "from_hours": from_h, "to_hours": to_h, "start": None, "end": None},
            "measure": measure, "group_by": group_by or [], "time_grain": grain, "compare": compare,
            "view": view, "limit": limit}


def _hyp(hyp_id: str, statement: str, kind: str) -> dict[str, Any]:
    return {"id": hyp_id, "statement": statement, "kind": kind, "status": "open", "evidence": []}


def _history(f: dict[str, Any], scope: list[tuple[str, str, list[str]]]) -> dict[str, Any]:
    measure = MEASURE_TO_SPEC.get(f["measure"], "count")
    compare = "baseline" if f["entity_dim"] in ("system", "user", "device", "feed") and measure != "delay" else "none"
    return spec("Has this happened before?", "Is this a one-off or a recurring pattern? Compare with the learned "
                "normal over three weeks.", "history", scope, -24 * 21, 72,
                measure if measure != "delay" else "count", grain="day", compare=compare, view="timeline", limit=60)


def _span_after(f: dict[str, Any]) -> int:
    """Hours after the finding's bucket start that its bucket covers (a daily finding is stamped at midnight)."""
    return 24 if f["grain"] == "day" or f["kind"] == "drift" else 2


def _changes(f: dict[str, Any]) -> dict[str, Any]:
    if f["entity_dim"] == "user":
        return spec("What changed just before?", "Any account, permission or configuration changes by or for "
                    "this user in the previous week?", "what_changed",
                    [("user", "eq", [f["entity"]]), ("action", "in", CHANGE_ACTIONS)], -24 * 7, 2,
                    group_by=["action", "description"])
    scope_dim = "feed" if f["entity_dim"] == "feed" else "system" if f["entity_dim"] == "system" else "device"
    return spec("What changed just before?", "Look for configuration or release activity shortly before or "
                "during the anomaly that could explain it.", "what_changed",
                [(scope_dim, "eq", [f["entity"]]), ("action", "in", CHANGE_ACTIONS)], -24, _span_after(f),
                group_by=["user", "description"])


def _plan(f: dict[str, Any], has_health_issue: bool) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Headline, hypotheses and steps for a finding, chosen by its shape (not a fixed list)."""
    dim, entity, action, kind = f["entity_dim"], f["entity"], f["action"], f["kind"]
    value, expected = f.get("value") or 0, f.get("expected") or 0
    scope = [(dim, "eq", [entity])] + ([("action", "eq", [action])] if action not in ("*", None) else [])

    if dim == "feed":
        delay = f["measure"] == "receipt_delay_s"
        hyps = [_hyp("h1", "A collection or forwarding problem on the feed (data quality)", "data_quality"),
                _hyp("h2", "A genuine change in activity on the systems behind the feed", "routine")]
        steps = [
            {"tests": ["h1", "h2"], "spec": spec(
                "Which systems are affected?", "If every system on the feed changed at the same time, the feed itself "
                "is the cause.", "breakdown", [("feed", "eq", [entity])], -12, 12, "delay" if delay else "count",
                ["system"], "hour", view="timeline")},
            {"tests": ["h2"], "spec": spec(
                "Did activity really change elsewhere?", "Compare with the other feeds over the same hours.",
                "who_else", [("feed", "ne", [entity])], -12, 12, "count", ["feed"], "hour", view="timeline")},
            {"tests": ["h1"], "spec": _history(f, [("feed", "eq", [entity])])},
        ]
        what = "receipt delay (s)" if delay else f["measure"].replace("_", " ")
        return f"{entity}: {what} {value:,.0f} against ~{expected:,.0f} expected", hyps, steps

    if kind == "new_value":
        hyps = [_hyp("h1", "A release or configuration change introduced it (routine)", "routine"),
                _hyp("h2", "Unusual or unauthorised use of the system", "concerning")]
        steps = [{"tests": ["h1"], "spec": _changes(f)},
                 {"tests": ["h2"], "spec": spec(
                     "Who is using it?", "Is it one account or many, and in which department?", "who_else",
                     scope, -2, 24, "count", ["user", "user_department"])},
                 {"tests": ["h1", "h2"], "spec": _history(f, scope)}]
        label = f["measure"].replace("new_", "").replace("_", " ")
        return f"{entity}: a {label} not seen before appeared ({value:,.0f} events)", hyps, steps

    hyps = [_hyp("h1", "A planned change, release or rollout (routine)", "routine"),
            _hyp("h2", "A scheduled job or automation (routine)", "routine"),
            _hyp("h3", "Misuse, compromise or data exfiltration", "concerning")]
    if has_health_issue:
        hyps.append(_hyp("h4", "A data-quality artefact caused by a feed problem", "data_quality"))
    measure = MEASURE_TO_SPEC.get(f["measure"], "count")
    if dim == "user":
        steps = [
            {"tests": ["h2", "h3"], "spec": _history(f, scope)},
            {"tests": ["h3"], "spec": spec(
                "What does normal look like for its peers?", "Do other people do this as much? Compare the top "
                "users for the same action over two weeks.", "peers",
                [("action", "eq", [action])] if action != "*" else [], -24 * 14, 24, measure, ["user"], limit=15)},
            {"tests": ["h3"], "spec": spec(
                "What else did it do at the same time?", "Which objects did it touch, and are they ones it normally "
                "uses?", "same_time", [("user", "eq", [entity])], -24 * 7, 24, "count", ["action", "object"])},
            {"tests": ["h1"], "spec": _changes(f)},
        ]
    else:
        steps = [
            {"tests": ["h1"], "spec": _changes(f)},
            {"tests": ["h1", "h2", "h3"], "spec": spec(
                "Who else does this?", "Many users across departments suggests a rollout; a few accounts suggest a "
                "job or misuse.", "who_else", scope, 0, 24, "count", ["user_department"], limit=20)},
            {"tests": ["h2", "h3"], "spec": _history(f, scope)},
            {"tests": ["h1", "h3"], "spec": spec(
                "What else happened at the same time?", "Which objects were involved? A single new object points "
                "to a rollout.", "same_time", scope, 0, 24, "count", ["object"], limit=15)},
        ]
    ratio = f"{value / expected:.1f}x normal" if expected else "from nothing"
    return (f"{entity} ({dim}): {f['measure'].replace('_', ' ')} {value:,.0f} against ~{expected:,.0f} "
            f"expected ({ratio})"), hyps, steps


def _chain_hypotheses(chain: dict[str, Any], cited) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Explanations and deeper steps for an attack chain, judged from the stages the statistics found."""
    stages = {s["stage"] for s in chain["stages"]}
    account, scanner = chain.get("account") or {}, chain.get("scanner") or {}
    # Evidence of a sequence: several kill-chain stages, or a spray across many accounts that ended in one success.
    sequence = len(stages) >= 2 or bool((chain.get("spray") or {}).get("accounts", 0) >= 10 and account)
    hyps = [
        {"id": "h1", "statement": "Authorised security testing or a vulnerability scan", "kind": "routine",
         "status": "ruled_out" if (chain.get("account") and chain.get("commands")) else "open",
         "evidence": cited("reach", "commands")},
        {"id": "h2", "statement": ("A compromised host is being used to reach a server and its credentials"
                                    if scanner else "An account has been compromised by password spraying"),
         "kind": "concerning", "status": "supported" if sequence else "open",
         "evidence": cited("reach", "account", "commands", "accounts_tried", "usual_source")},
    ]
    if chain.get("exfil"):
        hyps.append({"id": "h3", "statement": "Data is being taken out of the estate", "kind": "concerning",
                     "status": "supported", "evidence": cited("outbound")})
    steps = []
    if account.get("user"):
        steps.append({"tests": ["h2"], "spec": spec(
            f"Has {account['user']} used these systems before?", "A service account that suddenly acts interactively "
            "from a workstation is unusual.", "history", [("user", "eq", [account["user"]])], -24 * 21, 24, "count",
            ["src_ip"], limit=10)})
    if scanner.get("host"):
        steps.append({"tests": ["h2"], "spec": spec(
            f"Who else uses {scanner['host']}?", "Whether the host is shared or belongs to one person.", "who_else",
            [("src_host", "eq", [scanner["host"]]), ("action", "eq", ["Authenticate"])], -24 * 21, 24, "count",
            ["user"], limit=10)})
    return hyps, steps


def _from_incident(context: dict[str, Any]) -> dict[str, Any]:
    """An assessment written from an incident and its automatic pivots, as the model would do with that evidence.

    The pivots have already been run, so hypotheses are judged from their takeaways now, and the suggested steps go
    deeper than the obvious ones.
    """
    inc, pivots = context["incident"], {p["id"]: p for p in context["automatic_pivots"]}
    cited = lambda *ids: [i for i in ids if i in pivots]  # noqa: E731
    hyps: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    caveats = [f"Feed {h['feed']} was {h['status']} between {h['start']} and {h['end']}: absence of data here may "
               "mean 'we cannot see' rather than 'nothing happened'." for h in context.get("source_health", [])[:2]]
    ev, category = inc["evidence"], inc["category"]
    no_precedent = "no precedent" in (pivots.get("precedents") or pivots.get("history") or {}).get("takeaway", "")
    chain = inc.get("chain")
    if chain:
        hyps, steps = _chain_hypotheses(chain, cited)
    elif category == "security" and inc.get("actor"):
        actor = inc["actor"]
        hyps = [
            {"id": "h1", "statement": f"{actor} is doing planned bulk work (a migration, audit or hand-over)",
             "kind": "routine", "status": "open", "evidence": cited("same_time")},
            {"id": "h2", "statement": f"{actor}'s account is being misused, or data is being taken",
             "kind": "concerning", "status": "supported" if ev.get("off_hours_score", 0) >= 0.6 else "open",
             "evidence": cited("precedents", "peers", "what_touched")},
        ]
        steps = [
            {"tests": ["h2"], "spec": spec("Which sessions and devices were used?", "Is it the usual device and "
                                           "location for this user?", "same_time", [("user", "eq", [actor])],
                                           -4, 24, "count", ["device", "client_ip"], limit=10)},
            {"tests": ["h1", "h2"], "spec": spec(
                f"Who else uses {inc['primary']['action'].lower()} on {(inc['systems'] or ['this system'])[0]}?",
                "If only this user does, it is not shared work.", "who_else",
                [("system", "in", inc["systems"] or [inc["primary"]["entity"]]),
                 ("action", "eq", [inc["primary"]["action"]])], -24 * 21, 24, "count", ["user"], limit=10)},
        ]
    elif category == "data_source":
        hyps = [{"id": "h1", "statement": "A collection or forwarding problem on the feed", "kind": "data_quality",
                 "status": "open", "evidence": cited("feed_systems")},
                {"id": "h2", "statement": "A real change in activity on the systems behind it", "kind": "routine",
                 "status": "open", "evidence": cited("other_feeds")}]
    elif ev.get("shape") == "broad":
        change = inc.get("change_record") or {}
        hyps = [
            {"id": "h1", "statement": "A planned rollout or change made it visible to everyone (routine)", "kind": "routine",
             "status": "supported" if change else "open", "evidence": cited("what_changed", "departments")},
            {"id": "h2", "statement": "A link or client misconfiguration sending traffic (routine)", "kind": "routine",
             "status": "open", "evidence": []},
            {"id": "h3", "statement": "Credential sharing or scraping", "kind": "concerning",
             "status": "ruled_out" if ev.get("top_share", 1) < 0.02 else "open", "evidence": cited("departments")},
        ]
    else:
        hyps = [{"id": "h1", "statement": "A release or configuration change introduced this (routine)",
                 "kind": "routine", "status": "open", "evidence": cited("what_changed", "who")},
                {"id": "h2", "statement": "Unexpected use of the system", "kind": "concerning", "status": "open",
                 "evidence": cited("who", "history")}]
    if inc.get("source_degraded"):
        caveats.append("Some of this incident depends on a degraded feed; counts may be low.")
    significance = "high" if inc["concern_level"] >= 4 else "medium" if inc["concern_level"] >= 3 else "low"
    what = inc["headline"] + " " + " ".join(inc.get("facts", [])[:3])
    if no_precedent:
        what += " There is no precedent in the previous three weeks."
    return {"headline": inc["headline"], "what_happened": what, "significance": significance, "hypotheses": hyps,
            "caveats": caveats, "steps": steps}


class MockEngine:
    """Rule-based engine with the same interface as LlmEngine."""

    name = "mock"

    def assess(self, context: dict[str, Any], tools) -> dict[str, Any]:
        if context.get("incident") is not None and context.get("automatic_pivots") is not None:
            result = _from_incident(context)
            result["steps"] = [step for step in result["steps"] if self._valid(step["spec"], tools)]
            return result
        f = context["finding"]
        health = context.get("source_health") or []
        headline, hyps, steps = _plan(f, bool(health) and f["entity_dim"] != "feed")
        caveats = [f"Feed {row['feed']} was {row['status']} from {row['start']} to {row['end']}: data for this "
                   "period may be incomplete, so absence may mean 'we cannot see' rather than 'nothing happened'."
                   for row in health[:3]]
        if context.get("recorded_knowledge", {}).get("rules"):
            caveats.append("A known-behaviour rule already exists for this entity; this finding exceeded it.")
        score = f.get("score") or 0
        return {"headline": headline,
                "what_happened": f"{headline}. This is a {f['kind']} flagged at {f['bucket']} "
                                 f"(score {score}, z {f.get('z')}).",
                "significance": "high" if score > 30 else "medium" if score > 8 else "low",
                "hypotheses": hyps, "caveats": caveats,
                "steps": [step for step in steps if self._valid(step["spec"], tools)][:5]}

    def update(self, context: dict[str, Any], trail: list[dict[str, Any]], question: str | None,
               tools) -> dict[str, Any]:
        assessment = self.assess(context, tools)
        done = {step["spec"]["title"] for step in trail if step.get("type") == "step"}
        hyps = {hyp["id"]: hyp for hyp in assessment["hypotheses"]}
        for step in trail:
            if step.get("type") != "step":
                continue
            rows, title, step_id = step.get("rows") or [], step["spec"]["title"], step["step_id"]
            if title == "What changed just before?" and rows:
                self._mark(hyps, "h1", "supported", step_id)
            elif title == "What changed just before?":
                self._mark(hyps, "h1", "ruled_out", step_id)
            if title == "Who else does this?" and len(rows) >= 5:
                self._mark(hyps, "h3", "ruled_out", step_id)
                self._mark(hyps, "h2", "ruled_out", step_id)
            if title == "Which systems are affected?" and len(rows) >= 2:
                self._mark(hyps, "h1", "supported", step_id)
            if title == "Has this happened before?" and step.get("overlay"):
                over = [p for p in step["overlay"] if p.get("upper") is not None and p["value"] > p["upper"]]
                if len(over) <= 2:
                    self._mark(hyps, "h2", "ruled_out", step_id)
        assessment["hypotheses"] = list(hyps.values())
        assessment["steps"] = [step for step in assessment["steps"] if step["spec"]["title"] not in done]
        assessment["answer"] = None
        if question:
            supported = [h["statement"] for h in assessment["hypotheses"] if h["status"] == "supported"]
            ruled_out = [h["statement"] for h in assessment["hypotheses"] if h["status"] == "ruled_out"]
            assessment["answer"] = (
                "No language model is configured, so I cannot interpret a free-text question. What the evidence so far "
                f"shows: {assessment['headline']}. "
                + (f"Supported: {'; '.join(supported)}. " if supported else "No explanation is supported yet. ")
                + (f"Ruled out: {'; '.join(ruled_out)}. " if ruled_out else "")
                + "Use 'Your own step' to look at anything specific.")
        return assessment

    def draft_rule(self, context: dict[str, Any], trail: list[dict[str, Any]], decision: str | None) -> dict[str, Any]:
        f = context["finding"]
        decision = decision or ("data_quality" if f["entity_dim"] == "feed" else "benign_one_off")
        value = f.get("value") or 0
        rule = {"action": None if f["action"] in ("*", None) else f["action"], "measure": f["measure"],
                "kind": f["kind"], "ceiling": round(value * 1.4, 0) if value else None, "weekdays": None,
                "hours": None, "expires_days": 90,
                "feed": f["entity"] if f["entity_dim"] == "feed" else None}
        return {"decision": decision,
                "rationale": "Drafted by mock AI from the evidence trail; review and edit before saving.",
                "rule": rule}

    def advise_scope(self, context: dict[str, Any], candidates: list[dict[str, Any]]) -> dict[str, Any]:
        """Choose what a new normal is about: the narrowest candidate that explains nearly all of the activity."""
        from statpivot.scopeadvice import rule_based_advice

        return rule_based_advice(candidates)

    @staticmethod
    def _mark(hyps: dict[str, dict[str, Any]], hyp_id: str, status: str, evidence: str) -> None:
        if hyp_id in hyps:
            hyps[hyp_id]["status"] = status
            hyps[hyp_id]["evidence"].append(evidence)

    @staticmethod
    def _valid(spec_dict: dict[str, Any], tools) -> bool:
        try:
            validate(PivotSpec.from_dict(spec_dict), tools.store.entity_map)
            return True
        except PivotError:
            return False
