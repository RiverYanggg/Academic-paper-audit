import argparse
import json
import sys
import time
from pathlib import Path

from auditcore import prng
from auditcore.context import Paper, Project
from auditcore.runner import run_checks


def scan(pdf, out, online=False, only=None, exclude=None, cache=None):
    p = Project(Paper(pdf=pdf.resolve()), scope="pdf", workdir=out.parent, offline=not online)
    if cache:
        p.config["cache_db"] = str(cache)
    prng.search.__kwdefaults__["workers"] = 2
    started = time.time()

    def _cli_ev(cid, payload):
        if online and payload.get("log") and payload.get("message"):
            print(f"[{cid}] {payload['message']}", file=sys.stderr, flush=True)

    checks = [c.to_dict() for c in run_checks(p, only, exclude, on_event=_cli_ev if online else None)]
    for c in checks:
        st = c["stats"]
        if (
            c["check"] == "citation.verify"
            and c["status"] == "ok"
            and any(st.get(k) for k in ("unverified_refs", "unparsed_refs", "id_unchecked_refs"))
        ):
            c["status"] = "partial"
    data = dict(pdf=p.paper.sha256, started=started, offline=p.offline, checks=checks)
    out.parent.mkdir(exist_ok=True, parents=True)
    out.with_suffix(".tmp").write_text(json.dumps(data, ensure_ascii=False, indent=1))
    out.with_suffix(".tmp").replace(out)
    return data


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("pdf", type=Path)
    a.add_argument("out", type=Path)
    a.add_argument("--online", action="store_true")
    a.add_argument("--only", nargs="+")
    a.add_argument("--exclude", nargs="+")
    a.add_argument("--cache", type=Path)
    scan(**vars(a.parse_args()))
