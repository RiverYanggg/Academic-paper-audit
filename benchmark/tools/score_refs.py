"""Score completed PDF runs. No network, no verifier calls, no labels in scanner."""

import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

R = Path(__file__).resolve().parents[1]


def read(s):
    return json.loads((R / s).read_text())


def compact(s):
    return re.sub("[^a-z0-9]", "", unicodedata.normalize("NFKD", s.lower()))


def belongs(x, f):
    title, author = x["desc"].split(": ", 1)[1].rsplit(" (", 1)
    raw = f["data"].get("raw") or f["evidence"].splitlines()[0]
    return compact(title) in compact(raw) and compact(author) in compact(raw)


def specific(x, f):
    v = f["data"].get("verdict")
    return {
        "wrong_id": "编号指向另一篇论文" in f["evidence"],
        "nonexistent": v == "missing",
        "fake_authors": v in ("authors", "authors_partial"),
        "altered_title": v in ("missing", "altered"),
    }[x["kind"]]


def score(preview=False):
    reverse = {p: k for k, (g, p) in read("keys/map.json").items() if g == "fake_refs"}
    rows = []
    extras = []
    stats = []
    for paper in read("keys/splits/fake_refs.json"):
        pid = paper["id"]
        k = reverse[pid]
        if preview and not (R / "fullrefs" / f"{k}.json").exists():
            continue
        run = read(f"fullrefs/{k}.json")
        assert not run["offline"] and run["pdf"] == hashlib.sha256((R / "blind" / k / "paper.pdf").read_bytes()).hexdigest()
        c = next(c for c in run["checks"] if c["check"] == "citation.verify")
        st = c["stats"]
        high = {"MEDIUM", "HIGH", "BLOCKER"}
        flags = [f for chk in run["checks"] for f in chk["findings"]]
        used = set()
        hit = 0
        extra = set()
        low = set()
        for x in paper["items"]:
            matches = [f for f in flags if belongs(x, f)]
            valid = [f for f in matches if f["severity"] in high and specific(x, f)]
            assert len(valid) <= 1
            if valid:
                f = valid[0]
                assert f["fingerprint"] not in used
                used.add(f["fingerprint"])
                hit += 1
            else:
                f = matches[0] if matches else {}
            rows.append(
                [
                    k,
                    pid,
                    x["iid"],
                    x["kind"],
                    int(bool(valid)),
                    f.get("severity", ""),
                    f.get("location", ""),
                    f.get("title", ""),
                    f.get("fingerprint", ""),
                    f.get("evidence", ""),
                ]
            )
        for f in flags:
            if any(belongs(x, f) for x in paper["items"]):
                continue
            if f["severity"] in high:
                extra.add(f["location"])
            if f["severity"] == "LOW":
                low.add(f["location"])
            extras.append([k, pid, f["severity"], f["location"], f["title"], f["evidence"]])
        stats.append(
            [
                pid,
                k,
                st["references"],
                paper["refs"],
                c["status"],
                hit,
                len(extra),
                len(low),
                len(st["unverified_refs"]),
                len(st["id_unchecked_refs"]),
                len(st["unparsed_refs"]),
            ]
        )
    if not preview:
        assert len(stats) == 10 and len(rows) == 40
        for name, head, data in [
            ("专项逐项", "盲号 论文 标注 类型 检出 等级 位置 提醒 指纹 证据", rows),
            ("专项额外提醒", "盲号 论文 等级 位置 提醒 证据", extras),
            ("专项逐篇", "论文 盲号 解析 参考总数 状态 命中 额外中高等级条目 额外低等级条目 未核实 未核编号 未解析", stats),
        ]:
            with (R / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(head.split())
                w.writerows(data)
    return rows, stats, extras


if __name__ == "__main__":
    import sys

    rows, stats, extras = score("preview" in sys.argv)
    print(stats, Counter(x[5] for x in rows), Counter(x[2] for x in extras))
    print("Misses", [x[:8] for x in rows if not x[4]])
