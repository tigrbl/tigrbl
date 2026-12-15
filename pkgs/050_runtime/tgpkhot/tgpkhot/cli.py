"""Serve a compiled program without importing the authoring framework."""

import argparse
from pathlib import Path

from .loader import load_program


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tgpkhot")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--program", required=True, type=Path)
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--quic", action="store_true")
    serve.add_argument("--certfile")
    serve.add_argument("--keyfile")
    serve.add_argument("--webtransport-path")
    serve.add_argument("--webtransport-origin", action="append")
    args = parser.parse_args(argv)
    if bool(args.certfile) != bool(args.keyfile):
        parser.error("--certfile and --keyfile must be supplied together")
    if args.quic and not args.certfile:
        parser.error("--quic requires --certfile and --keyfile")
    if (args.webtransport_path or args.webtransport_origin) and not args.quic:
        parser.error("WebTransport options require --quic")
    try:
        app = load_program(args.program)
        from tigrcorn import run
        from tigrcorn.config.load import config_from_mapping

        listener = {
            "host": args.host, "port": args.port,
            "ssl_certfile": args.certfile, "ssl_keyfile": args.keyfile,
        }
        listeners = [{"kind": "tcp", "http_versions": ["1.1"], **listener}]
        if args.quic:
            listeners.append({
                "kind": "udp", "http_versions": ["3"], "protocols": ["webtransport"],
                **listener,
            })
        webtransport = {}
        if args.webtransport_path:
            webtransport["path"] = args.webtransport_path
        if args.webtransport_origin:
            webtransport["origins"] = args.webtransport_origin
        config = config_from_mapping({
            "app": {"interface": "asgi3", "lifespan": "on"},
            "listeners": listeners,
            "logging": {"access_log": False},
            "webtransport": webtransport,
        })
    except (ValueError, ImportError, OSError) as exc:
        parser.error(str(exc))

    async def gateway(scope, receive, send):
        await app(scope, receive, send)

    run(gateway, config=config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
