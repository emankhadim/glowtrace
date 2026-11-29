"""Optional: make running spans glow *while* they run.

Standard OTel exporters only send a span after it ends, so glowtrace sees
finished work. `glowtrace.instrument()` adds a span processor that also
reports span *starts* immediately and ships ends without batching delay.

    import glowtrace
    glowtrace.instrument()                 # before your framework instrumentor
    OpenAIInstrumentor().instrument()      # or LangChainInstrumentor, CrewAIInstrumentor, …

Needs `pip install glowtrace[live]` (opentelemetry-sdk).
"""
from __future__ import annotations

import json
import os
import queue
import threading
import urllib.request

try:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
except ImportError as e:  # pragma: no cover
    raise ImportError("glowtrace live mode needs the OpenTelemetry SDK: pip install 'glowtrace[live]'") from e


def _any(v):
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [_any(x) for x in v]}}
    return {"stringValue": str(v)}


def _attrs(d) -> list:
    return [{"key": k, "value": _any(v)} for k, v in (d or {}).items()]


def _span_json(span, ended: bool) -> dict:
    ctx = span.get_span_context()
    out = {
        "traceId": format(ctx.trace_id, "032x"),
        "spanId": format(ctx.span_id, "016x"),
        "parentSpanId": format(span.parent.span_id, "016x") if span.parent else "",
        "name": span.name,
        "startTimeUnixNano": str(span.start_time or 0),
        "endTimeUnixNano": str(span.end_time or 0) if ended else "0",
        "attributes": _attrs(span.attributes),
    }
    if ended:
        out["status"] = {"code": span.status.status_code.value, "message": span.status.description or ""}
        out["events"] = [{"name": e.name, "attributes": _attrs(e.attributes)} for e in span.events]
    return out


class LiveSpanProcessor(SpanProcessor):
    """Posts span starts and ends to glowtrace as OTLP/JSON from a background thread."""

    def __init__(self, endpoint: str | None = None, token: str | None = None):
        base = endpoint or os.environ.get("GLOWTRACE_OTLP", "http://localhost:4318")
        self.url = base.rstrip("/") + ("" if base.rstrip("/").endswith("/v1/traces") else "/v1/traces")
        self.headers = {"Content-Type": "application/json"}
        token = token or os.environ.get("GLOWTRACE_TOKEN")
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.q: queue.Queue = queue.Queue(maxsize=10_000)
        self._warned = False
        threading.Thread(target=self._loop, daemon=True).start()

    def on_start(self, span, parent_context=None):
        self._put(span, ended=False)

    def on_end(self, span):
        self._put(span, ended=True)

    def _put(self, span, ended):
        try:
            self.q.put_nowait((span.resource, _span_json(span, ended)))
        except queue.Full:
            pass

    def _loop(self):
        while True:
            items = [self.q.get()]
            while not self.q.empty() and len(items) < 200:
                items.append(self.q.get_nowait())
            by_res: dict = {}
            for res, sj in items:
                by_res.setdefault(id(res), (res, []))[1].append(sj)
            body = {"resourceSpans": [{"resource": {"attributes": _attrs(res.attributes)},
                                       "scopeSpans": [{"spans": spans}]} for res, spans in by_res.values()]}
            try:
                req = urllib.request.Request(self.url, json.dumps(body).encode(), self.headers, method="POST")
                urllib.request.urlopen(req, timeout=3).read()
            except Exception as e:
                if not self._warned:
                    print(f"[glowtrace] could not reach {self.url} ({e}); is `glowtrace serve` running?")
                    self._warned = True

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis: int = 30000):
        return True


def instrument(endpoint: str | None = None, service_name: str | None = None, token: str | None = None):
    """Attach glowtrace to the global TracerProvider (creating one if needed)."""
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider(resource=Resource.create({"service.name": service_name or "glowtrace-app"}))
        trace.set_tracer_provider(provider)
    provider.add_span_processor(LiveSpanProcessor(endpoint, token))
    return provider
