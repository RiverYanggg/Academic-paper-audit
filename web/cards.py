"""Stable keys for cards that are not report findings (AI recalculations, unverified references).

The API builds the cards and the worker computes their PDF positions; both must derive the same fingerprint."""

from __future__ import annotations

import hashlib
from typing import Any


def _vfp(key: str, prefix: str = "v") -> str:
    return prefix + hashlib.sha1(key.encode("utf-8")).hexdigest()[:15]


def _calc_page(c: dict[str, Any]) -> int | None:
    return int(c["page"]) if str(c.get("page") or "").isdigit() and int(c["page"]) > 0 else None


def _calc_key(c: dict[str, Any]) -> str:
    return f"calc|{str(c.get('target') or '').strip() or 'AI 复算项'}|{_calc_page(c)}"


def ref_key(kind: str, label: str, raw: str) -> str:
    return f"ref|{kind}|{label}|{raw[:120]}"


def positionable_cards(report: dict[str, Any], signals: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    """[(fingerprint, finding-like dict)] for every card shown next to the PDF besides the report's own findings."""
    out: list[tuple[str, dict[str, Any]]] = []
    for chk in report.get("checks") or []:
        st = chk.get("stats") or {}
        if chk.get("check") == "logic.agent":
            for c in st.get("calculations") or []:
                if not isinstance(c, dict) or str(c.get("status") or "").lower() not in ("mismatch", "uncertain"):
                    continue
                page, printed = _calc_page(c), str(c.get("printed") or "").strip()
                f = {
                    "check": "logic.agent",
                    "title": str(c.get("target") or ""),
                    "location": (f"p.{page} " if page else "") + str(c.get("target") or ""),
                    "evidence": f"原文「{printed}」" if printed and "「" not in printed else printed,
                    "data": {"source": "agent", "anchors": c.get("anchors") or None},
                }
                out += [(_vfp(_calc_key(c), "c"), f), (_vfp(_calc_key(c)), f)]
        elif chk.get("check") == "citation.verify":
            for kind, key in (("unverified", "unverified_refs"), ("id", "id_unchecked_refs")):
                for r in st.get(key) or []:
                    if isinstance(r, dict):
                        raw = str(r.get("raw") or "").strip()
                        label = str(r.get("label") or (f"[{r['idx']}]" if r.get("idx") is not None else "")).strip()
                        out.append(
                            (
                                _vfp(ref_key(kind, label, raw)),
                                {
                                    "check": "citation.verify",
                                    "title": "",
                                    "evidence": raw,
                                    "location": str(r.get("location") or f"参考文献 {label}"),
                                },
                            )
                        )
    for chk in (signals or {}).get("checks") or []:  # alerts the AI review left out are still listed
        out += [(f["fingerprint"], f) for f in chk.get("findings") or [] if f.get("fingerprint")]
    return out
