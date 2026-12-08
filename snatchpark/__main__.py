"""Command line: `snatchpark serve`, `snatchpark version`, `snatchpark memory`."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__
from .config import load_config


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="snatchpark", description="SnatchPark AI Agent (MiniMax)")
    parser.add_argument("--config", help="path to config file (default /etc/snatchpark/snatchpark.env)")
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="start the web chat and API server")
    p_serve.add_argument("--host")
    p_serve.add_argument("--port", type=int)
    sub.add_parser("version", help="print the version")
    sub.add_parser("memory", help="list the shared long-term memory")
    sub.add_parser("config", help="print the active config (secrets hidden)")

    args = parser.parse_args(argv)
    if args.command == "version":
        print(__version__)
        return 0

    cfg = load_config(args.config)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.command == "serve":
        from .server import serve

        if args.host:
            cfg.host = args.host
        if args.port:
            cfg.port = args.port
        serve(cfg)
        return 0

    if args.command == "memory":
        from .memory import MemoryStore

        store = MemoryStore(cfg.db_path)
        for mem in store.list_memories():
            print(f"[#{mem['id']}] ({mem['source_channel'] or '-'}) {mem['content']}")
        return 0

    if args.command == "config":
        for key, value in vars(cfg).items():
            if key in ("minimax_api_key", "agent_api_key"):
                value = "(set)" if value else "(empty)"
            elif key == "system_prompt":
                value = value[:60] + "..."
            print(f"{key} = {value}")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
