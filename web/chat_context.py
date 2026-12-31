"""What the assistant in 问问 AI is told: the paper itself, the audit result, and how the reader handled it."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .report import LEVEL_ZH, level

PAPER_CHARS = 48_000  # the prompt is one command-line argument for some engines, so it has a hard ceiling
MAX_BYTES = 110_000
STATUS_ZH = {"resolved": "已处理", "dismissed": "用户标为误报"}


def _handled(f: dict[str, Any]) -> str:
    t = f.get("triage") or {}
    bits = [STATUS_ZH.get(t.get("status") or "", ""), f"备注：{t['note']}" if t.get("note") else ""]
    return "，".join(b for b in bits if b)


@lru_cache(maxsize=8)
def _texts(path: str, mtime_ns: int) -> tuple[str, ...]:
    import pymupdf

    with pymupdf.open(path) as doc:
        return tuple(p.get_text() for p in doc)


def page_texts(pdf: Path) -> list[str]:
    return list(_texts(str(pdf), pdf.stat().st_mtime_ns)) if pdf.is_file() else []


def pick_pages(pages: list[str], question: str, focus: list[int], limit: int = PAPER_CHARS) -> list[int]:
    """1-based pages to include: all if they fit, else the pages in focus, their neighbours, then the best matches."""
    if sum(map(len, pages)) <= limit:
        return list(range(1, len(pages) + 1))
    words = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]{3,}|\d+(?:\.\d+)?%?|[\u4e00-\u9fff]{2,4}", question)}
    named = [int(n) for n in re.findall(r"(?:第\s*|\bp\.?\s*)(\d{1,3})", question, re.I)]
    first = [p for p in dict.fromkeys(named + focus) if 1 <= p <= len(pages)]
    score = {i: sum(t.lower().count(w) for w in words) for i, t in enumerate(pages, 1)}
    near = [q for p in first for q in (p - 1, p + 1) if 1 <= q <= len(pages)]
    order = dict.fromkeys([*first, *near, 1, *sorted(score, key=lambda i: -score[i])])
    out: list[int] = []
    used = 0
    for p in order:
        if used + len(pages[p - 1]) <= limit:
            out.append(p)
            used += len(pages[p - 1])
    return sorted(out)


def build_prompt(
    ws: dict[str, Any],
    pages: list[str],
    question: str,
    *,
    finding: dict[str, Any] | None = None,
    page: int | None = None,
    history: list[dict[str, Any]] | None = None,
) -> str:
    job = ws["job"]
    findings, verify = ws.get("findings") or [], ws.get("verify_items") or []
    parts = [f"【论文】{job['title']}（共 {job['pages']} 页）"]
    if ws.get("summary"):
        parts.append(f"【核查摘要】{ws['summary'][:1200]}")
    lines = []
    for i, f in enumerate(findings[:40], 1):
        done = _handled(f)
        lines.append(f"{i}. [{LEVEL_ZH[level(f)]}] {f['title']}（p.{f.get('page') or '-'}）{'〔' + done[:300] + '〕' if done else ''}")
    if lines:
        parts.append("【核查发现的问题】\n" + "\n".join(lines))
    if verify:
        parts.append("【待核实】\n" + "\n".join(f"- {f['title']}" + (f"（{_handled(f)}）" if _handled(f) else "") for f in verify[:15]))
    gaps = [f"{c['name']}：{str(c.get('note') or '未完成')[:160]}" for c in ws.get("checks") or [] if c.get("status") != "ok"]
    if gaps or ws.get("limitations"):
        parts.append("【未覆盖】\n" + "\n".join([*gaps[:8], str(ws.get("limitations") or "")[:800]]).strip())
    if finding:
        done = _handled(finding)
        parts.append(
            f"【用户正在问的问题】[{LEVEL_ZH[level(finding)]}] {finding['title']}\n位置：{finding['location']}\n"
            f"证据：{finding['evidence'][:2500]}\n可能的合理解释：{finding['benign']}\n建议：{finding['action']}"
            + (f"\n用户的处理：{done}" if done else "")
        )
    if page:
        parts.append(f"（用户正在看第 {page} 页）")
    focus = [p for p in ((finding or {}).get("page"), page) if p]
    chosen = pick_pages(pages, question + " " + ((finding or {}).get("title") or ""), focus)
    if chosen:
        note = "" if len(chosen) == len(pages) else f"，因篇幅只给出其中 {len(chosen)} 页，答案不在其中时请直说"
        parts.append(f"【论文原文{note}】\n" + "\n".join(f"=== p.{p} ===\n{pages[p - 1].strip()}" for p in chosen))
    talk = "\n".join(
        f"{'用户' if m['role'] == 'user' else '助手'}：{m['text'][:800]}"
        for m in (history or [])[-8:]
        if m["state"] == "done" and m["text"]
    )
    if talk:
        parts.append(f"【本次对话】\n{talk}")
    tail = f"\n\n【用户提问】\n{question}"
    body = "\n\n".join(parts).encode("utf-8")[: MAX_BYTES - len(tail.encode("utf-8"))].decode("utf-8", "ignore")
    return body + tail
