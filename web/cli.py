"""The `preflight` command.

preflight                 start the web app (same as `serve`)
preflight serve --port 9000
preflight run --harness codex --pdf paper.pdf --out out/ --online
preflight probe           list the AI engines found on this machine
preflight dblp            download the latest DBLP index for fast reference lookup, or update it
preflight users --help    manage accounts for a shared server
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int | None:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "serve"
    if command in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if command in ("run", "probe"):
        from harnesses.__main__ import main as harness_main

        return harness_main(args)
    if command == "dblp":
        from .config import load_local_env

        load_local_env()  # PAPER_AUDIT_HOME may be set there
        from auditcore import dblp_local

        return dblp_local.main(args[1:])
    if command == "users":
        from .auth import _cli

        return _cli(args[1:])
    if command != "serve" and not command.startswith("-"):
        print(f"Unknown command: {command}\n\n{__doc__.strip()}", file=sys.stderr)
        return 2

    from .__main__ import main as serve_main

    return serve_main(args[1:] if command == "serve" else args)


if __name__ == "__main__":
    raise SystemExit(main())
