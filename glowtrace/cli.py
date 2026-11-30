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

    if args.cmd == "serve":
        from .server import run
        try:
            run(args.host, args.port, args.token, args.all_spans)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
