"""The audit report: one standalone A4 document (HTML or PDF), optionally signed.

It reads in the order a reader needs it: the conclusion, a list of the findings, their details, how findings were
handled, what was checked and what was not, and a signature. A signature binds the report content, how each finding
was handled, and the PDF hash.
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
GROUPS = [
    ("citation.", "参考文献"),
    ("numeric.", "表格与统计"),
    ("randomness.", "图表与曲线"),
    ("figure.", "图表与曲线"),
    ("text.", "正文"),
    ("logic.", "AI 通读"),
]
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
    triage = {
        f.get("fingerprint", ""): [(f.get("triage") or {}).get("status") or "open", (f.get("triage") or {}).get("note") or ""]
        for f in (ws.get("findings") or []) + (ws.get("verify_items") or [])
    }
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
_RADICALS = dict(
    zip(
        "\u2e8c\u2e8d\u2e9d\u2e9f\u2ea0\u2ec4\u2ec5\u2ec6\u2ec9\u2ecb\u2ed3\u2ed4\u2ed8\u2ed9\u2eda\u2edb\u2edc\u2edd\u2ee2\u2ee3\u2ee5\u2ee6\u2ee7\u2ee8\u2ee9\u2eec\u2eee\u2ef0\u2ef3",
        "小小月母民西见角贝车长门青韦页风飞食马骨鱼鸟卤麦黄齐齿龙龟",
    )
)
# Text the authors left unfinished. It is quoted as it stands, so it is marked to keep it from looking like a fault here.
_UNFINISHED = re.compile(
    r"X{2,}\.X+\s?%?|X{2,}\s?%|(?<![A-Za-z])X{3,}(?![A-Za-z])|\?{2,}|\[(?:TODO|TBD|FIXME|CITE|cite|REF|ref)\b[^\]]*\]|\b(?:TODO|TBD|FIXME)\b|[Ll]orem ipsum"
)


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
        out += [html.escape(s[at : m.start()]), f"<mark>{html.escape(m.group())}</mark>"]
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
        para(src[pos : m.start()])
        q = re.sub(r"\s+", " ", m.group(1)).strip()
        if q and q not in quotes:
            quotes.append(q)
        pos = m.end()
    para(src[pos:])
    return notes, quotes


_RANK = {"high": 0, "mid": 1, "low": 2, "none": 3}
KIND_ZH = {**LEVEL_ZH, "none": "待核实"}


def _kind(f: dict[str, Any]) -> str:
    return "none" if f.get("kind") == "verify" else level(f)  # 待核实 is a level of its own


def _pill(f: dict[str, Any]) -> str:
    return f'<span class="pill {_kind(f)}">{KIND_ZH[_kind(f)]}</span>'


def _where(f: dict[str, Any]) -> str:
    return f"第 {f['page']} 页" if f.get("page") else "全文"


def _check_name(c: dict[str, Any]) -> str:
    return str(CHECK_ZH.get(str(c.get("check"))) or c.get("name") or c.get("check") or "")


def _verdict(findings: list[dict[str, Any]], handled: int, dismissed: int, unfinished: int) -> str:
    """The conclusion in one sentence, so that page one can be read on its own."""
    n = len(findings)
    severe = sum(_kind(f) == "high" for f in findings)
    if n:
        head = f"{n} 处待处理" + (f"，其中 <em>{severe} 处严重</em>" if severe and severe < n else "，<em>均为严重</em>" if severe else "")
    else:
        head = "所列问题均已处理" if handled or dismissed else "未发现问题"
    tail = "，".join(
        x
        for x in (
            f"已处理 {handled} 处" if handled else "",
            f"误报 {dismissed} 处" if dismissed else "",
            f"{unfinished} 项检查未完成" if unfinished else "",
        )
        if x
    )
    return f'<p class="verdict">{head}</p>' + (f'<p class="aside">{tail}</p>' if tail else "")


def _distribution(findings: list[dict[str, Any]], pages: int) -> str:
    if not pages or not findings:
        return ""
    worst: dict[int, str] = {}
    for f in findings:
        p, lv = int(f.get("page") or 0), _kind(f)
        if 1 <= p <= pages and _RANK[lv] < _RANK.get(worst.get(p, ""), 9):
            worst[p] = lv
    # Every page is numbered while the numbers fit; longer papers get a number every five or ten pages.
    step = 1 if pages <= 32 else 5 if pages <= 90 else 10
    cells = "".join(f'<span><i class="{worst.get(p, "")}"></i>{p if p == 1 or p % step == 0 else ""}</span>' for p in range(1, pages + 1))
    return f'<div class="dist" role="img" aria-label="问题在各页的分布">{cells}</div>'


def _index(findings: list[dict[str, Any]]) -> str:
    return "".join(
        f'<li><a href="#f{i}"><b>{i}</b><span>{_t(f.get("title"))}</span>{_pill(f)}<small>{_where(f)}</small></a></li>'
        for i, f in enumerate(findings, 1)
    )


def _finding(i: int, f: dict[str, Any]) -> str:
    note = str((f.get("triage") or {}).get("note") or "").strip()
    notes, quotes = _evidence(f.get("evidence"))
    full = [q for q in quotes if len(q) > 32]
    bits = [q for q in quotes if len(q) <= 32]  # cells and headings make no sense as separate paragraphs
    quoted = "".join(f"<p>{_t(q)}</p>" for q in full)
    if bits:
        quoted += f'<p class="bits">{"".join(f"<span>{_t(q)}</span>" for q in bits)}</p>'
    body = "".join(f"<p>{_t(x)}</p>" for x in notes)
    if quoted:
        body += f"<blockquote>{quoted}</blockquote>"
    if f.get("action"):
        body += f'<p class="act"><b>建议</b>{_e(f["action"])}</p>'
    if note:
        body += f'<p class="note"><b>备注</b>{_e(note)}</p>'
    # A short entry stays on one page; a long one may run on instead of leaving half a page empty.
    keep = " keep" if len(body) < 1500 else ""
    return (
        f'<article id="f{i}" class="{_kind(f)}{keep}"><b class="no">{i}</b><div><header><h3>{_e(f.get("title"))}</h3>'
        f"<p>{_pill(f)}{_where(f)}<i></i>{_e(_check_name(f))}</p></header>{body}</div></article>"
    )


def _handled(items: list[dict[str, Any]]) -> str:
    rows = ""
    for f in items:
        tri = f.get("triage") or {}
        zh = "已处理" if tri.get("status") == "resolved" else "误报"
        note = f"<p>{_e(tri['note'])}</p>" if str(tri.get("note") or "").strip() else ""
        rows += f'<li><span class="pill {tri.get("status")}">{zh}</span><div>{_t(f.get("title"))}{note}</div><small>{KIND_ZH[_kind(f)]} · {_where(f)}</small></li>'
    return rows


def _checklist(checks: list[dict[str, Any]], findings: list[dict[str, Any]], fixed: list[dict[str, Any]]) -> str:
    groups: dict[str, list[str]] = {}
    for c in checks:
        cid = str(c.get("check") or "")
        name = next((zh for p, zh in GROUPS if cid.startswith(p)), "其他")
        mine = [_kind(f) for f in findings if f.get("check") == cid]
        handled = not mine and any(f.get("check") == cid for f in fixed)
        done = c.get("status") == "ok"  # handling its findings does not complete a check that never finished
        cls = min(mine, key=_RANK.__getitem__) if mine else "ok" if done else "part"
        tail = f"{len(mine)} 处" if mine else "未完成" if not done else "已处理" if handled else "通过"
        groups.setdefault(name, []).append(f'<li class="{cls}"><span>{_e(_check_name(c))}</span><b>{tail}</b></li>')
    return "".join(f"<section><h3>{_e(g)}</h3><ul>{''.join(rows)}</ul></section>" for g, rows in groups.items())


MARK = (
    '<svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="#0b6b4f"/>'
    '<path d="M10 8h8l4 4v12H10z" fill="#fff"/><path d="m12.6 17.4 2.5 2.5 4.6-5" fill="none" stroke="#0b6b4f" stroke-width="2"'
    ' stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

CSS = """
@page{size:A4;margin:17mm 18mm 18mm;@bottom-right{content:counter(page) " / " counter(pages);font-size:8.5px;color:#98989d}}
:root{--ink:#1d1d1f;--sub:#6e6e73;--faint:#98989d;--line:#e8e8ed}
*{box-sizing:border-box;margin:0;padding:0}ul,ol{list-style:none}a{color:inherit;text-decoration:none}
body{background:#f2f2f5;color:var(--ink);font:13px/1.7 -apple-system,"PingFang SC","Noto Sans SC","Noto Sans CJK SC","Microsoft YaHei",system-ui,sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact;font-variant-numeric:tabular-nums}
main{max-width:800px;margin:32px auto;padding:56px 64px;background:#fff;border-radius:16px}
.high{--c:#c4161c;--bg:#fdecec}.mid{--c:#a05a00;--bg:#fff2de}.low{--c:#56606f;--bg:#eef0f3}.none{--c:#56606f;--bg:#fff}
.ok,.resolved{--c:#1f7a35;--bg:#e8f5eb}.dismissed{--c:#6e6e73;--bg:#f2f2f5}
.pill{display:inline-block;flex:none;padding:0 8px;border-radius:99px;background:var(--bg);color:var(--c);font-size:11px;line-height:19px;font-weight:600;white-space:nowrap}
.pill.none{box-shadow:inset 0 0 0 1px #c7ccd4}
.top{display:flex;align-items:center;gap:9px;font-size:13px;font-weight:600}.top svg{width:22px;height:22px}.top span{margin-left:auto;color:var(--faint);font-size:11px;font-weight:400}
h1{margin:38px 0 10px;font-size:23px;line-height:1.38;font-weight:650;letter-spacing:-.005em;text-wrap:balance}
.meta{color:var(--sub);font-size:12px;overflow-wrap:anywhere}.meta span+span::before{content:"·";margin:0 7px;color:#c7c7cc}
.result{margin:28px 0 0;padding:22px 0 20px;border-top:1px solid var(--ink);border-bottom:1px solid var(--line);break-inside:avoid}
.verdict{font-size:19px;line-height:1.4;font-weight:650}.verdict em{font-style:normal;color:#c4161c}.aside{margin-top:2px;color:var(--sub);font-size:12px}
.nums{display:flex;gap:40px;margin-top:16px}.nums li{font-size:12px;color:var(--sub)}.nums b{display:block;font-size:26px;line-height:1.2;font-weight:600;color:var(--c)}.nums .zero b{color:#c7c7cc}
.dist{display:flex;gap:2px;margin-top:18px}.dist span{flex:1;min-width:0;text-align:center;color:var(--faint);font-size:8.5px;line-height:1.5;white-space:nowrap}
.dist i{display:block;height:6px;margin-bottom:3px;border-radius:2px;background:#ececf0}.dist i.high{background:#e5383b}.dist i.mid{background:#f5a524}.dist i.low{background:#a3abb8}.dist i.none{background:#d5d9df}
h2{margin:34px 0 8px;font-size:15px;font-weight:650;break-after:avoid}h2 small{margin-left:8px;color:var(--faint);font-size:12px;font-weight:400}h2.new{break-before:page}
.index li{break-inside:avoid}.index a{display:flex;gap:12px;align-items:baseline;padding:7px 0;border-top:1px solid var(--line)}.index li:first-child a{border-top:0}
.index b{flex:none;width:18px;color:var(--faint);font-weight:500}.index span:not(.pill){flex:1}.index small,.done small{flex:none;min-width:58px;text-align:right;color:var(--sub);font-size:12px}
article{display:flex;gap:14px;padding:18px 0;border-top:1px solid var(--line)}article:first-of-type{border-top:0;padding-top:6px}article.keep{break-inside:avoid}
article>div{flex:1;min-width:0}.no{flex:none;width:24px;height:24px;margin-top:1px;border-radius:50%;background:var(--bg);color:var(--c);font-size:12px;line-height:24px;text-align:center;font-weight:650}
.none>.no{box-shadow:inset 0 0 0 1px #c7ccd4}article header{break-inside:avoid;break-after:avoid}h3{font-size:14.5px;line-height:1.5;font-weight:650}
header p{display:flex;align-items:center;gap:8px;margin:4px 0 8px;color:var(--sub);font-size:12px}header i{width:3px;height:3px;border-radius:50%;background:#c7c7cc}
article div>p{margin-top:6px;white-space:pre-wrap;overflow-wrap:anywhere;orphans:2;widows:2}
blockquote{margin:10px 0;padding:2px 0 2px 14px;border-left:2px solid #d2d2d7;color:#3a3a3c;font-family:Charter,"Times New Roman","Songti SC","Noto Serif SC",serif;line-height:1.65;overflow-wrap:anywhere}
blockquote p+p{margin-top:6px}.bits span+span::before{content:"　/　";color:#aeaeb2}
.act b,.note b{margin-right:10px;font-weight:650}.act b{color:#0b6b4f}.note{padding:7px 12px;border-radius:8px;background:#f5f5f7}
mark{padding:0 3px;border-radius:3px;background:#ffe88f;color:inherit}.hint{margin-bottom:6px;color:var(--sub);font-size:11.5px}
.done .pill{width:52px;padding:0;text-align:center}.done li{display:flex;gap:12px;align-items:baseline;padding:8px 0;border-top:1px solid var(--line);break-inside:avoid}.done li:first-child{border-top:0}.done div{flex:1;overflow-wrap:anywhere}.done p{color:var(--sub);font-size:12px}
.scope{columns:2;column-gap:44px}.scope section{break-inside:avoid;padding-bottom:16px}.scope h3{padding-bottom:4px;border-bottom:1px solid var(--line);font-size:12px;color:var(--sub);font-weight:500}
.scope li{display:flex;padding:3.5px 0;font-size:12.5px}.scope li span{flex:1}.scope li b{color:var(--c);font-weight:600;font-size:12px}.scope .ok b{font-weight:400}.scope .part b{color:var(--faint);font-weight:400}
.gaps{margin-top:2px;color:#424245;font-size:12px}.gaps li{padding:3px 0 3px 14px;overflow-wrap:anywhere;text-indent:-14px}.gaps li::before{content:"–";display:inline-block;width:14px;text-indent:0;color:var(--faint)}h4{margin:4px 0;font-size:12px;color:var(--sub);font-weight:500;break-after:avoid}
.sign{margin-top:36px;padding-top:20px;border-top:1px solid var(--ink);break-inside:avoid}.sign h2{margin:0 0 2px}.sign>p{color:var(--sub)}
.sign>div{display:flex;gap:44px;margin-top:10px}.sign label{flex:1;color:var(--sub);font-size:12px}.sign label:first-child{flex:1.7}.sign u{display:flex;align-items:flex-end;height:66px;margin-bottom:5px;padding-bottom:4px;border-bottom:1px solid #aeaeb2;color:var(--ink);font-size:14px;text-decoration:none}.sign img{max-width:240px;max-height:60px}
footer{margin-top:22px;color:var(--faint);font-size:10px;line-height:1.7;overflow-wrap:anywhere}footer code{font:9.5px ui-monospace,Menlo,Consolas,monospace}
@media print{body{background:#fff}main{max-width:none;margin:0;padding:0;border-radius:0}h2.new{margin-top:0}}
@media(max-width:640px){main{margin:0;padding:28px 20px;border-radius:0}.scope{columns:1}.nums{gap:26px}.index a{flex-wrap:wrap}.index span:not(.pill){flex-basis:calc(100% - 40px)}.index .pill{margin-left:30px}.index small{text-align:left}}
"""


def render_html(ws: dict[str, Any], sign: dict[str, Any] | None = None, *, autoprint: bool = False) -> str:
    """Conclusion, list of findings, details, how findings were handled, what was checked, signature."""
    job = ws["job"]
    everything = (ws.get("findings") or []) + (ws.get("verify_items") or [])
    status = lambda f: (f.get("triage") or {}).get("status") or "open"
    findings = sorted((f for f in everything if status(f) == "open"), key=lambda f: _RANK[_kind(f)])  # numbers count what is still open
    fixed = [f for f in everything if status(f) == "resolved"]
    rejected = [f for f in everything if status(f) == "dismissed"]
    checks = ws.get("checks") or []
    pages = int(job.get("pages") or 0)
    counts = {k: sum(_kind(f) == k for f in findings) for k in KIND_ZH if k != "none" or any(_kind(f) == k for f in everything)}
    signed = sign if sign_state(ws, sign) == "valid" else None
    engine = " ".join(x for x in (ENGINE_ZH.get(job.get("harness", ""), ""), job.get("model") or "") if x) or "程序"
    when = job.get("finished") or job.get("created")
    number = f"{_date(when, '%Y%m%d')}-{str(job.get('id', ''))[:8].upper()}"

    unfinished = [c for c in checks if c.get("status") != "ok"]
    gaps = [f"{_check_name(c)}：{c.get('note') or '未完成'}" for c in unfinished if c.get("check") != "logic.agent"]
    gaps += [x.strip() for x in str(ws.get("limitations") or "").split("\n") if x.strip()]

    meta = [job.get("filename"), f"{pages} 页", MODE_ZH.get(job.get("mode", ""), job.get("mode", "")), engine, _date(when)]
    nums = "".join(f'<li class="{k if n else "zero"}"><b>{n}</b>{KIND_ZH[k]}</li>' for k, n in counts.items())
    details = "".join(_finding(i, f) for i, f in enumerate(findings, 1))
    hint = '<p class="hint"><mark>黄色</mark> 是论文原稿里没有写完的内容，按原样引用。</p>' if "<mark>" in details else ""
    sig_img = f'<img alt="签名" src="{_e(signed["image"])}">' if signed else ""

    sections = ""
    if findings:
        sections += f'<h2>问题一览</h2><ol class="index">{_index(findings)}</ol><h2 class="new">问题详情</h2>{hint}{details}'
    if fixed or rejected:
        sections += f'<h2>处理记录<small>{len(fixed) + len(rejected)}</small></h2><ul class="done">{_handled(fixed + rejected)}</ul>'
    # The scope and the signature share the last page, so a signature never stands alone.
    sections += f'<h2{" class=new" if findings else ""}>核查范围</h2><div class="scope">{_checklist(checks, findings, fixed)}</div>'
    if gaps:
        sections += f'<h4>未覆盖</h4><ul class="gaps">{"".join(f"<li>{_e(x)}</li>" for x in gaps)}</ul>'

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>论文核查报告 · {_e(job.get("title"))}</title><style>{CSS}</style>{'<script src="/js/report_print.js" defer></script>' if autoprint else ""}</head>
<body><main>
<div class="top">{MARK}论文核查报告<span>{_e(number)}</span></div>
<h1>{_e(job.get("title"))}</h1>
<p class="meta">{"".join(f"<span>{_e(x)}</span>" for x in meta if x)}</p>
<section class="result">{_verdict(findings, len(fixed), len(rejected), len(unfinished))}<ul class="nums">{nums}</ul>{_distribution(findings, pages)}</section>
{sections}
<section class="sign"><h2>签字确认</h2><p>{STATEMENT}</p><div><label><u>{sig_img}</u>签字</label><label><u>{_e(_date(signed["ts"], "%Y-%m-%d")) if signed else ""}</u>日期</label></div></section>
<footer>仅依据所提交的 PDF 自动核查，可能有遗漏或误报。<br>报告校验码 <code>{digest(ws)[:16]}</code>　文件 SHA-256 <code>{_e(job.get("pdf_sha256"))}</code></footer>
</main></body></html>
"""


# ------------------------------------------------------------------ PDF
def find_browser() -> str | None:
    """A Chromium-family browser prints the report; none is bundled."""
    override = os.environ.get("CHROME_BIN")
    if override:
        return override if Path(override).is_file() else None
    for p in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ):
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
            new = re.sub(
                rb"(beginbfchar)(.*?)(endbfchar)",
                lambda m: m[1] + re.sub(rb"(<[0-9A-Fa-f]+>\s*)<([0-9A-Fa-f]{4})>", lambda c: c[1] + b"<" + good(c[2]) + b">", m[2]) + m[3],
                cmap,
                flags=re.S,
            )
            new = re.sub(
                rb"(beginbfrange)(.*?)(endbfrange)",
                lambda m: m[1] + re.sub(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]{4})>", span, m[2]) + m[3],
                new,
                flags=re.S,
            )
            if new != cmap:
                doc.update_stream(x, new)
        return doc.tobytes(deflate=True)


def readable(data: bytes) -> bool:
    """Whether the heading was printed. Without a Chinese font (common on Linux servers) characters become empty boxes."""
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return "论文核查报告" in doc[0].get_text()


def render_pdf(doc: str, timeout: float = 45) -> bytes | None:
    """HTML → PDF through a headless browser. None when this machine has no browser or no Chinese font, or printing fails."""
    exe = find_browser()
    if not exe:
        return None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        src, out = Path(t) / "report.html", Path(t) / "report.pdf"
        src.write_text(doc, encoding="utf-8")
        proc = subprocess.Popen(
            [
                exe,
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                f"--user-data-dir={t}/profile",
                "--no-pdf-header-footer",
                f"--print-to-pdf={out}",
                src.as_uri(),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Some versions write the file but never exit, so wait for a complete file rather than for the process.
        end = time.time() + timeout
        try:
            while time.time() < end:
                exited = proc.poll() is not None
                data = out.read_bytes() if out.is_file() else b""
                if data.startswith(b"%PDF") and data.rstrip().endswith(b"%%EOF"):
                    data = fix_text_layer(data)
                    return data if readable(data) else None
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
