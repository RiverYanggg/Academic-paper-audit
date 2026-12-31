"""Re-judge missed items with an explicit matching rule: three independent votes, majority wins.

Every labelled item of an affected paper is sent, hits included, without saying which is which. The items that
were already hits act as a control: if the rule were stricter or erratic, they would drop out.

    python tools/realign.py 6        # needs a signed-in Codex CLI; finished votes are skipped
"""

from audit import *

VOTES = 3
out_dir = root / "realign"


def missed_papers():
    import csv

    rows = csv.DictReader((root / "逐项判分.csv").open(encoding="utf-8-sig"))
    return sorted({r["盲号"] for r in rows if r["最新检出"] != "1" and r["提醒序号或指纹"] == "0"})


def vote(job):
    k, n = job
    out = out_dir / f"{k}_{n}.json"
    data = read(root / "results" / (k + ".json"))
    issues = [
        {f: x.get(f) for f in ("location", "page", "title", "evidence", "action")} | {"index": j + 1} for j, x in enumerate(data["issues"])
    ]
    items = [{q: x.get(q) for q in ("iid", "type", "desc", "where")} for x in papers[mapping[k][1]]["items"]]
    doc = pymupdf.open(root / "blind" / k / "paper.pdf")
    payload = dict(items=items, issues=issues, pages={i + 1: p.get_text() for i, p in enumerate(doc)})
    prompt = (root / "prompts/realign.txt").read_text() + "\n" + json.dumps(payload, ensure_ascii=False)
    with tempfile.TemporaryDirectory() as t:
        res = Path(t) / "out.json"
        cmd = [
            "codex",
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-m",
            "gpt-6.3-astra",
            "-c",
            'model_reasoning_effort="medium"',
            "--output-schema",
            str(root / "tools/grade.json"),
            "-o",
            str(res),
            "-",
        ]
        r = subprocess.run(cmd, cwd=t, input=prompt, text=True, capture_output=True, timeout=1200)
        if r.returncode:
            return f"{k}_{n} failed: {r.stderr[-200:]}"
        rows = json.loads(res.read_text())["items"]
    if sorted(x["iid"] for x in rows) != sorted(x["iid"] for x in items) or not all(0 <= x["index"] <= len(issues) for x in rows):
        return f"{k}_{n} invalid"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    return f"{k}_{n} ok"


if __name__ == "__main__":
    out_dir.mkdir(exist_ok=True)
    jobs = [(k, n) for k in missed_papers() for n in range(1, VOTES + 1) if not (out_dir / f"{k}_{n}.json").exists()]
    print(len(jobs), "votes", flush=True)
    with cf.ThreadPoolExecutor(int(sys.argv[1])) as pool:
        for line in pool.map(vote, jobs):
            print(line, flush=True)
