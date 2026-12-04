"""One process, one port (4318 = the standard OTLP/HTTP port).

  GET  /            the live UI
  GET  /ws          event stream for browsers (and glowtrace.Tracer producers)
  POST /v1/traces   OTLP/HTTP traces, protobuf or JSON, optionally gzipped
  GET  /api/explain why a run failed (?session=<id>, &llm=1 for a plain-language summary)

Because 4318 is OpenTelemetry's default, anything already instrumented with
OTel shows up without changing a line of code.

With --token, only requests carrying it (?token=… or `Authorization: Bearer …`)
may send data; everyone else is a read-only viewer.
"""
from __future__ import annotations

import asyncio
import gzip
import hmac
import json
from importlib import resources

from aiohttp import WSMsgType, web

from .cost import CostTagger, Prices
from .explain import analyse, llm_explain
from .otel import Mapper, parse_json, parse_protobuf

MAX_HISTORY = 20_000


class Hub:
    def __init__(self, token: str | None = None, all_spans: bool = False, prices: Prices | None = None):
        self.token = token
        self.tag_cost = CostTagger(prices or {})
        self.clients: set[web.WebSocketResponse] = set()
        self.history: list[str] = []
        self.mapper = Mapper(all_spans=all_spans)
        html = resources.files("glowtrace").joinpath("static/index.html").read_text("utf-8")
        self.page = html.replace("<!--GLOWTRACE_CONFIG-->",
                                 '<script>window.GLOWTRACE_WS="/ws";window.GLOWTRACE_API="/api";</script>')

    # ------------------------------------------------------------ auth
    def authorized(self, req: web.Request) -> bool:
        if not self.token:
            return True
        given = req.query.get("token") or req.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return hmac.compare_digest(given, self.token)

    # ------------------------------------------------------------ routes
    async def index(self, _req):
        return web.Response(text=self.page, content_type="text/html", headers={"Cache-Control": "no-cache"})

    async def health(self, _req):
        return web.json_response({"ok": True, "viewers": len(self.clients), "events": len(self.history)})

    async def ws(self, req: web.Request):
        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=8 * 2**20)
        await ws.prepare(req)
        writer = self.authorized(req)
        self.clients.add(ws)
        try:
            if self.history:
                await ws.send_str("[" + ",".join(self.history) + "]")
            async for m in ws:
                if m.type != WSMsgType.TEXT or not writer:
                    continue
                try:
                    data = json.loads(m.data)
                except ValueError:
                    continue
                events = data if isinstance(data, list) else [data]
                self.publish([e for e in events if isinstance(e, dict)], exclude=ws)
        finally:
            self.clients.discard(ws)
        return ws

    async def otlp(self, req: web.Request):
        if not self.authorized(req):
            return web.Response(status=401, text="missing or wrong token")
        body = await req.read()
        if req.headers.get("Content-Encoding", "").lower() == "gzip":
            body = gzip.decompress(body)
        is_json = "json" in req.content_type
        try:
            spans = parse_json(json.loads(body)) if is_json else parse_protobuf(body)
        except Exception as e:  # malformed payload
            return web.Response(status=400, text=f"could not parse OTLP payload: {e}")
        self.publish(self.mapper.ingest(spans))
        if is_json:
            return web.json_response({})
        return web.Response(body=b"", content_type="application/x-protobuf")  # empty ExportTraceServiceResponse

    async def explain(self, req: web.Request):
        events = [json.loads(h) for h in self.history]
        report = analyse(events, req.query.get("session"))
        if req.query.get("llm") in ("1", "true"):
            if not self.authorized(req):  # an LLM call costs money: writers only
                return web.Response(status=401, text="missing or wrong token")
            try:
                report.llm = await asyncio.get_running_loop().run_in_executor(None, llm_explain, events, report)
            except Exception as e:
                report.llm = f"(LLM explanation unavailable: {e})"
        return web.json_response(report.to_dict())

    # ------------------------------------------------------------ fan-out
    def publish(self, events: list[dict], exclude=None):
        if not events:
            return
        events = [self.tag_cost(e) for e in events]
        for e in events:
            if e.get("type") == "reset":
                self.history.clear()
            self.history.append(json.dumps(e, default=str))
        del self.history[:-MAX_HISTORY]
        raw = json.dumps(events, default=str)
        for c in list(self.clients):
            if c is not exclude and not c.closed:
                asyncio.ensure_future(c.send_str(raw))


@web.middleware
async def cors(request, handler):
    if request.method == "OPTIONS":
        resp = web.Response()
    else:
        resp = await handler(request)
    resp.headers.update({"Access-Control-Allow-Origin": "*",
                         "Access-Control-Allow-Headers": "Content-Type, Content-Encoding, Authorization",
                         "Access-Control-Allow-Methods": "GET, POST, OPTIONS"})
    return resp


def make_app(token: str | None = None, all_spans: bool = False, prices: Prices | None = None) -> web.Application:
    hub = Hub(token, all_spans, prices)
    app = web.Application(middlewares=[cors], client_max_size=32 * 2**20)
    app["hub"] = hub
    app.router.add_get("/", hub.index)
    app.router.add_get("/index.html", hub.index)
    app.router.add_get("/healthz", hub.health)
    app.router.add_get("/ws", hub.ws)
    app.router.add_post("/v1/traces", hub.otlp)
    app.router.add_get("/api/explain", hub.explain)
    app.router.add_route("OPTIONS", "/v1/traces", hub.otlp)
    return app


def run(host: str = "localhost", port: int = 4318, token: str | None = None, all_spans: bool = False,
        prices: Prices | None = None):
    shown = "localhost" if host in ("0.0.0.0", "") else host
    print(f"\n  glowtrace  →  http://{shown}:{port}\n"
          f"  OTLP in    →  http://{shown}:{port}/v1/traces"
          f"{'   (token required to send)' if token else ''}\n")
    web.run_app(make_app(token, all_spans, prices), host=host, port=port, print=None)
