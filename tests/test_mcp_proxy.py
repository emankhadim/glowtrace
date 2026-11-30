"""mcp-proxy: JSON-RPC traffic -> tool spans -> glowtrace graph, and a real stdio round trip."""
import json
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from glowtrace.mcp_proxy import Observer
from glowtrace.otel import Mapper, parse_json

from test_mapper import by_title, tree


class FakeExporter:
    def __init__(self):
        self.spans = []

    def send(self, span):
        self.spans.append(span)


def msg(**m):
    return json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n"


def call(rid, tool, **args):
    return msg(id=rid, method="tools/call", params={"name": tool, "arguments": args})


def graph(spans):
    doc = {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "mcp: files"}}]},
                              "scopeSpans": [{"spans": spans}]}]}
    return tree(Mapper().ingest(parse_json(doc)))


def test_tool_call_becomes_a_tool_node_with_args_and_result():
    exp = FakeExporter()
    obs = Observer(exp, "files")
    obs.from_client(msg(id=0, method="initialize", params={}))
    obs.from_server(msg(id=0, result={"serverInfo": {"name": "fs"}}))
    obs.from_client(call(1, "read_file", path="notes.txt"))
    obs.from_server(msg(id=1, result={"content": [{"type": "text", "text": "hello"}]}))
    obs.close()

    nodes = graph(exp.spans)
    tool = by_title(nodes, "read_file")
    assert tool["kind"] == "tool"
    assert tool["status"] == "done"
    assert json.loads(tool["args"]) == {"path": "notes.txt"}
    assert tool["result"] == "hello"
    assert nodes[tool["parent"]]["kind"] == "session"
    assert len([n for n in nodes.values() if n["kind"] == "tool"]) == 1  # initialize is not a tool call


def test_running_call_is_sent_before_the_answer():
    exp = FakeExporter()
    obs = Observer(exp, "files")
    obs.from_client(call(7, "slow_search", q="x"))
    assert exp.spans[-1]["endTimeUnixNano"] == "0"
    assert by_title(graph(exp.spans), "slow_search")["status"] == "running"


def test_tool_error_and_jsonrpc_error_are_marked_as_errors():
    exp = FakeExporter()
    obs = Observer(exp, "files")
    obs.from_client(call(1, "read_file", path="missing"))
    obs.from_server(msg(id=1, result={"isError": True, "content": [{"type": "text", "text": "ENOENT"}]}))
    obs.from_client(call(2, "nope"))
    obs.from_server(msg(id=2, error={"code": -32602, "message": "Unknown tool: nope"}))

    nodes = graph(exp.spans)
    assert by_title(nodes, "read_file")["status"] == "error"
    assert "ENOENT" in by_title(nodes, "read_file")["result"]
    assert by_title(nodes, "nope")["status"] == "error"
    assert "Unknown tool" in by_title(nodes, "nope")["result"]
    assert obs.errors == 2


def test_numeric_and_string_ids_are_different_requests():
    exp = FakeExporter()
    obs = Observer(exp, "files")
    obs.from_client(call(1, "a"))
    obs.from_client(call("1", "b"))
    obs.from_server(msg(id="1", result={"content": [{"type": "text", "text": "from b"}]}))

    nodes = graph(exp.spans)
    assert by_title(nodes, "a")["status"] == "running"
    assert by_title(nodes, "b")["result"] == "from b"


def test_server_requests_and_garbage_lines_are_ignored():
    exp = FakeExporter()
    obs = Observer(exp, "files")
    obs.from_client(call(1, "a"))
    obs.from_server(msg(id=1, method="sampling/createMessage", params={}))  # server -> client request, same id
    obs.from_server(b"not json\n")
    assert by_title(graph(exp.spans), "a")["status"] == "running"


def test_cancelled_and_unanswered_calls_end_as_errors():
    exp = FakeExporter()
    obs = Observer(exp, "files")
    obs.from_client(call(1, "cancel_me"))
    obs.from_client(msg(method="notifications/cancelled", params={"requestId": 1}))
    obs.from_client(call(2, "never_answered"))
    obs.close()

    nodes = graph(exp.spans)
    assert by_title(nodes, "cancel_me")["status"] == "error"
    assert by_title(nodes, "never_answered")["status"] == "error"


def test_privacy_flags_and_clipping():
    exp = FakeExporter()
    obs = Observer(exp, "files", capture_args=False, capture_results=False)
    obs.from_client(call(1, "read_file", path="secret.txt"))
    obs.from_server(msg(id=1, result={"content": [{"type": "text", "text": "secret"}]}))
    keys = {a["key"] for s in exp.spans for a in s["attributes"]}
    assert "gen_ai.tool.call.arguments" not in keys and "gen_ai.tool.call.result" not in keys

    exp = FakeExporter()
    obs = Observer(exp, "files", max_chars=10)
    obs.from_client(call(1, "read_file"))
    obs.from_server(msg(id=1, result={"content": [{"type": "text", "text": "x" * 50}]}))
    result = next(a["value"]["stringValue"] for a in exp.spans[-1]["attributes"] if a["key"] == "gen_ai.tool.call.result")
    assert result.startswith("x" * 10) and "40 more chars" in result


# ------------------------------------------------------------------ stdio round trip
FAKE_SERVER = textwrap.dedent("""
    import json, sys
    for line in sys.stdin:
        m = json.loads(line)
        if "id" not in m:
            continue
        if m["method"] == "initialize":
            r = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake"}}
        else:
            r = {"content": [{"type": "text", "text": "echo: " + m["params"]["arguments"]["text"]}]}
        print("server log line", file=sys.stderr)
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}) + "\\n")
        sys.stdout.flush()
""")


def collector():
    got = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, got


def test_stdio_round_trip_passes_messages_through_and_exports_spans(tmp_path):
    server = tmp_path / "fake_server.py"
    server.write_text(FAKE_SERVER, encoding="utf-8")
    srv, got = collector()
    requests = (msg(id=1, method="initialize", params={}) + msg(method="notifications/initialized")
                + call(2, "echo", text="hi"))

    proc = subprocess.run(
        [sys.executable, "-m", "glowtrace.cli", "mcp-proxy", "--name", "fake",
         "--endpoint", f"http://127.0.0.1:{srv.server_port}", "--", sys.executable, str(server)],
        input=requests, capture_output=True, timeout=20)
    srv.shutdown()

    assert proc.returncode == 0
    replies = [json.loads(line) for line in proc.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2]  # stdout is only the server's messages, unchanged
    assert replies[1]["result"]["content"][0]["text"] == "echo: hi"
    assert b"server log line" in proc.stderr

    spans = [s for doc in got for rs in doc["resourceSpans"] for ss in rs["scopeSpans"] for s in ss["spans"]]
    nodes = graph(spans)
    echo = by_title(nodes, "echo")
    assert echo["status"] == "done" and echo["result"] == "echo: hi"


def test_proxy_keeps_working_when_glowtrace_is_not_running(tmp_path):
    server = tmp_path / "fake_server.py"
    server.write_text(FAKE_SERVER, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "glowtrace.cli", "mcp-proxy", "--endpoint", "http://127.0.0.1:9",
         "--", sys.executable, str(server)],
        input=call(1, "echo", text="still works"), capture_output=True, timeout=20)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["result"]["content"][0]["text"] == "echo: still works"
    assert b"could not send traces" in proc.stderr
