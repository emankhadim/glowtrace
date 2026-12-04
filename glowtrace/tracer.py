"""Glowtrace tracer — drop this into any agent code to stream events.

    from glowtrace import Tracer
    tr = Tracer(trace_file="run.jsonl")   # default ws://localhost:4318/ws
    tr.session("orch", "Orchestrator", input=user_request)
    with tr.step("s1", "Retrieve data"):
        with tr.agent("ret", "retriever", parent="s1", system=SYS, input=task) as a:
            tr.message("orch", "ret", task)
            with tr.tool("t1", "sql_query", parent="ret", args=sql) as t:
                t.result = run_sql(sql)
            a.output = answer
            a.tokens_in, a.tokens_out = usage.prompt_tokens, usage.completion_tokens  # cost via --prices

Every event is also appended to `trace_file` (JSONL), which the UI can
replay with "Replay trace file…" — handy for a GitHub demo GIF.
If the relay isn't running, the tracer keeps working and only writes the file.
"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from typing import Any

try:
    from websockets.sync.client import connect
except ImportError:  # websockets not installed -> file-only mode
    connect = None


class _Span:
    """Mutable handle yielded by context managers; set fields before exit."""

    def __init__(self):
        self.output: Any = None
        self.result: Any = None
        self.tokens: int | None = None
        self.tokens_in: int | None = None
        self.tokens_out: int | None = None
        self.cost: float | None = None
        self.model: str | None = None
        self.note: str | None = None


class Tracer:
    def __init__(self, url: str | None = None, trace_file: str | None = None, reset: bool = False, token: str | None = None):
        url = url or os.environ.get("GLOWTRACE_URL", "ws://localhost:4318/ws")
        token = token or os.environ.get("GLOWTRACE_TOKEN")
        if token:
            url += ("&" if "?" in url else "?") + "token=" + token
        self._lock = threading.Lock()
        self._file = open(trace_file, "a", encoding="utf-8") if trace_file else None
        self._ws = None
        if connect:
            try:
                self._ws = connect(url, open_timeout=2).__enter__()
            except Exception as e:  # relay not running is fine
                print(f"[glowtrace] relay not reachable ({e}); writing trace file only")
        if reset:
            self.emit({"type": "reset"})

    # -- low level ---------------------------------------------------------
    def emit(self, ev: dict):
        ev = {k: v for k, v in ev.items() if v is not None}
        ev["ts"] = round(time.time(), 3)
        line = json.dumps(ev, default=str)
        with self._lock:
            if self._file:
                self._file.write(line + "\n")
                self._file.flush()
            if self._ws:
                try:
                    self._ws.send(line)
                except Exception:
                    self._ws = None

    def node(self, id, kind, title, parent=None, status="running", **fields):
        self.emit({"type": "node", "id": id, "kind": kind, "title": title, "parent": parent, "status": status, **fields})

    def update(self, id, **fields):
        self.emit({"type": "update", "id": id, **fields})

    def message(self, frm, to, content, label=None, tokens=None):
        self.emit({"type": "message", "from": frm, "to": to, "content": content, "label": label, "tokens": tokens})

    # -- high level ----------------------------------------------------------
    def session(self, id, title, **fields):
        self.node(id, "session", title, **fields)

    def end_session(self, id, output=None, tokens=None):
        self.update(id, status="done", output=output, tokens=tokens)

    def plan_step(self, id, title, parent=None):
        """Announce a step that hasn't started yet (shows as 'waiting')."""
        self.node(id, "step", title, parent=parent, status="waiting")

    @contextmanager
    def _span(self, id, kind, title, parent, **fields):
        self.node(id, kind, title, parent=parent, **fields)
        span = _Span()
        try:
            yield span
        except Exception as e:
            # tokens spent before the failure still count
            self.update(id, status="error", note=type(e).__name__, result=str(e), **self._usage(span))
            raise
        else:
            self.update(id, status="done", output=span.output, result=span.result, note=span.note, **self._usage(span))

    @staticmethod
    def _usage(span: _Span) -> dict:
        tokens = span.tokens
        if tokens is None and (span.tokens_in or span.tokens_out):
            tokens = (span.tokens_in or 0) + (span.tokens_out or 0)
        return {"tokens": tokens, "tokens_in": span.tokens_in, "tokens_out": span.tokens_out,
                "cost": span.cost, "model": span.model}

    def step(self, id, title, parent=None, **f):
        return self._span(id, "step", title, parent, **f)

    def agent(self, id, title, parent=None, **f):
        return self._span(id, "agent", title, parent, **f)

    def tool(self, id, title, parent=None, **f):
        return self._span(id, "tool", title, parent, **f)

    def close(self):
        if self._ws:
            self._ws.close()
        if self._file:
            self._file.close()
