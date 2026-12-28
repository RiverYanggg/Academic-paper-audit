"""Report exporters: structured JSON, enhanced Markdown, and standalone offline HTML."""
from __future__ import annotations

import html
import json
import time
from typing import Any

SEV_ORDER = {"BLOCKER": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
CERTAINTY_ZH = {"confirmed": "已确证", "probable": "较可能", "uncertain": "待确认"}
TRIAGE_ZH = {"open": "待处理", "resolved": "已处理", "dismissed": "已忽略"}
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
                lines.append(f"- **核查备注**：{tr['note']}")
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


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def export_html(workspace: dict[str, Any]) -> str:
    """Render a standalone, offline-ready, print-friendly HTML report (zero external deps)."""
    job = workspace["job"]
    rep = workspace.get("report") or {}
    findings = sorted(
        workspace.get("findings") or [],
        key=lambda f: (SEV_ORDER.get(f["severity"], 9), f.get("page") or 9999),
    )
    checks = workspace.get("checks") or []
    calcs = workspace.get("calculations") or []
    counts = job.get("counts") or {}

    finding_cards = []
    for idx, f in enumerate(findings, 1):
        sev = _esc(f.get("severity", "LOW"))
        sev_zh = _esc(f.get("severity_zh") or sev)
        badges = [f'<span class="badge sev-{sev}">{sev_zh}</span>']
        if f.get("certainty"):
            badges.append(f'<span class="badge cert-{_esc(f["certainty"])}">{_esc(CERTAINTY_ZH.get(f["certainty"], f["certainty"]))}</span>')
        if f.get("impact"):
            badges.append(f'<span class="badge">影响 {_esc(f["impact"])}</span>')
        if f.get("requires_correction"):
            badges.append('<span class="badge req">须修正</span>')
        tr = f.get("triage") or {}
        if tr.get("status") and tr["status"] != "open":
            badges.append(f'<span class="badge">{_esc(TRIAGE_ZH.get(tr["status"], tr["status"]))}</span>')

        ev_html = f'<pre class="ev">{_esc(f.get("evidence", ""))}</pre>' if f.get("evidence") else ""
        benign_html = f'<p class="kv"><b>合理解释：</b>{_esc(f["benign"])}</p>' if f.get("benign") else ""
        action_html = f'<p class="kv"><b>建议措施：</b>{_esc(f["action"])}</p>' if f.get("action") else ""
        note_html = f'<p class="kv note"><b>核查备注：</b>{_esc(tr["note"])}</p>' if tr.get("note") else ""

        finding_cards.append(
            f"""<article class="card">
  <div class="card-h">
    <div class="badges">{"".join(badges)}</div>
    <h3>{idx}. {_esc(f.get("title"))}</h3>
    <div class="meta">{_esc(f.get("location") or "—")} · <code>{_esc(f.get("check"))}</code> · <code>{_esc(f.get("fingerprint"))}</code></div>
  </div>
  {ev_html}
  {benign_html}
  {action_html}
  {note_html}
</article>"""
        )

    calc_html = ""
    if calcs:
        items = "".join(f"<li>{_esc(_format_calc_text(c))}</li>" for c in calcs)
        calc_html = f'<section><h2>数据复算记录 ({len(calcs)})</h2><ol class="calcs">{items}</ol></section>'

    check_rows = []
    status_order = {"error": 0, "partial": 1, "skipped": 2, "ok": 3}
    for c in sorted(checks, key=lambda x: status_order.get(x.get("status", "ok"), 9)):
        st = c.get("status", "ok")
        check_rows.append(
            f'<tr><td><b>{_esc(c.get("name"))}</b><br><code class="sub">{_esc(c.get("check"))}</code></td>'
            f'<td><span class="badge st-{_esc(st)}">{_esc(STATUS_ZH.get(st, st))}</span></td>'
            f'<td class="num">{int(c.get("finding_count", 0))}</td>'
            f'<td>{_esc(c.get("note") or "—")}</td></tr>'
        )

    summary_html = f'<section class="callout"><h2>总体摘要</h2><p>{_esc(workspace["summary"])}</p></section>' if workspace.get("summary") else ""
    lim_html = f'<div class="callout warn"><h3>核查局限与缺失材料</h3><p>{_esc(workspace["limitations"])}</p></div>' if workspace.get("limitations") else ""
    fb_html = f'<div class="callout"><h3>补查与降级说明</h3><p>{_esc(workspace["fallback"])}</p></div>' if workspace.get("fallback") else ""

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>论文可信度核查报告 · {_esc(job.get("title"))}</title>
<style>
  :root {{ --ink:#17211c; --sub:#55625b; --line:#dfe4e0; --bg:#f6f7f5; --card:#fff; --accent:#0b6b4f;
          --b:#b3261e; --b-s:#fbeae8; --h:#a65300; --h-s:#fcefdd; --m:#75650a; --m-s:#f6f1d5; --l:#4f5d66; --l-s:#eef1f3; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink); font:14.5px/1.65 "PingFang SC","Noto Sans SC",system-ui,sans-serif; }}
  .wrap {{ max-width:920px; margin:2rem auto; padding:2.4rem 2.6rem; background:var(--card); border:1px solid var(--line); border-radius:12px; }}
  h1 {{ font-size:1.55rem; line-height:1.3; margin:0 0 .6rem; }}
  h2 {{ font-size:1.12rem; margin:2rem 0 .8rem; padding-bottom:.3rem; border-bottom:1.5px solid var(--ink); }}
  h3 {{ font-size:1rem; margin:.3rem 0; }}
  p {{ margin:.4rem 0; white-space:pre-wrap; }}
  code {{ font-family:ui-monospace,Menlo,Consolas,monospace; font-size:.85em; }}
  .sub {{ color:var(--sub); font-size:.86rem; }}
  .meta-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:.6rem 1.2rem; padding:.9rem 1rem; background:#f8faf8; border:1px solid var(--line); border-radius:8px; margin:1rem 0 1.4rem; font-size:.9rem; }}
  .kpis {{ display:flex; flex-wrap:wrap; gap:.6rem; margin-bottom:1.2rem; }}
  .kpi {{ padding:.4rem .8rem; border-radius:7px; border:1px solid var(--line); background:#fff; font-size:.9rem; font-weight:600; }}
  .callout {{ background:#f3f7f5; border-left:3.5px solid var(--accent); padding:.85rem 1.1rem; border-radius:0 8px 8px 0; margin:1rem 0; }}
  .callout.warn {{ background:var(--h-s); border-left-color:var(--h); }}
  .card {{ border:1px solid var(--line); border-radius:9px; padding:1rem 1.15rem; margin:.85rem 0; break-inside:avoid; }}
  .badges {{ display:flex; flex-wrap:wrap; gap:.35rem; margin-bottom:.35rem; }}
  .badge {{ display:inline-block; padding:.06rem .45rem; border-radius:4px; font-size:.78rem; font-weight:600; background:var(--l-s); color:var(--l); }}
  .sev-BLOCKER {{ background:var(--b); color:#fff; }}
  .sev-HIGH {{ background:var(--h-s); color:var(--h); }}
  .sev-MEDIUM {{ background:var(--m-s); color:var(--m); }}
  .req {{ background:var(--b-s); color:var(--b); }}
  .cert-confirmed {{ background:#e5f0eb; color:var(--accent); }}
  .st-ok {{ background:#e5f0eb; color:var(--accent); }}
  .st-partial {{ background:var(--h-s); color:var(--h); }}
  .st-error {{ background:var(--b-s); color:var(--b); }}
  .meta {{ color:var(--sub); font-size:.85rem; }}
  pre.ev {{ white-space:pre-wrap; overflow-wrap:anywhere; background:#f7f8f6; border:1px solid #ebeeeb; border-radius:6px; padding:.7rem .85rem; margin:.65rem 0; font:inherit; font-size:.9rem; }}
  .kv {{ font-size:.92rem; margin:.35rem 0; }}
  .kv.note {{ background:#eef6f2; padding:.4rem .65rem; border-radius:6px; }}
  ol.calcs {{ padding-left:1.4rem; }}
  ol.calcs li {{ margin:.45rem 0; }}
  table {{ width:100%; border-collapse:collapse; font-size:.88rem; margin-top:.6rem; }}
  th, td {{ text-align:left; padding:.45rem .6rem; border-bottom:1px solid var(--line); vertical-align:top; }}
  th {{ color:var(--sub); font-weight:600; background:#fafbf9; }}
  .num {{ font-variant-numeric:tabular-nums; text-align:right; }}
  footer {{ margin-top:2rem; padding-top:.8rem; border-top:1px solid var(--line); color:var(--sub); font-size:.82rem; }}
  @media print {{ body {{ background:#fff; }} .wrap {{ margin:0; padding:0; border:0; max-width:none; }} }}
</style>
</head>
<body>
<main class="wrap">
  <div class="sub">论文可信度核查 · Academic Paper Audit</div>
  <h1>{_esc(job.get("title"))}</h1>
  <div class="meta-grid">
    <div><span class="sub">文件</span><br><b>{_esc(job.get("filename"))}</b>（{int(job.get("pages") or 0)} 页）</div>
    <div><span class="sub">核查引擎</span><br><b>{_esc(job.get("harness"))}</b>{_esc(" / " + job["model"] if job.get("model") else "")}</div>
    <div><span class="sub">模式 / 联网</span><br><b>{_esc(job.get("mode"))}</b> · {"联网书目" if job.get("online") else "离线"}</div>
    <div><span class="sub">SHA-256 / 报告</span><br><code>{_esc((job.get("pdf_sha256") or "")[:14])}</code> · <code>{_esc((rep.get("sha") or "")[:12])}</code></div>
  </div>
  <div class="kpis">
    <span class="kpi">底线 {int(counts.get("BLOCKER", 0))}</span>
    <span class="kpi">高风险 {int(counts.get("HIGH", 0))}</span>
    <span class="kpi">中风险 {int(counts.get("MEDIUM", 0))}</span>
    <span class="kpi">低风险 {int(counts.get("LOW", 0))}</span>
    <span class="kpi">须修正 {int(counts.get("requires_correction", 0))}</span>
    <span class="kpi">覆盖缺口 {int(counts.get("gaps", 0))}</span>
  </div>
  {summary_html}
  <section>
    <h2>问题与证据明细 ({len(findings)})</h2>
    {"".join(finding_cards) if finding_cards else '<p class="sub">未发现问题条目，请结合覆盖缺口人工复核。</p>'}
  </section>
  {calc_html}
  <section>
    <h2>覆盖范围与检查状态</h2>
    {lim_html}
    {fb_html}
    <table>
      <thead><tr><th>检查项</th><th>状态</th><th class="num">发现数</th><th>说明</th></tr></thead>
      <tbody>{"".join(check_rows)}</tbody>
    </table>
  </section>
  <footer>生成时间：{_esc(rep.get("created") or time.strftime("%Y-%m-%d %H:%M:%S"))} · 本报告仅基于提交的 PDF，无法核验原始数据与未附代码/附录。</footer>
</main>
</body>
</html>
"""
