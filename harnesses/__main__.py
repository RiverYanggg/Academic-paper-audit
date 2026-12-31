"""CLI entrypoint for probing and running multi-harness paper audits.

Usage:
  python -m harnesses probe
  python -m harnesses run --harness deepseek --pdf path/to/paper.pdf --out out/run1 [--model deepseek-flash] [--online]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import websearch
from .adapters import HARNESS_IDS, probe_harnesses, run_harness_audit


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="preflight", description="Run an audit from the command line")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="Inspect available harnesses and configuration (secret-safe)")
    p_probe.add_argument("--repo-root", type=Path, default=_repo_root())
    p_probe.add_argument("--json", action="store_true", dest="as_json", help="Print JSON output")
    p_probe.add_argument("--web", action="store_true", help="Also try one real web search with each engine")

    p_run = sub.add_parser("run", help="Run a paper audit through a selected harness")
    p_run.add_argument("--harness", required=True, choices=HARNESS_IDS)
    p_run.add_argument("--pdf", required=True, type=Path)
    p_run.add_argument("--out", required=True, type=Path)
    p_run.add_argument("--signals", type=Path, default=None, help="Optional precomputed signals.json")
    p_run.add_argument("--model", type=str, default=None)
    p_run.add_argument("--online", action="store_true", help="Allow online bibliography lookup")
    p_run.add_argument("--timeout", type=int, default=900, help="Timeout in seconds")
    p_run.add_argument("--repo-root", type=Path, default=_repo_root())
    p_run.add_argument("--quiet", action="store_true", help="Do not stream progress logs to stderr")

    args = parser.parse_args(argv)

    if args.command == "probe":
        rows = probe_harnesses(args.repo_root)
        if args.as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            for r in rows:
                status = "READY" if r["available"] else "UNAVAILABLE"
                ver = r["version"] or "-"
                model = r["default_model"] or "-"
                print(f"{r['id']:13s} [{status:11s}] model={model:22s} ver={ver}  -- {r['note']}")
        if args.web:
            websearch.probe()
        return 0

    if args.command == "run":

        def _log(line: str) -> None:
            if not args.quiet:
                print(line, file=sys.stderr, flush=True)

        result = run_harness_audit(
            args.harness,
            args.pdf,
            args.out,
            repo_root=args.repo_root,
            signals_path=args.signals,
            model=args.model,
            online=args.online,
            timeout_sec=args.timeout,
            on_log=_log,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
