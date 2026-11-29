import argparse
import os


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
    args = ap.parse_args()

    if args.cmd == "serve":
        from .server import run
        try:
            run(args.host, args.port, args.token, args.all_spans)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
