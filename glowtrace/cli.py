import argparse
import os
import sys


def main():
    ap = argparse.ArgumentParser(prog="glowtrace", description="Live visualizer for multi-agent systems")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="serve the UI, the event stream and an OTLP/HTTP trace receiver")
    s.add_argument("--host", default=os.environ.get("GLOWTRACE_HOST", "localhost"))
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", 4318)),
                   help="default 4318 = OpenTelemetry's standard OTLP/HTTP port")
    s.add_argument("--token", default=os.environ.get("GLOWTRACE_TOKEN"),
                   help="only clients with this token may send data (use when hosting publicly)")
    s.add_argument("--all-spans", action="store_true",
                   help="also show non-AI spans (HTTP, DB…); hidden by default")
    s.add_argument("--prices", default=None,
                   help="JSON file with your model prices in USD per 1M tokens, to show cost per step "
                        '(e.g. {"gpt-4o-mini": {"input": 0.15, "output": 0.6}}); or $GLOWTRACE_PRICES')
    e = sub.add_parser("explain", help="explain why a recorded run failed (rules first, optional LLM summary)")
    e.add_argument("trace", help=".jsonl trace file (Tracer(trace_file=…) or 'Copy trace' in the UI)")
    e.add_argument("--session", help="which run to explain (default: the last one in the file)")
    e.add_argument("--llm", action="store_true",
                   help="also ask an OpenAI-compatible model for a plain-language summary "
                        "($GLOWTRACE_LLM_URL, $GLOWTRACE_LLM_MODEL, $GLOWTRACE_LLM_KEY or $OPENAI_API_KEY)")
    e.add_argument("--prices", default=None, help="price file, to include cost (see `serve --prices`)")
    e.add_argument("--json", action="store_true", help="print the report as JSON")
    c = sub.add_parser("cost", help="tokens and cost per step of a recorded run")
    c.add_argument("trace", help=".jsonl trace file")
    c.add_argument("--session", help="which run (default: the last one in the file)")
    c.add_argument("--prices", default=None, help="price file (see `serve --prices`)")
    p = sub.add_parser("mcp-proxy", help="run an MCP server behind a proxy that traces its tool calls",
                       description="Put this in front of an MCP server in your client's config "
                                   "(Copilot, Claude Desktop, Cursor …) to see every tool call in glowtrace. "
                                   "Example: glowtrace mcp-proxy --name files -- npx -y "
                                   "@modelcontextprotocol/server-filesystem ./demo")
    p.add_argument("--name", help="label for this server in glowtrace (default: the command name)")
    p.add_argument("--endpoint", default=None,
                   help="OTLP/HTTP endpoint (default: $GLOWTRACE_OTLP or http://localhost:4318)")
    p.add_argument("--token", default=None, help="token for a `glowtrace serve --token` server (or $GLOWTRACE_TOKEN)")
    p.add_argument("--no-args", action="store_true", help="don't record tool arguments")
    p.add_argument("--no-results", action="store_true", help="don't record tool results")
    p.add_argument("--max-chars", type=int, default=4000, help="cut arguments and results longer than this")
    p.add_argument("server", nargs=argparse.REMAINDER, help="-- followed by the MCP server command")
    args = ap.parse_args()

    if args.cmd == "mcp-proxy":
        from .mcp_proxy import run as run_proxy
        server = args.server[1:] if args.server[:1] == ["--"] else args.server
        code = run_proxy(server, args.name, args.endpoint, args.token,
                         capture_args=not args.no_args, capture_results=not args.no_results,
                         max_chars=args.max_chars)
        sys.stdout.flush()
        sys.stderr.flush()
        # The stdin reader thread may still be blocked on a client that hasn't closed the pipe;
        # a normal interpreter shutdown would then abort ("could not acquire lock for stdin").
        os._exit(code)

    if args.cmd in ("explain", "cost"):
        from .cost import CostTagger, load_prices
        from .explain import read_events
        tag = CostTagger(load_prices(args.prices))
        events = [tag(ev) for ev in read_events(args.trace)]
        if args.cmd == "cost":
            from .report import cost_table
            print(cost_table(events, args.session), end="")
            return
        from .explain import analyse, llm_explain, render
        report = analyse(events, args.session)
        if args.llm:
            try:
                report.llm = llm_explain(events, report)
            except Exception as ex:
                report.llm = f"(LLM explanation unavailable: {ex})"
        if args.json:
            import json
            print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(render(report), end="")
        sys.exit(1 if report.status == "error" else 0)

    if args.cmd == "serve":
        from .cost import load_prices
        from .server import run
        try:
            run(args.host, args.port, args.token, args.all_spans, load_prices(args.prices))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
