"""Full PDF bibliography pass. Inputs are blind paper directories, never labels."""

import concurrent.futures as cf
import json
import os
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
skill = root.parent / ".agents/skills/academic-paper-audit"


def run(k):
    dest = root / "fullrefs" / (k + ".json")
    if dest.exists():
        return
    cmd = [
        sys.executable,
        str(skill / "scripts/scan.py"),
        str(root / "blind" / k / "paper.pdf"),
        str(dest),
        "--online",
        "--only",
        "citation",
        "--cache",
        str(Path(os.environ["PAPER_AUDIT_HOME"]) / "lookups.sqlite"),
    ]
    with (root / "logs" / (k + ".lookup")).open("w") as f:
        subprocess.run(cmd, stdout=f, stderr=f, check=True)
    c = next(c for c in json.loads(dest.read_text())["checks"] if c["check"] == "citation.verify")
    print(time.strftime("%T"), k, c["status"], c["stats"].get("verdicts"), c["note"], flush=True)


if __name__ == "__main__":
    (root / "fullrefs").mkdir(exist_ok=True)
    with cf.ThreadPoolExecutor(2) as pool:
        list(pool.map(run, sys.argv[1:] or sorted(p.name for p in (root / "blind").glob("P*"))))
