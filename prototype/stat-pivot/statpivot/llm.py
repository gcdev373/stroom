"""Client for an OpenAI-compatible chat endpoint (e.g. an organisation LiteLLM proxy) and the day-0 smoke check.

All connection details come from :mod:`statpivot.config` at run time. Nothing here names an endpoint.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from statpivot.config import LlmConfig, build_ssl_context


class LlmNotConfigured(RuntimeError):
    """Raised when a live call is attempted while running in mock AI mode."""


def make_client(llm: LlmConfig):
    """Build an ``openai.OpenAI`` client pointed at the configured endpoint, trusting the configured CA."""
    if not llm.enabled:
        raise LlmNotConfigured("LLM_BASE_URL, LLM_API_KEY and LLM_MODEL must all be supplied for live AI")
    from openai import OpenAI

    http_client = httpx.Client(verify=build_ssl_context(llm), timeout=llm.timeout_s)
    # max_retries is kept low so a misconfigured proxy fails fast and visibly during a demo.
    return OpenAI(base_url=llm.base_url, api_key=llm.api_key, http_client=http_client, max_retries=1)


@dataclass
class CheckResult:
    """Outcome of one smoke check."""

    name: str
    ok: bool
    seconds: float
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)


_SERIES_TOOL = {
    "type": "function",
    "function": {
        "name": "get_series",
        "description": "Return a count series for an entity.",
        "parameters": {
            "type": "object",
            "properties": {
                "entity": {"type": "string"},
                "metric": {"type": "string", "enum": ["count", "distinct_count"]},
            },
            "required": ["entity", "metric"],
            "additionalProperties": False,
        },
        "strict": True,
    },
}

_VERDICT_SCHEMA = {
    "name": "verdict",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "severity": {"type": "string", "enum": ["low", "medium", "high"]},
        },
        "required": ["summary", "severity"],
        "additionalProperties": False,
    },
}


def run_smoke_checks(llm: LlmConfig, client=None) -> list[CheckResult]:
    """Exercise each capability the triage loop depends on and report what the endpoint supports.

    The checks only send synthetic text, never event data.
    """
    client = client or make_client(llm)
    model = llm.model
    effort = llm.reasoning_effort_propose

    def chat(**kwargs):
        return client.chat.completions.create(model=model, **kwargs)

    def basic():
        response = chat(messages=[{"role": "user", "content": "Reply with the single word: ready"}])
        text = (response.choices[0].message.content or "").strip()
        usage = response.usage.model_dump() if getattr(response, "usage", None) else {}
        return bool(text), text[:80], {"usage": usage}

    def reasoning_effort():
        response = chat(messages=[{"role": "user", "content": "Reply with: ok"}], reasoning_effort=effort)
        return bool(response.choices[0].message.content), f"reasoning_effort={effort} accepted", {}

    def tool_call():
        response = chat(
            messages=[{"role": "user", "content": "Get the distinct_count series for entity 'Reporting'."}],
            tools=[_SERIES_TOOL],
            tool_choice="required",
        )
        calls = response.choices[0].message.tool_calls or []
        if not calls:
            return False, "no tool call returned", {}
        args = json.loads(calls[0].function.arguments)
        return args.get("entity") == "Reporting", f"{calls[0].function.name}({args})", {}

    def tool_round_trip():
        messages: list[dict[str, Any]] = [{
            "role": "user",
            "content": "Use the tool to get the count series for 'Reporting', then say how many points it has.",
        }]
        first = chat(messages=messages, tools=[_SERIES_TOOL], tool_choice="required")
        call = first.choices[0].message.tool_calls[0]
        messages.append(first.choices[0].message.model_dump(exclude_none=True))
        messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps({"points": [3, 4, 5]})})
        second = chat(messages=messages, tools=[_SERIES_TOOL])
        text = second.choices[0].message.content or ""
        return "3" in text or "three" in text.lower(), text[:80], {}

    def structured_output():
        response = chat(
            messages=[{"role": "user", "content": "Summarise: distinct users rose from 200 to 1900."}],
            response_format={"type": "json_schema", "json_schema": _VERDICT_SCHEMA},
        )
        parsed = json.loads(response.choices[0].message.content)
        return set(parsed) == {"summary", "severity"}, json.dumps(parsed)[:80], {}

    def streaming():
        started = time.monotonic()
        first_token_s = None
        chunks = 0
        stream = chat(messages=[{"role": "user", "content": "Count from one to five in words."}], stream=True)
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                chunks += 1
                if first_token_s is None:
                    first_token_s = round(time.monotonic() - started, 2)
        return chunks > 0, f"{chunks} chunks", {"first_token_s": first_token_s}

    checks: list[tuple[str, Callable[[], tuple[bool, str, dict[str, Any]]]]] = [
        ("basic_chat", basic),
        ("reasoning_effort", reasoning_effort),
        ("tool_call", tool_call),
        ("tool_round_trip", tool_round_trip),
        ("structured_output_strict", structured_output),
        ("streaming", streaming),
    ]
    results = []
    for name, check in checks:
        started = time.monotonic()
        try:
            ok, detail, data = check()
        except Exception as exc:  # noqa: BLE001 - every failure is reported, none is fatal
            ok, detail, data = False, f"{type(exc).__name__}: {redact(str(exc), llm)}", {}
        results.append(CheckResult(name, ok, round(time.monotonic() - started, 2), detail, data))
    return results


def redact(message: str, llm: LlmConfig) -> str:
    """Strip the key and endpoint from error text before it is printed or logged."""
    for secret in (llm.api_key, llm.base_url):
        if secret:
            message = message.replace(secret, "[redacted]")
    return message[:300]
