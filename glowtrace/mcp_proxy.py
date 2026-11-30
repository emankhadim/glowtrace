"""See the tool calls any MCP client makes (Copilot, Claude Desktop, Cursor …) in glowtrace.

Put the proxy in front of an MCP server in your client's config:

    "command": "glowtrace",
    "args": ["mcp-proxy", "--name", "files", "--",
             "npx", "-y", "@modelcontextprotocol/server-filesystem", "C:/demo"]

The proxy starts the real server, passes every message through unchanged, and sends
one OpenTelemetry span per `tools/call` to `glowtrace serve` (or any OTLP/HTTP endpoint).
Only the standard library is used. stdout carries the MCP protocol, so the proxy itself
writes only to stderr, and if glowtrace is not running the spans are dropped while the
client and server keep talking.
"""
from __future__ import annotations

import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from typing import Any, Callable, IO

OK, ERROR = 1, 2


def _now() -> int:
    return time.time_ns()


def _any(v: Any) -> dict:
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": str(v)}


def _attrs(d: dict) -> list:
    return [{"key": k, "value": _any(v)} for k, v in d.items() if v is not None]


def _clip(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[:limit] + f"… [{len(s) - limit} more chars]"


def _result_text(result: Any) -> str:
    """The text a tool returned: its text content parts, else the result as JSON."""
    if isinstance(result, dict):
        parts = result.get("content")
        if isinstance(parts, list):
            texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"]
            others = [p.get("type", "?") for p in parts if isinstance(p, dict) and p.get("type") != "text"]
            out = "\n".join(t for t in texts if t)
            if others:
                out += ("\n" if out else "") + f"[+ {', '.join(others)} content]"
            if out:
                return out
        if result.get("structuredContent") is not None:
            return json.dumps(result["structuredContent"], ensure_ascii=False, default=str)
    return json.dumps(result, ensure_ascii=False, default=str)


class Exporter:
    """Posts spans as OTLP/JSON from a background thread; never blocks or raises into the proxy."""

    def __init__(self, endpoint: str, service_name: str, token: str | None = None,
                 log: Callable[[str], None] | None = None):
        base = endpoint.rstrip("/")
        self.url = base if base.endswith("/v1/traces") else base + "/v1/traces"
        self.headers = {"Content-Type": "application/json"}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.resource = _attrs({"service.name": service_name, "glowtrace.source": "mcp-proxy"})
        self.log = log or (lambda m: print(m, file=sys.stderr, flush=True))
        self.q: queue.Queue = queue.Queue(maxsize=10_000)
        self._warned = False
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def send(self, span: dict) -> None:
        try:
            self.q.put_nowait(span)
        except queue.Full:
            pass

    def flush(self, timeout: float = 2.0) -> None:
        """Wait (briefly) for queued spans to go out, so the last calls are not lost on exit."""
        deadline = time.monotonic() + timeout
        while self.q.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.02)

    def _loop(self) -> None:
        while True:
            batch = [self.q.get()]
            while len(batch) < 200:
                try:
                    batch.append(self.q.get_nowait())
                except queue.Empty:
                    break
            body = {"resourceSpans": [{"resource": {"attributes": self.resource},
                                       "scopeSpans": [{"scope": {"name": "glowtrace.mcp_proxy"}, "spans": batch}]}]}
            try:
                req = urllib.request.Request(self.url, json.dumps(body).encode(), self.headers, method="POST")
                urllib.request.urlopen(req, timeout=3).read()
            except Exception as e:  # glowtrace not running, wrong port, bad token …
                if not self._warned:
                    self.log(f"[glowtrace mcp-proxy] could not send traces to {self.url} ({e}); "
                             "the MCP server keeps working. Is `glowtrace serve` running?")
                    self._warned = True
            finally:
                for _ in batch:
                    self.q.task_done()


class Observer:
    """Reads the JSON-RPC traffic in both directions and turns each tools/call into a span."""

    def __init__(self, exporter: Exporter, server_name: str, capture_args: bool = True,
                 capture_results: bool = True, max_chars: int = 4000):
        self.exp = exporter
        self.server_name = server_name
        self.capture_args = capture_args
        self.capture_results = capture_results
        self.max_chars = max_chars
        self.trace_id = secrets.token_hex(16)
        self.root_id = secrets.token_hex(8)
        self.root_start = _now()
        self.pending: dict[str, dict] = {}  # JSON-RPC id of a client request -> open span
        self.lock = threading.Lock()
        self.calls = 0
        self.errors = 0
        self.exp.send(self._root(end=0))

    # ------------------------------------------------------------ spans
    def _root(self, end: int) -> dict:
        span = {"traceId": self.trace_id, "spanId": self.root_id, "parentSpanId": "",
                "name": f"mcp {self.server_name}", "kind": 2,
                "startTimeUnixNano": str(self.root_start), "endTimeUnixNano": str(end),
                "attributes": _attrs({"glowtrace.kind": "session", "mcp.server.name": self.server_name,
                                      "mcp.tool_calls": self.calls if end else None,
                                      "mcp.tool_errors": self.errors if end else None})}
        if end:
            span["status"] = {"code": OK}
        return span

    def _span(self, call: dict, end: int = 0, status: int = 0, message: str = "", extra: dict | None = None) -> dict:
        attrs = dict(call["attrs"])
        attrs.update(extra or {})
        span = {"traceId": self.trace_id, "spanId": call["span_id"], "parentSpanId": self.root_id,
                "name": f"tools/call {call['tool']}", "kind": 3,
                "startTimeUnixNano": str(call["start"]), "endTimeUnixNano": str(end),
                "attributes": _attrs(attrs)}
        if end:
            span["status"] = {"code": status or OK, "message": message}
        return span

    # ------------------------------------------------------------ traffic
    def from_client(self, line: bytes) -> None:
        for msg in self._parse(line):
            method = msg.get("method")
            if method == "tools/call" and "id" in msg:
                self._start_call(msg)
            elif method == "notifications/cancelled":
                rid = (msg.get("params") or {}).get("requestId")
                self._finish(rid, ERROR, "cancelled by the client", {"error.type": "cancelled"})

    def from_server(self, line: bytes) -> None:
        for msg in self._parse(line):
            if "method" in msg or "id" not in msg:
                continue  # a server request/notification, not an answer to the client
            if "error" in msg:
                err = msg.get("error") or {}
                text = f"{err.get('code', '')} {err.get('message', '')}".strip()
                self._finish(msg["id"], ERROR, text, {"error.type": str(err.get("code", "jsonrpc_error")),
                                                      "gen_ai.tool.call.result": _clip(text, self.max_chars)})
                continue
            result = msg.get("result")
            is_error = isinstance(result, dict) and result.get("isError") is True
            extra: dict = {}
            text = _result_text(result) if (self.capture_results or is_error) else ""
            if self.capture_results:
                extra["gen_ai.tool.call.result"] = _clip(text, self.max_chars)
            message = ""
            if is_error:
                extra["error.type"] = "tool_error"
                # glowtrace shows the status message on failed tools; keep it to the tool's own error text
                message = _clip(text, 500) if self.capture_results else "the tool reported an error"
            self._finish(msg["id"], ERROR if is_error else OK, message, extra)

    def close(self, reason: str = "the MCP server exited before answering") -> None:
        with self.lock:
            ids = list(self.pending)
        for rid in ids:
            self._finish(rid, ERROR, reason, {"error.type": "no_response"}, key_is_raw=True)
        self.exp.send(self._root(end=_now()))

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _parse(line: bytes) -> list[dict]:
        try:
            doc = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            return []
        items = doc if isinstance(doc, list) else [doc]  # JSON-RPC batches (2025-03-26 spec)
        return [m for m in items if isinstance(m, dict)]

    @staticmethod
    def _key(rid: Any) -> str:
        return json.dumps(rid)  # ids may be numbers or strings; 1 and "1" are different requests

    def _start_call(self, msg: dict) -> None:
        params = msg.get("params") or {}
        tool = str(params.get("name") or "?")
        attrs = {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": tool,
                 "gen_ai.tool.call.id": str(msg["id"]), "mcp.method.name": "tools/call",
                 "mcp.server.name": self.server_name}
        if self.capture_args:
            attrs["gen_ai.tool.call.arguments"] = _clip(
                json.dumps(params.get("arguments") or {}, ensure_ascii=False, default=str), self.max_chars)
        call = {"span_id": secrets.token_hex(8), "tool": tool, "start": _now(), "attrs": attrs}
        with self.lock:
            self.pending[self._key(msg["id"])] = call
            self.calls += 1
        self.exp.send(self._span(call))

    def _finish(self, rid: Any, status: int, message: str, extra: dict, key_is_raw: bool = False) -> None:
        with self.lock:
            call = self.pending.pop(rid if key_is_raw else self._key(rid), None)
            if call is not None and status == ERROR:
                self.errors += 1
        if call is not None:
            self.exp.send(self._span(call, end=_now(), status=status, message=message, extra=extra))


# ---------------------------------------------------------------- process plumbing
def _pump(src: IO[bytes], dst: IO[bytes], observe: Callable[[bytes], None], on_eof: Callable[[], None]) -> None:
    """Copy newline-delimited messages from src to dst unchanged, showing each to `observe`."""
    try:
        for line in iter(src.readline, b""):
            try:
                dst.write(line)
                dst.flush()
            except (BrokenPipeError, OSError, ValueError):
                break
            try:
                observe(line)
            except Exception:  # tracing must never break the connection
                pass
    finally:
        on_eof()


def resolve_command(cmd: list[str]) -> list[str]:
    """On Windows `npx` is `npx.cmd`; find the real executable so Popen can start it."""
    found = shutil.which(cmd[0])
    return [found, *cmd[1:]] if found else cmd


def run(cmd: list[str], name: str | None = None, endpoint: str | None = None, token: str | None = None,
        capture_args: bool = True, capture_results: bool = True, max_chars: int = 4000,
        stdin: IO[bytes] | None = None, stdout: IO[bytes] | None = None) -> int:
    """Run the MCP server `cmd` behind the proxy; returns its exit code."""
    if not cmd:
        print("glowtrace mcp-proxy: give the server command after --", file=sys.stderr)
        return 2
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    name = name or os.path.splitext(os.path.basename(cmd[0]))[0]
    endpoint = endpoint or os.environ.get("GLOWTRACE_OTLP", "http://localhost:4318")
    exporter = Exporter(endpoint, f"mcp: {name}", token or os.environ.get("GLOWTRACE_TOKEN"))
    observer = Observer(exporter, name, capture_args, capture_results, max_chars)

    try:
        child = subprocess.Popen(resolve_command(cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=None, bufsize=0)  # stderr: the server's logs go straight to ours
    except OSError as e:
        print(f"glowtrace mcp-proxy: could not start {cmd[0]!r}: {e}", file=sys.stderr)
        observer.close("the MCP server could not be started")
        exporter.flush()
        return 127

    def client_gone():
        try:
            child.stdin.close()  # the server sees EOF and shuts down, as it would without the proxy
        except OSError:
            pass

    to_server = threading.Thread(target=_pump, args=(stdin, child.stdin, observer.from_client, client_gone),
                                 daemon=True)
    to_server.start()
    _pump(child.stdout, stdout, observer.from_server, lambda: None)  # until the server closes stdout

    try:
        code = child.wait()
    except KeyboardInterrupt:
        child.terminate()
        code = child.wait()
    observer.close()
    exporter.flush()
    return code
