"""Detection and false alarms of the reference check on a stratified sample of HALLMARK (https://github.com/rpatrik96/hallmark, MIT).

Asks the public databases only, no model and no web search. The sample is drawn by error type, so the total is not a score on the
whole benchmark. Data: `data/v1.0/dev_public.jsonl` in that repository.

    python benchmark/tools/hallmark.py dev_public.jsonl --per-type 8 --valid 60 --out hallmark.json
"""

import argparse
import collections
import json
import random
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".agents/skills/academic-paper-audit/scripts"))

from auditcore.checks import citations as C
from auditcore.models import Severity
from auditcore.refs import refs_from_bib


def sample(path: Path, per_type: int, valid: int, seed: int, used: set[str]) -> list[dict]:
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = [r for r in rows if r["bibtex_key"] not in used]
    groups = collections.defaultdict(list)
    for r in rows:
        groups[r.get("hallucination_type") or "VALID"].append(r)
    rng, out = random.Random(seed), []
    for k in sorted(groups):
        g = sorted(groups[k], key=lambda r: r["bibtex_key"])
        out += rng.sample(g, min(len(g), valid if k == "VALID" else per_type))
    return out


def to_bib(row: dict) -> str:
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in row["fields"].items() if v)
    return f"@{row['bibtex_type']}{{{row['bibtex_key']},\n{body}\n}}\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data", type=Path)
    ap.add_argument("--per-type", type=int, default=8)
    ap.add_argument("--valid", type=int, default=60)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--exclude", type=Path, nargs="*", default=[], help="earlier --out files; their entries are not drawn again")
    ap.add_argument("--cache", type=Path, default=Path("hallmark_cache.sqlite"))
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rows = sample(a.data, a.per_type, a.valid, a.seed, {x["key"] for f in a.exclude for x in json.loads(f.read_text(encoding="utf-8"))})
    refs = []
    for r in rows:  # one by one: the benchmark repeats keys
        refs += refs_from_bib({Path("x.bib"): to_bib(r)}, None)
    assert len(refs) == len(rows)
    for i, r in enumerate(refs):
        r.idx = i + 1
    prj = SimpleNamespace(config={"cache_db": str(a.cache)}, workdir=a.cache.parent, _refs=(refs, "bib"))
    t = time.time()
    out, down = C._verify_all(prj)
    res = []
    for row, o in zip(rows, out):
        fs = C.finding_from_verified(o)
        top = max((f.severity for f in fs), default=None)
        res.append(
            dict(
                key=row["bibtex_key"],
                type=row.get("hallucination_type") or "VALID",
                verdict=o["verdict"],
                level=top.name if top is not None else "",
                titles=[f.title for f in fs],
                fields=row["fields"],
                why=row["explanation"],
                sources=o["tried"],
            )
        )
    n = collections.Counter(r["type"] for r in res)
    lo, me = (
        collections.Counter(r["type"] for r in res if r["level"] and Severity[r["level"]] >= s) for s in (Severity.LOW, Severity.MEDIUM)
    )
    print(f"{'type':<26}{'entries':>8}{'any':>6}{'MEDIUM+':>9}")
    for k in sorted(n, key=lambda k: (k == "VALID", k)):
        print(f"{k:<26}{n[k]:>8}{lo[k]:>6}{me[k]:>9}")
    bad = sum(v for k, v in n.items() if k != "VALID")
    for name, c in (("any", lo), ("MEDIUM+", me)):
        tp, fp = sum(v for k, v in c.items() if k != "VALID"), c["VALID"]
        print(f"{name}: found {tp}/{bad} ({tp / max(1, bad):.1%}), false alarms {fp}/{n['VALID']} ({fp / max(1, n['VALID']):.1%})")
    print("verdicts:", dict(collections.Counter(o["verdict"] for o in out)), "no answer:", sorted(down), f"{time.time() - t:.0f} s")
    if a.out:
        a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
