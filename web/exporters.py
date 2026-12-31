"""Plain-data exports: structured JSON and Markdown. The formatted report lives in report.py."""

from __future__ import annotations

import json
import time
from typing import Any

SEV_ORDER = {"BLOCKER": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
CERTAINTY_ZH = {"confirmed": "已确证", "probable": "较可能", "uncertain": "待确认"}
TRIAGE_ZH = {"open": "待处理", "resolved": "已解决", "dismissed": "误报"}
STATUS_ZH = {"ok": "已完成", "partial": "部分完成", "skipped": "已跳过", "error": "执行出错"}
CALC_STATUS_ZH = {"consistent": "符合", "mismatch": "不符合", "uncertain": "存疑"}


def _format_calc_text(c: Any) -> str:
    if isinstance(c, dict):
        st = CALC_STATUS_ZH.get(str(c.get("status") or ""), str(c.get("status") or "符合"))
        target = str(c.get("target") or "复算项")
        pg = f" (p.{c['page']})" if c.get("page") else ""
        parts = [f"[{st}] {target}{pg}"]
        diff_bits = []
        if c.get("printed"):
            diff_bits.append(f"原文={c['printed']}")
        if c.get("computed"):
            diff_bits.append(f"复算={c['computed']}")
        if c.get("diff"):
            diff_bits.append(f"偏差={c['diff']}")
        if diff_bits:
            parts.append("（" + " · ".join(diff_bits) + "）")
        if c.get("detail"):
            parts.append(f"：{c['detail']}")
        if c.get("action"):
            parts.append(f" 建议：{c['action']}")
        return "".join(parts)
    return str(c)


def export_json(workspace: dict[str, Any]) -> bytes:
    """Return downloadable JSON containing the canonical report plus studio triage/meta."""
    rep = workspace.get("report") or {}
    payload = {
        **rep,
        "studio_meta": {
            "job_id": workspace["job"]["id"],
            "harness": workspace["job"]["harness"],
            "model": workspace["job"]["model"],
            "mode": workspace["job"]["mode"],
            "online": workspace["job"]["online"],
            "exported_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
            "triage": workspace.get("triage") or {},
        },
    }
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def export_markdown(workspace: dict[str, Any]) -> str:
    """Render a structured Markdown audit report with evidence, recomputations, and coverage gaps."""
    job = workspace["job"]
    rep = workspace.get("report") or {}
    findings = sorted(
        workspace.get("findings") or [],
        key=lambda f: (SEV_ORDER.get(f["severity"], 9), f.get("page") or 9999),
    )
    checks = workspace.get("checks") or []
    calcs = workspace.get("calculations") or []
    counts = job.get("counts") or {}

    model_str = f" (`{job['model']}`)" if job.get("model") else ""
    lines: list[str] = [
        f"# 论文可信度核查报告：{job['title']}",
        "",
        f"- **文件**：`{job['filename']}`（{job.get('pages') or 0} 页，SHA-256 `{job.get('pdf_sha256', '')[:16]}`）",
        f"- **核查模式**：`{job['mode']}` · **Harness**：`{job['harness']}`{model_str} · **联网书目**：{'是' if job.get('online') else '否'}",
        f"- **状态结论**：`{job.get('readiness', '')}` · 报告摘要 `{(rep.get('sha') or '')[:16]}` · 生成时间 `{rep.get('created') or time.strftime('%Y-%m-%d %H:%M')}`",
        f"- **问题统计**：底线 {counts.get('BLOCKER', 0)} · 高风险 {counts.get('HIGH', 0)} · 中风险 {counts.get('MEDIUM', 0)} · 低风险 {counts.get('LOW', 0)} · 需修正 {counts.get('requires_correction', 0)} · 覆盖缺口 {counts.get('gaps', 0)}",
        "",
    ]

    if workspace.get("summary"):
        lines += ["## 总体摘要", "", workspace["summary"].strip(), ""]

    lines += ["## 问题与证据明细", ""]
    if not findings:
        lines += ["未发现问题条目。请注意结合下方「覆盖与缺口」确认未查范围。", ""]
    else:
        for idx, f in enumerate(findings, 1):
            tags = [f"[{f.get('severity_zh') or f['severity']}]"]
            if f.get("certainty"):
                tags.append(CERTAINTY_ZH.get(f["certainty"], f["certainty"]))
            if f.get("impact"):
                tags.append(f"影响:{f['impact']}")
            if f.get("requires_correction"):
                tags.append("须修正")
            tr = f.get("triage") or {}
            if tr.get("status") and tr["status"] != "open":
                tags.append(f"标注:{TRIAGE_ZH.get(tr['status'], tr['status'])}")

            lines.append(f"### {idx}. {' '.join(tags)} {f['title']}")
            lines.append(f"- **位置**：{f.get('location') or '—'} · **来源**：`{f.get('check')}`（`{f.get('fingerprint')}`）")
            if f.get("evidence"):
                ev = f["evidence"].strip().replace("\n", "\n> ")
                lines += ["", f"> {ev}", ""]
            if f.get("benign"):
                lines.append(f"- **合理解释**：{f['benign']}")
            if f.get("action"):
                lines.append(f"- **建议措施**：{f['action']}")
            if f.get("repro"):
                lines += ["", "```", f["repro"].strip(), "```"]
            if tr.get("note"):
                lines.append(f"- **作者备注**：{tr['note']}")
            lines.append("")

    if calcs:
        lines += ["## 数据复算记录", ""]
        for i, c in enumerate(calcs, 1):
            lines.append(f"{i}. {_format_calc_text(c)}")
        lines.append("")

    lines += ["## 覆盖范围与未查缺口", ""]
    if workspace.get("limitations"):
        lines += ["### 核查局限与缺失材料", "", workspace["limitations"].strip(), ""]
    if workspace.get("fallback"):
        lines += ["### 补查与降级说明", "", workspace["fallback"].strip(), ""]

    gap_checks = [c for c in checks if c.get("status") != "ok"]
    if gap_checks:
        lines += ["### 未完成或部分完成的检查项", ""]
        for c in gap_checks:
            st = STATUS_ZH.get(c["status"], c["status"])
            note_part = f"：{c['note']}" if c.get("note") else ""
            lines.append(f"- **{c['name']}** (`{c['check']}`) — **{st}**{note_part}")
        lines.append("")

    ok_checks = [c for c in checks if c.get("status") == "ok"]
    if ok_checks:
        lines += ["### 已正常执行的检查项", ""]
        for c in ok_checks:
            lines.append(f"- {c['name']} (`{c['check']}`) — 发现 {c.get('finding_count', 0)} 条")
        lines.append("")

    lines += [
        "---",
        "*说明：本报告仅基于提交的 PDF 内容生成，无法核验原始实验数据、代码仓库或未附补充材料；程序或 AI 判断均可能存在遗漏或误报，请结合原文复核。*",
        "",
    ]
    return "\n".join(lines)
