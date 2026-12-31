"""Start the web app: `preflight` or `python -m web [--host 127.0.0.1] [--port 8800] [--data .local/web_data] [--auth]`."""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from .app import LOCAL_NAMES, serve
from .config import DEFAULT_DATA_DIR, auth_enabled_from_env, load_local_env


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="preflight", description="Preflight web app")
    p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8800, help="Bind port (default: 8800)")
    p.add_argument("--data", type=Path, default=DEFAULT_DATA_DIR, help="SQLite & job artifacts directory")
    p.add_argument("--workers", type=int, default=2, help="Max concurrent audit workers")
    auth_grp = p.add_mutually_exclusive_group()
    auth_grp.add_argument("--auth", action="store_true", help="Require user login and isolate jobs per user")
    auth_grp.add_argument("--no-auth", action="store_true", help="Disable login requirement (local use only)")
    p.add_argument(
        "--harnesses",
        default="",
        help="Comma-separated allowed harness IDs (e.g. codex,program_only); overrides PAPER_AUDIT_ENABLED_HARNESSES",
    )
    args = p.parse_args(argv)

    load_local_env()  # before anything below reads a setting
    non_loopback = args.host.strip().lower() not in LOCAL_NAMES
    if args.auth:
        auth_enabled = True
    elif args.no_auth:
        auth_enabled = False
        if non_loopback:
            print("WARNING: --no-auth enabled on non-loopback host; anyone who reaches this port can access all papers!", flush=True)
    else:
        auth_enabled = auth_enabled_from_env() or non_loopback

    enabled_harnesses: frozenset[str] | None = None
    if args.harnesses.strip():
        items = {x.strip().lower() for x in re.split(r"[\s,;]+", args.harnesses) if x.strip()}
        if items:
            items.add("program_only")
            enabled_harnesses = frozenset(items)
            os.environ["PAPER_AUDIT_ENABLED_HARNESSES"] = ",".join(sorted(enabled_harnesses))

    serve(
        data_dir=args.data,
        host=args.host,
        port=args.port,
        workers=args.workers,
        auth_enabled=auth_enabled,
        enabled_harnesses=enabled_harnesses,
    )


if __name__ == "__main__":
    main()
