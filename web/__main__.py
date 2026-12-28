"""CLI entrypoint: `python -m web [--host 127.0.0.1] [--port 8800] [--data .local/web_data]`."""
from __future__ import annotations

import argparse
from pathlib import Path

from .app import serve
from .config import DEFAULT_DATA_DIR


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m web", description="Academic Paper Audit Web Studio")
    p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8800, help="Bind port (default: 8800)")
    p.add_argument("--data", type=Path, default=DEFAULT_DATA_DIR, help="SQLite & job artifacts directory")
    p.add_argument("--workers", type=int, default=2, help="Max concurrent audit workers")
    args = p.parse_args(argv)
    serve(data_dir=args.data, host=args.host, port=args.port, workers=args.workers)


if __name__ == "__main__":
    main()
