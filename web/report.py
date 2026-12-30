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
import unicodedata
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
# Characters copied out of a PDF that a reader cannot see or recognise: math alphabets, ligatures and radical
# look-alikes have a plain equivalent; private-use glyphs and control characters do not.
_FOLD = re.compile("[\u2e80-\u2fdf\uf900-\ufaff\ufb00-\ufb06\U0001d400-\U0001d7ff]")
_LOST = re.compile("(?:[\ue000-\uf8ff\ufffd]|\\(cid:\\d+\\))+")
_HIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]")
# The radicals supplement has no compatibility mapping in Unicode, so the forms used in Chinese are listed.
_RADICALS = dict(zip("\u2e8c\u2e8d\u2e9d\u2e9f\u2ea0\u2ec4\u2ec5\u2ec6\u2ec9\u2ecb\u2ed3\u2ed4\u2ed8\u2ed9\u2eda\u2edb\u2edc\u2edd\u2ee2\u2ee3\u2ee5\u2ee6\u2ee7\u2ee8\u2ee9\u2eec\u2eee\u2ef0\u2ef3",
                     "小小月母民西见角贝车长门青韦页风飞食马骨鱼鸟卤麦黄齐齿龙龟"))
# Text the authors left unfinished. It is quoted as it stands, so it is marked to keep it from looking like a fault here.
_UNFINISHED = re.compile(r"X{2,}\.X+\s?%?|X{2,}\s?%|(?<![A-Za-z])X{3,}(?![A-Za-z])|\?{2,}|\[(?:TODO|TBD|FIXME|CITE|cite|REF|ref)\b[^\]]*\]|\b(?:TODO|TBD|FIXME)\b|[Ll]orem ipsum")


def plain(v: Any) -> str:
    s = _HIDDEN.sub("", str(v if v is not None else ""))
    s = _FOLD.sub(lambda m: _RADICALS.get(m.group(), unicodedata.normalize("NFKC", m.group())), s)
    return _LOST.sub("[符号]", s)


def _e(v: Any) -> str:
    return html.escape(plain(v), quote=True)


def _t(v: Any) -> str:
    """Escaped text with unfinished passages marked."""
    s, out, at = plain(v), [], 0
    for m in _UNFINISHED.finditer(s):
        out += [html.escape(s[at:m.start()]), f"<mark>{html.escape(m.group())}</mark>"]
        at = m.end()
    return "".join(out) + html.escape(s[at:])


def _date(ts: Any, fmt: str = "%Y-%m-%d %H:%M") -> str:
    try:
        return time.strftime(fmt, time.localtime(float(ts)))
    except (TypeError, ValueError):
        return ""


def level(f: dict[str, Any]) -> str:
    return LEVELS.get(str(f.get("severity")), "low")


def _evidence(text: Any) -> tuple[list[str], list[str]]:
    """原文「…」 / 对照「…」 are quotes from the paper; the rest is explanation."""
    notes: list[str] = []
    quotes: list[str] = []
    pos, src = 0, str(text or "").strip()

    def para(s: str) -> None:
        s = s.lstrip(" \n，。；;、").rstrip(" \n，；;、")
        if s:
            notes.append(s)

    for m in re.finditer(r"(?:原文|对照)\s*[:：]?\s*「([\s\S]*?)」", src):
        para(src[pos:m.start()])
        q = re.sub(r"\s+", " ", m.group(1)).strip()
        if q and q not in quotes:
            quotes.append(q)
        pos = m.end()
    para(src[pos:])
    return notes, quotes


_RANK = {"high": 0, "mid": 1, "low": 2}


def _checklist(checks: list[dict[str, Any]], findings: list[dict[str, Any]], fixed: list[dict[str, Any]]) -> str:
    groups: dict[str, list[str]] = {}
    for c in checks:
        cid = str(c.get("check") or "")
        name = next((zh for p, zh in GROUPS if cid.startswith(p)), "其他")
        mine = [level(f) for f in findings if f.get("check") == cid]
        handled = not mine and any(f.get("check") == cid for f in fixed)
        done = c.get("status") == "ok" or handled
        cls = min(mine, key=_RANK.__getitem__) if mine else "ok" if done else "part"
        tail = f"{len(mine)} 处" if mine else "已处理" if handled else "通过" if done else "未完成"
        groups.setdefault(name, []).append(
            f'<li class="{cls}"><i></i><span>{_e(CHECK_ZH.get(cid) or c.get("name") or cid)}</span><b>{tail}</b></li>')
    return "".join(f"<section><h3>{_e(g)}</h3><ul>{''.join(rows)}</ul></section>" for g, rows in groups.items())


def _distribution(findings: list[dict[str, Any]], pages: int) -> str:
    if not pages or not findings:
        return ""
    worst: dict[int, str] = {}
    for f in findings:
        p, lv = int(f.get("page") or 0), level(f)
        if 1 <= p <= pages and _RANK[lv] < _RANK.get(worst.get(p, ""), 9):
            worst[p] = lv
    # Every page is numbered while the numbers fit; longer papers get a number every five or ten pages.
    step = 1 if pages <= 32 else 5 if pages <= 90 else 10
    cells = "".join(f'<span><i class="{worst.get(p, "")}"></i>{p if p == 1 or p % step == 0 else ""}</span>' for p in range(1, pages + 1))
    return f'<div class="dist"><b>各页分布</b><div>{cells}</div></div>'


def _finding(i: int, f: dict[str, Any]) -> str:
    lv = level(f)
    tri = f.get("triage") or {}
    note = str(tri.get("note") or "").strip()
    where = f"第 {f['page']} 页" if f.get("page") else "全文"
    notes, quotes = _evidence(f.get("evidence"))
    full = [q for q in quotes if len(q) > 32]
    bits = [q for q in quotes if len(q) <= 32]        # cells and headings make no sense as separate paragraphs
    quoted = "".join(f"<p>{_t(q)}</p>" for q in full) + (f'<p class="bits">{"".join(f"<span>{_t(q)}</span>" for q in bits)}</p>' if bits else "")
    rows = [("说明", "", "".join(f"<p>{_t(x)}</p>" for x in notes)), ("论文原文", "quote", quoted),
            ("建议", "act", f"<p>{_e(f['action'])}</p>" if f.get("action") else ""), ("备注", "note", f"<p>{_e(note)}</p>" if note else "")]
    body = "".join(f'<div class="r {c}"><b>{zh}</b><div>{x}</div></div>' for zh, c, x in rows if x)
    tag = f'<span class="tag">{LEVEL_ZH[lv]}</span>' if tri.get("status") == "resolved" else ""       # its group no longer says it
    return (f'<article class="{lv}"><header><span class="no">{i}</span><h4>{_e(f.get("title"))}</h4>{tag}'
            f'<span class="pg">{where}</span></header>{body}</article>')


def _simple(items: list[dict[str, Any]]) -> str:
    out = ""
    for f in items:
        tri = f.get("triage") or {}
        note = str(tri.get("note") or "").strip()
        page = f'<span class="pg">第 {f["page"]} 页</span>' if f.get("page") else ""
        done = '<span class="tag done">已核实</span>' if tri.get("status") == "resolved" else ""
        out += f'<li><div><span>{_t(f.get("title"))}</span>{done}{page}</div>{f"<p>{_e(note)}</p>" if note else ""}</li>'
    return out


CSS = """
@page{size:A4;margin:15mm 15mm 17mm;@bottom-center{content:counter(page) " / " counter(pages);font-size:9px;color:#8e8e93}}
:root{--ink:#1d1d1f;--sub:#6e6e73;--line:#e3e3e8;--high:#c9100f;--high-bg:#fdeeed;--mid:#a85400;--mid-bg:#fff4e3;--low:#5b6472;--low-bg:#f0f2f5;--ok:#1f7a35}
*{box-sizing:border-box;margin:0}
body{background:#ececf0;color:var(--ink);font:13px/1.65 -apple-system,"PingFang SC","Noto Sans SC","Noto Sans CJK SC","Microsoft YaHei",system-ui,sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact}
main{max-width:840px;margin:32px auto;padding:48px 54px;background:#fff;border-radius:14px}
.high{--c:var(--high);--bg:var(--high-bg)}.mid{--c:var(--mid);--bg:var(--mid-bg)}.low{--c:var(--low);--bg:var(--low-bg)}
.top{display:flex;justify-content:space-between;align-items:center;padding:13px 20px;border-radius:10px;background:var(--ink);color:#fff}
.top b{font-size:16px;letter-spacing:.08em}.top span{font-size:11px;opacity:.75;font-variant-numeric:tabular-nums}
h1{font-size:20px;line-height:1.4;margin:24px 0 14px;font-weight:650}
dl{display:grid;grid-template-columns:auto 1.4fr auto 1fr;gap:5px 16px;font-size:12px}dt{color:var(--sub)}dd{overflow-wrap:anywhere}
.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:10.5px}
.res{display:grid;grid-template-columns:1.5fr 1fr 1fr 1fr;gap:10px;margin-top:22px;list-style:none;padding:0}
.res li{padding:14px 18px;border-radius:10px;background:var(--bg,#f5f5f7);color:var(--c,var(--ink));font-size:12px;font-weight:500}
.res b{display:block;font-size:30px;line-height:1.15;font-weight:650;letter-spacing:-.02em}.res .zero{background:#f7f7f9;color:#aeaeb2}
.res small{margin-left:8px;color:var(--sub);font-size:11px;font-weight:400}
.dist{margin-top:18px}.dist b{font-size:12px;font-weight:500;color:var(--sub)}.dist div{display:flex;gap:2px;margin-top:5px}
.dist span{flex:1;min-width:0;text-align:center;color:#8e8e93;font-size:9px;font-variant-numeric:tabular-nums;white-space:nowrap}
.dist i{display:block;height:16px;margin-bottom:2px;border-radius:3px;background:#ececf0}.dist i.high{background:#ff453a}.dist i.mid{background:#ff9f0a}.dist i.low{background:#a3abb8}
h2{display:flex;align-items:baseline;gap:8px;margin:32px 0 12px;font-size:16px;font-weight:650;break-after:avoid}h2.new{break-before:page}h2 small{color:var(--sub);font-size:12px;font-weight:400}
.list{columns:2;column-gap:14px}.list section{break-inside:avoid;margin-bottom:12px;padding:10px 14px;border:1px solid var(--line);border-radius:10px}
.list h3{margin-bottom:3px;font-size:12px;font-weight:650}
.list ul{list-style:none;padding:0}.list li{display:flex;gap:9px;align-items:center;padding:2.5px 0;font-size:12px}.list li span{flex:1}
.list li i{width:7px;height:7px;border-radius:50%;background:var(--c)}.list li b{font-weight:600;font-size:11.5px;color:var(--c)}
.list li.ok{--c:var(--ok)}.list li.ok b{font-weight:400}.list li.part{color:var(--sub);--c:#8e8e93}.list li.part i{background:none;box-shadow:inset 0 0 0 1.5px #aeaeb2}.list li.part b{font-weight:400}
.band.ok{--c:var(--ok)}.band{display:flex;justify-content:space-between;margin:20px 0 10px;padding:6px 14px;border-radius:8px;background:var(--c);color:#fff;font-size:13px;font-weight:600;break-after:avoid}
article{margin:0 0 12px;border:1px solid var(--line);border-left:3px solid var(--c);border-radius:8px;break-inside:avoid}
article header{display:flex;gap:10px;align-items:baseline;padding:9px 14px;border-radius:0 7px 0 0;background:var(--bg);break-after:avoid;break-inside:avoid}
article h4{flex:1;font-size:13.5px;line-height:1.5;font-weight:650}.no{color:var(--c);font-weight:700;font-variant-numeric:tabular-nums}
.pg{flex:none;color:var(--sub);font-size:11.5px;white-space:nowrap}.tag{flex:none;padding:0 8px;border-radius:99px;font-size:11px;line-height:18px}.tag{background:#fff;color:var(--c)}.tag.done{background:#e3f3e6;color:var(--ok)}
.r{display:grid;grid-template-columns:52px 1fr;gap:12px;padding:0 14px;margin:9px 0;font-size:12px}.r>b{color:var(--sub);font-weight:500;text-align:right}
.r p{white-space:pre-wrap;overflow-wrap:anywhere;orphans:2;widows:2}.r p+p{margin-top:5px}
.quote>div{padding:7px 12px;border-radius:6px;background:#f5f5f7;font-family:Charter,"Times New Roman","Songti SC","Noto Serif SC",serif;line-height:1.6}
.quote>b{padding-top:7px}.note>b{padding-top:5px}.quote p+p{padding-top:5px;border-top:1px dashed #d2d2d7}.bits span+span::before{content:"　/　";color:#aeaeb2}
.act>b,.act>div{color:#0b57b0}.note>div{padding:5px 12px;border-radius:6px;background:#e9f5ec;color:#17602a}
mark{padding:0 3px;border-radius:3px;background:#ffe27a;color:inherit}.hint{margin:-4px 0 10px;color:var(--sub);font-size:11.5px}
.rest{list-style:none;padding:0;font-size:12px}.rest li{padding:7px 0;border-top:1px solid var(--line);overflow-wrap:anywhere}.rest div{display:flex;gap:10px;align-items:baseline}.rest div>span:first-child{flex:1}
.rest p{margin-top:3px;color:#17602a}.rest p::before{content:"备注　"}.rest.fp p{color:#424245}.rest.fp p::before{content:"理由　";color:var(--sub)}
.sign{margin-top:36px;padding:18px 20px 22px;border:1px solid #c7c7cc;border-radius:10px;break-inside:avoid}
.sign>div{display:flex;gap:40px;margin-top:18px;align-items:flex-end}.sign label{display:flex;gap:12px;align-items:flex-end;flex:1.4}.sign label+label{flex:1}
.sign u{flex:1;height:60px;border-bottom:1px solid var(--ink);text-decoration:none;display:flex;align-items:flex-end;padding-bottom:3px}.sign img{max-height:56px;max-width:230px}
footer{margin-top:16px;color:#8e8e93;font-size:10.5px}
@media print{h2.new{margin-top:0}body{background:#fff}main{margin:0;padding:0;max-width:none;border-radius:0}}
@media(max-width:640px){main{margin:0;padding:22px 16px;border-radius:0}.list{columns:1}dl{grid-template-columns:auto 1fr}.res{grid-template-columns:1fr 1fr}.r{grid-template-columns:1fr;gap:3px}.r>b{text-align:left}}
"""


def render_html(ws: dict[str, Any], sign: dict[str, Any] | None = None, *, autoprint: bool = False) -> str:
    job = ws["job"]
    everything = ws.get("findings") or []
    by = lambda st: [f for f in everything if ((f.get("triage") or {}).get("status") or "open") == st]
    findings, fixed, rejected = by("open"), by("resolved"), by("dismissed")      # numbers count what is still open
    checks = ws.get("checks") or []
    verify = ws.get("verify_items") or []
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
    body, i = "", 0
    for lv, zh in LEVEL_ZH.items():
        mine = [f for f in findings if level(f) == lv]
        if mine:
            body += f'<div class="band {lv}"><span>{zh}</span><span>{len(mine)}</span></div>'
        for f in mine:
            i += 1
            body += _finding(i, f)
    if fixed:
        body += f'<div class="band ok"><span>已处理</span><span>{len(fixed)}</span></div>'
        body += "".join(_finding(i + n, f) for n, f in enumerate(fixed, 1))
    hint = '<p class="hint"><mark>黄色</mark> 是论文原稿里没有写完的内容，按原样引用。</p>' if "<mark>" in body else ""
    sig_img = f'<img alt="签名" src="{_e(signed["image"])}">' if signed else ""
    tiles = "".join(f'<li class="{k if counts[k] else "zero"}"><b>{counts[k]}</b>{zh}</li>' for k, zh in LEVEL_ZH.items())
    aside = "　".join(x for x in (f"已处理 {len(fixed)}" if fixed else "", f"误报 {len(rejected)}" if rejected else "") if x)

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>论文核查报告 · {_e(job.get("title"))}</title><style>{CSS}</style>{'<script src="/js/report_print.js" defer></script>' if autoprint else ''}</head>
<body><main>
<div class="top"><b>论文核查报告</b><span>No. {_e(number)}</span></div>
<h1>{_e(job.get("title"))}</h1>
<dl><dt>文件</dt><dd>{_e(job.get("filename"))}</dd><dt>页数</dt><dd>{pages}</dd>
<dt>范围</dt><dd>{_e(MODE_ZH.get(job.get("mode", ""), job.get("mode", "")))}</dd><dt>时间</dt><dd>{_e(_date(job.get("finished") or job.get("created")))}</dd>
<dt>引擎</dt><dd>{_e(engine)}</dd><dt>SHA-256</dt><dd class="mono">{_e(str(job.get("pdf_sha256") or "")[:32])}</dd></dl>
<ul class="res"><li><b>{len(findings)}</b>{"处待处理" if aside else "处问题"}{f"<small>{aside}</small>" if aside else ""}</li>{tiles}</ul>
{_distribution(findings, pages)}
<h2>核查清单</h2><div class="list">{_checklist(checks, findings, fixed)}</div>
<h2 class="new">问题明细</h2>{hint}{body or "<p>未发现问题。</p>"}
{f'<h2>已标为误报<small>未计入问题数</small></h2><ul class="rest fp">{_simple(rejected)}</ul>' if rejected else ''}
{f'<h2>待核实<small>现有材料不足以判断</small></h2><ul class="rest">{_simple(verify)}</ul>' if verify else ''}
{f'<h2>未覆盖</h2><ul class="rest">{rest}</ul>' if rest else ''}
<section class="sign"><p>{STATEMENT}</p><div><label>签字<u>{sig_img}</u></label><label>日期<u>{_e(_date(signed["ts"], "%Y-%m-%d")) if signed else ""}</u></label></div></section>
<footer>仅依据所提交的 PDF 自动核查，可能有遗漏或误报。报告校验码 {digest(ws)[:16]}</footer>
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


def fix_text_layer(data: bytes) -> bytes:
    """Chrome maps some Chinese glyphs to radical look-alikes (⽂ for 文), which breaks copy and search. Map them back."""
    import pymupdf

    is_radical = lambda n: 0x2E80 <= n <= 0x2FDF and len(plain(chr(n))) == 1
    good = lambda h: f"{ord(plain(chr(int(h, 16)))):04X}".encode() if is_radical(int(h, 16)) else h

    def span(m: re.Match[bytes]) -> bytes:
        a, b, u = (int(m.group(i), 16) for i in (1, 2, 3))
        if not any(is_radical(u + i) for i in range(b - a + 1)):
            return m.group()
        return b"<%s> <%s> [%s]" % (m.group(1), m.group(2), b" ".join(b"<" + good(b"%04X" % (u + i)) + b">" for i in range(b - a + 1)))

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for x in range(1, doc.xref_length()):
            cmap = doc.xref_stream(x) if doc.xref_is_stream(x) else None
            if not cmap or b"begincmap" not in cmap:
                continue
            new = re.sub(rb"(beginbfchar)(.*?)(endbfchar)", lambda m: m[1] + re.sub(
                rb"(<[0-9A-Fa-f]+>\s*)<([0-9A-Fa-f]{4})>", lambda c: c[1] + b"<" + good(c[2]) + b">", m[2]) + m[3], cmap, flags=re.S)
            new = re.sub(rb"(beginbfrange)(.*?)(endbfrange)", lambda m: m[1] + re.sub(
                rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]{4})>", span, m[2]) + m[3], new, flags=re.S)
            if new != cmap:
                doc.update_stream(x, new)
        return doc.tobytes(deflate=True)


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
                    return fix_text_layer(data)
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
