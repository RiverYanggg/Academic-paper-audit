import concurrent.futures as cf
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pymupdf

root = Path(__file__).resolve().parents[1]


def render(doc, pages, t):
    args = []
    for j in sorted(set(pages)):
        p = doc[j]
        f = Path(t) / f"{j + 1:03}.jpg"
        p.get_pixmap(matrix=pymupdf.Matrix(960 / p.rect.width, 960 / p.rect.width)).save(str(f), jpg_quality=82)
        args += ["-i", str(f)]
    return args


def execute(k, phase, text, images, t):
    out = root / ("results" if phase == "review" else "grading") / (k + ".json")
    log = root / "logs" / (k + "_" + phase + ".log")
    cmd = [
        "codex",
        *(["--search"] if phase == "review" else []),
        "exec",
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "-s",
        "read-only",
        "-c",
        'model_reasoning_effort="medium"',
        "--output-schema",
        str(root / "tools" / (phase + ".json")),
        "-o",
        str(Path(t) / "out.json"),
        *images,
        "-",
    ]
    ts = time.time()
    with log.open("w") as f:
        r = subprocess.run(cmd, cwd=t, input=text, text=True, stdout=f, stderr=f, timeout=1250)
    if r.returncode:
        raise RuntimeError(log.read_text()[-300:])
    data = json.loads((Path(t) / "out.json").read_text())
    data["elapsed_sec"] = round(time.time() - ts, 1)
    if phase == "review":
        sys.path.insert(0, str(root.parent / ".agents/skills/academic-paper-audit/scripts"))
        from decisions import classify

        data["issues"] = [classify(row) for row in data["issues"]]
        record = log.read_text()
        data["model"] = re.search(r"^model: (.+)", record, re.M)[1]
        commands = [x for x in record.splitlines() if x.startswith("/bin/") or x.startswith("exec ")]
        data["commands"] = len(commands)
        if (
            not any(
                "signals.json" in x
                for x in re.findall(r"^/bin/.*? in /private/[^\n]*\n (?:succeeded|exited \d+) in [^\n]+:", record, re.M | re.S)
            )
            and '"check": "citation.placeholder"' not in record
        ):
            raise RuntimeError("confirm read signals")
    out.with_suffix(".tmp").write_text(json.dumps(data, ensure_ascii=False, indent=2))
    out.with_suffix(".tmp").replace(out)
    return len(data.get("issues", []))


def one(k):
    try:
        if (root / "results" / (k + ".json")).exists():
            return "done"
        doc = pymupdf.open(root / "blind" / k / "paper.pdf")
        pages = [p.get_text() for p in doc]
        vis = [
            i
            for i, p in enumerate(doc)
            if re.search(r"(?im)^\s*(?:fig(?:ure)?\.?|table)\s*[A-Z]?\d+[.: ]", pages[i])
            or p.get_images()
            or len(p.get_drawings()) > 16
            or len(pages[i]) < 200
        ]
        with tempfile.TemporaryDirectory() as t:
            imgs = render(doc, vis, t)
            w = Path(t)
            shutil.copyfile(root / "blind" / k / "paper.pdf", w / "paper.pdf")
            shutil.copytree(root.parent / ".agents", w / ".agents", ignore=shutil.ignore_patterns("__pycache__"))
            d = json.loads((root / "local" / (k + ".json")).read_text())
            d["offline"] = False
            fresh = json.loads((root / "fullrefs" / (k + ".json")).read_text())
            assert fresh["pdf"] == d["pdf"]
            d["checks"] = fresh["checks"] + [c for c in d["checks"] if not c["check"].startswith("citation.")]
            (root / "refs" / (k + ".json")).write_text(
                json.dumps(next(c for c in fresh["checks"] if c["check"] == "citation.verify"), ensure_ascii=False)
            )
            (root / "signals" / (k + ".json")).write_text(json.dumps(d, ensure_ascii=False, indent=1))
            for c in d["checks"]:
                for f in c["findings"]:
                    f.pop("data", None)
                    f.pop("repro", None)
            (w / "signals.json").write_text(json.dumps(d, ensure_ascii=False, indent=1))
            text = (
                (root / "prompts/review.txt").read_text()
                + "\n页面图按以下 PDF 页码依次排列 "
                + str([j + 1 for j in vis])
                + "。已提供完整文本，可按需要自行选择工具。\n"
                + "".join(f"\n=== PDF p.{j + 1} ===\n{v}" for j, v in enumerate(pages))
            )
            return execute(k, "review", text, imgs, t)
    except Exception as e:
        return str(e)[-300:]


def batch(fn, keys, n):
    with cf.ProcessPoolExecutor(n) as pool:
        jobs = {pool.submit(fn, k): k for k in keys}
        for i, f in enumerate(cf.as_completed(jobs)):
            print(time.strftime("%H:%M:%S"), i + 1, jobs[f], f.result(), flush=True)


if __name__ == "__main__":
    keys = sys.argv[2:] or sorted(d.name for d in (root / "blind").glob("P*") if not (root / "results" / (d.name + ".json")).exists())
    batch(one, keys, int(sys.argv[1]))
