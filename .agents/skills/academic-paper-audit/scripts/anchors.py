"""给 Agent 用的定位辅助。

python anchors.py lines paper.pdf paper_lines.txt     导出带行编号的全文（论文自带行号已剔除）
python anchors.py check paper.pdf review.json         核对 review.json 里的 anchors，逐条列出不合格的原因
"""

import json
import sys
from pathlib import Path

from auditcore.context import Paper
from auditcore.locate import Index, _signature
from auditcore.textmap import norm, raw


def check(ix, review):
    """返回 (锚点总数, 问题列表)。"""
    T, bad, total = ix.map, [], 0
    for i, x in enumerate(review.get("issues") or []):
        if not isinstance(x, dict):
            continue
        A = x.get("anchors") or []
        if not A:
            bad.append(
                {
                    "issue": i,
                    "title": str(x.get("title"))[:60],
                    "problem": "没有 anchors；若确实没有对应原文（例如缺少某项声明）可以保持为空",
                }
            )
        for j, a in enumerate(A):
            total += 1
            row = {"issue": i, "anchor": j, "title": str(x.get("title"))[:60]}
            ids, quote, focus = a.get("line_ids") or [], str(a.get("quote") or ""), str(a.get("focus") or "")
            gone = [k for k in ids if k not in T.by_id]
            h = ix.resolve(quote, T.by_id[ids[0]].page if ids and not gone else None, [k for k in ids if k in T.by_id]) if quote else None
            if gone:
                row["problem"] = f"行编号不存在：{gone}"
            elif not ids:
                row["problem"] = "缺少 line_ids"
            elif not h:
                row["problem"] = "这些行里找不到 quote，请从 paper_lines.txt 逐字复制"
                row["lines"] = {k: T.by_id[k].text for k in ids[:6]}
            elif not any(a < T.by_id[k].b and b > T.by_id[k].a for a, b in h.spans for k in ids):
                row["problem"] = "quote 在别处，与 line_ids 不符"
                row["found_at"] = sorted({T.lines[T.chars[a][1]].id for a, _ in h.spans})
            elif h.conf != "exact":
                got = T.text(h.spans)
                row["problem"] = (
                    "数字、正负号或比较符号与原文不一致"
                    if _signature(got) != _signature(quote)
                    else "quote 与原文不完全一致，或在这些行里出现多次，请多引几个字"
                )
                row["source"] = got[:300]
            elif focus and raw(focus) not in raw(quote) and norm(focus) not in norm(quote):
                row["problem"] = "focus 不是 quote 的一部分"
            else:
                continue
            bad.append(row)
    return total, bad


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("lines", "check"):
        sys.exit(__doc__)
    ix = Index(Paper(pdf=Path(sys.argv[2]).resolve()))
    if sys.argv[1] == "lines":
        Path(sys.argv[3]).write_text(ix.map.numbered(), encoding="utf-8")
        print(f"{len(ix.map.by_id)} lines, {len(ix.map.page_rect)} pages")
    else:
        total, bad = check(ix, json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")))
        print(json.dumps({"anchors": total, "problems": len(bad), "items": bad}, ensure_ascii=False, indent=1))
