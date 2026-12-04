<h1><img src="https://raw.githubusercontent.com/emankhadim/glowtrace/main/docs/logo.png" alt="glowtrace" width="360"></h1>

[![PyPI](https://img.shields.io/pypi/v/glowtrace)](https://pypi.org/project/glowtrace/)
[![Python](https://img.shields.io/pypi/pyversions/glowtrace)](https://pypi.org/project/glowtrace/)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow)](https://github.com/emankhadim/glowtrace/blob/main/LICENSE)

**See your multi-agent app as a live graph: which agent is running, who it handed work to, and the exact prompt behind every step.**

![glowtrace demo](https://raw.githubusercontent.com/emankhadim/glowtrace/main/docs/demo.gif)

**[Try the demo in your browser](https://emankhadim.github.io/glowtrace/)**: it plays a built-in sample run, no install needed.

When three or four agents start passing work to each other, logs stop being enough. You can't tell which agent is stuck, which tool call failed, or what prompt actually went to the model. glowtrace shows you that while the run is happening.

- **Two commands, no code changes** for apps that already export OpenTelemetry traces
- **Live graph:** agents, LLM calls and tool calls appear as they run; failures turn red
- **Click any node** for the system prompt, messages, response, tool args and results, tokens and timing
- **Readable by default:** framework internals like `RunnableSequence` and prompt templates are folded away
- **Works with MCP clients you didn't write:** put `glowtrace mcp-proxy` in front of an MCP server to see the tool calls Copilot, Claude Desktop or Cursor make
- **Explains failures:** `glowtrace explain` (or the *Explain this run* button) points at the step that broke, why, and what to try
- **Tokens and cost per step:** see input/output tokens on every call, and cost once you give it your prices
- **Works across frameworks** that use OpenInference, OpenTelemetry GenAI or OpenLLMetry spans (tested end to end with LangGraph so far)

It's a debugging view for runs in progress. For stored history, evals and long-term cost reports, use it next to Phoenix or Langfuse rather than instead of them.

## Install and run

```bash
pip install glowtrace
glowtrace serve
```

The UI is at http://localhost:4318. Port 4318 is the default OTLP/HTTP port, so an app that already exports traces with default settings needs no changes. Otherwise:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_BSP_SCHEDULE_DELAY=200   # optional, the default batch delay is 5 s
```

OTLP exporters only send a span when it ends, so by default a node appears once its step has finished. To see steps while they are still running, add this to your app (needs `pip install "glowtrace[live]"`):

```python
import glowtrace
glowtrace.instrument()
```

## Watch an MCP client's tool calls

Copilot, Claude Desktop and Cursor don't export traces, but they all start MCP servers from a config file. `glowtrace mcp-proxy` goes in front of the server command there: it starts the real server, passes every message through unchanged, and sends one span per tool call to `glowtrace serve`.

Before:

```json
"files": {
  "command": "npx",
  "args": ["-y", "@modelcontextprotocol/server-filesystem", "/path/to/demo"]
}
```

After:

```json
"files": {
  "command": "glowtrace",
  "args": ["mcp-proxy", "--name", "files", "--",
           "npx", "-y", "@modelcontextprotocol/server-filesystem", "/path/to/demo"]
}
```

Run `glowtrace serve` and use the client as usual. Each tool call shows up with its arguments, result and duration; tool errors turn red. If glowtrace isn't running, the proxy still forwards everything and only drops the spans.

Tool arguments and results can contain your data. `--no-args` and `--no-results` leave them out, and `--max-chars` (default 4000) cuts long values. `--endpoint` sends the spans to any other OTLP/HTTP backend instead.

I have tested this with the official MCP Python SDK client and server over stdio. MCP servers that use HTTP transports aren't supported yet.

## Why did it fail? Where did the tokens go?

```bash
python examples/failing_run.py                                  # a scripted run that goes wrong, no API key
glowtrace explain failing_trace.jsonl
```

```
Revenue analyst — error  (4.3s · 13,462 tokens · $0.0365)

Failed at sql_analyst › run_sql: it asked for something that doesn't exist (3×).

✗ tool 'run_sql' asked for something that doesn't exist (3×): RuntimeError: SQL compilation error: Object 'SALES_2026' does not exist or not authorized.
  it was called with: {"sql": "SELECT product, SUM(amount) FROM sales_2026 WHERE quarter = 3 GROUP BY product"}
  fix:   The agent referenced a table, file, tool or id that isn't there — often a guessed name. …

! tool 'web_search' returned nothing ([])
  fix:   The run kept going without this data and 'writer' still wrote an answer — check it doesn't invent values.

! 'run_sql' was called 3× with the same arguments
· most expensive step: 'writer' used 10,210 tokens, $0.0286 (78% of the run)
```

The checks are plain rules, no model involved: the deepest failing step is the cause (parents that failed because of it are marked as such), identical failures are grouped, and it flags empty tool results that later steps answered anyway, repeated identical tool calls, steps that never finished, and the slowest and most expensive step. The exit code is 1 for a failed run, so it also works in CI.

Add `--llm` for a short plain-language explanation from any OpenAI-compatible model (`GLOWTRACE_LLM_URL`, `GLOWTRACE_LLM_MODEL`, `GLOWTRACE_LLM_KEY`; a local model through Ollama works). Under `glowtrace serve`, pin a run or a failed node and press **Explain this run**.

**Cost.** glowtrace doesn't ship a price list, since prices change and differ per contract. Put yours in a JSON file (USD per 1M tokens, see `examples/prices.json`) and pass `--prices` to `serve`, `explain` or `cost`:

```bash
glowtrace cost failing_trace.jsonl --prices examples/prices.json   # tokens and cost per step, most expensive first
```

The native tracer takes `a.tokens_in` / `a.tokens_out`; OpenTelemetry spans are read from `gen_ai.usage.*` / `llm.token_count.*`, and a cost already on the span (`gen_ai.usage.cost`) is kept.

## What it reads

glowtrace maps spans that follow any of these conventions:

- [OpenInference](https://github.com/Arize-ai/openinference), used by the instrumentors for LangChain/LangGraph, LlamaIndex, CrewAI, the OpenAI Agents SDK and others
- [OpenTelemetry GenAI semantic conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/) (`gen_ai.*`)
- [OpenLLMetry](https://github.com/traceloop/openllmetry) (`traceloop.*`)

So far I have tested it end to end with LangGraph and with the unmodified [langgraph-supervisor](https://github.com/langchain-ai/langgraph-supervisor-py) quickstart. The other conventions are covered by unit tests, not by real runs. If a framework shows up wrong, an issue with the trace attached helps most.

Spans that carry no agent, LLM or tool meaning (HTTP calls, prompt templates, `RunnableSequence` and similar) are folded into their parent so the graph stays readable. `glowtrace serve --all-spans` turns this off.

### LangGraph setup

```python
from openinference.instrumentation.langchain import LangChainInstrumentor
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
import glowtrace

provider = TracerProvider()
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)
glowtrace.instrument()   # optional
LangChainInstrumentor().instrument(tracer_provider=provider)
```

### Without OpenTelemetry

There is a small tracer for plain Python code:

```python
from glowtrace import Tracer

tr = Tracer()
tr.session("orch", "Orchestrator", input=question)
with tr.agent("a1", "researcher", parent="orch", system=SYSTEM, input=task) as a:
    with tr.tool("t1", "sql_query", parent="a1", args=sql) as t:
        t.result = run(sql)
    a.output, a.tokens = answer, usage
```

It sends JSON events over the `/ws` WebSocket, so any language can do the same:

| event | fields |
|---|---|
| `node` | `id, kind (session/step/agent/llm/tool), parent, title, status, model, system, input, args` |
| `update` | `id, status (waiting/running/done/error), note, output, result, tokens` |
| `message` | `from, to, content, label, tokens` |
| `remove` | `id` (its children move up to its parent) |

## Examples

The examples in `examples/` work with any OpenAI-compatible endpoint, including a local model through Ollama. Set `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` to point them somewhere else.

```bash
pip install "glowtrace[live]" openai langgraph langchain-openai langgraph-supervisor \
    openinference-instrumentation-langchain opentelemetry-exporter-otlp-proto-http
python examples/test_supervisor.py   # langgraph-supervisor quickstart
python examples/langgraph_team.py    # small LangGraph team
python examples/real_agents.py       # plain Python agents with the native tracer
python examples/fake_run.py          # scripted events, no LLM
python examples/failing_run.py       # a run that fails, for `glowtrace explain` / `glowtrace cost`
```

### Node.js (no model or npm dependencies)

With Node.js 22 or newer, start `glowtrace serve` and open `http://localhost:4318`. In another terminal, run `node examples/websocket_run.mjs` from the repository root. The synthetic session, agent and tool call appear in the live graph; no API key is needed for the default local server. The example uses the built-in WebSocket client and respects `GLOWTRACE_URL` if you run the hub at a different address.

## Limitations

- History is kept in memory only (the last 20,000 events) and is gone when the server stops. glowtrace is not a replacement for Phoenix or Langfuse if you need stored traces, evals or cost tracking.
- One process, no auth beyond an optional write token (`--token`). Without the token anyone who can reach the port can send data.
- Large runs with hundreds of nodes get crowded on screen.
- The *Explain this run* button needs `glowtrace serve`; for a recorded file use `glowtrace explain`.
- Token totals add up every node, so a framework that reports usage on both an agent span and its LLM spans is counted twice.
- `mcp-proxy` handles stdio MCP servers only, and records `tools/call` requests (not resources or prompts).

## How it works

```
your app --OTLP/HTTP--> glowtrace serve --WebSocket--> browser
```

The server accepts protobuf or JSON OTLP, turns spans into graph events, and keeps a history so a tab opened mid-run can catch up. Exporters often send child spans before their parents, so an unknown parent gets a placeholder node that is filled in when its span arrives.

The UI is TypeScript without a framework. It builds into one HTML file that ships inside the Python package, so `pip install` does not need Node.

## Development

```bash
pip install -e ".[live]" pytest && pytest
cd web && npm install && npm test && npm run build
```

`glowtrace/` holds the server, the span mapper and the tracer. `web/src/` holds the UI. The built `glowtrace/static/index.html` is committed and CI checks that it matches the source.

## Contributing

Traces from frameworks that render oddly, bug reports and PRs are welcome. See [CONTRIBUTING.md](https://github.com/emankhadim/glowtrace/blob/main/CONTRIBUTING.md) and the [good first issues](https://github.com/emankhadim/glowtrace/labels/good%20first%20issue).

MIT License
