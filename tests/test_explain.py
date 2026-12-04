"""Failure explainer, cost tracking and the /api/explain endpoint."""
import asyncio
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

from glowtrace import Tracer
from glowtrace.cost import CostTagger, cost_usd, load_prices
from glowtrace.explain import analyse, classify_error, llm_explain, read_events, render
from glowtrace.otel import Mapper, Span
from glowtrace.report import cost_table
from glowtrace.server import make_app

ROOT = Path(__file__).resolve().parents[1]
PRICES = {"gpt-4o": {"input": 2.5, "output": 10.0}, "gpt-4o-mini": {"input": 0.15, "output": 0.6}}


def failing_events(tmp_path):
    out = tmp_path / "run.jsonl"
    env = {**os.environ, "FAST": "1", "TRACE_FILE": str(out), "GLOWTRACE_URL": "ws://127.0.0.1:9/ws",
           "PYTHONPATH": str(ROOT)}
    subprocess.run([sys.executable, str(ROOT / "examples" / "failing_run.py")], check=True, env=env, capture_output=True)
    return read_events(str(out))


# ------------------------------------------------------------------ rules
def test_root_cause_is_the_deepest_failure_and_retries_are_grouped(tmp_path):
    r = analyse(failing_events(tmp_path))
    assert r.status == "error" and r.title == "Revenue analyst"
    roots = [f for f in r.findings if f.kind == "root_cause"]
    assert len(roots) == 1  # 3 identical failing calls = one problem
    assert roots[0].title == "run_sql" and "(3×)" in roots[0].what and "SALES_2026" in roots[0].what
    assert roots[0].path == "sql_analyst › run_sql"
    assert "doesn't exist" in r.summary
    assert any(f.kind == "propagated" and f.title == "sql_analyst" for f in r.findings)


def test_empty_result_loop_and_expensive_step(tmp_path):
    r = analyse(failing_events(tmp_path))
    kinds = {f.kind: f for f in r.findings}
    assert "writer" in kinds["empty_result"].hint  # the step that answered anyway
    assert kinds["loop"].title == "run_sql" and "3×" in kinds["loop"].what
    assert kinds["expensive"].title == "writer"


def test_clean_run_and_unfinished_steps():
    ok = [{"type": "node", "id": "s", "kind": "session", "title": "ok", "ts": 0},
          {"type": "node", "id": "t", "kind": "tool", "title": "lookup", "parent": "s", "ts": 1},
          {"type": "update", "id": "t", "status": "done", "result": "42 rows", "ts": 2},
          {"type": "update", "id": "s", "status": "done", "ts": 3}]
    r = analyse(ok)
    assert r.status == "done" and r.summary == "Run finished without errors." and not r.findings
    hung = ok[:2] + [ok[3]]
    r = analyse(hung)
    assert [f.kind for f in r.findings] == ["unfinished"] and "lookup" in r.findings[0].what


def test_error_classes():
    assert classify_error("HTTP 429 Too Many Requests")[0] == "was rate limited"
    assert classify_error("ReadTimeout: timed out after 30s")[0] == "timed out"
    assert "too long" in classify_error("This model's maximum context length is 128000 tokens")[0]
    assert "auth" in classify_error("403 Forbidden")[0]
    assert classify_error("something odd")[0] == "failed"


def test_picks_requested_session_and_renders(tmp_path):
    ev = failing_events(tmp_path)
    ev += [{"type": "node", "id": "s2", "kind": "session", "title": "second", "ts": 9e9},
           {"type": "update", "id": "s2", "status": "done", "ts": 9e9 + 1}]
    assert analyse(ev).title == "second"  # latest by default
    r = analyse(ev, session="run")
    assert r.title == "Revenue analyst"
    text = render(r)
    assert "✗ tool 'run_sql'" in text and "fix:" in text


def test_otlp_spans_get_explained_too():
    T = "cd" * 16
    span = lambda sid, parent, name, s, e, status=0, **a: Span(T, sid, parent, name, s, e, status, "",
                                                                a, {"service.name": "app"},
                                                                [{"name": "exception", "exception.type": "TimeoutError",
                                                                  "exception.message": "read timed out"}] if status else [])
    events = Mapper().ingest([
        span("t1", "a1", "execute_tool fetch", 1, 31, 2, **{"gen_ai.tool.name": "fetch", "gen_ai.operation.name": "execute_tool"}),
        span("a1", "r", "invoke_agent web", 0.5, 31.5, 2, **{"gen_ai.agent.name": "web", "gen_ai.operation.name": "invoke_agent"}),
        span("r", "", "workflow", 0, 32, 2),
    ])
    r = analyse(events)
    root = next(f for f in r.findings if f.kind == "root_cause")
    assert root.title == "fetch" and root.cause == "timed out"
    assert any(f.kind == "slow" and f.title == "fetch" for f in r.findings)


# ------------------------------------------------------------------ cost
def test_prices_match_longest_prefix(tmp_path):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"_comment": "x", **PRICES}))
    prices = load_prices(str(p))
    assert cost_usd(prices, "gpt-4o-mini-2024-07-18", 1_000_000, 0) == 0.15  # not gpt-4o's price
    assert cost_usd(prices, "openai/gpt-4o", 1000, 1000) == 0.0125
    assert cost_usd(prices, "llama3", 1000, 1000) is None
    assert cost_usd({}, "gpt-4o", 1000, 1000) is None


def test_tracer_reports_split_tokens_even_on_error(tmp_path):
    f = tmp_path / "t.jsonl"
    tr = Tracer(url="ws://127.0.0.1:9/ws", trace_file=str(f))
    try:
        with tr.agent("a", "agent", model="gpt-4o") as a:
            a.tokens_in, a.tokens_out = 1000, 100
            raise ValueError("boom")
    except ValueError:
        pass
    tr.close()
    upd = [e for e in read_events(str(f)) if e["type"] == "update"][0]
    assert upd["status"] == "error" and upd["tokens"] == 1100 and upd["tokens_in"] == 1000
    tag = CostTagger(PRICES)
    tagged = [tag(e) for e in read_events(str(f))]
    assert tagged[-1]["cost"] == 0.0035


def test_otel_split_tokens_and_span_cost():
    s = Span("ef" * 16, "c", "", "chat", 0, 1, attrs={"gen_ai.request.model": "gpt-4o", "gen_ai.operation.name": "chat",
                                                      "gen_ai.usage.input_tokens": 10, "gen_ai.usage.output_tokens": 5,
                                                      "gen_ai.usage.cost": 0.0002})
    from glowtrace.otel import details
    d = details(s, "llm")
    assert (d["tokens"], d["tokens_in"], d["tokens_out"], d["cost"]) == (15, 10, 5, 0.0002)


def test_cost_table(tmp_path):
    tag = CostTagger(PRICES)
    text = cost_table([tag(e) for e in failing_events(tmp_path)])
    lines = text.splitlines()
    assert lines[0].startswith("Revenue analyst: 13,462 tokens · $0.0365")
    assert lines[3].startswith("writer") and "$0.0286" in lines[3]


def test_cli_explain_exit_code_and_json(tmp_path):
    failing_events(tmp_path)
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    p = subprocess.run([sys.executable, "-m", "glowtrace.cli", "explain", str(tmp_path / "run.jsonl"), "--json"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 1
    assert json.loads(p.stdout)["findings"][0]["kind"] == "root_cause"


# ------------------------------------------------------------------ LLM pass (fake OpenAI-compatible server)
class _FakeLLM(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeLLM.seen.append((self.path, self.headers.get("Authorization"), body))
        out = json.dumps({"choices": [{"message": {"content": "  The SQL table name was guessed.  "}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def test_llm_explain_sends_trace_and_findings(tmp_path):
    srv = HTTPServer(("127.0.0.1", 0), _FakeLLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ev = failing_events(tmp_path)
        r = analyse(ev)
        text = llm_explain(ev, r, url=f"http://127.0.0.1:{srv.server_port}/v1", model="m", key="k")
        assert text == "The SQL table name was guessed."
        path, auth, body = _FakeLLM.seen[-1]
        assert path == "/v1/chat/completions" and auth == "Bearer k" and body["model"] == "m"
        prompt = body["messages"][0]["content"]
        assert "SALES_2026" in prompt and "[tool] run_sql · error" in prompt
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ server
def test_server_tags_cost_and_explains(tmp_path):
    events = failing_events(tmp_path)

    async def run():
        async with TestServer(make_app(prices=PRICES)) as server:
            async with ClientSession() as c:
                async with c.ws_connect(server.make_url("/ws")) as producer:
                    await producer.send_str(json.dumps(events))
                    await asyncio.sleep(0.2)
                async with c.ws_connect(server.make_url("/ws")) as viewer:
                    hist = json.loads(await asyncio.wait_for(viewer.receive_str(), timeout=5))
                writer = next(e for e in hist if e["type"] == "update" and e["id"] == "writer")
                assert writer["cost"] == 0.0286
                async with c.get(server.make_url("/api/explain")) as resp:
                    rep = await resp.json()
                assert rep["status"] == "error" and round(rep["cost"], 4) == 0.0365
                assert rep["findings"][0]["title"] == "run_sql"
                page = await (await c.get(server.make_url("/"))).text()
                assert 'GLOWTRACE_API="/api"' in page

    asyncio.run(run())


def test_llm_endpoint_needs_token():
    async def run():
        async with TestServer(make_app(token="secret")) as server:
            async with ClientSession() as c:
                async with c.get(server.make_url("/api/explain?llm=1")) as resp:
                    assert resp.status == 401
                async with c.get(server.make_url("/api/explain")) as resp:
                    assert resp.status == 200

    asyncio.run(run())
