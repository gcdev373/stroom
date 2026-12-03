"""Helping the analyst say what a "new normal" is about.

The word *host* (and "the user's machine" versus "the server") is ambiguous, so the system first works out the real
candidates from the events (:mod:`statpivot.newnormal`). This module then picks and explains one:

* :func:`rule_based_advice` is deterministic and is what the mock engine returns (and the fallback when the model is
  unavailable or answers badly);
* the model version gets the same candidates and may only choose among them, ask the analyst a question, and draft the
  rationale. :func:`validate_advice` rejects anything that is not one of the offered candidates or windows, so the
  model can never invent a scope.
"""

from __future__ import annotations

from typing import Any

from statpivot.newnormal import CLOSE_SHARE, WINDOW_CHOICES

WINDOW_TEXT = {"working_hours": "in working hours", "observed": "at the hours it was seen", "all": "at any time"}

ADVICE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["choice", "window", "reason", "question", "rationale"],
    "properties": {
        "choice": {"type": "integer", "description": "Index of the chosen candidate"},
        "window": {"type": "string", "enum": list(WINDOW_CHOICES)},
        "reason": {"type": "string", "description": "Why this candidate and not the others, in one or two sentences"},
        "question": {"type": ["string", "null"],
                     "description": "A question for the analyst when the evidence cannot settle it, otherwise null"},
        "rationale": {"type": "string", "description": "A draft rationale for the decision record"},
    },
}

ADVICE_PROMPT = (
    "The analyst has decided that the behaviour in this incident is benign and is the new normal. Decide what it is "
    "ABOUT, choosing exactly one of the numbered candidates (never invent one). The word 'host' is ambiguous: it can "
    "be the person's own machine, the server that logged the event, or a host that was reached; each candidate says "
    "which it is. Prefer the narrowest candidate that explains nearly all of the activity: a rule about one user on one "
    "machine must not silence the same user elsewhere. For behaviour that people initiate, working hours is the "
    "default window; choose 'observed' only if the activity was outside working hours, and then ask whether it is a "
    "regular rota or a one-off. If two candidates are equally plausible (the person's change or the machine's), put "
    "the deciding question to the analyst in 'question'. Cite numbers from the candidates, and write a short rationale "
    "the analyst can keep in the record.")


def level_text(candidate: dict[str, Any]) -> str:
    return f"up to {candidate['level']:,} events a day {WINDOW_TEXT[candidate['window']]}"


def rule_based_advice(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """The narrowest candidate that explains nearly all of the activity, with the questions a careful analyst
    would ask. Candidates arrive narrowest first."""
    if not candidates:
        return {"choice": -1, "window": "all", "reason": "No scope explains this activity (it has no events behind "
                "it), so a new normal cannot be recorded for it.", "question": None, "rationale": ""}
    choice = next((i for i, c in enumerate(candidates) if c["share"] >= CLOSE_SHARE), 0)
    chosen = candidates[choice]
    questions = []
    if chosen["outside_working_hours"]:
        questions.append("This happened outside working hours. Is it a regular rota or shift (then the new normal "
                         "covers those hours), or a one-off?")
    machine = next((c for c in candidates if c["kind"] == "client_ip"), None)
    if machine and machine["other_users"] > 0 and chosen["kind"] in ("user_id", "pair"):
        questions.append(f"The machine is also used by {machine['other_users']} other user(s). Is this the person's "
                         "own behaviour, or something about that machine?")
    if chosen["kind"] in ("device", "system"):
        questions.append(f"Is this because of what {chosen['label']} now does (a new job or release), rather than "
                         "because of particular people?")
    return {"choice": choice, "window": chosen["window"], "reason": chosen["why"], "question": " ".join(questions) or None,
            "rationale": f"Behaviour of {chosen['label']} is expected: {level_text(chosen)}, "
                         f"{chosen['share']:.0%} of the activity in this incident."}


def validate_advice(advice: Any, candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The model's advice if it is one of the offered candidates and windows, otherwise None."""
    if not isinstance(advice, dict) or not candidates:
        return None
    choice, window = advice.get("choice"), advice.get("window")
    if not isinstance(choice, int) or not 0 <= choice < len(candidates) or window not in WINDOW_CHOICES:
        return None
    return {"choice": choice, "window": window, "reason": str(advice.get("reason") or "")[:600],
            "question": (str(advice["question"])[:600] if advice.get("question") else None),
            "rationale": str(advice.get("rationale") or "")[:1500]}


def candidates_for_model(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the model sees of each candidate: no raw rows, just the facts to choose with."""
    return [{"index": i, "about": c["label"], "kind": c["kind"], "share_of_activity": c["share"],
             "other_users_sharing": c["other_users"], "why": c["why"], "default_window": c["window"],
             "covers_by_window": {name: opt["covers"] for name, opt in c["windows"].items()},
             "level_per_day_by_window": {name: opt["level"] for name, opt in c["windows"].items()},
             "outside_working_hours": c["outside_working_hours"]} for i, c in enumerate(candidates)]
