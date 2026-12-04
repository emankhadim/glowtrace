"""Why did this run fail? — a plain-language report from a trace.

Works on the same events the UI shows (a .jsonl trace file or a live server's
history). The rule-based part needs no LLM and no network: it finds the step
where things went wrong, sorts real causes from errors that only propagated
upwards, and flags the usual suspects (empty tool results, loops, slow or
expensive steps, steps that never finished).

`llm=True` additionally asks any OpenAI-compatible endpoint (OpenAI, Azure,
Ollama, vLLM, LM Studio …) to explain the run in a few sentences:

    GLOWTRACE_LLM_URL=http://localhost:11434/v1  GLOWTRACE_LLM_MODEL=llama3.1  glowtrace explain run.jsonl --llm
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from .cost import fmt_usd

FIELDS = ("kind", "title", "parent", "status", "model", "input", "output", "args", "result", "note",
          "tokens", "tokens_in", "tokens_out", "cost", "start_ts", "end_ts")

# (pattern, label, hint) — checked in order against the error text
CAUSES = [
    (r"\b(429|rate.?limit|too many requests|quota)", "was rate limited",
     "The provider throttled the call. Add retries with backoff or lower the concurrency."),
    (r"\b(timed? ?out|timeout|deadline exceeded)", "timed out",
     "The call took too long. Raise the timeout, make the request smaller, or add a retry."),
    (r"\b(401|403|unauthori[sz]ed|forbidden|permission denied|access denied|invalid api key|authentication)", "was not allowed (auth / permissions)",
     "Credentials or permissions are missing for this call. Check the key/role the agent runs with."),
    (r"(context length|context window|maximum context|too many tokens|token limit|prompt is too long)", "got a prompt that is too long",
     "The prompt no longer fits the model. Trim history, summarise earlier steps or retrieve less."),
    (r"\b(404|not found|no such|does not exist|unknown (table|column|tool|function)|invalid identifier)", "asked for something that doesn't exist",
     "The agent referenced a table, file, tool or id that isn't there — often a guessed name. Give it the real names in the prompt or a lookup tool."),
    (r"(json|parse|decode|validation|schema|expected .* got|keyerror|typeerror|valueerror|missing (required )?(field|argument))", "got or produced data in the wrong format",
     "A step produced or received data in the wrong shape. Validate tool arguments and use structured output."),
    (r"(connection (refused|reset|error)|unreachable|name resolution|ssl|econnrefused|502|503|504|service unavailable)", "couldn't reach a service",
     "A dependency was down or unreachable. Check the service and add a retry."),
]
EMPTY = re.compile(r"^\s*(\[\s*\]|\{\s*\}|null|none|nan|0 rows?|no (rows|results?|data)( found)?\.?)?\s*$", re.I)


@dataclass
class Finding:
    severity: str          # "error" | "warning" | "info"
    kind: str              # root_cause | propagated | empty_result | loop | slow | expensive | unfinished
    node: str
    title: str
    path: str
    what: str
    hint: str = ""
    cause: str = ""


@dataclass
class Report:
    session: str | None
    title: str
    status: str
    summary: str
    findings: list[Finding] = field(default_factory=list)
    duration_s: float | None = None
    tokens: int = 0
    cost: float | None = None
    llm: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------ events → nodes
def build_nodes(events: Iterable[dict]) -> dict[str, dict]:
    nodes: dict[str, dict] = {}
    for e in events:
        t = e.get("type")
        if t == "reset":
            nodes.clear()
        elif t in ("node", "update"):
            if t == "update" and e.get("id") not in nodes:
                continue
            n = nodes.setdefault(e["id"], {"id": e["id"], "first_ts": e.get("ts")})
            for k in FIELDS:
                if e.get(k) is not None:
                    n[k] = e[k]
            if e.get("status") in ("done", "error") and e.get("ts") is not None:
                n["last_ts"] = e["ts"]
        elif t == "remove" and e.get("id") in nodes:
            gone = nodes.pop(e["id"])
            for n in nodes.values():
                if n.get("parent") == e["id"]:
                    n["parent"] = gone.get("parent")
    for n in nodes.values():
        n.setdefault("kind", "step")
        n.setdefault("title", n["id"])
        n.setdefault("status", "running")
    return nodes


def sessions(nodes: dict[str, dict]) -> list[str]:
    return [i for i, n in nodes.items() if n["kind"] == "session"]


def _subtree(nodes: dict[str, dict], root: str) -> list[dict]:
    kids: dict[str, list[str]] = {}
    for i, n in nodes.items():
        kids.setdefault(n.get("parent"), []).append(i)
    out, stack = [], [root]
    while stack:
        i = stack.pop()
        if i in nodes:
            out.append(nodes[i])
            stack.extend(reversed(kids.get(i, [])))
    return out


def _span(n: dict) -> tuple[float | None, float | None]:
    start = n.get("start_ts", n.get("first_ts"))
    end = n.get("end_ts", n.get("last_ts"))
    return start, end


def duration(n: dict) -> float | None:
    s, e = _span(n)
    return round(e - s, 3) if s is not None and e is not None and e >= s else None


def _path(nodes: dict[str, dict], n: dict) -> str:
    parts, cur, hops = [], n, 0
    while cur and hops < 50:
        if cur["kind"] != "session":
            parts.append(cur["title"])
        cur, hops = nodes.get(cur.get("parent")), hops + 1
    return " › ".join(reversed(parts))


def _text(v: Any) -> str:
    if v is None:
        return ""
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)


def _short(v: Any, n: int = 160) -> str:
    t = re.sub(r"\s+", " ", _text(v)).strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def _error_text(n: dict) -> str:
    raw = _text(n.get("result") if n["kind"] == "tool" else n.get("output")) or _text(n.get("output") or n.get("result"))
    note = n.get("note") or ""
    if note and raw.startswith(note):
        return raw
    return f"{note}: {raw}" if note and raw else (note or raw)


def classify_error(text: str) -> tuple[str, str]:
    low = text.lower()
    for pat, label, hint in CAUSES:
        if re.search(pat, low):
            return label, hint
    return "failed", "Open the step to read the full error; the input it received is usually the clue."


# ------------------------------------------------------------------ rules
def analyse(events: Iterable[dict], session: str | None = None) -> Report:
    nodes = build_nodes(events)
    sids = sessions(nodes)
    sid = session if session in nodes else (sids[-1] if sids else None)
    run = _subtree(nodes, sid) if sid else list(nodes.values())
    root = nodes.get(sid) if sid else None
    steps = [n for n in run if n["kind"] != "session"]
    ids = {n["id"] for n in run}
    kids: dict[str, list[dict]] = {}
    for n in run:
        kids.setdefault(n.get("parent"), []).append(n)

    findings: list[Finding] = []
    add = lambda sev, kind, n, what, hint="": findings.append(
        Finding(sev, kind, n["id"], n["title"], _path(nodes, n), what, hint))

    # 1. errors: the deepest failing step is the cause, failing parents only propagated it
    errors = [n for n in steps if n["status"] == "error"]
    def has_failing_child(n):
        return any(c["status"] == "error" for c in kids.get(n["id"], []))
    roots = [n for n in errors if not has_failing_child(n)]
    groups: dict[tuple, list[dict]] = {}
    for n in roots:  # the same call failing the same way 3× is one problem, not three
        groups.setdefault((n["kind"], n["title"], _error_text(n), _text(n.get("args"))), []).append(n)
    for (_, _, msg, _), same in groups.items():
        n = same[0]
        label, hint = classify_error(msg)
        times = f" ({len(same)}×)" if len(same) > 1 else ""
        what = f"{n['kind']} '{n['title']}' {label}{times}" + (f": {_short(msg, 220)}" if msg else "")
        given = n.get("args") if n["kind"] == "tool" else n.get("input")
        if given is not None:
            what += f"\n  it was called with: {_short(given, 220)}"
        add("error", "root_cause", n, what, hint)
        findings[-1].cause = label + times
    for n in errors:
        if n not in roots:
            add("info", "propagated", n, f"'{n['title']}' failed because a step inside it failed")

    # 2. tools that returned nothing — the next LLM step may have made something up
    order = sorted(steps, key=lambda x: _span(x)[0] or 0)
    for i, n in enumerate(order):
        if n["kind"] == "tool" and n["status"] == "done" and "result" in n and EMPTY.match(_text(n["result"])):
            later = [m for m in order[i + 1:] if m["kind"] in ("llm", "agent") and m.get("output")
                     and m["id"] != n.get("parent")]
            hint = (f"The run kept going without this data and '{later[-1]['title']}' still wrote an answer — "
                    "check it doesn't invent values." if later
                    else "Check the arguments; an empty result is often a wrong filter or name.")
            add("warning", "empty_result", n, f"tool '{n['title']}' returned nothing ({_short(n['result'], 40) or 'empty'})"
                f"\n  called with: {_short(n.get('args'), 200)}", hint)

    # 3. the same tool call over and over → the agent is looping
    calls = Counter((n["title"], _text(n.get("args"))) for n in steps if n["kind"] == "tool")
    for (title, args), cnt in calls.items():
        if cnt >= 3:
            first = next(n for n in steps if n["kind"] == "tool" and n["title"] == title and _text(n.get("args")) == args)
            add("warning", "loop", first, f"'{title}' was called {cnt}× with the same arguments",
                "The agent is stuck retrying. Feed the tool's result/error back clearly or cap the iterations.")

    # 4. steps that never finished
    if root is None or root["status"] != "running":
        for n in steps:
            if n["status"] == "running" and n["title"] != "…":
                add("warning", "unfinished", n, f"{n['kind']} '{n['title']}' started but never finished",
                    "It hung, crashed without reporting, or its span was never ended.")

    # 5. where the time and the money went
    total_s = duration(root) if root else None
    # leaf work (LLM and tool calls) first: an agent is always as slow as what it waits for
    timed = [(duration(n), n) for n in steps if n["kind"] in ("llm", "tool")]
    timed = [(d, n) for d, n in timed if d is not None] or [
        (d, n) for d, n in ((duration(n), n) for n in steps if n["kind"] == "agent") if d is not None]
    if timed:
        d, n = max(timed, key=lambda x: x[0])
        if d >= 2 and (not total_s or d >= 0.4 * total_s):
            share = f" ({d / total_s:.0%} of the run)" if total_s else ""
            add("info", "slow", n, f"slowest step: {n['kind']} '{n['title']}' took {d:.1f}s{share}")
    tokens = sum(n.get("tokens") or 0 for n in steps)
    costs = [n["cost"] for n in steps if n.get("cost") is not None]
    cost = round(sum(costs), 6) if costs else None
    priced = [n for n in steps if n.get("tokens")]
    if tokens and len(priced) > 1:
        n = max(priced, key=lambda x: (x.get("cost") or 0, x["tokens"]))
        share = (n["cost"] / cost) if cost and n.get("cost") else n["tokens"] / tokens
        if share >= 0.4:
            extra = f", {fmt_usd(n['cost'])}" if n.get("cost") is not None else ""
            add("info", "expensive", n, f"most expensive step: '{n['title']}' used {n['tokens']:,} tokens{extra} "
                f"({share:.0%} of the run)", "Shorter prompts, less retrieved context or a smaller model here saves the most.")

    status = root["status"] if root else ("error" if errors else "done")
    rc = [f for f in findings if f.kind == "root_cause"]
    if rc:
        summary = f"Failed at {rc[0].path or rc[0].title}: it {rc[0].cause}."
        if len(rc) > 1:
            summary = summary[:-1] + f" (+{len(rc) - 1} more failing step{'s' if len(rc) > 2 else ''})."
    elif status == "running":
        summary = "Run is still in progress."
    elif any(f.severity == "warning" for f in findings):
        summary = "Run finished, but something looks off — see warnings."
    else:
        summary = "Run finished without errors."
    return Report(sid, root["title"] if root else "trace", status, summary, findings, total_s, tokens, cost)


# ------------------------------------------------------------------ optional LLM pass
def compact_trace(events: Iterable[dict], session: str | None = None, limit: int = 12_000) -> str:
    """The run as indented text, short enough for a prompt."""
    nodes = build_nodes(events)
    sids = sessions(nodes)
    sid = session if session in nodes else (sids[-1] if sids else None)
    depth: dict[str, int] = {}
    lines = []
    for n in (_subtree(nodes, sid) if sid else nodes.values()):
        d = depth[n["id"]] = depth.get(n.get("parent"), -1) + 1
        pad = "  " * d
        dur = duration(n)
        head = f"{pad}- [{n['kind']}] {n['title']} · {n['status']}" + (f" · {dur:.1f}s" if dur is not None else "")
        if n.get("tokens"):
            head += f" · {n['tokens']} tok"
        lines.append(head)
        for k in ("input", "args", "result", "output", "note"):
            if n.get(k) not in (None, ""):
                lines.append(f"{pad}    {k}: {_short(n[k], 300)}")
    txt = "\n".join(lines)
    return txt if len(txt) <= limit else txt[:limit] + "\n… (trace truncated)"


PROMPT = """You are helping a developer debug a run of their AI agent system.
Below is the run as a tree (kind, name, status, duration, inputs and outputs), followed by
what an automatic check found. In plain language and at most 150 words:
1. What went wrong (or, if nothing failed, what looks risky)?
2. Why, most likely? Point at the exact step and quote the evidence.
3. One concrete fix.
Do not invent steps that are not in the trace.

RUN
{trace}

AUTOMATIC CHECK
{findings}
"""


def llm_explain(events: list[dict], report: Report, url: str | None = None, model: str | None = None,
                key: str | None = None, timeout: float = 60) -> str:
    url = (url or os.environ.get("GLOWTRACE_LLM_URL") or "https://api.openai.com/v1").rstrip("/")
    model = model or os.environ.get("GLOWTRACE_LLM_MODEL") or "gpt-4o-mini"
    key = key or os.environ.get("GLOWTRACE_LLM_KEY") or os.environ.get("OPENAI_API_KEY") or ""
    found = "\n".join(f"- {f.severity}: {f.what}" for f in report.findings) or "- nothing flagged"
    body = {"model": model, "temperature": 0,
            "messages": [{"role": "user", "content": PROMPT.format(trace=compact_trace(events, report.session), findings=found)}]}
    req = urllib.request.Request(url + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read())
    return data["choices"][0]["message"]["content"].strip()


# ------------------------------------------------------------------ text output
ICON = {"error": "✗", "warning": "!", "info": "·"}


def render(r: Report) -> str:
    head = f"{r.title} — {r.status}"
    meta = [f"{r.duration_s:.1f}s" if r.duration_s is not None else None,
            f"{r.tokens:,} tokens" if r.tokens else None,
            fmt_usd(r.cost) if r.cost is not None else None]
    meta = " · ".join(m for m in meta if m)
    out = [head + (f"  ({meta})" if meta else ""), "", r.summary, ""]
    for f in sorted(r.findings, key=lambda f: ("error", "warning", "info").index(f.severity)):
        out.append(f"{ICON[f.severity]} {f.what}")
        if f.path and f.path != f.title:
            out.append(f"  where: {f.path}")
        if f.hint:
            out.append(f"  fix:   {f.hint}")
        out.append("")
    if r.llm:
        out += ["In plain words:", r.llm, ""]
    return "\n".join(out).rstrip() + "\n"


def read_events(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    except ValueError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
