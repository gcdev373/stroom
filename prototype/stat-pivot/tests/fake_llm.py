"""A scripted stand-in for the OpenAI client, for testing LlmEngine without contacting any endpoint."""

import json
from types import SimpleNamespace


def message(content=None, tool_calls=None):
    """A chat completion whose message has text content and/or tool calls [(name, args), ...]."""
    calls = [SimpleNamespace(id=f"c{i}", type="function",
                             function=SimpleNamespace(name=name, arguments=json.dumps(args)))
             for i, (name, args) in enumerate(tool_calls or [])]
    msg = SimpleNamespace(content=content, tool_calls=calls or None)
    msg.model_dump = lambda exclude_none=True: {
        "role": "assistant", "content": content,
        "tool_calls": [{"id": c.id, "type": "function",
                        "function": {"name": c.function.name, "arguments": c.function.arguments}}
                       for c in calls] or None}
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)


class FakeClient:
    """Replays scripted responses and records every request (as JSON) for inspection."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        return self.responses.pop(0)
