"""OTLP traces → glowtrace graph events.

Understands the three span conventions agent frameworks actually emit:

* OpenTelemetry GenAI semantic conventions (gen_ai.*) — OpenLIT, OpenAI Agents SDK
  exporters, Google ADK, Semantic Kernel, Pydantic AI / Logfire, Strands, …
* OpenInference (openinference.span.kind, llm.*, input.value) — Arize Phoenix
  instrumentors for LangChain/LangGraph, LlamaIndex, CrewAI, DSPy, smolagents, …
* OpenLLMetry (traceloop.*, gen_ai.prompt.N.*) — Traceloop instrumentors.

Spans are usually exported when they *end*, so children arrive before their
parents. Unknown parents get a placeholder node (shown as running) that is
filled in when the real span arrives.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

MAX_TEXT = 20_000
ERROR = 2


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_id: str
    name: str
    start: float
    end: float | None
    status: int = 0
    status_msg: str = ""
    attrs: dict = field(default_factory=dict)
    resource: dict = field(default_factory=dict)
    events: list = field(default_factory=list)


# ----------------------------------------------------------------- parsing
def _pb_value(v):
    kind = v.WhichOneof("value")
    if kind is None:
        return None
    if kind == "array_value":
        return [_pb_value(x) for x in v.array_value.values]
    if kind == "kvlist_value":
        return {kv.key: _pb_value(kv.value) for kv in v.kvlist_value.values}
    if kind == "bytes_value":
        return v.bytes_value.hex()
    return getattr(v, kind)


def parse_protobuf(body: bytes) -> list[Span]:
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    req = ExportTraceServiceRequest()
    req.ParseFromString(body)
    out = []
    for rs in req.resource_spans:
        res = {kv.key: _pb_value(kv.value) for kv in rs.resource.attributes}
        for ss in rs.scope_spans:
            for s in ss.spans:
                out.append(Span(
                    s.trace_id.hex(), s.span_id.hex(), s.parent_span_id.hex(), s.name,
                    s.start_time_unix_nano / 1e9, (s.end_time_unix_nano / 1e9) or None,
                    s.status.code, s.status.message,
                    {kv.key: _pb_value(kv.value) for kv in s.attributes}, res,
                    [{"name": e.name, **{kv.key: _pb_value(kv.value) for kv in e.attributes}} for e in s.events]))
    return out


def _json_value(v: dict):
    if not isinstance(v, dict):
        return v
    for k, x in v.items():
        if k == "stringValue":
            return x
        if k == "intValue":
            return int(x)
        if k == "doubleValue":
            return float(x)
        if k == "boolValue":
            return bool(x)
        if k == "arrayValue":
            return [_json_value(i) for i in x.get("values", [])]
        if k == "kvlistValue":
            return {kv["key"]: _json_value(kv.get("value", {})) for kv in x.get("values", [])}
        if k == "bytesValue":
            return x
    return None


def _json_attrs(items) -> dict:
    return {kv["key"]: _json_value(kv.get("value", {})) for kv in items or []}


def parse_json(doc: dict) -> list[Span]:
    out = []
    for rs in doc.get("resourceSpans", []):
        res = _json_attrs(rs.get("resource", {}).get("attributes"))
        for ss in rs.get("scopeSpans", rs.get("instrumentationLibrarySpans", [])):
            for s in ss.get("spans", []):
                code = s.get("status", {}).get("code", 0)
                code = ERROR if code in (2, "STATUS_CODE_ERROR") else 0
                end = int(s.get("endTimeUnixNano") or 0) / 1e9
                out.append(Span(
                    s.get("traceId", ""), s.get("spanId", ""), s.get("parentSpanId", "") or "", s.get("name", ""),
                    int(s.get("startTimeUnixNano") or 0) / 1e9, end or None,
                    code, s.get("status", {}).get("message", ""),
                    _json_attrs(s.get("attributes")), res,
                    [{"name": e.get("name", ""), **_json_attrs(e.get("attributes"))} for e in s.get("events", [])]))
    return out


# ----------------------------------------------------------------- helpers
def _first(a: dict, *keys):
    for k in keys:
        v = a.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def _num(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _text(v) -> str | None:
    if v is None:
        return None
    if not isinstance(v, str):
        v = json.dumps(v, indent=2, default=str, ensure_ascii=False)
    else:
        s = v.strip()
        if s[:1] in "[{":
            try:
                v = json.dumps(json.loads(s), indent=2, ensure_ascii=False)
            except ValueError:
                pass
    return v if len(v) <= MAX_TEXT else v[:MAX_TEXT] + "\n… (truncated)"


def _part_text(p) -> str:
    if isinstance(p, str):
        return p
    if not isinstance(p, dict):
        return str(p)
    t = p.get("type")
    if t == "tool_call":
        return f"→ tool_call {p.get('name')}({json.dumps(p.get('arguments'), ensure_ascii=False, default=str)})"
    if t == "tool_call_response":
        return f"← tool result: {_part_text(p.get('response') or p.get('result') or '')}"
    return str(p.get("content") or p.get("text") or json.dumps(p, ensure_ascii=False, default=str))


def _semconv_messages(raw) -> list[tuple[str, str]]:
    """gen_ai.input.messages / gen_ai.output.messages (JSON string or list)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return [("message", raw)]
    if isinstance(raw, dict):
        raw = [raw]
    out = []
    for m in raw or []:
        if not isinstance(m, dict):
            out.append(("message", str(m)))
            continue
        parts = m.get("parts")
        if parts is not None:
            txt = "\n".join(_part_text(p) for p in parts)
        else:
            c = m.get("content")
            txt = "\n".join(_part_text(p) for p in c) if isinstance(c, list) else str(c or "")
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function", tc)
                txt += f"\n→ tool_call {fn.get('name')}({fn.get('arguments')})"
        out.append((m.get("role", "message"), txt.strip()))
    return out


def _indexed(a: dict, prefix: str, role_key: str, content_key: str) -> list[tuple[str, str]]:
    """Flattened lists: gen_ai.prompt.0.content, llm.input_messages.0.message.content, …"""
    rows: dict[int, dict] = {}
    for k, v in a.items():
        if k.startswith(prefix):
            idx, _, rest = k[len(prefix):].partition(".")
            if idx.isdigit():
                rows.setdefault(int(idx), {})[rest] = v
    out = []
    for _, d in sorted(rows.items()):
        txt = str(d.get(content_key) or "")
        names = sorted(k for k in d if k.endswith("function.name") or k.endswith("tool_call.name"))
        for nk in names:
            ak = nk.rsplit(".", 1)[0] + ".arguments"
            txt += f"\n→ tool_call {d[nk]}({d.get(ak, '')})"
        if txt.strip():
            out.append((str(d.get(role_key) or "message"), txt.strip()))
    return out


def _messages(a: dict, events: list, which: str) -> list[tuple[str, str]]:
    if which == "input":
        m = _first(a, "gen_ai.input.messages")
        if m is not None:
            return _semconv_messages(m)
        return (_indexed(a, "gen_ai.prompt.", "role", "content")
                or _indexed(a, "llm.input_messages.", "message.role", "message.content")
                or [(e["name"].split(".")[1], str(e.get("content") or e.get("gen_ai.event.content") or ""))
                    for e in events if e.get("name", "").startswith("gen_ai.") and e["name"].endswith(".message")])
    m = _first(a, "gen_ai.output.messages")
    if m is not None:
        return _semconv_messages(m)
    return (_indexed(a, "gen_ai.completion.", "role", "content")
            or _indexed(a, "llm.output_messages.", "message.role", "message.content")
            or [("assistant", str(e.get("message") or e.get("content") or ""))
                for e in events if e.get("name") == "gen_ai.choice"])


def _langchain_messages(v) -> str | None:
    """LangChain/LangGraph state dumps ({"messages": [...]}) → readable "[human] …" text."""
    if isinstance(v, str):
        if '"messages"' not in v[:200] and '"data"' not in v[:200]:
            return None
        try:
            v = json.loads(v)
        except ValueError:
            return None
    if isinstance(v, dict) and isinstance(v.get("data"), dict) and "content" in v["data"]:
        content = v["data"]["content"]  # a single serialized message (e.g. a ToolMessage result)
        return _text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str))
    if not isinstance(v, dict) or not isinstance(v.get("messages"), list):
        return None
    rows = []
    for m in v["messages"]:
        if not isinstance(m, dict):
            continue
        data = m.get("data") if isinstance(m.get("data"), dict) else m
        role = data.get("type") or m.get("type") or data.get("role") or "message"
        content = data.get("content")
        if isinstance(content, list):
            content = "\n".join(_part_text(p) for p in content)
        txt = str(content or "").strip()
        for tc in data.get("tool_calls") or []:
            txt += f"\n→ tool_call {tc.get('name')}({json.dumps(tc.get('args'), ensure_ascii=False, default=str)})"
        if data.get("name") and role in ("ai", "tool"):
            role = f"{role} · {data['name']}"
        if txt.strip():
            rows.append((str(role), txt.strip()))
    return _fmt(rows) if rows else None


def _readable(v):
    return _langchain_messages(v) or _text(v)


def _fmt(msgs: list[tuple[str, str]]) -> str | None:
    if not msgs:
        return None
    if len(msgs) == 1 and msgs[0][0] in ("message", "assistant", "user"):
        return _text(msgs[0][1])
    return _text("\n\n".join(f"[{r}]\n{t}" for r, t in msgs))


# ----------------------------------------------------------------- mapping
GENAI_PREFIXES = ("gen_ai.", "llm.", "traceloop.", "openinference.", "glowtrace.", "embedding.", "retrieval.")


def classify(s: Span, all_spans: bool = False) -> str | None:
    a = s.attrs
    forced = str(a.get("glowtrace.kind", "")).lower()
    if forced:
        return forced
    op = str(a.get("gen_ai.operation.name", "")).lower()
    oi = str(a.get("openinference.span.kind", "")).upper()
    tl = str(a.get("traceloop.span.kind", "")).lower()
    if op in ("invoke_agent", "create_agent") or oi == "AGENT" or tl == "agent":
        return "agent"
    if op == "execute_tool" or oi == "TOOL" or tl == "tool":
        return "tool"
    if (op in ("chat", "text_completion", "generate_content", "embeddings", "completion")
            or oi in ("LLM", "EMBEDDING") or "gen_ai.request.model" in a or "llm.model_name" in a):
        return "llm"
    if "gen_ai.tool.name" in a:
        return "tool"
    if "gen_ai.agent.name" in a:
        return "agent"
    if oi or tl or any(k.startswith(GENAI_PREFIXES) for k in a):
        return "step"
    return "step" if all_spans else None


def details(s: Span, kind: str) -> dict[str, Any]:
    a = s.attrs
    d: dict[str, Any] = {}
    model = _first(a, "gen_ai.response.model", "gen_ai.request.model", "llm.model_name")
    if model:
        d["model"] = str(model)
    t_in = _num(_first(a, "gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens", "llm.token_count.prompt"))
    t_out = _num(_first(a, "gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens", "llm.token_count.completion"))
    tokens = (t_in + t_out) or _num(_first(a, "llm.token_count.total", "llm.usage.total_tokens"))
    if tokens:
        d["tokens"] = tokens
    if t_in or t_out:
        d["tokens_in"], d["tokens_out"] = t_in, t_out
    cost = _first(a, "gen_ai.usage.cost", "llm.cost.total", "glowtrace.cost")
    if cost is not None:
        try:
            d["cost"] = round(float(cost), 6)
        except (TypeError, ValueError):
            pass

    ins = _messages(a, s.events, "input")
    system = _first(a, "gen_ai.system_instructions")
    sys_msgs = [t for r, t in ins if r == "system"]
    d["system"] = _text(system if system is not None else ("\n\n".join(sys_msgs) if sys_msgs else None))
    d["input"] = _fmt([(r, t) for r, t in ins if r != "system"]) or _readable(
        _first(a, "input.value", "traceloop.entity.input", "gen_ai.prompt"))
    d["output"] = _fmt(_messages(a, s.events, "output")) or _readable(
        _first(a, "output.value", "traceloop.entity.output", "gen_ai.completion"))

    if kind == "tool":
        d["args"] = _text(_first(a, "gen_ai.tool.call.arguments", "tool.parameters", "input.value", "traceloop.entity.input"))
        d["result"] = _readable(_first(a, "gen_ai.tool.call.result", "output.value", "traceloop.entity.output"))
        d.pop("input", None)
        d.pop("output", None)
    if kind == "agent":
        role = _first(a, "gen_ai.agent.description")
        if role:
            d["role"] = str(role)[:120]

    if s.status == ERROR:
        exc = next((e for e in s.events if e.get("name") == "exception"), {})
        d["note"] = str(exc.get("exception.type") or s.status_msg or "error")[:60]
        msg = exc.get("exception.message") or s.status_msg
        if msg:
            d["result" if kind == "tool" else "output"] = _text(f"ERROR: {msg}")
    d["attrs"] = {k: (v if len(str(v)) < 400 else str(v)[:400] + "…") for k, v in sorted(a.items())}
    return {k: v for k, v in d.items() if v not in (None, "", {})}


def title_of(s: Span, kind: str) -> str:
    a = s.attrs
    if kind == "agent":
        return str(_first(a, "gen_ai.agent.name", "agent.name", "traceloop.entity.name") or s.name)
    if kind == "tool":
        return str(_first(a, "gen_ai.tool.name", "tool.name", "traceloop.entity.name") or s.name)
    if kind == "llm":
        op = _first(a, "gen_ai.operation.name") or "llm"
        model = _first(a, "gen_ai.response.model", "gen_ai.request.model", "llm.model_name")
        return f"{op} · {model}" if model else s.name
    return str(_first(a, "traceloop.entity.name", "graph.node.id", "langgraph.node") or s.name)


GENERIC_AGENT = {"agent", "agents", "agentexecutor", "agent executor"}
# framework wrappers that just call one sub-agent (langgraph-supervisor's call_agent, …)
WRAPPERS = {"call_agent", "acall_agent", "invoke_agent"}


def _explicit(s: Span) -> bool:
    """Spans the user explicitly marked as a workflow stage — never collapse those."""
    a = s.attrs
    return bool(a.get("glowtrace.kind")) or str(a.get("traceloop.span.kind", "")).lower() in ("workflow", "task")


class Mapper:
    """Stateful: turns a stream of spans (in any order, starts and/or ends) into graph events.

    Compact mode (default) keeps what a human cares about — agents, LLM calls, tool
    calls and the top-level stages of a workflow — and folds framework plumbing
    (RunnableSequence, prompt templates, routers, HTTP calls …) into its parent.
    """

    def __init__(self, all_spans: bool = False, max_traces: int = 200):
        self.all_spans = all_spans
        self.max_traces = max_traces
        self.traces: dict[str, dict] = {}

    def ingest(self, spans: list[Span]) -> list[dict]:
        events: list[dict] = []
        for s in sorted(spans, key=lambda x: x.end or x.start):  # chronological: starts and ends as they happened
            events += self._one(s)
        return [{k: v for k, v in e.items() if v is not None} for e in events]

    # ---------------------------------------------------------------- state
    def _state(self, s: Span, ev: list) -> dict:
        st = self.traces.get(s.trace_id)
        if st is None:
            if len(self.traces) >= self.max_traces:
                self.traces.pop(next(iter(self.traces)))
            title = str(s.resource.get("service.name") or "")
            st = self.traces[s.trace_id] = {
                "sid": "trace-" + s.trace_id, "nodes": {}, "skip": {}, "root": None, "raw": {}, "names": {},
                "promote": set(), "generic": {}, "ended": set(), "generic_title": not title or title.startswith("unknown_service")}
            ev.append({"type": "node", "id": st["sid"], "kind": "session", "title": title if not st["generic_title"] else "trace",
                       "status": "running", "ts": s.start, "start_ts": s.start})
        return st

    def _resolve(self, st: dict, p: str, s: Span, ev: list) -> str:
        """Display parent for raw parent id p (walks through folded spans, creates placeholders)."""
        hops = 0
        while p and hops < 64:
            if p == st["root"]:
                return st["sid"]
            if p in st["nodes"]:
                return p
            if p in st["skip"]:
                p, hops = st["skip"][p], hops + 1
                continue
            st["nodes"][p] = {"parent": st["sid"], "kind": "step", "chain": True}
            ev.append({"type": "node", "id": p, "kind": "step", "title": "…", "parent": st["sid"],
                       "status": "running", "ts": s.start, "start_ts": s.start})
            return p
        return st["sid"]

    def _fold(self, st: dict, nid: str, s: Span | None, ev: list):
        """Remove a displayed node; its children move up to its (real) parent."""
        raw_parent = st["raw"].get(nid, "")
        if s is not None:
            p = self._resolve(st, raw_parent, s, ev)
            if st["nodes"][nid]["parent"] != p:
                st["nodes"][nid]["parent"] = p
                ev.append({"type": "node", "id": nid, "parent": p})
        node = st["nodes"].pop(nid)
        for c in st["nodes"].values():
            if c["parent"] == nid:
                c["parent"] = node["parent"]
        st["skip"][nid] = raw_parent
        ev.append({"type": "remove", "id": nid})

    # ---------------------------------------------------------------- spans
    def _one(self, s: Span) -> list[dict]:
        ev: list[dict] = []
        st = self._state(s, ev)
        if s.end is not None:
            # the same finished span can arrive twice (glowtrace.instrument + a normal exporter)
            if s.span_id in st["ended"]:
                return ev
            st["ended"].add(s.span_id)
        elif s.span_id in st["ended"]:
            return ev  # a late "start" for a span we already closed
        st["names"][s.span_id] = s.name
        st["raw"][s.span_id] = s.parent_id
        running = s.end is None
        compact = not self.all_spans

        if not s.parent_id:  # the trace root becomes the session itself
            if st["root"] is None:
                st["root"] = s.span_id
                if s.span_id in st["nodes"]:
                    self._fold(st, s.span_id, None, ev)
            if not running:
                d = details(s, classify(s) or "step")
                close = {"type": "update", "id": st["sid"], "status": "error" if s.status == ERROR else "done",
                         "ts": s.end, "end_ts": s.end, "output": d.get("output"), "input": d.get("input")}
                if st["generic_title"]:
                    close["title"] = s.name
                ev.append(close)
                if compact:
                    self._compact(st, s, ev)
            return ev

        kind = classify(s, self.all_spans)

        if running:  # span start (from glowtrace.instrument): show it now, decide what it is later
            if s.span_id in st["nodes"]:
                return ev
            parent = self._resolve(st, s.parent_id, s, ev)
            k = kind or "step"
            st["nodes"][s.span_id] = {"parent": parent, "kind": k, "chain": k == "step", "open": True, "title": title_of(s, k)}
            ev.append({"type": "node", "id": s.span_id, "kind": k, "parent": parent, "title": title_of(s, k),
                       "status": "running", "ts": s.start, "start_ts": s.start})
            if kind in ("agent", "llm", "tool"):
                d = details(s, kind)
                ev.append({"type": "message", "from": parent, "to": s.span_id, "ts": s.start,
                           "content": d.get("input") or d.get("args") or s.name})
            return ev

        # ---- span end
        if kind is None:  # plumbing: HTTP call, DB query … fold it away
            if s.span_id in st["nodes"]:
                self._fold(st, s.span_id, s, ev)
            else:
                st["skip"][s.span_id] = s.parent_id
            return ev

        title = title_of(s, kind)
        # LangGraph-style prebuilt agents: a generic "agent" node inside a named sub-graph
        # → the sub-graph *is* the agent; fold the generic node into it.
        parent_name = st["names"].get(s.parent_id, "")
        is_generic = compact and kind == "agent" and title.strip().lower() in GENERIC_AGENT and s.parent_id != st["root"]
        if is_generic and not parent_name:  # parent not seen yet: remember, decide when it ends
            st["generic"].setdefault(s.parent_id, []).append(s.span_id)
        if is_generic and parent_name and parent_name.lower() not in GENERIC_AGENT:
            st["promote"].add(s.parent_id)
            p = self._resolve(st, s.parent_id, s, ev)
            if p == s.parent_id:
                st["nodes"][p].update(kind="agent", chain=False, title=parent_name)
                ev.append({"type": "node", "id": p, "kind": "agent", "title": parent_name})
            if s.span_id in st["nodes"]:
                self._fold(st, s.span_id, s, ev)
            else:
                st["skip"][s.span_id] = s.parent_id
            return ev

        late = st["generic"].pop(s.span_id, []) if s.name.lower() not in GENERIC_AGENT else []
        if late:
            st["promote"].add(s.span_id)
        if s.span_id in st["promote"]:
            kind, title = "agent", s.name
        # a wrapper whose only child is the same thing one level down
        # (step "researcher" → agent "researcher", or call_agent → agent): show the child only
        if compact and kind in ("agent", "step") and s.span_id not in st["promote"] and not _explicit(s):
            kids = [c for c, v in st["nodes"].items() if v["parent"] == s.span_id]
            if len(kids) == 1 and st["nodes"][kids[0]]["kind"] in ("agent", "step"):
                kid_title = st["nodes"][kids[0]].get("title", "")
                if kid_title == title or title.lower() in WRAPPERS:
                    if s.span_id in st["nodes"]:
                        self._fold(st, s.span_id, s, ev)
                    else:
                        st["skip"][s.span_id] = s.parent_id
                    return ev
        parent = self._resolve(st, s.parent_id, s, ev)
        d = details(s, kind)
        chain = kind == "step" and s.span_id not in st["promote"] and not _explicit(s)
        st["nodes"][s.span_id] = {"parent": parent, "kind": kind, "chain": chain, "title": title}
        ev.append({"type": "node", "id": s.span_id, "kind": kind, "parent": parent, "title": title,
                   "status": "error" if s.status == ERROR else "done",
                   "ts": s.end, "start_ts": s.start, "end_ts": s.end, **d})
        for gid in late:  # fold the generic "agent" nodes we kept earlier
            if gid in st["nodes"]:
                self._fold(st, gid, s, ev)
        if compact and chain and st["root"] and s.parent_id != st["root"]:
            self._fold(st, s.span_id, s, ev)  # nested framework plumbing
            return ev
        content = d.get("output") or d.get("result") or f"{title} finished"
        ev.append({"type": "message", "from": s.span_id, "to": parent, "ts": s.end, "content": content,
                   "label": "error" if s.status == ERROR else None, "tokens": d.get("tokens")})
        return ev

    def _compact(self, st: dict, root: Span, ev: list):
        """Root just finished: fold every nested plumbing step we kept while the root was unknown."""
        for nid in [n for n, v in st["nodes"].items() if v["chain"] and not v.get("open") and n not in st["promote"]]:
            if nid in st["nodes"] and st["raw"].get(nid) not in (st["root"], None):
                self._fold(st, nid, root, ev)
