"""Paired comparison of review variants. Nothing under results/ or grading/ is read or changed.

    python tools/ab.py run  dev  A,B,A2,B2,H 1 8     # split, arms, repetitions, parallel jobs
    python tools/ab.py show dev                      # table of recall and alert quality
    python tools/ab.py score A2                      # metrics.json `current`: dev and test from this arm, the rest kept

Arms: A = exp/skills/A.md, B = exp/skills/B.md, H = A at high effort, X2 = a second, separate session that gets
the titles found by X and looks only for what is missing (scored together with X).
Tune on dev. Run test and clean once, after the choice is fixed.
"""

import collections
import threading

from audit import *

sys.path.insert(0, str(root.parent))
from harnesses.adapters import SECOND_PASS_PROMPT

EXP = root / "exp"
lock, stop = threading.Lock(), threading.Event()
SPLIT = {k: v[0] for k, v in mapping.items()}


def codex(prompt, schema, images, cwd, log, effort="medium", search=False):
    if stop.is_set():
        raise RuntimeError("stopped")
    out = Path(cwd) / "out.json"
    cmd = [
        "codex",
        *(["--search"] if search else []),
        "exec",
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "-s",
        "read-only",
        "-m",
        "gpt-6.3-astra",
        "-c",
        f'model_reasoning_effort="{effort}"',
        "--output-schema",
        str(root / "tools" / schema),
        "-o",
        str(out),
        *images,
        "-",
    ]
    t0 = time.time()
    with log.open("w") as f:
        r = subprocess.run(cmd, cwd=cwd, input=prompt, text=True, stdout=f, stderr=f, timeout=1800)
    if r.returncode:
        tail = log.read_text(errors="ignore")[-400:]
        if "usage limit" in tail.lower():
            stop.set()
        raise RuntimeError(tail)
    return json.loads(out.read_text()) | {"elapsed_sec": round(time.time() - t0, 1)}


def material(k):
    """Page texts and rendered pages, prepared once per paper (pymupdf is not thread safe)."""
    d = EXP / "cache" / k
    with lock:
        if not (d / "pages.json").exists():
            d.mkdir(parents=True, exist_ok=True)
            doc = pymupdf.open(root / "blind" / k / "paper.pdf")
            text = [p.get_text() for p in doc]
            vis = [
                i
                for i, p in enumerate(doc)
                if re.search(r"(?im)^\s*(?:fig(?:ure)?\.?|table)\s*[A-Z]?\d+[.: ]", text[i])
                or p.get_images()
                or len(p.get_drawings()) > 16
                or len(text[i]) < 200
            ]
            render(doc, vis, d)
            (d / "pages.json").write_text(json.dumps([text, vis]))
    text, vis = read(d / "pages.json")
    return text, vis, [x for j in vis for x in ("-i", str(d / f"{j + 1:03}.jpg"))]


def review(k, arm, rep):
    out = EXP / arm / str(rep) / f"{k}.json"
    if out.exists():
        return read(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    base = arm[0]
    text, vis, imgs = material(k)
    with tempfile.TemporaryDirectory() as t:
        w = Path(t)
        shutil.copyfile(root / "blind" / k / "paper.pdf", w / "paper.pdf")
        shutil.copytree(root.parent / ".agents", w / ".agents", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(EXP / "skills" / ("B.md" if base == "B" else "A.md"), w / ".agents/skills/academic-paper-audit/SKILL.md")
        d = read(root / "signals" / f"{k}.json")
        for f in (f for c in d["checks"] for f in c["findings"]):
            f.pop("data", None), f.pop("repro", None)
        (w / "signals.json").write_text(json.dumps(d, ensure_ascii=False, indent=1))
        prompt = (root / "prompts/review.txt").read_text()
        if arm.endswith("2"):
            first = review(k, base, rep)["issues"]
            prompt += (
                "\n"
                + SECOND_PASS_PROMPT
                + json.dumps([{f: x[f] for f in ("page", "location", "title")} for x in first], ensure_ascii=False)
            )
        prompt += "\n页面图按以下 PDF 页码依次排列 " + str([j + 1 for j in vis]) + "。已提供完整文本，可按需要自行选择工具。\n"
        prompt += "".join(f"\n=== PDF p.{j + 1} ===\n{v}" for j, v in enumerate(text))
        data = codex(prompt, "review.json", imgs, t, out.with_suffix(".log"), "high" if base == "H" else "medium", True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    return data


def grade(k, arm, rep, vote=1):
    out = EXP / arm / str(rep) / f"{k}.grade{vote}.json"
    items = [{q: x.get(q) for q in ("iid", "type", "desc", "where")} for x in papers[mapping[k][1]]["items"]]
    if out.exists() or not items:
        return
    issues = [
        {"index": j + 1} | {f: x.get(f) for f in ("location", "page", "title", "evidence", "action")}
        for j, x in enumerate(review(k, arm, rep)["issues"])
    ]
    rows = [dict(iid=x["iid"], index=0, why="") for x in items]
    if issues:
        payload = dict(items=items, issues=issues, pages=dict(enumerate(material(k)[0], 1)))
        with tempfile.TemporaryDirectory() as t:
            rows = codex(
                (root / "prompts/realign.txt").read_text() + "\n" + json.dumps(payload, ensure_ascii=False),
                "grade.json",
                [],
                t,
                out.with_suffix(".log"),
            )["items"]
        assert sorted(x["iid"] for x in rows) == sorted(x["iid"] for x in items) and all(0 <= x["index"] <= len(issues) for x in rows)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))


def verify(k, arm, rep):
    out = EXP / arm / str(rep) / f"{k}.verify.json"
    issues = [
        {"index": j + 1} | {f: x.get(f) for f in ("location", "page", "title", "evidence", "severity", "action", "benign")}
        for j, x in enumerate(review(k, arm, rep)["issues"])
    ]
    if out.exists():
        return
    rows = []
    if issues:
        text, vis, imgs = material(k)
        prompt = (
            (root / "prompts/verify.txt").read_text()
            + "\n图片按 PDF 页码排列 "
            + str([j + 1 for j in vis])
            + "\n"
            + json.dumps(dict(issues=issues, pages=dict(enumerate(text, 1))), ensure_ascii=False)
        )
        with tempfile.TemporaryDirectory() as t:
            rows = codex(prompt, "verify.json", imgs, t, out.with_suffix(".log"))["items"]
        assert sorted(x["index"] for x in rows) == [x["index"] for x in issues]
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))


def step(fn, *args):
    for n in (1, 2, 3):
        try:
            fn(*args)
            return True
        except Exception as e:
            print("retry" if n < 3 else "FAILED", fn.__name__, args, str(e)[-160:].replace("\n", " "), flush=True)
            if stop.is_set():
                return False
            time.sleep(10 * n)
    return False


def chain(job):
    k, arm, rep, votes = job
    ok = step(review, k, arm, rep) and all([step(grade, k, arm, rep, v) for v in range(1, votes + 1)] + [step(verify, k, arm, rep)])
    print(time.strftime("%H:%M:%S"), k, arm, rep, "ok" if ok else "FAILED", flush=True)


def run(split, arms, reps, jobs, votes):
    keys = sorted(k for k, s in SPLIT.items() if s in split.split(","))
    waves = [[a for a in arms if not a.endswith("2")], [a for a in arms if a.endswith("2")]]  # X2 needs X
    for wave in waves:
        work = [(k, a, r, votes) for r in range(1, reps + 1) for k in keys for a in wave]
        with cf.ThreadPoolExecutor(jobs) as pool:
            list(pool.map(chain, work))
    print("DONE", split, arms, "stopped" if stop.is_set() else "", flush=True)


def hits(k, arm, rep):
    ballots = [read(p) for p in sorted((EXP / arm / str(rep)).glob(f"{k}.grade?.json"))]
    found = {
        i
        for i in {x["iid"] for b in ballots for x in b}
        if 2 * sum(x["index"] > 0 for b in ballots for x in b if x["iid"] == i) > len(ballots)
    }
    return found | (hits(k, arm[0], rep) if arm.endswith("2") else set()) if ballots or arm.endswith("2") else set()


def show(split):
    import csv

    ok = {
        r["错误编号"] for r in csv.DictReader((root / "keys/labels/errors.csv").open(encoding="utf-8-sig")) if r["能否从PDF判断"] == "明确"
    }
    keys = sorted(k for k, s in SPLIT.items() if s in split.split(","))
    for arm in ("A", "B", "H", "A2", "B2", "H2"):
        for rep in (1, 2, 3):
            src = [arm[0], arm] if arm.endswith("2") else [arm]
            done = [k for k in keys if all((EXP / a / str(rep) / f"{k}.verify.json").exists() for a in src)]
            if not done:
                continue
            items = [x["iid"] for k in done for x in papers[mapping[k][1]]["items"] if x["iid"] in ok]
            found = set().union(*(hits(k, arm, rep) for k in done)) & set(items)
            rows = collections.Counter(x["verdict"] for a in src for k in done for x in read(EXP / a / str(rep) / f"{k}.verify.json"))
            n = sum(rows.values())
            bad = rows["wrong"] + rows["trivial"]
            sec = sum(review(k, a, rep)["elapsed_sec"] for a in src for k in done) / len(done)
            print(
                f"{arm:3} rep{rep} papers {len(done):3}  recall {len(found)}/{len(items)} {len(found) / max(1, len(items)):.1%}  "
                f"alerts/paper {n / len(done):.1f}  bad {bad}/{n - rows['cannot_tell']} {bad / max(1, n - rows['cannot_tell']):.1%}  "
                f"unknown {rows['cannot_tell']}  {sec:.0f}s/paper"
            )


def score(arm):
    """Calibrated score with dev and test replaced by the first repetition of `arm`; planted and fake_refs were not rerun."""
    import csv

    names = {"dev": "开发集", "test": "留出集", "planted": "植入错误", "fake_refs": "假引用专项"}
    rows = [r for r in csv.DictReader((root / "校准判分.csv").open(encoding="utf-8-sig")) if r["可从PDF判断"] == "明确"]
    for r in rows:
        r["hit"] = r["标注号"] in hits(r["盲号"], arm, 1) if r["组别"] in ("dev", "test") else r["结果"] != "未检出"
    tally = lambda key: {
        names.get(k, k): [sum(r["hit"] for r in rows if r[key] == k), sum(r[key] == k for r in rows)]
        for k in dict.fromkeys(r[key] for r in rows)
    }
    alerts = {}
    for s, zh in (("dev", "开发集"), ("test", "留出集"), ("clean", "对照组")):
        for a, label in ((arm[0], "只读一遍"), (arm, "加第二遍")):
            keys = [k for k in SPLIT if SPLIT[k] == s]
            got = [x["verdict"] for b in dict.fromkeys((a[0], a)) for k in keys for x in read(EXP / b / "1" / f"{k}.verify.json")]
            alerts.setdefault(zh, {})[label] = [len(keys), len(got), got.count("wrong") + got.count("trivial"), got.count("cannot_tell")]
    path = root / "metrics.json"
    data = read(path)
    data["current"] = dict(detected=sum(r["hit"] for r in rows), known=len(rows), groups=tally("组别"), types=tally("类别"), alerts=alerts)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(data["current"], ensure_ascii=False))
    print("remaining:", [(r["盲号"], r["标注号"], r["类别"]) for r in rows if not r["hit"]])


if __name__ == "__main__":
    if sys.argv[1] == "show":
        show(sys.argv[2])
    elif sys.argv[1] == "score":
        score(sys.argv[2])
    else:
        run(sys.argv[2], sys.argv[3].split(","), int(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6]) if len(sys.argv) > 6 else 1)
