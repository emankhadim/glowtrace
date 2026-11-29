"""Example: a small traced agent loop for any OpenAI-compatible chat API.

Not part of the glowtrace package (glowtrace only traces) — it shows how a
hand-written agent can report itself with the native Tracer.

Works with Ollama (free, local), Groq, OpenRouter, Google Gemini, Together,
LM Studio, vLLM, Azure OpenAI, OpenAI — anything that speaks
`/v1/chat/completions` with tool calling.

    from openai import OpenAI
    from glowtrace import Tracer
    from agent_loop import Agent          # examples/agent_loop.py

    client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")
    tr = Tracer()
    tr.session("orch", "Orchestrator", input="...")
    researcher = Agent(tr, client, model="qwen2.5:7b", name="researcher",
                       system="You research using tools.", tools=[read_doc])
    answer = researcher.run("Find X", parent="s1", sender="orch")

Tools are plain Python functions with type hints and a docstring; the JSON
schema is generated from them.
"""
from __future__ import annotations

import inspect
import itertools
import json
from typing import Any, Callable, get_type_hints

_ids = itertools.count(1)
_PY2JSON = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


def tool_schema(fn: Callable) -> dict:
    hints = get_type_hints(fn)
    params = inspect.signature(fn).parameters
    props, required = {}, []
    for name, p in params.items():
        props[name] = {"type": _PY2JSON.get(hints.get(name, str), "string")}
        if p.default is inspect.Parameter.empty:
            required.append(name)
    doc = inspect.getdoc(fn) or fn.__name__
    return {"type": "function", "function": {
        "name": fn.__name__, "description": doc,
        "parameters": {"type": "object", "properties": props, "required": required}}}


class Agent:
    def __init__(self, tracer, client, *, model: str, name: str, system: str,
                 tools: list[Callable] | None = None, max_turns: int = 6, temperature: float = 0.2):
        self.tr, self.client, self.model, self.name = tracer, client, model, name
        self.system, self.max_turns, self.temperature = system, max_turns, temperature
        self.tools = {t.__name__: t for t in (tools or [])}
        self.schemas = [tool_schema(t) for t in self.tools.values()]

    def run(self, task: str, *, parent: str, sender: str, id: str | None = None, title: str | None = None) -> str:
        """Run the agent on `task`; streams node/tool/message events. Returns the final text."""
        aid = id or f"{self.name}-{next(_ids)}"
        tr = self.tr
        tr.node(aid, "agent", title or self.name, parent=parent, model=self.model, role=self.name,
                system=self.system, input=task)
        tr.message(sender, aid, task)
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.system},
                                          {"role": "user", "content": task}]
        tokens = 0
        try:
            for turn in range(self.max_turns):
                kwargs = dict(model=self.model, messages=messages, temperature=self.temperature)
                if self.schemas:
                    kwargs["tools"] = self.schemas
                resp = self.client.chat.completions.create(**kwargs)
                if getattr(resp, "usage", None):
                    tokens += (resp.usage.prompt_tokens or 0) + (resp.usage.completion_tokens or 0)
                    tr.update(aid, tokens=tokens)
                msg = resp.choices[0].message
                calls = getattr(msg, "tool_calls", None) or []
                if not calls:
                    text = (msg.content or "").strip()
                    tr.update(aid, status="done", output=text, tokens=tokens, note=None)
                    tr.message(aid, sender, text)
                    return text
                messages.append({"role": "assistant", "content": msg.content or "",
                                 "tool_calls": [{"id": c.id, "type": "function",
                                                 "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                                for c in calls]})
                if msg.content:
                    tr.update(aid, note=msg.content[:60])
                for c in calls:
                    messages.append({"role": "tool", "tool_call_id": c.id,
                                     "content": self._call_tool(aid, c.id, c.function.name, c.function.arguments)})
            text = "Stopped: reached max_turns without a final answer."
            tr.update(aid, status="error", note="max turns", output=text, tokens=tokens)
            tr.message(aid, sender, text)
            return text
        except Exception as e:
            tr.update(aid, status="error", note=type(e).__name__, output=str(e), tokens=tokens)
            raise

    def _call_tool(self, aid: str, call_id: str, name: str, raw_args: str) -> str:
        tid = f"{aid}:{call_id or next(_ids)}"
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError:
            args = {"_raw": raw_args}
        self.tr.node(tid, "tool", name, parent=aid, args=args)
        self.tr.message(aid, tid, f"{name}({json.dumps(args)[:200]})")
        fn = self.tools.get(name)
        try:
            if fn is None:
                raise KeyError(f"unknown tool {name!r}")
            result = fn(**args) if isinstance(args, dict) else fn(args)
            out = result if isinstance(result, str) else json.dumps(result, default=str)
            self.tr.update(tid, status="done", result=out)
        except Exception as e:
            out = f"ERROR: {type(e).__name__}: {e}"
            self.tr.update(tid, status="error", note=type(e).__name__, result=out)
        self.tr.message(tid, aid, out[:500])
        return out
