"""Calibrated score on top of 逐项判分.csv. No model calls, no network.

Rules 1 and 3 apply to every item; rule 2 only to missed ones (earlier hits were sampled as controls).
1. An item counts as detected at any severity level.
2. Missed items are re-judged under realign.txt by three votes (realign.py); two of three decide.
3. Items the annotators marked 部分 under 能否从PDF判断 leave the benchmark, detected or not.
P039's bibliography lookup had failed because a data source was down; its rerun replaces that lookup.

Writes 校准判分.csv (local) and the `calibrated` entry of metrics.json.
"""

import csv
import json
from collections import Counter
from pathlib import Path

root = Path(__file__).resolve().parents[1]
RERUN = {"R014-1": ("P039", "realign/P039_refs.json", "[54]")}
NAMES = {"dev": "开发集", "test": "留出集", "planted": "植入错误", "fake_refs": "假引用专项"}


def table(path):
    with (root / path).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def rerun_hit(iid):
    if iid not in RERUN:
        return False
    _, path, ref = RERUN[iid]
    checks = json.loads((root / path).read_text())["checks"]
    return any(f["severity"] in ("MEDIUM", "HIGH", "BLOCKER") and ref in f["location"] for c in checks for f in c["findings"])


def main():
    labels = {x["错误编号"]: x for x in table("keys/labels/errors.csv")}
    baseline = {x["标注号"]: x for x in table("通读逐项.csv")}
    rows = []
    for r in table("逐项判分.csv"):
        iid, k = r["标注号"], r["盲号"]
        if r["最新检出"] == "1":
            how = "原判检出"
        elif r["提醒序号或指纹"] not in ("0", ""):
            how = "低等级提醒"
        elif rerun_hit(iid):
            how = "补跑书目"
        else:
            votes = [
                next(x for x in json.loads((root / f"realign/{k}_{n}.json").read_text()) if x["iid"] == iid)["index"] > 0 for n in (1, 2, 3)
            ]
            how = "复判检出" if sum(votes) >= 2 else "未检出"
        rows.append(
            {
                "盲号": k,
                "组别": r["组别"],
                "标注号": iid,
                "类别": r["类别"],
                "可从PDF判断": labels[iid]["能否从PDF判断"],
                "结果": how,
                "标注": r["标注"],
            }
        )
    assert len(rows) == 279 and len(baseline) == 279
    with (root / "校准判分.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows(rows)

    kept = [r for r in rows if r["可从PDF判断"] == "明确"]
    hit = lambda rs: sum(r["结果"] != "未检出" for r in rs)
    old = lambda rs: sum(r["结果"] == "原判检出" for r in rs)
    out = {
        "known": len(kept),
        "detected": hit(kept),
        "removed": {
            "detected": old([r for r in rows if r not in kept]),
            "missed": len(rows) - len(kept) - old([r for r in rows if r not in kept]),
        },
        "without_removal": [hit(rows), len(rows)],
        "steps": dict(Counter(r["结果"] for r in kept)),
        "groups": {zh: [hit(g), len(g)] for s, zh in NAMES.items() if (g := [r for r in kept if r["组别"] == s])},
        "types": {t: [hit(g), len(g)] for t in dict.fromkeys(r["类别"] for r in kept) if (g := [r for r in kept if r["类别"] == t])},
    }
    path = root / "metrics.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["calibrated"] = out
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{out['detected']}/{out['known']} = {out['detected'] / out['known']:.2%}")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print("remaining:", [(r["盲号"], r["标注号"], r["类别"]) for r in kept if r["结果"] == "未检出"])


if __name__ == "__main__":
    main()
