"""Reconcile aggregate counts without PDFs, labels, network access or model calls."""
import json
from pathlib import Path


def totals(rows):
    return [sum(column) for column in zip(*rows, strict=True)]


def main():
    path = Path(__file__).resolve().parents[2] / "docs" / "metrics.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    groups = data["groups"]
    papers, known, old, bare, current = totals(groups.values())
    if totals(data["types"].values()) != [known, old, bare, current]:
        raise ValueError("问题类型与分组计数不一致")
    if totals(data["sources"].values()) != [known, current] or sum(
        data["papers_by_source"].values()
    ) != papers:
        raise ValueError("结果来源与分组计数不一致")
    reviews = data["reviews"]
    other = totals(row for key, row in reviews.items() if key != "假引用专项")
    if other[2:] != data["non_special"]["Skill"]:
        raise ValueError("通读复核汇总不一致")
    print("分组\t篇数\t已知\tPreflight\t裸 Codex\t最新\t检出率")
    for name, row in [*groups.items(), ("合计", [papers, known, old, bare, current])]:
        rate = f"{row[-1] / row[1]:.2%}" if row[1] else "—"
        print(name, *row, rate, sep="\t")
    print(f"全部通读检出 {totals(reviews.values())[2]}/{known}")
    print(f"排除假引用专项，误读或无须处理 {other[3]}/{other[4]}，无法判定 {other[5]}")


if __name__ == "__main__":
    main()
