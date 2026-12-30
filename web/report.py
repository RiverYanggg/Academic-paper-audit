"""The audit report: one standalone A4 document (HTML or PDF), optionally signed.

Layout follows plagiarism / AI-rate reports: identification, result at a glance with a per-page
distribution, the checklist that was run, the findings, what was not covered, and a signature.
A signature binds the report content, how each finding was handled, and the PDF hash.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

LEVELS = {"BLOCKER": "high", "HIGH": "high", "MEDIUM": "mid", "LOW": "low", "INFO": "low"}
LEVEL_ZH = {"high": "严重", "mid": "一般", "low": "轻微"}
MODE_ZH = {"full": "全文核查", "citation_only": "参考文献核查", "program_only": "程序检查"}
ENGINE_ZH = {"codex": "Codex", "claude": "Claude Code", "deepseek": "DeepSeek", "antigravity": "AntiGravity"}
CHECK_ZH = {
    "citation.placeholder": "文献占位符",
    "citation.verify": "文献真实性",
    "citation.retracted": "撤稿文献",
    "randomness.prng_figure": "伪随机曲线",
    "randomness.shared_noise": "曲线共享噪声",
    "randomness.typed_digits": "手工键入数值",
    "figure.duplicate": "图像重复",
    "figure.metadata": "图片元数据",
    "figure.garbled_text": "插图乱码",
    "numeric.table_mean": "表格均值",
    "numeric.partition_sum": "比例之和",
    "numeric.row_reuse": "重复行与方差",
    "numeric.bold_best": "最优值加粗",
    "numeric.stat_recheck": "统计检验",
    "numeric.abstract_trace": "摘要数字",
    "text.llm_residue": "AI 对话残留",
    "text.hidden": "隐藏文字",
    "text.placeholder": "正文占位符",
    "text.tortured": "异常替换短语",
    "text.crossref": "图表引用",
    "text.ai_disclosure": "AI 使用声明",
    "logic.agent": "AI 通读",
}
STATUS_ZH = {"resolved": "已处理", "dismissed": "误报"}
GROUPS = [("citation.", "参考文献"), ("numeric.", "表格与统计"), ("randomness.", "图表与曲线"), ("figure.", "图表与曲线"),
          ("text.", "正文"), ("logic.", "AI 通读")]
STATEMENT = "本人已阅读本报告，并核对所列问题。"

MAX_SIGNATURE_BYTES = 400_000
_SIG_RE = re.compile(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/]+={0,2})")
_SIG_MAGIC = {"png": b"\x89PNG\r\n\x1a\n", "jpeg": b"\xff\xd8\xff"}


# ------------------------------------------------------------------ Signature
def check_signature_image(data: Any) -> str:
    """Accept only a base64 PNG/JPEG data URL of bounded size with matching magic bytes."""
    m = _SIG_RE.fullmatch(str(data or "").strip())
    if not m:
        raise ValueError("请先签名")
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except ValueError as e:
        raise ValueError("签名图片无法识别") from e
    if len(raw) > MAX_SIGNATURE_BYTES:
        raise ValueError("签名图片过大")
    if not raw.startswith(_SIG_MAGIC[m.group(1)]):
        raise ValueError("签名图片格式不正确")
    return m.group(0)


def digest(ws: dict[str, Any]) -> str:
    """What a signature covers: the report, the PDF, and how every card was handled."""
    triage = {f.get("fingerprint", ""): [(f.get("triage") or {}).get("status") or "open", (f.get("triage") or {}).get("note") or ""]
              for f in (ws.get("findings") or []) + (ws.get("verify_items") or [])}
    blob = json.dumps([ws.get("report") or {}, (ws.get("job") or {}).get("pdf_sha256", ""), triage], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def make_signature(ws: dict[str, Any], image: Any) -> dict[str, Any]:
    if not ws.get("report"):
        raise ValueError("报告尚未生成")
    return {"image": check_signature_image(image), "ts": time.time(), "digest": digest(ws)}


def sign_state(ws: dict[str, Any], sign: dict[str, Any] | None) -> str:
    if not sign:
        return "none"
    return "valid" if sign.get("digest") == digest(ws) else "stale"


# ------------------------------------------------------------------ Rendering
def _e(v: Any) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


def _date(ts: Any, fmt: str = "%Y-%m-%d %H:%M") -> str:
    try:
        return time.strftime(fmt, time.localtime(float(ts)))
    except (TypeError, ValueError):
        return ""


def level(f: dict[str, Any]) -> str:
    return LEVELS.get(str(f.get("severity")), "low")


def _evidence(text: Any) -> str:
    """原文「…」 / 对照「…」 become quotes; the rest stays as paragraphs."""
    out: list[str] = []
    pos, src = 0, str(text or "").strip()

    def para(s: str) -> None:
        s = s.lstrip(" \n，。；;、").rstrip(" \n，；;、")
        if s:
            out.append(f"<p>{_e(s)}</p>")

    for m in re.finditer(r"(?:原文|对照)\s*[:：]?\s*「([\s\S]*?)」", src):
        para(src[pos:m.start()])
        if m.group(1).strip():
            out.append(f"<blockquote>{_e(m.group(1).strip())}</blockquote>")
        pos = m.end()
    para(src[pos:])
    return "".join(out)


def _checklist(checks: list[dict[str, Any]], findings: list[dict[str, Any]]) -> str:
    groups: dict[str, list[str]] = {}
    for c in checks:
        cid = str(c.get("check") or "")
        name = next((zh for p, zh in GROUPS if cid.startswith(p)), "其他")
        n = sum(1 for f in findings if f.get("check") == cid)
        done = c.get("status") == "ok"
        icon, cls = ("!", "part") if not done else ("✓", "ok")
        tail = f"{n} 处" if n else ("" if done else "未完成")
        groups.setdefault(name, []).append(
            f'<li class="{cls}"><i>{icon}</i><span>{_e(CHECK_ZH.get(cid) or c.get("name") or cid)}</span><b>{tail}</b></li>')
    return "".join(f"<section><h3>{_e(g)}</h3><ul>{''.join(rows)}</ul></section>" for g, rows in groups.items())


def _distribution(findings: list[dict[str, Any]], pages: int) -> str:
    if not pages:
        return ""
    rank = {"high": 0, "mid": 1, "low": 2}
    worst: dict[int, str] = {}
    for f in findings:
        p, lv = int(f.get("page") or 0), level(f)
        if 1 <= p <= pages and rank[lv] < rank.get(worst.get(p, ""), 9):
            worst[p] = lv
    cells = "".join(f'<i class="{worst.get(p, "")}"></i>' for p in range(1, pages + 1))
    return f'<div class="dist">{cells}</div><div class="dist-ax"><span>第 1 页</span><span>第 {pages} 页</span></div>'


def _finding(i: int, f: dict[str, Any]) -> str:
    lv = level(f)
    st = STATUS_ZH.get((f.get("triage") or {}).get("status") or "", "")
    where = f"第 {f['page']} 页" if f.get("page") else "全文"
    action = f'<p class="act">{_e(f["action"])}</p>' if f.get("action") else ""
    note = str((f.get("triage") or {}).get("note") or "").strip()
    return (f'<article class="{lv}"><header><span class="no">{i}</span><h4>{_e(f.get("title"))}</h4>'
            f'<span class="tag {lv}">{LEVEL_ZH[lv]}</span><span class="pg">{where}</span></header>'
            f'{_evidence(f.get("evidence"))}{action}'
            + (f'<p class="st">{_e("：".join(x for x in (st, note) if x))}</p>' if st or note else "") + "</article>")


CSS = """
@page{size:A4;margin:16mm 16mm 18mm;@bottom-center{content:counter(page) " / " counter(pages);font-size:9px;color:#8e8e93}}
*{box-sizing:border-box;margin:0}
body{background:#f5f5f7;color:#1d1d1f;font:13px/1.65 -apple-system,"PingFang SC","Noto Sans SC","Noto Sans CJK SC","Microsoft YaHei",system-ui,sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact}
main{max-width:820px;margin:32px auto;padding:52px 60px;background:#fff;border-radius:14px}
.top{display:flex;justify-content:space-between;align-items:baseline;padding-bottom:12px;border-bottom:2px solid #1d1d1f}
.top b{font-size:19px;letter-spacing:.06em}.top span{color:#6e6e73;font-size:11.5px;font-variant-numeric:tabular-nums}
h1{font-size:19px;line-height:1.4;margin:26px 0 14px;font-weight:650}
dl{display:grid;grid-template-columns:auto 1fr auto 1fr;gap:6px 18px;font-size:12px}dt{color:#6e6e73}dd{overflow-wrap:anywhere}
.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:10.5px}
h2{font-size:14.5px;margin:34px 0 12px;font-weight:650;break-after:avoid}
.res{display:flex;align-items:center;gap:44px;margin-top:26px;padding:22px 26px;border-radius:12px;background:#f5f5f7}
.res .n{font-size:46px;font-weight:650;line-height:1;letter-spacing:-.03em}.res .n small{font-size:13px;font-weight:400;color:#6e6e73;letter-spacing:0;margin-left:6px}
.res ul{display:flex;gap:28px;list-style:none;padding:0}.res li{font-size:12px;color:#6e6e73}.res li b{display:block;font-size:19px;color:#1d1d1f;font-weight:600}
.res li.high b{color:#d70015}.res li.mid b{color:#b25000}
.dist{display:flex;gap:2px;margin-top:16px}.dist i{flex:1;height:14px;border-radius:2px;background:#e8e8ed}
.dist i.high{background:#ff453a}.dist i.mid{background:#ff9f0a}.dist i.low{background:#aeaeb2}
.dist-ax{display:flex;justify-content:space-between;color:#8e8e93;font-size:10.5px;margin-top:4px}
.list{columns:2;column-gap:36px}.list section{break-inside:avoid;margin-bottom:14px}.list h3{font-size:12px;color:#6e6e73;font-weight:500;margin-bottom:4px}
.list ul{list-style:none;padding:0}.list li{display:flex;gap:8px;align-items:baseline;padding:3.5px 0;font-size:12px}
.list li span{flex:1}.list li i{font-style:normal;font-weight:700;color:#248a3d;width:12px}.list li.part i,.list li.part b{color:#b25000}.list li b{font-weight:600}
article{padding:14px 0;border-top:1px solid #e8e8ed}article header{display:flex;gap:10px;align-items:baseline;break-after:avoid;break-inside:avoid}
article h4{flex:1;font-size:13px;font-weight:600}.no{color:#8e8e93;min-width:18px;font-variant-numeric:tabular-nums}.pg{color:#6e6e73;font-size:11.5px;white-space:nowrap}
.tag{font-size:11px;font-weight:600;color:#6e6e73}.tag.high{color:#d70015}.tag.mid{color:#b25000}
article p,article blockquote{margin:6px 0 0 28px;font-size:12px;color:#424245;white-space:pre-wrap;overflow-wrap:anywhere}
article blockquote{padding:5px 12px;border-left:2px solid #d2d2d7;color:#1d1d1f}
article .act::before{content:"建议　";color:#1d1d1f;font-weight:600}article .st{color:#248a3d;font-weight:600}
.rest{padding-left:18px;font-size:12px;color:#424245}.rest li{margin:4px 0;overflow-wrap:anywhere}
.sign{margin-top:44px;break-inside:avoid;border-top:1px solid #d2d2d7;padding-top:18px}
.sign>div{display:flex;gap:44px;margin-top:26px;align-items:flex-end}.sign label{display:flex;gap:12px;align-items:flex-end;flex:1}
.sign u{flex:1;height:58px;border-bottom:1px solid #1d1d1f;text-decoration:none;display:flex;align-items:flex-end;padding-bottom:3px}.sign img{max-height:56px;max-width:220px}
footer{margin-top:26px;color:#8e8e93;font-size:10.5px}
@media print{body{background:#fff}main{margin:0;padding:0;max-width:none;border-radius:0}}
@media(max-width:640px){main{margin:0;padding:28px 20px;border-radius:0}.list{columns:1}dl{grid-template-columns:auto 1fr}.res{flex-wrap:wrap;gap:20px}}
"""


def render_html(ws: dict[str, Any], sign: dict[str, Any] | None = None, *, autoprint: bool = False) -> str:
    job = ws["job"]
    findings = ws.get("findings") or []
    checks = ws.get("checks") or []
    verify = ws.get("verify_items") or []
    rep = ws.get("report") or {}
    pages = int(job.get("pages") or 0)
    counts = {k: sum(1 for f in findings if level(f) == k) for k in LEVEL_ZH}
    signed = sign if sign_state(ws, sign) == "valid" else None
    engine = ENGINE_ZH.get(job.get("harness", ""), "")
    engine = " · ".join(x for x in (engine, job.get("model") or "") if x) or "程序"
    number = f"{_date(job.get('finished') or job.get('created'), '%Y%m%d')}-{str(job.get('id', ''))[:8].upper()}"

    gaps = [f"{CHECK_ZH.get(c.get('check')) or c.get('name') or c.get('check')}：{c.get('note') or '未完成'}"
            for c in checks if c.get("status") != "ok" and c.get("check") != "logic.agent"]
    limits = [x.strip() for x in str(ws.get("limitations") or "").split("\n") if x.strip()]
    rest = "".join(f"<li>{_e(x)}</li>" for x in gaps + limits)
    verify_html = "".join(f"<li>{_e(f.get('title'))}{'（第 ' + str(f['page']) + ' 页）' if f.get('page') else ''}"
                          f"{' — ' + STATUS_ZH[(f.get('triage') or {}).get('status')] if (f.get('triage') or {}).get('status') in STATUS_ZH else ''}</li>"
                          for f in verify)
    body = "".join(_finding(i, f) for i, f in enumerate(findings, 1)) or "<p>未发现问题。</p>"
    sig_img = f'<img alt="签名" src="{_e(signed["image"])}">' if signed else ""

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>论文核查报告 · {_e(job.get("title"))}</title><style>{CSS}</style>{'<script src="/js/report_print.js" defer></script>' if autoprint else ''}</head>
<body><main>
<div class="top"><b>论文核查报告</b><span>No. {_e(number)}</span></div>
<h1>{_e(job.get("title"))}</h1>
<dl><dt>文件</dt><dd>{_e(job.get("filename"))}</dd><dt>页数</dt><dd>{pages}</dd>
<dt>范围</dt><dd>{_e(MODE_ZH.get(job.get("mode", ""), job.get("mode", "")))}</dd><dt>时间</dt><dd>{_e(_date(job.get("finished") or job.get("created")))}</dd>
<dt>引擎</dt><dd>{_e(engine)}</dd><dt>SHA-256</dt><dd class="mono">{_e(str(job.get("pdf_sha256") or "")[:32])}</dd></dl>
<div class="res"><div class="n">{len(findings)}<small>处问题</small></div><ul>{''.join(f'<li class="{k}"><b>{counts[k]}</b>{zh}</li>' for k, zh in LEVEL_ZH.items())}</ul></div>
{_distribution(findings, pages)}
<h2>核查清单</h2><div class="list">{_checklist(checks, findings)}</div>
<h2>问题明细</h2>{body}
{f'<h2>待核实</h2><ul class="rest">{verify_html}</ul>' if verify_html else ''}
{f'<h2>未覆盖</h2><ul class="rest">{rest}</ul>' if rest else ''}
<section class="sign"><p>{STATEMENT}</p><div><label>签字<u>{sig_img}</u></label><label>日期<u>{_e(_date(signed["ts"], "%Y-%m-%d")) if signed else ""}</u></label></div></section>
<footer>仅依据所提交的 PDF 自动核查，可能有遗漏或误报。{_e("报告校验码 " + str(rep.get("sha"))[:16] if rep.get("sha") else "")}</footer>
</main></body></html>
"""


# ------------------------------------------------------------------ PDF
def find_browser() -> str | None:
    """A Chromium-family browser prints the report; none is bundled."""
    override = os.environ.get("CHROME_BIN")
    if override:
        return override if Path(override).is_file() else None
    for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
              "/Applications/Chromium.app/Contents/MacOS/Chromium"):
        if Path(p).is_file():
            return p
    return next((w for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge") if (w := shutil.which(n))), None)


def render_pdf(doc: str, timeout: float = 45) -> bytes | None:
    """HTML → PDF through a headless browser. None when no browser is installed or printing fails."""
    exe = find_browser()
    if not exe:
        return None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        src, out = Path(t) / "report.html", Path(t) / "report.pdf"
        src.write_text(doc, encoding="utf-8")
        proc = subprocess.Popen(
            [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
             f"--user-data-dir={t}/profile", "--no-pdf-header-footer", f"--print-to-pdf={out}", src.as_uri()],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Some versions write the file but never exit, so wait for a complete file rather than for the process.
        end = time.time() + timeout
        try:
            while time.time() < end:
                exited = proc.poll() is not None
                data = out.read_bytes() if out.is_file() else b""
                if data.startswith(b"%PDF") and data.rstrip().endswith(b"%%EOF"):
                    return data
                if exited:
                    return None
                time.sleep(0.1)
            return None
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
