"""FastAPI backend of the Preflight web app."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterable
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, report
from . import auth as auth_mod
from .cards import _calc_key, _calc_page, _vfp, ref_key
from .chat_context import build_prompt, page_texts
from .config import (
    CATEGORIES_ZH,
    DEFAULT_DATA_DIR,
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    REPO_ROOT,
    auth_enabled_from_env,
    dblp_status,
    default_daily_quota,
    enabled_harnesses_from_env,
    get_harnesses_info,
    list_benchmarks,
    load_local_env,
    max_user_active_jobs,
    redact_secrets,
    resolve_benchmark_entry,
    resolve_python,
)
from .db import DB
from .exporters import export_json, export_markdown
from .worker import (
    atomic_write_json,
    enrich_locate_file,
    ensure_locate,
    render_page_images,
    run_program_export,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
VALID_MODES = ("full", "program_only", "citation_only")
VALID_HARNESSES = ("codex", "antigravity", "claude", "deepseek", "program_only")
VALID_TRIAGE = ("open", "resolved", "dismissed")
SEV_RANK = {"BLOCKER": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
SEV_ZH = {"BLOCKER": "底线", "HIGH": "需解释", "MEDIUM": "需核对", "LOW": "轻微", "INFO": "提示"}
RETIRED_CHECKS = frozenset({"figure.gallery", "text.overlap"})
MAX_CHATS = 4
_TEXT_MAP_LOCK = threading.Lock()
LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}
_PUBLIC_API_PATHS = frozenset(
    {
        "/api/health",
        "/api/auth/me",
        "/api/auth/bootstrap",
        "/api/auth/login",
        "/api/auth/register",
        "/api/auth/logout",
    }
)


def _bad(msg: str, code: int = 400) -> HTTPException:
    return HTTPException(status_code=code, detail=msg)


def _as_bool(val: Any, default: bool = False) -> bool:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def inspect_pdf(path: Path, fallback_name: str = "paper.pdf") -> dict[str, Any]:
    """Validate PDF integrity, extract page count, SHA-256, title, and soft scanned warning."""
    import pymupdf

    with open(path, "rb") as fh:
        head = fh.read(1024)
    if b"%PDF-" not in head:
        raise _bad("上传的文件不是有效的 PDF 文件")

    try:
        doc = pymupdf.open(str(path))
    except Exception:
        raise _bad("PDF 文件无法打开，可能已损坏，请重新导出后再试") from None

    try:
        if doc.needs_pass:
            raise _bad("这份 PDF 设有打开密码，请先解除加密后再上传")
        num_pages = len(doc)
        if num_pages == 0:
            raise _bad("PDF 没有任何页面")
        if num_pages > MAX_PDF_PAGES:
            raise _bad(f"PDF 有 {num_pages} 页，超过 {MAX_PDF_PAGES} 页上限")

        sample_idx = list(range(num_pages))[:: max(1, num_pages // 12)]
        chars = sum(len(doc[i].get_text().strip()) for i in sample_idx)
        scanned_warning = chars < 100 * max(1, len(sample_idx))

        # Best-effort title from page 1 largest font spans
        title = ""
        try:
            spans = [
                (round(s["size"], 1), s["text"])
                for b in doc[0].get_text("dict")["blocks"]
                for ln in b.get("lines", [])
                if abs(ln["dir"][1]) < 0.1
                for s in ln["spans"]
                if s["text"].strip()
            ]
            if spans:
                max_sz = max((z for z, t in spans if len(t.strip()) > 3), default=0)
                cand = re.sub(r"\s+", " ", " ".join(t for z, t in spans if z >= max_sz - 0.6)).strip()
                if 8 <= len(cand) <= 260:
                    title = cand
        except Exception:
            title = ""
    finally:
        doc.close()

    return {
        "sha256": _sha256_file(path),
        "pages": num_pages,
        "scanned_warning": scanned_warning,
        "title": title or Path(fallback_name).stem,
    }


def _kill_proc_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except OSError:
            return


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _tail_lines(path: Path, limit: int = 120) -> list[str]:
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return [redact_secrets(ln) for ln in lines[-limit:]]
    except OSError:
        return []


def _extract_page_num(finding: dict[str, Any], locs: list[dict[str, Any]]) -> int | None:
    if locs and isinstance(locs[0].get("page"), int):
        return locs[0]["page"]
    m = re.search(r"p\.(\d+)", str(finding.get("location") or ""))
    return int(m.group(1)) if m else None


def _finding_row(f: dict[str, Any], cid: str, check_name: str, locs: list, tr: dict[str, Any] | None) -> dict[str, Any]:
    data = f.get("data") or {}
    tr = tr or {"status": "open", "note": "", "updated": None}
    return {
        "fingerprint": f["fingerprint"],
        "check": f.get("check", cid),
        "check_name": check_name,
        "category": f.get("category") or cid.split(".")[0],
        "severity": f.get("severity", "LOW"),
        "severity_zh": f.get("severity_zh") or SEV_ZH.get(f.get("severity", "LOW"), ""),
        "title": f.get("title", ""),
        "evidence": f.get("evidence", ""),
        "location": f.get("location", ""),
        "page": _extract_page_num(f, locs),
        "benign": f.get("benign", ""),
        "action": f.get("action", ""),
        "bibtex": data.get("bibtex", ""),
        "confidence": f.get("confidence", 0.8),
        "repro": f.get("repro", ""),
        "source": "agent" if (data.get("source") == "agent" or cid == "logic.agent") else "program",
        "certainty": data.get("certainty"),
        "impact": data.get("impact"),
        "requires_correction": bool(data.get("requires_correction", False)),
        "locate": locs,
        "triage": {
            "status": tr.get("status", "open"),
            "note": tr.get("note", ""),
            "updated": tr.get("updated"),
            "ts": tr.get("updated"),
        },
    }


def _split_points(text: str) -> list[str]:
    parts = re.split(r"\n+|(?:^|(?<=[\s；;。：:]))(?=\d{1,2}(?:\s*[）)、]|\.(?!\d)))", text or "")
    return [re.sub(r"^\s*\d{1,2}(?:\s*[）)、]|\.(?!\d))\s*", "", x).strip() for x in parts if x and x.strip()]


def _ai_exclusion_reason(f: dict[str, Any], texts: list[str]) -> str:
    """Find the sentence in the AI's own write-up that explains why it dropped this program alert."""
    cid = str(f.get("check") or "")
    keys = [cid]
    m = re.search(r"\[\d+\]", str(f.get("location") or ""))
    if m:
        keys.append(m.group(0))
    raw = str((f.get("data") or {}).get("raw") or "")
    title = re.sub(r"^[^：:]*[：:]", "", str(f.get("title") or "")).strip(" …")
    for t in (title, raw):
        w = re.findall(r"[A-Za-z][A-Za-z0-9-]{4,}", t)
        if w:
            keys.append(w[0])
    for text in texts:
        for pt in _split_points(text):
            if any(k and k in pt for k in keys):
                return pt[:400]
    return ""


def _ai_excluded(
    signals: dict[str, Any] | None,
    findings: list[dict[str, Any]],
    triage_map: dict[str, dict[str, Any]],
    locate_map: dict[str, Any],
    texts: list[str],
    alerts: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Program alerts (signals.json) that the AI review did not carry into the final report.

    Returns (restored, excluded): alerts the author re-opened (they carry a triage record and are shown
    as ordinary findings) and alerts that stay excluded, each with the AI's reason where one is written.
    Reviews made before the AI had to answer every alert (`alerts`) are matched by place and wording.
    """
    answers = {a["id"]: a for a in alerts or []}
    if not signals:
        return [], []
    fps = {f["fingerprint"] for f in findings}
    restored: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for chk in signals.get("checks") or []:
        cid = chk.get("check", "")
        if cid in RETIRED_CHECKS or cid == "logic.agent":
            continue
        for f in chk.get("findings") or []:
            fp = f.get("fingerprint")
            if not fp or fp in fps or f.get("severity") == "INFO":
                continue
            answer = answers.get(fp)
            if answer and (answer["verdict"] == "adopted" or answer["verdict"] == "unverified" and f.get("severity") != "LOW"):
                continue  # already among the findings
            page = _extract_page_num(f, locate_map.get(fp) or [])
            loc = str(f.get("location") or "")
            adopted = False
            for g in [] if answer else findings:
                if g.get("check") != cid:
                    continue
                if cid.startswith("citation."):
                    adopted = bool(loc) and g.get("location") == loc
                else:
                    adopted = g.get("page") == page or not (g.get("page") and page)
                if adopted:
                    break
            if adopted:
                continue
            row = _finding_row(f, cid, chk.get("name", cid), locate_map.get(fp) or [], triage_map.get(fp))
            row["ai_excluded"] = True
            row["ai_reason"] = answer["reason"] if answer else _ai_exclusion_reason(f, texts)
            (restored if fp in triage_map else excluded).append(row)
    return restored, excluded


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _distinct_nums(text: str) -> set[str]:
    """Numbers specific enough to identify a claim: at least three digits or a decimal (drops 1, 2, 10 …)."""
    out = set()
    for m in _NUM.findall(text or ""):
        n = m.replace(",", "").rstrip(".")
        if "." in n or len(n) >= 3:
            out.add(n.lstrip("0") or "0")
    return out


def _calc_covered_by(c: dict[str, Any], findings: list[dict[str, Any]]) -> str | None:
    """The finding that reports this recalculation mismatch: it quotes the printed text, or shares ≥2 of its numbers."""
    printed = re.sub(r"\s+", " ", str(c.get("printed") or "")).strip()
    nums = _distinct_nums(" ".join(str(c.get(k) or "") for k in ("printed", "computed", "diff")))
    best, score = None, 0
    for f in findings:
        text = re.sub(r"\s+", " ", f"{f.get('title', '')} {f.get('evidence', '')}")
        if len(printed) >= 12 and printed in text:
            return f["fingerprint"]
        shared = len(nums & _distinct_nums(text))
        if shared >= min(2, len(nums)) and shared > score:
            best, score = f["fingerprint"], shared
    return best


def _calc_mismatch_findings(
    calculations: list[Any],
    findings: list[dict[str, Any]],
    triage_map: dict[str, dict[str, Any]],
    locate_map: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any] | None]]:
    """Every AI recalculation marked 不符 must appear in 问题清单. Mismatches the AI did not also write up as an
    issue become findings of their own. Also returns, per calculation, the card it links to (or None)."""
    locate_map = locate_map or {}
    extra: list[dict[str, Any]] = []
    links: list[dict[str, Any] | None] = []
    for c in calculations or []:
        if not isinstance(c, dict):
            links.append(None)
            continue
        st = str(c.get("status") or "").strip().lower()
        if st == "uncertain":
            links.append({"fp": _vfp(_calc_key(c)), "kind": "verify"})
            continue
        if st != "mismatch":
            links.append(None)
            continue
        fp = _calc_covered_by(c, findings)
        if not fp:
            page = _calc_page(c)
            target = str(c.get("target") or "").strip() or "AI 复算项"
            fp = _vfp(_calc_key(c), "c")
            ev = "\n".join(
                x
                for x in (
                    f"原文：{c['printed']}" if c.get("printed") else "",
                    f"复算：{c['computed']}" if c.get("computed") else "",
                    f"差异：{c['diff']}" if c.get("diff") else "",
                    str(c.get("detail") or "").strip(),
                )
                if x
            )
            row = _finding_row(
                {
                    "fingerprint": fp,
                    "check": "logic.agent",
                    "severity": "MEDIUM",
                    "title": f"AI 复算不符：{target}",
                    "evidence": ev,
                    "location": f"p.{page}" if page else "",
                    "action": str(c.get("action") or "").strip() or "核对该处数字与计算过程，修正数值或表述。",
                    "benign": "AI 的复算可能误读了表格或口径；请对照原始数据确认。",
                    "confidence": 0.7,
                    "data": {"source": "agent", "certainty": "likely"},
                },
                "logic.agent",
                "AI 数值复算",
                locate_map.get(fp) or [],
                triage_map.get(fp),
            )
            row["page"] = page
            row["calc_only"] = True
            extra.append(row)
        links.append({"fp": fp, "kind": "issue"})
    return extra, links


def _verify_items(
    checks: list[dict[str, Any]],
    calculations: list[Any],
    triage_map: dict[str, dict[str, Any]],
    locate_map: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Things the program/AI could not settle, one card each (需你核实): AI recalculations marked uncertain and
    references whose existence or identifier could not be checked online. Shaped like findings so the same card,
    locate and triage machinery applies; fingerprints are derived from content so triage survives a reload."""
    locate_map = locate_map or {}
    out: list[dict[str, Any]] = []

    def add(key: str, row: dict[str, Any]) -> None:
        fp = _vfp(key)
        tr = triage_map.get(fp) or {"status": "open", "note": "", "updated": None}
        out.append(
            {
                "fingerprint": fp,
                "kind": "verify",
                "severity": "INFO",
                "severity_zh": "待核实",
                "confidence": 0.5,
                "repro": "",
                "source": "program",
                "certainty": "uncertain",
                "impact": None,
                "requires_correction": False,
                "locate": locate_map.get(fp) or [],
                "triage": {
                    "status": tr.get("status", "open"),
                    "note": tr.get("note", ""),
                    "updated": tr.get("updated"),
                    "ts": tr.get("updated"),
                },
                **row,
            }
        )

    for c in calculations or []:
        if not isinstance(c, dict) or str(c.get("status") or "").strip().lower() != "uncertain":
            continue
        target = str(c.get("target") or "").strip() or "AI 复算项"
        page = _calc_page(c)
        ev = "\n".join(
            x
            for x in (
                f"原文：{c['printed']}" if c.get("printed") else "",
                f"复算：{c['computed']}" if c.get("computed") else "",
                str(c.get("detail") or "").strip(),
            )
            if x
        )
        add(
            _calc_key(c),
            {
                "verify_type": "calc",
                "check": "logic.agent",
                "check_name": "AI 数值复算",
                "category": "numeric",
                "title": target,
                "evidence": ev,
                "location": f"p.{page}" if page else "",
                "page": page,
                "benign": "",
                "action": "AI 没能确认这里的数字是否正确（通常是缺原始数据或证据不足），不等于有错。请对照原始实验结果核对；必要时在正文补充依据或调整表述。",
            },
        )

    cit = next((c for c in checks if c.get("check") == "citation.verify"), None)
    st = (cit or {}).get("stats") or {}
    down = "、".join(x for x in st.get("sources_down") or [] if "未安装" not in x)
    for kind, refs in (("unverified", st.get("unverified_refs") or []), ("id", st.get("id_unchecked_refs") or [])):
        for r in refs:
            if not isinstance(r, dict):
                continue
            raw = str(r.get("raw") or "").strip()
            label = str(r.get("label") or (f"[{r['idx']}]" if r.get("idx") is not None else "")).strip()
            loc = str(r.get("location") or (f"参考文献 {label}" if label else "参考文献"))
            m = re.search(r"p\.(\d+)", loc)
            short = raw if len(raw) <= 60 else raw[:60] + "…"
            if kind == "unverified":
                title = f"未能联网核验：{short}"
                ev = f"{raw}\n\n核验时数据源{('（' + down + '）') if down else ''}不可用，程序没能确认这条文献是否存在、信息是否准确。"
                act = "数据源恢复后重新提交这篇论文通常即可补上。也可以打开出版方页面核对，并在备注里附上 DOI 或链接。"
            else:
                title = f"arXiv 编号未核对：{short}"
                ev = f"{raw}\n\n文献本身已在其他数据库找到，但 arXiv 当时没有响应，编号 {r.get('arxiv') or ''} 是否指向这篇论文没有核对。"
                act = "打开 arxiv.org 上该编号的页面，确认题名与作者一致。"
            add(
                ref_key(kind, label, raw),
                {
                    "verify_type": "ref",
                    "check": "citation.verify",
                    "check_name": (cit or {}).get("name", "citation.verify"),
                    "category": "citation",
                    "title": title,
                    "evidence": ev,
                    "location": loc,
                    "page": int(m.group(1)) if m else None,
                    "benign": "",
                    "action": act,
                },
            )
    return out


def _build_findings_and_checks(
    rep: dict[str, Any] | None,
    locate_map: dict[str, Any],
    triage_map: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    if not rep:
        return [], [], {"summary": "", "limitations": "", "fallback": "", "calculations": []}

    checks_out: list[dict[str, Any]] = []
    findings_out: list[dict[str, Any]] = []
    agent_meta = {"summary": "", "limitations": "", "fallback": "", "calculations": []}

    for chk in rep.get("checks", []):
        cid = chk["check"]
        if cid in RETIRED_CHECKS:
            continue
        c_findings = chk.get("findings") or []
        checks_out.append(
            {
                "check": cid,
                "name": chk.get("name", cid),
                "category": cid.split(".")[0],
                "status": chk.get("status", "ok"),
                "note": chk.get("note", ""),
                "required": bool(chk.get("required", False)),
                "seconds": chk.get("seconds", 0),
                "finding_count": len(c_findings),
                "stats": chk.get("stats") or {},
            }
        )
        if cid == "logic.agent":
            st = chk.get("stats") or {}
            agent_meta["summary"] = str(st.get("summary") or "")
            agent_meta["fallback"] = str(st.get("fallback") or "")
            agent_meta["alerts"] = st.get("alerts") or []
            agent_meta["calculations"] = [
                x if isinstance(x, dict) else str(x)
                for x in (st.get("calculations") or [])
                if x is not None and (isinstance(x, dict) or str(x).strip())
            ]
            agent_meta["limitations"] = str(chk.get("note") or "")

        for f in c_findings:
            fp = f["fingerprint"]
            findings_out.append(_finding_row(f, cid, chk.get("name", cid), locate_map.get(fp) or [], triage_map.get(fp)))

    findings_out.sort(key=lambda x: (SEV_RANK.get(x["severity"], 9), x["page"] or 9999, x["title"]))
    return findings_out, checks_out, agent_meta


@lru_cache(maxsize=4)
def _text_map_uncached_impl(path: str, mtime_ns: int, size: int) -> Any:
    """Traceable text layer of a job's PDF; the search bar queries it on every keystroke."""
    from auditcore.context import Paper
    from auditcore.textmap import TextMap

    return TextMap(Paper(pdf=Path(path)).doc)


def _text_map(path: str, mtime_ns: int, size: int) -> Any:
    """Serialize MuPDF opens across concurrent FastAPI worker threads."""
    with _TEXT_MAP_LOCK:
        return _text_map_uncached_impl(path, mtime_ns, size)


def create_app(
    data_dir: Path | str | None = None,
    repo_root: Path | str | None = None,
    workers: int = 2,
    start_worker_loop: bool = True,
    auth_enabled: bool = False,
    enabled_harnesses: Iterable[str] | None = None,
    local_only: bool = False,
) -> FastAPI:
    root_repo = Path(repo_root or REPO_ROOT).resolve()
    load_local_env(root_repo)
    auth_on = bool(auth_enabled)
    if enabled_harnesses is not None:
        _items = {str(x).strip().lower() for x in enabled_harnesses if str(x).strip()}
        _items.add("program_only")
        allowed_harnesses: frozenset[str] | None = frozenset(_items)
    else:
        allowed_harnesses = None
    data = Path(data_dir or DEFAULT_DATA_DIR).expanduser().resolve()
    jobs_root = data / "jobs"
    jobs_root.mkdir(parents=True, exist_ok=True)
    cache_db = data / "http_cache.sqlite"
    try:
        data.chmod(0o700)
    except OSError:
        pass

    db = DB(data / "studio.db")
    login_limiter = auth_mod.LoginRateLimiter()
    procs: dict[str, subprocess.Popen] = {}
    chats: dict[tuple[str, int], subprocess.Popen] = {}
    chat_owners: dict[tuple[str, int], str] = {}
    cancelled_jobs: set[str] = set()
    state_lock = threading.RLock()
    stop_ev = threading.Event()

    # Optional initial admin bootstrap from environment variables when auth is enabled and no users exist yet.
    if auth_on and db.count_users() == 0:
        env_admin = (os.environ.get("PAPER_AUDIT_ADMIN_USER") or "").strip()
        env_pass = (os.environ.get("PAPER_AUDIT_ADMIN_PASS") or "").strip()
        if env_admin and env_pass:
            try:
                uname = auth_mod.normalize_username(env_admin)
                pw_hash = auth_mod.hash_password(env_pass)
                u = db.create_user(
                    username=uname,
                    display_name=auth_mod.normalize_display_name(os.environ.get("PAPER_AUDIT_ADMIN_NAME"), uname),
                    password_hash=pw_hash,
                    role="admin",
                    daily_full_quota=0,
                )
                db.assign_orphan_jobs(u["id"])
            except ValueError as exc:
                print(f"[web.app] skipped env admin bootstrap: {exc}", file=sys.stderr, flush=True)

    def harnesses_info(*, force: bool = False) -> dict[str, Any]:
        return get_harnesses_info(root_repo, force=force, allowed_harnesses=allowed_harnesses)

    def _effective_allowed_harnesses() -> tuple[str, ...]:
        if allowed_harnesses is None:
            return VALID_HARNESSES
        return tuple(h for h in VALID_HARNESSES if h in allowed_harnesses)

    def _client_ip(req: Request) -> str:
        """Address used for rate limits. A proxy on this machine is trusted to name the client; anyone else could forge it."""
        peer = req.client.host if req.client else ""
        if peer in ("127.0.0.1", "::1"):
            # A proxy appends the address it saw, so only the last entry is reliable.
            peer = (req.headers.get("x-forwarded-for") or "").split(",")[-1].strip() or peer
        return peer or "local"

    def _cookie_secure(req: Request) -> bool:
        proto = (req.headers.get("x-forwarded-proto") or req.url.scheme or "").split(",")[0].strip().lower()
        return proto == "https"

    def _set_session_cookie(resp: Response, req: Request, raw_token: str) -> None:
        resp.set_cookie(
            key=auth_mod.COOKIE_NAME,
            value=raw_token,
            max_age=auth_mod.SESSION_TTL_SEC,
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(req),
            path="/",
        )

    def _clear_session_cookie(resp: Response, req: Request) -> None:
        resp.delete_cookie(
            key=auth_mod.COOKIE_NAME,
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(req),
            path="/",
        )

    def _current_user(req: Request) -> dict[str, Any] | None:
        return getattr(req.state, "user", None)

    def require_job(job_id: str, req: Request) -> tuple[Path, dict[str, Any]]:
        jdir = job_dir(job_id)
        row = db.get_job(job_id)
        if not row:
            raise _bad("找不到该核查任务", 404)
        if auth_on:
            user = _current_user(req)
            if not user:
                raise _bad("请先登录", 401)
            if user["role"] != "admin" and row.get("owner_id") != user["id"]:
                raise _bad("找不到该核查任务", 404)
        return jdir, row

    def _check_user_job_limits(user: dict[str, Any] | None, *, mode: str, precomputed: bool = False) -> None:
        if not auth_on or not user or precomputed or user.get("role") == "admin":
            return
        limit = max_user_active_jobs()
        if limit > 0 and db.count_user_active_jobs(user["id"]) >= limit:
            raise _bad(f"您当前已有 {limit} 个进行中或排队中的任务，请等待完成后再提交", 429)
        if mode == "full":
            quota = int(user.get("daily_full_quota") or 0)
            if quota > 0 and db.count_user_recent_full_jobs(user["id"], time.time() - 86400) >= quota:
                raise _bad(f"过去 24 小时深度审稿配额已用完（上限 {quota} 次），可先使用参考文献核查或联系管理员调整配额", 429)

    def job_dir(job_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{10,16}", job_id):
            raise _bad("无效的任务 ID", 400)
        p = (jobs_root / job_id).resolve()
        if not p.is_relative_to(jobs_root.resolve()):
            raise _bad("非法路径", 400)
        return p

    def settle_chat(job_id: str, msg_id: int) -> None:
        jdir = jobs_root / job_id
        out_path = jdir / "chat" / f"{msg_id}.json"
        o = _read_json(out_path, {})
        msg = db.one("SELECT * FROM chat_messages WHERE id=? AND job_id=?", msg_id, job_id)
        if not msg or msg["state"] != "running":
            return
        st = o.get("state")
        if st == "done" and o.get("text"):
            db.run("UPDATE chat_messages SET state='done', text=? WHERE id=?", o["text"], msg_id)
        elif st == "stopped":
            db.run("UPDATE chat_messages SET state='stopped', text=? WHERE id=?", o.get("text") or "已停止", msg_id)
        else:
            err = redact_secrets(str(o.get("error") or "AI 未返回有效回答，请重试"))
            db.run("UPDATE chat_messages SET state='failed', text=? WHERE id=?", err, msg_id)
        if msg.get("session_id"):
            db.touch_chat_session(msg["session_id"])

    def tick() -> None:
        with state_lock:
            for jid, proc in list(procs.items()):
                rc = proc.poll()
                if rc is None:
                    continue
                procs.pop(jid, None)
                jdir = jobs_root / jid
                res = _read_json(jdir / "result.json", {})
                was_cancelled = jid in cancelled_jobs or res.get("state") == "cancelled" or rc == 143
                cancelled_jobs.discard(jid)
                now = time.time()
                if was_cancelled:
                    db.update_job(jid, state="cancelled", stage="cancelled", finished=now, error="任务已取消")
                elif rc == 0:
                    updates: dict[str, Any] = {"state": "done", "stage": "done", "finished": now, "error": ""}
                    row = db.get_job(jid)
                    if row and row["title"].startswith("\u200b") and res.get("title"):
                        updates["title"] = str(res["title"])[:300]
                    if res.get("model"):
                        updates["model"] = str(res["model"])[:120]
                    db.update_job(jid, **updates)
                else:
                    err = res.get("error") or (
                        (jdir / "error.txt").read_text(encoding="utf-8", errors="replace").strip()
                        if (jdir / "error.txt").is_file()
                        else f"审核进程异常退出（code={rc}）"
                    )
                    db.update_job(jid, state="failed", stage="failed", finished=now, error=redact_secrets(err)[:1200])

            for (jid, mid), proc in list(chats.items()):
                if proc.poll() is not None:
                    chats.pop((jid, mid), None)
                    chat_owners.pop((jid, mid), None)
                    settle_chat(jid, mid)

            # Sync current stage for running jobs from progress.json
            for jid in list(procs.keys()):
                pg = _read_json(jobs_root / jid / "progress.json")
                if pg and pg.get("stage"):
                    db.update_job(jid, stage=str(pg["stage"]))

            slots = max(0, workers - len(procs))
            if slots > 0:
                queued = db.all("SELECT * FROM jobs WHERE state='queued' ORDER BY created ASC LIMIT ?", slots)
                py_bin = resolve_python(root_repo)
                for row in queued:
                    jid = row["id"]
                    jdir = jobs_root / jid
                    jdir.mkdir(parents=True, exist_ok=True)
                    (jdir / "error.txt").unlink(missing_ok=True)
                    (jdir / "result.json").unlink(missing_ok=True)
                    cfg = {
                        "id": jid,
                        "mode": row["mode"],
                        "harness": row["harness"],
                        "model": row["model"],
                        "online": bool(row["online"]),
                        "repo_root": str(root_repo),
                        "cache_db": str(cache_db),
                        "timeout_sec": 1200,
                    }
                    atomic_write_json(jdir / "job_config.json", cfg)
                    env = {
                        **os.environ,
                        "OMP_NUM_THREADS": "2",
                        "PYTHONUNBUFFERED": "1",
                        "PYTHONPATH": str(root_repo) + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""),
                    }
                    log_fh = open(jdir / "stderr.log", "a", encoding="utf-8")
                    try:
                        proc = subprocess.Popen(
                            [py_bin, "-m", "web.worker", str(jdir)],
                            stdout=log_fh,
                            stderr=log_fh,
                            cwd=str(root_repo),
                            env=env,
                            start_new_session=True,
                        )
                    finally:
                        log_fh.close()
                    procs[jid] = proc
                    db.update_job(jid, state="running", stage="render_pages", started=time.time(), finished=None, error="")

    def loop() -> None:
        db.run("UPDATE jobs SET state='queued', stage='queued' WHERE state='running'")
        db.run("UPDATE chat_messages SET state='failed', text='服务重启，回答中断，请重新提问' WHERE state='running'")
        while not stop_ev.wait(0.8):
            try:
                tick()
            except Exception as exc:
                print(f"[web.app] queue loop error: {exc}", file=sys.stderr, flush=True)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_worker_loop:
            threading.Thread(target=loop, daemon=True, name="audit-queue").start()
            threading.Thread(target=lambda: harnesses_info(), daemon=True, name="harness-warmup").start()
        yield
        stop_ev.set()
        with state_lock:
            for p in [*procs.values(), *chats.values()]:
                _kill_proc_group(p)
        db.close()

    app = FastAPI(title="Preflight", version=__version__, lifespan=lifespan)
    app.state.db = db
    app.state.data_dir = data
    app.state.repo_root = root_repo
    app.state.tick = tick
    app.state.auth_enabled = auth_on

    def _apply_security_headers(req: Request, resp: Response) -> Response:
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'"
        )
        if req.url.path.startswith("/api/") and "cache-control" not in resp.headers:
            resp.headers["Cache-Control"] = "no-store"
        elif "cache-control" not in resp.headers and (req.url.path in ("/", "") or req.url.path.endswith((".html", ".js", ".css"))):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    def _cross_site(req: Request) -> bool:
        """A change requested by a page of another site. Browsers always name the page in Origin; other clients send none."""
        origin = (req.headers.get("origin") or "").strip()
        if req.method in ("GET", "HEAD", "OPTIONS") or not origin:
            return False
        host = (req.headers.get("x-forwarded-host") or req.headers.get("host") or "").split(",")[0].strip().lower()
        return urlparse(origin).netloc.lower() != host

    @app.middleware("http")
    async def security_headers(req: Request, call_next):
        req.state.user = None
        req.state.session_hash = None
        if local_only and (urlparse(f"//{req.headers.get('host', '')}").hostname or "") not in LOCAL_NAMES:
            # Without a login, another name for this address means a web page is trying to reach the app.
            return _apply_security_headers(req, JSONResponse({"detail": "仅限本机访问"}, status_code=403))
        if _cross_site(req):
            return _apply_security_headers(req, JSONResponse({"detail": "禁止跨站请求"}, status_code=403))
        if auth_on and req.url.path.startswith("/api/"):
            raw_tok = req.cookies.get(auth_mod.COOKIE_NAME) or ""
            if raw_tok:
                tok_hash = auth_mod.hash_session_token(raw_tok)
                u = db.get_session_user(tok_hash)
                if u:
                    req.state.user = u
                    req.state.session_hash = tok_hash
            if req.url.path not in _PUBLIC_API_PATHS and req.state.user is None:
                return _apply_security_headers(req, JSONResponse({"detail": "请先登录"}, status_code=401))
            if req.url.path.startswith("/api/admin/") and (not req.state.user or req.state.user["role"] != "admin"):
                return _apply_security_headers(req, JSONResponse({"detail": "仅管理员可访问"}, status_code=403))
        resp = await call_next(req)
        return _apply_security_headers(req, resp)

    def summarize_job(row: dict[str, Any]) -> dict[str, Any]:
        jid = row["id"]
        jdir = jobs_root / jid
        rep = _read_json(jdir / "report.json")
        pg = _read_json(jdir / "progress.json")
        triage_map = db.get_triage(jid)
        counts = {
            "BLOCKER": 0,
            "HIGH": 0,
            "MEDIUM": 0,
            "LOW": 0,
            "INFO": 0,
            "total": 0,
            "requires_correction": 0,
            "gaps": 0,
            "resolved": 0,
            "open": {"BLOCKER": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0, "INFO": 0, "VERIFY": 0},  # not yet handled, by severity
        }
        unresolved_high = 0
        if rep:
            for chk in rep.get("checks", []):
                if chk.get("check") in RETIRED_CHECKS:
                    continue
                if chk.get("status") in ("error", "partial"):
                    counts["gaps"] += 1
                for f in chk.get("findings", []):
                    sev = f.get("severity", "LOW")
                    if sev in counts:
                        counts[sev] += 1
                    counts["total"] += 1
                    data = f.get("data") or {}
                    if data.get("requires_correction"):
                        counts["requires_correction"] += 1
                    tr_st = (triage_map.get(f["fingerprint"]) or {}).get("status", "open")
                    if tr_st in ("resolved", "dismissed"):
                        counts["resolved"] += 1
                    else:
                        counts["open"][sev if sev in counts["open"] else "LOW"] += 1
                        unresolved_high += sev in ("BLOCKER", "HIGH")
            # Program alerts the AI dropped but the author re-opened count as ordinary findings.
            rep_fps = {f["fingerprint"] for c in rep.get("checks", []) for f in c.get("findings", [])}
            if any(fp not in rep_fps for fp in triage_map):
                for chk in (_read_json(jdir / "signals.json") or {}).get("checks", []):
                    for f in chk.get("findings") or []:
                        fp = f.get("fingerprint")
                        if fp in rep_fps or fp not in triage_map:
                            continue
                        rep_fps.add(fp)
                        sev = f.get("severity", "LOW")
                        if sev in counts:
                            counts[sev] += 1
                        counts["total"] += 1
                        if triage_map[fp].get("status") in ("resolved", "dismissed"):
                            counts["resolved"] += 1
                        else:
                            counts["open"][sev if sev in counts["open"] else "LOW"] += 1
                            unresolved_high += sev in ("BLOCKER", "HIGH")

        if rep:
            agent = next((c for c in rep.get("checks", []) if c.get("check") == "logic.agent"), None)
            calcs = ((agent or {}).get("stats") or {}).get("calculations") or []
            if any(isinstance(c, dict) and str(c.get("status") or "").lower() == "mismatch" for c in calcs):
                raw = [f for c in rep.get("checks", []) for f in c.get("findings", [])]
                extra, _ = _calc_mismatch_findings(calcs, raw, triage_map)
                for f in extra:
                    counts["MEDIUM"] += 1
                    counts["total"] += 1
                    if f["triage"]["status"] in ("resolved", "dismissed"):
                        counts["resolved"] += 1
                    else:
                        counts["open"]["MEDIUM"] += 1
            verify = _verify_items(rep.get("checks", []), calcs, triage_map)
            counts["verify"] = len(verify)
            counts["open"]["VERIFY"] = sum(f["triage"]["status"] == "open" for f in verify)

        st = row["state"]
        stage = (pg.get("stage") if (st == "running" and pg and pg.get("stage")) else row["stage"]) or st
        if st in ("queued", "running"):
            readiness = "running"
        elif st == "failed":
            readiness = "failed"
        elif st == "cancelled":
            readiness = "cancelled"
        elif counts["BLOCKER"] > 0 or unresolved_high > 0 or counts["requires_correction"] > 0:
            readiness = "attention"
        elif counts["gaps"] > 0:
            readiness = "incomplete"
        elif counts["MEDIUM"] > 0:
            readiness = "review"
        else:
            readiness = "pass"

        started = row.get("started")
        finished = row.get("finished")
        duration = round((finished or time.time()) - started, 1) if started else 0.0
        if st == "queued":
            duration = 0.0
            ahead_row = db.one(
                """SELECT COUNT(*) AS cnt FROM jobs
                   WHERE state='running'
                      OR (state='queued' AND (created < ? OR (created = ? AND id < ?)))""",
                row["created"],
                row["created"],
                jid,
            )
            queue_ahead = int((ahead_row or {}).get("cnt") or 0)
        else:
            queue_ahead = 0

        out = {
            "id": jid,
            "title": row["title"].lstrip("\u200b"),
            "filename": row["filename"],
            "pdf_sha256": row["pdf_sha256"],
            "pages": int(row["pages"] or (len((pg or {}).get("pages") or []))),
            "scanned_warning": bool(row["scanned_warning"]),
            "source": row["source"],
            "benchmark_id": row["benchmark_id"],
            "mode": row["mode"],
            "harness": row["harness"],
            "model": row["model"],
            "online": bool(row["online"]),
            "state": st,
            "stage": stage,
            "queue_ahead": queue_ahead,
            "created": row["created"],
            "started": started,
            "finished": finished,
            "duration_sec": max(0.0, duration),
            "error": row["error"],
            "has_signals": (jdir / "signals.json").is_file(),
            "has_report": rep is not None,
            "readiness": readiness,
            "counts": counts,
        }
        if auth_on:
            oid = str(row.get("owner_id") or "")
            out["owner_id"] = oid
            owner_row = db.get_user(oid) if oid else None
            out["owner_name"] = (owner_row["display_name"] if owner_row else "") or (owner_row["username"] if owner_row else "")
        return out

    def build_workspace(row: dict[str, Any]) -> dict[str, Any]:
        jid = row["id"]
        jdir = jobs_root / jid
        rep = _read_json(jdir / "report.json")
        if rep and isinstance(rep.get("checks"), list):
            rep = {**rep, "checks": [c for c in rep["checks"] if c.get("check") not in RETIRED_CHECKS]}
            if row.get("mode") == "citation_only":  # checks outside the chosen scope are not gaps
                rep["checks"] = [c for c in rep["checks"] if str(c.get("check")).startswith("citation.") or c.get("findings")]
        loc = ensure_locate(jdir, rep) if rep else _read_json(jdir / "locate.json", {}) or {}
        live = _read_json(jdir / "live.json", []) or []
        pg = _read_json(jdir / "progress.json") or {
            "stage": row["stage"],
            "percent": 100 if row["state"] == "done" else 0,
            "started": row["started"],
            "finished": row["finished"],
            "pages": [],
            "steps": [],
            "agent": {"state": "wait", "act": "", "seconds": 0},
        }
        if isinstance(pg.get("steps"), list):
            pg = {**pg, "steps": [s for s in pg["steps"] if s.get("id") not in RETIRED_CHECKS]}
        pg["now"] = time.time()
        triage_raw = db.get_triage(jid)
        triage = {k: {**v, "ts": v["updated"]} for k, v in triage_raw.items()}
        findings, checks, agent_meta = _build_findings_and_checks(rep, loc, triage_raw)
        restored, excluded = _ai_excluded(
            _read_json(jdir / "signals.json") if rep else None,
            findings,
            triage_raw,
            loc,
            [agent_meta["fallback"], agent_meta["limitations"], agent_meta["summary"]],
            agent_meta.get("alerts"),
        )
        if restored:
            findings = sorted(findings + restored, key=lambda x: (SEV_RANK.get(x["severity"], 9), x["page"] or 9999, x["title"]))
        calc_extra, calc_links = _calc_mismatch_findings(agent_meta["calculations"], findings, triage_raw, loc) if rep else ([], [])
        if calc_extra:
            findings = sorted(findings + calc_extra, key=lambda x: (SEV_RANK.get(x["severity"], 9), x["page"] or 9999, x["title"]))
        verify = _verify_items(checks, agent_meta["calculations"], triage_raw, loc) if rep else []

        # Normalize live items so frontend can render them identically to final findings
        live_norm = []
        for f in live:
            locs = f.get("locate") or loc.get(f.get("fingerprint", ""), []) or []
            live_norm.append(
                {
                    "fingerprint": f.get("fingerprint", ""),
                    "check": f.get("check", ""),
                    "category": f.get("category") or str(f.get("check", "")).split(".")[0],
                    "severity": f.get("severity", "MEDIUM"),
                    "severity_zh": f.get("severity_zh") or SEV_ZH.get(f.get("severity", "MEDIUM"), ""),
                    "title": f.get("title", ""),
                    "evidence": f.get("evidence", ""),
                    "location": f.get("location", ""),
                    "page": _extract_page_num(f, locs),
                    "benign": f.get("benign", ""),
                    "action": f.get("action", ""),
                    "locate": locs,
                }
            )

        hinfo = harnesses_info()
        return {
            "job": summarize_job(row),
            "progress": pg,
            "log_tail": _tail_lines(jdir / "worker.log", 120),
            "report": rep,
            "locate": loc,
            "live": live_norm,
            "triage": triage,
            "summary": agent_meta["summary"],
            "limitations": agent_meta["limitations"],
            "fallback": agent_meta["fallback"],
            "calculations": agent_meta["calculations"],
            "checks": checks,
            "findings": findings,
            "ai_excluded": excluded,
            "verify_items": verify,
            "calc_links": calc_links,
            "categories": CATEGORIES_ZH,
            "chat_available": bool(hinfo.get("chat_available")),
        }

    # ------------------------------------------------------------ Health / Auth / Admin / Harnesses / Benchmarks
    @app.get("/api/health")
    def api_health(req: Request):
        running = len(db.all("SELECT 1 FROM jobs WHERE state='running'"))
        pending = len(db.all("SELECT 1 FROM jobs WHERE state='queued'"))
        res: dict[str, Any] = {
            "ok": True,
            "version": __version__,
            "auth_enabled": auth_on,
            "has_users": db.count_users() > 0 if auth_on else False,
            "queue_running": running,
            "queue_pending": pending,
        }
        if not auth_on or (_current_user(req) and _current_user(req)["role"] == "admin"):
            res["data_dir"] = str(data)
        return res

    @app.get("/api/auth/me")
    def api_auth_me(req: Request):
        if not auth_on:
            return {"auth_enabled": False, "authenticated": True, "needs_bootstrap": False, "user": None}
        user = _current_user(req)
        return {
            "auth_enabled": True,
            "authenticated": user is not None,
            "needs_bootstrap": db.count_users() == 0,
            "user": auth_mod.public_user(user),
        }

    @app.post("/api/auth/bootstrap")
    def api_auth_bootstrap(req: Request, body: dict[str, Any] = Body()):
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        try:
            uname = auth_mod.normalize_username(body.get("username"))
            pw_hash = auth_mod.hash_password(str(body.get("password") or ""))
            dname = auth_mod.normalize_display_name(body.get("display_name"), uname)
        except ValueError as exc:
            raise _bad(str(exc), 400) from None

        with state_lock:
            if db.count_users() > 0:
                raise _bad("管理员已初始化，请直接登录", 409)
            user = db.create_user(
                username=uname,
                display_name=dname,
                password_hash=pw_hash,
                role="admin",
                daily_full_quota=0,
            )
            db.assign_orphan_jobs(user["id"])
            db.update_user(user["id"], last_login=time.time())
            raw_tok, tok_hash = auth_mod.new_session_token()
            db.create_session(user["id"], tok_hash, auth_mod.SESSION_TTL_SEC, req.headers.get("user-agent", ""))
            user = db.get_user(user["id"]) or user

        resp = JSONResponse({"ok": True, "user": auth_mod.public_user(user)})
        _set_session_cookie(resp, req, raw_tok)
        return resp

    @app.post("/api/auth/login")
    def api_auth_login(req: Request, body: dict[str, Any] = Body()):
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        client_ip = _client_ip(req)
        raw_u = str(body.get("username") or "").strip().lower()
        pw = str(body.get("password") or "")
        rkey = f"{client_ip}:{raw_u}"
        if login_limiter.is_limited(rkey) or login_limiter.is_limited(f"ip:{client_ip}"):
            raise _bad("登录尝试过于频繁，请 5 分钟后再试", 429)

        user = db.get_user_by_username(raw_u) if raw_u else None
        if not user or not auth_mod.verify_password(pw, user["password_hash"]):
            login_limiter.record_failure(rkey)
            login_limiter.record_failure(f"ip:{client_ip}")
            raise _bad("用户名或密码错误", 401)
        if not user.get("enabled"):
            raise _bad("该账号已被管理员停用", 403)

        login_limiter.clear(rkey)
        db.prune_sessions()
        db.update_user(user["id"], last_login=time.time())
        raw_tok, tok_hash = auth_mod.new_session_token()
        db.create_session(user["id"], tok_hash, auth_mod.SESSION_TTL_SEC, req.headers.get("user-agent", ""))
        user = db.get_user(user["id"]) or user

        resp = JSONResponse({"ok": True, "user": auth_mod.public_user(user)})
        _set_session_cookie(resp, req, raw_tok)
        return resp

    @app.post("/api/auth/register")
    def api_auth_register(req: Request, body: dict[str, Any] = Body()):
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        client_ip = _client_ip(req)
        if login_limiter.is_limited(f"reg:{client_ip}"):
            raise _bad("注册尝试过于频繁，请稍后再试", 429)

        invite_code = str(body.get("invite_code") or "").strip().upper()
        if not invite_code:
            raise _bad("需要邀请码才能注册", 400)
        try:
            uname = auth_mod.normalize_username(body.get("username"))
            pw_hash = auth_mod.hash_password(str(body.get("password") or ""))
            dname = auth_mod.normalize_display_name(body.get("display_name"), uname)
        except ValueError as exc:
            raise _bad(str(exc), 400) from None

        with state_lock:
            if db.get_user_by_username(uname):
                raise _bad("该用户名已被占用", 409)
            inv = db.consume_invite(invite_code)
            if not inv:
                login_limiter.record_failure(f"reg:{client_ip}")
                raise _bad("邀请码无效、已过期或已用完", 400)
            user = db.create_user(
                username=uname,
                display_name=dname,
                password_hash=pw_hash,
                role=inv["role"] if inv["role"] in auth_mod.VALID_ROLES else "member",
                daily_full_quota=int(inv.get("daily_full_quota", default_daily_quota())),
            )
            db.update_user(user["id"], last_login=time.time())
            raw_tok, tok_hash = auth_mod.new_session_token()
            db.create_session(user["id"], tok_hash, auth_mod.SESSION_TTL_SEC, req.headers.get("user-agent", ""))
            user = db.get_user(user["id"]) or user

        resp = JSONResponse({"ok": True, "user": auth_mod.public_user(user)})
        _set_session_cookie(resp, req, raw_tok)
        return resp

    @app.post("/api/auth/logout")
    def api_auth_logout(req: Request):
        tok_hash = getattr(req.state, "session_hash", None)
        if tok_hash:
            db.delete_session(tok_hash)
        resp = JSONResponse({"ok": True})
        _clear_session_cookie(resp, req)
        return resp

    @app.post("/api/auth/password")
    def api_auth_change_password(req: Request, body: dict[str, Any] = Body()):
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        user = _current_user(req)
        if not user:
            raise _bad("请先登录", 401)
        old_pw = str(body.get("old_password") or "")
        if not auth_mod.verify_password(old_pw, user["password_hash"]):
            raise _bad("当前密码不正确", 400)
        try:
            new_hash = auth_mod.hash_password(str(body.get("new_password") or ""))
        except ValueError as exc:
            raise _bad(str(exc), 400) from None
        db.update_user(user["id"], password_hash=new_hash)
        cur_hash = getattr(req.state, "session_hash", None)
        db.delete_user_sessions(user["id"], except_hash=cur_hash)
        return {"ok": True}

    @app.get("/api/admin/users")
    def api_admin_list_users():
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        rows = db.list_users()
        return {"users": [{**(auth_mod.public_user(r) or {}), "job_count": int(r.get("job_count") or 0)} for r in rows]}

    @app.post("/api/admin/users")
    def api_admin_create_user(body: dict[str, Any] = Body()):
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        try:
            uname = auth_mod.normalize_username(body.get("username"))
            pw_hash = auth_mod.hash_password(str(body.get("password") or ""))
            dname = auth_mod.normalize_display_name(body.get("display_name"), uname)
        except ValueError as exc:
            raise _bad(str(exc), 400) from None
        role = str(body.get("role") or "member").strip().lower()
        if role not in auth_mod.VALID_ROLES:
            raise _bad("角色只能是 admin 或 member", 400)
        try:
            quota = max(0, int(body.get("daily_full_quota", 0 if role == "admin" else default_daily_quota())))
        except (TypeError, ValueError):
            raise _bad("每日配额必须为非负整数", 400) from None
        with state_lock:
            if db.get_user_by_username(uname):
                raise _bad("该用户名已存在", 409)
            u = db.create_user(
                username=uname,
                display_name=dname,
                password_hash=pw_hash,
                role=role,
                daily_full_quota=quota,
            )
        return {"ok": True, "user": auth_mod.public_user(u)}

    @app.patch("/api/admin/users/{user_id}")
    def api_admin_update_user(user_id: str, req: Request, body: dict[str, Any] = Body()):
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        target = db.get_user(user_id)
        if not target:
            raise _bad("找不到该用户", 404)
        me = _current_user(req)
        updates: dict[str, Any] = {}
        revoke = False

        if "display_name" in body:
            updates["display_name"] = auth_mod.normalize_display_name(body.get("display_name"), target["username"])
        if "enabled" in body:
            en = bool(body.get("enabled"))
            if me and me["id"] == user_id and not en:
                raise _bad("不能停用当前正在使用的管理员账号", 400)
            updates["enabled"] = int(en)
            if not en:
                revoke = True
        if "role" in body:
            role = str(body.get("role") or "").strip().lower()
            if role not in auth_mod.VALID_ROLES:
                raise _bad("角色只能是 admin 或 member", 400)
            if me and me["id"] == user_id and role != "admin":
                raise _bad("不能取消自己的管理员权限", 400)
            updates["role"] = role
        if "daily_full_quota" in body:
            try:
                updates["daily_full_quota"] = max(0, int(body["daily_full_quota"]))
            except (TypeError, ValueError):
                raise _bad("每日配额必须为非负整数", 400) from None
        if body.get("password"):
            try:
                updates["password_hash"] = auth_mod.hash_password(str(body["password"]))
            except ValueError as exc:
                raise _bad(str(exc), 400) from None
            revoke = True

        if updates:
            db.update_user(user_id, **updates)
        if revoke:
            db.delete_user_sessions(user_id)
        return {"ok": True, "user": auth_mod.public_user(db.get_user(user_id))}

    @app.get("/api/admin/invites")
    def api_admin_list_invites():
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        return {"invites": db.list_invites()}

    @app.post("/api/admin/invites")
    def api_admin_create_invite(req: Request, body: dict[str, Any] = Body(default={})):
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        role = str(body.get("role") or "member").strip().lower()
        if role not in auth_mod.VALID_ROLES:
            raise _bad("角色只能是 admin 或 member", 400)
        try:
            max_uses = max(1, min(200, int(body.get("max_uses", 1))))
            days = max(0, min(365, int(body.get("expires_days", 7))))
            quota = max(0, int(body.get("daily_full_quota", default_daily_quota())))
        except (TypeError, ValueError):
            raise _bad("邀请码参数必须为有效整数", 400) from None
        note = str(body.get("note") or "").strip()[:120]
        expires = time.time() + days * 86400 if days > 0 else None
        me = _current_user(req)
        inv = db.create_invite(
            code=auth_mod.new_invite_code(),
            role=role,
            daily_full_quota=quota,
            max_uses=max_uses,
            note=note,
            created_by=me["username"] if me else "",
            expires=expires,
        )
        return {"ok": True, "invite": inv}

    @app.delete("/api/admin/invites/{code}")
    def api_admin_delete_invite(code: str):
        if not auth_on:
            raise _bad("当前未启用用户认证", 400)
        if not db.delete_invite(code):
            raise _bad("找不到该邀请码", 404)
        return {"ok": True}

    @app.get("/api/harnesses")
    def api_harnesses(refresh: bool = False):
        return harnesses_info(force=refresh)

    @app.get("/api/benchmarks")
    def api_benchmarks():
        return {"samples": list_benchmarks(root_repo)}

    # ------------------------------------------------------------ Jobs CRUD & Lifecycle
    @app.get("/api/jobs")
    def api_list_jobs(req: Request, scope: str = Query(default="mine")):
        if auth_on:
            user = _current_user(req)
            if scope == "all" and user and user["role"] == "admin":
                rows = db.list_jobs()
            else:
                rows = db.list_jobs(owner_id=user["id"] if user else "")
        else:
            rows = db.list_jobs()
        return [summarize_job(r) for r in rows]

    @app.post("/api/jobs")
    async def api_create_job(req: Request):
        user = _current_user(req)
        ctype = (req.headers.get("content-type") or "").lower()
        upload_file = None
        if "multipart/form-data" in ctype or "application/x-www-form-urlencoded" in ctype:
            form = await req.form()
            fields = {k: v for k, v in form.items() if not hasattr(v, "file")}
            upload_file = form.get("file") if hasattr(form.get("file"), "file") else None
        else:
            try:
                fields = await req.json()
                if not isinstance(fields, dict):
                    raise _bad("请求体必须为 JSON 对象")
            except HTTPException:
                raise
            except Exception:
                raise _bad("无法解析请求内容") from None

        mode = str(fields.get("mode") or "full").strip()
        if mode not in VALID_MODES:
            raise _bad(f"不支持的核查模式：{mode}")

        harness = str(fields.get("harness") or "").strip()
        if mode != "full":
            harness = "program_only"
        elif not harness:
            harness = harnesses_info()["default_harness"]
        if harness not in VALID_HARNESSES:
            raise _bad(f"不支持的 Harness：{harness}")
        if harness not in _effective_allowed_harnesses():
            raise _bad(f"当前服务未开放该引擎：{harness}")

        model = str(fields.get("model") or "").strip()[:120]
        online = _as_bool(fields.get("online"), default=True)
        use_precomputed = _as_bool(fields.get("use_precomputed"), default=False)
        custom_title = str(fields.get("title") or "").strip()[:300]
        benchmark_id = str(fields.get("benchmark_id") or "").strip()

        if upload_file is None and not benchmark_id:
            raise _bad("请上传论文 PDF 或选择一个基准/样例论文")

        _check_user_job_limits(user, mode=mode, precomputed=use_precomputed and bool(benchmark_id))

        owner_id = user["id"] if (auth_on and user) else ""

        jid = secrets.token_hex(6)
        jdir = jobs_root / jid
        jdir.mkdir(parents=True, exist_ok=True)
        dst_pdf = jdir / "paper.pdf"

        precomputed_dir: Path | None = None
        source = "upload"
        filename = "paper.pdf"

        try:
            if upload_file is not None:
                filename = os.path.basename(getattr(upload_file, "filename", None) or "paper.pdf")[:160]
                size = 0
                with open(dst_pdf, "wb") as out_fh:
                    while chunk := await upload_file.read(1 << 20):
                        size += len(chunk)
                        if size > MAX_PDF_BYTES:
                            raise _bad("PDF 超过 80 MB 上限，请压缩后再上传", 413)
                        out_fh.write(chunk)
                if size == 0:
                    raise _bad("上传的文件为空")
            else:
                try:
                    src_pdf, pre_dir, src_label = resolve_benchmark_entry(benchmark_id, root_repo)
                except FileNotFoundError as exc:
                    raise _bad(str(exc), 404) from None
                except ValueError as exc:
                    raise _bad(str(exc), 400) from None
                shutil.copyfile(src_pdf, dst_pdf)
                filename = src_pdf.name
                source = src_label
                if use_precomputed and pre_dir is not None:
                    precomputed_dir = pre_dir

            meta = inspect_pdf(dst_pdf, filename)
            now = time.time()

            if precomputed_dir is not None:
                for fname in (
                    "report.json",
                    "locate.json",
                    "locate_meta.json",
                    "live.json",
                    "progress.json",
                    "signals.json",
                    "review.json",
                ):
                    src_f = precomputed_dir / fname
                    if src_f.is_file():
                        shutil.copyfile(src_f, jdir / fname)
                dims = render_page_images(dst_pdf, jdir)
                rep = _read_json(jdir / "report.json")
                if rep:
                    enrich_locate_file(dst_pdf, jdir, rep)
                pg = _read_json(jdir / "progress.json") or {}
                pg["pages"] = dims
                pg["stage"] = "done"
                pg["percent"] = 100
                pg.setdefault("started", now)
                pg.setdefault("finished", now)
                atomic_write_json(jdir / "progress.json", pg)

                pre_title = custom_title or (str((rep or {}).get("title") or "").strip()) or meta["title"]
                pre_model = str((rep or {}).get("llm") or "")
                db.create_job(
                    {
                        "id": jid,
                        "title": pre_title,
                        "filename": filename,
                        "pdf_sha256": meta["sha256"],
                        "pages": meta["pages"],
                        "scanned_warning": meta["scanned_warning"],
                        "source": "precomputed",
                        "benchmark_id": benchmark_id,
                        "mode": "full" if pre_model and pre_model != "none" else "program_only",
                        "harness": "precomputed",
                        "model": pre_model,
                        "online": not bool((rep or {}).get("offline", True)),
                        "state": "done",
                        "stage": "done",
                        "created": now,
                        "started": now,
                        "finished": now,
                        "error": "",
                        "owner_id": owner_id,
                    }
                )
            else:
                db.create_job(
                    {
                        "id": jid,
                        "title": custom_title or ("\u200b" + meta["title"]),
                        "filename": filename,
                        "pdf_sha256": meta["sha256"],
                        "pages": meta["pages"],
                        "scanned_warning": meta["scanned_warning"],
                        "source": source,
                        "benchmark_id": benchmark_id,
                        "mode": mode,
                        "harness": harness,
                        "model": model,
                        "online": online,
                        "state": "queued",
                        "stage": "queued",
                        "created": now,
                        "started": None,
                        "finished": None,
                        "error": "",
                        "owner_id": owner_id,
                    }
                )
        except Exception:
            shutil.rmtree(jdir, ignore_errors=True)
            raise

        row = db.get_job(jid)
        return {"id": jid, "job": summarize_job(row)}

    @app.get("/api/jobs/{job_id}")
    def api_get_job(job_id: str, req: Request):
        ws = _workspace_or_404(job_id, req)
        return {**ws, "sign_state": report.sign_state(ws, _signature(job_id))}

    @app.get("/api/jobs/{job_id}/events")
    async def api_job_events(job_id: str, req: Request):
        jdir, _ = require_job(job_id, req)

        def _fmt(event: str, data_obj: Any) -> str:
            return f"event: {event}\ndata: {json.dumps(data_obj, ensure_ascii=False)}\n\n"

        async def stream():
            last_pg_sig = ""
            last_live_sig = ""
            sent_log_count = 0
            last_beat = time.monotonic()

            while True:
                if await req.is_disconnected():
                    break
                cur = db.get_job(job_id)
                if not cur:
                    yield _fmt("error", {"error": "任务已被删除"})
                    break

                summary = summarize_job(cur)
                pg = _read_json(jdir / "progress.json") or {
                    "stage": summary["stage"],
                    "percent": 100 if summary["state"] == "done" else 0,
                    "pages": [],
                    "steps": [],
                    "agent": {"state": "wait", "act": "", "seconds": 0},
                }
                if isinstance(pg.get("steps"), list):
                    pg = {**pg, "steps": [s for s in pg["steps"] if s.get("id") not in RETIRED_CHECKS]}
                pg["now"] = time.time()
                pg_sig = json.dumps(
                    [summary["state"], summary["stage"], pg.get("percent"), len(pg.get("pages") or []), pg.get("steps"), pg.get("agent")],
                    ensure_ascii=False,
                )
                if pg_sig != last_pg_sig:
                    last_pg_sig = pg_sig
                    yield _fmt("progress", {"job": summary, "progress": pg})

                all_logs = _tail_lines(jdir / "worker.log", 500)
                if len(all_logs) > sent_log_count:
                    new_lines = all_logs[sent_log_count:]
                    sent_log_count = len(all_logs)
                    yield _fmt("log", {"lines": new_lines})

                live = _read_json(jdir / "live.json", []) or []
                live_sig = json.dumps([x.get("fingerprint") for x in live])
                if live and live_sig != last_live_sig:
                    last_live_sig = live_sig
                    yield _fmt("finding", {"live": live})

                if summary["state"] == "done":
                    yield _fmt("done", {"job": summary})
                    break
                if summary["state"] in ("failed", "cancelled"):
                    yield _fmt("error", {"job": summary, "error": summary["error"] or "任务未完成"})
                    break

                now_mono = time.monotonic()
                if now_mono - last_beat >= 10.0:
                    last_beat = now_mono
                    yield ": heartbeat\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/jobs/{job_id}/cancel")
    def api_cancel_job(job_id: str, req: Request):
        _, row = require_job(job_id, req)
        with state_lock:
            if row["state"] == "queued":
                db.update_job(job_id, state="cancelled", stage="cancelled", finished=time.time(), error="任务已取消")
            elif row["state"] == "running":
                cancelled_jobs.add(job_id)
                proc = procs.get(job_id)
                if proc is not None:
                    _kill_proc_group(proc)
                db.update_job(job_id, state="cancelled", stage="cancelled", finished=time.time(), error="任务已取消")
        return {"ok": True, "job": summarize_job(db.get_job(job_id))}

    @app.post("/api/jobs/{job_id}/retry")
    def api_retry_job(job_id: str, req: Request, body: dict[str, Any] | None = Body(default=None)):
        jdir, row = require_job(job_id, req)
        if row["state"] in ("queued", "running"):
            raise _bad("任务正在队列或执行中，请先取消后再重试")

        b = body or {}
        mode = str(b.get("mode") or row["mode"]).strip()
        if mode not in VALID_MODES:
            raise _bad(f"不支持的核查模式：{mode}")
        harness = str(b.get("harness") or row["harness"]).strip()
        if mode != "full":
            harness = "program_only"
        elif harness == "precomputed" or harness not in VALID_HARNESSES:
            harness = harnesses_info()["default_harness"]
        if harness not in _effective_allowed_harnesses():
            raise _bad(f"当前服务未开放该引擎：{harness}")
        _check_user_job_limits(_current_user(req), mode=mode)
        model = str(b["model"]).strip()[:120] if "model" in b and b["model"] is not None else row["model"]
        online = _as_bool(b.get("online"), default=True)

        for fname in (
            "report.json",
            "live.json",
            "locate.json",
            "locate_meta.json",
            "review.json",
            "paper_lines.txt",
            "error.txt",
            "result.json",
            "worker.log",
        ):
            (jdir / fname).unlink(missing_ok=True)
        db.update_job(
            job_id,
            mode=mode,
            harness=harness,
            model=model,
            online=int(online),
            state="queued",
            stage="queued",
            started=None,
            finished=None,
            error="",
        )
        return {"ok": True, "job": summarize_job(db.get_job(job_id))}

    @app.post("/api/jobs/{job_id}/fallback-export")
    def api_fallback_export(job_id: str, req: Request):
        jdir, row = require_job(job_id, req)
        if row["state"] in ("queued", "running"):
            raise _bad("任务尚未结束，请等待或先取消")
        sig_path = jdir / "signals.json"
        pdf_path = jdir / "paper.pdf"
        if not sig_path.is_file():
            raise _bad("未找到程序扫描信号 signals.json，无法降级导出", 409)

        dims = render_page_images(pdf_path, jdir)
        rep = run_program_export(pdf_path, jdir, sig_path, review_path=None)
        pg = _read_json(jdir / "progress.json") or {}
        pg["pages"] = dims
        pg["stage"] = "done"
        pg["percent"] = 100
        pg["finished"] = time.time()
        atomic_write_json(jdir / "progress.json", pg)

        updates: dict[str, Any] = {
            "state": "done",
            "stage": "done",
            "mode": "program_only",
            "finished": time.time(),
            "error": "",
        }
        if row["title"].startswith("\u200b") and rep.get("title"):
            updates["title"] = str(rep["title"])[:300]
        db.update_job(job_id, **updates)
        return {"ok": True, "job": summarize_job(db.get_job(job_id))}

    @app.delete("/api/jobs/{job_id}")
    def api_delete_job(job_id: str, req: Request):
        jdir, _ = require_job(job_id, req)
        with state_lock:
            cancelled_jobs.add(job_id)
            proc = procs.pop(job_id, None)
            if proc is not None:
                _kill_proc_group(proc)
            for (jid, mid), cproc in list(chats.items()):
                if jid == job_id:
                    chats.pop((jid, mid), None)
                    chat_owners.pop((jid, mid), None)
                    _kill_proc_group(cproc)
        db.delete_job(job_id)
        shutil.rmtree(jdir, ignore_errors=True)
        return {"ok": True}

    # ------------------------------------------------------------ Triage
    @app.post("/api/jobs/{job_id}/triage")
    def api_triage(job_id: str, req: Request, body: dict[str, Any] = Body()):
        require_job(job_id, req)
        fp = str(body.get("fingerprint") or "").strip()
        if not fp or len(fp) > 64:
            raise _bad("缺少有效的问题 fingerprint")
        status = str(body.get("status") or "open").strip()
        if status not in VALID_TRIAGE:
            raise _bad(f"状态只能是 {' / '.join(VALID_TRIAGE)}")
        note = str(body.get("note") or "").strip()[:2000]
        if status == "dismissed" and not note:
            raise _bad("标为误报需要写明理由")
        raw = db.set_triage(job_id, fp, status, note)
        triage = {k: {**v, "ts": v["updated"]} for k, v in raw.items()}
        return {"ok": True, "triage": triage}

    # ------------------------------------------------------------ Report signature
    def _signature(job_id: str) -> dict[str, Any] | None:
        return (db.get_attest(job_id) or {}).get("report_sign")

    def _set_signature(job_id: str, sign: dict[str, Any] | None) -> None:
        db.set_attest(job_id, {**(db.get_attest(job_id) or {}), "report_sign": sign})

    def _workspace_or_404(job_id: str, req: Request) -> dict[str, Any]:
        _, row = require_job(job_id, req)
        return build_workspace(row)

    @app.get("/api/jobs/{job_id}/sign")
    def api_get_sign(job_id: str, req: Request):
        ws = _workspace_or_404(job_id, req)
        sign = _signature(job_id)
        return {"sign_state": report.sign_state(ws, sign), "image": (sign or {}).get("image")}

    @app.post("/api/jobs/{job_id}/sign")
    def api_sign(job_id: str, req: Request, body: dict[str, Any] = Body()):
        ws = _workspace_or_404(job_id, req)
        try:
            sign = report.make_signature(ws, body.get("image"))
        except ValueError as e:
            raise _bad(str(e)) from e
        _set_signature(job_id, sign)
        return {"sign_state": "valid"}

    @app.delete("/api/jobs/{job_id}/sign")
    def api_unsign(job_id: str, req: Request):
        _workspace_or_404(job_id, req)
        _set_signature(job_id, None)
        return {"sign_state": "none"}

    # ------------------------------------------------------------ Assets & Exports
    @app.get("/api/jobs/{job_id}/pages/{page_num}.jpg")
    def api_page_image(job_id: str, page_num: int, req: Request):
        if page_num < 1 or page_num > MAX_PDF_PAGES:
            raise _bad("页码超出范围", 404)
        jdir, _ = require_job(job_id, req)
        img = jdir / f"p{page_num}.jpg"
        if not img.is_file():
            raise _bad("该页图像尚未生成或不存在", 404)
        return FileResponse(img, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/jobs/{job_id}/search")
    def api_search(job_id: str, req: Request, q: str = ""):
        """Full-text search in the original PDF (the viewer shows page images, which the browser cannot search).
        Rects are normalized to the displayed (rotated) page, the same convention as locate.json."""
        jdir, _ = require_job(job_id, req)
        q = re.sub(r"\s+", " ", q or "").strip()[:100]
        pdf = jdir / "paper.pdf"
        if not q or not pdf.is_file():
            return {"q": q, "hits": [], "truncated": False}
        st = pdf.stat()
        text = _text_map(str(pdf), st.st_mtime_ns, st.st_size)
        spans, truncated = text.search(q)
        hits: list[dict[str, Any]] = []
        for a, b in spans:
            first, last = text.lines[text.chars[a][1]], text.lines[text.chars[b - 1][1]]
            before = text.text([(max(first.a, a - 60), a)])
            after = text.text([(b, min(last.b, b + 60))])
            snippet = re.sub(r"\s+", " ", f"{before} {text.text([(a, b)])} {after}").strip()
            for page, rects in text.rects([(a, b)])[:1]:
                hits.append({"page": page + 1, "rect": rects[0], "rects": rects, "snippet": snippet})
        return {"q": q, "hits": hits, "truncated": truncated}

    @app.get("/api/jobs/{job_id}/paper.pdf")
    def api_paper_pdf(job_id: str, req: Request):
        jdir, row = require_job(job_id, req)
        pdf = jdir / "paper.pdf"
        if not pdf.is_file():
            raise _bad("找不到 PDF 文件", 404)
        safe_stem = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_\-]+", "_", row["title"].lstrip("\u200b"))[:60].strip("_") or "paper"
        return FileResponse(pdf, media_type="application/pdf", filename=f"{safe_stem}.pdf")

    @app.get("/api/jobs/{job_id}/export")
    def api_export(job_id: str, req: Request, format: str = Query(default="html"), inline: bool = False, print: bool = False):
        ws = _workspace_or_404(job_id, req)
        if not ws.get("report"):
            raise _bad("报告尚未生成，无法导出", 409)
        fmt = format.strip().lower()
        if fmt == "json":
            content, media = export_json(ws), "application/json"
        elif fmt == "md":
            content, media = export_markdown(ws).encode("utf-8"), "text/markdown"
        elif fmt == "html":
            content, media = report.render_html(ws, _signature(job_id), autoprint=print).encode("utf-8"), "text/html"
        elif fmt == "pdf":
            pdf = report.render_pdf(report.render_html(ws, _signature(job_id)))
            if pdf is None:
                raise _bad("本机没有可用的 Chrome 或 Edge", 501)
            content, media = pdf, "application/pdf"
        else:
            raise _bad("导出格式仅支持 pdf、html、md 或 json")
        stem = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_\-]+", "_", ws["job"]["title"])[:50].strip("_") or job_id
        disp = "inline" if inline and fmt in ("html", "pdf") else "attachment"
        return Response(
            content=content,
            media_type=media if fmt == "pdf" else f"{media}; charset=utf-8",
            headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(f'{stem}_核查报告.{fmt}')}"},
        )

    # ------------------------------------------------------------ Follow-up Q&A Chat (Multi-Session)
    def _chat_thread(job_id: str, session_id: str | None = None) -> dict[str, Any]:
        jdir = jobs_root / job_id
        sessions_raw = db.list_chat_sessions(job_id)
        session_ids = {s["id"] for s in sessions_raw}
        if session_id and session_id in session_ids:
            active_sid = session_id
        elif sessions_raw:
            active_sid = sessions_raw[0]["id"]
        else:
            active_sid = None

        msgs = []
        if active_sid is not None:
            for m in db.list_chat(job_id, active_sid):
                item = {
                    "id": m["id"],
                    "session_id": m.get("session_id", active_sid),
                    "role": m["role"],
                    "text": m["text"],
                    "act": "",
                    "fp": m["fp"],
                    "fp_title": m["fp_title"],
                    "state": m["state"],
                    "ts": m["ts"],
                }
                if m["state"] == "running":
                    live_o = _read_json(jdir / "chat" / f"{m['id']}.json", {}) or {}
                    item["text"] = live_o.get("text", "")
                    item["act"] = live_o.get("act", "")
                msgs.append(item)

        sessions = [
            {
                "id": s["id"],
                "title": s["title"],
                "message_count": int(s["message_count"]),
                "created": s["created"],
                "updated": s["updated"],
            }
            for s in sessions_raw
        ]
        return {
            "session_id": active_sid,
            "sessions": sessions,
            "messages": msgs,
            "available": bool(harnesses_info().get("chat_available")),
        }

    @app.get("/api/jobs/{job_id}/chat")
    def api_chat_get(job_id: str, req: Request, session_id: str | None = Query(default=None)):
        require_job(job_id, req)
        return _chat_thread(job_id, session_id)

    @app.post("/api/jobs/{job_id}/chat/sessions")
    def api_chat_create_session(job_id: str, req: Request, body: dict[str, Any] | None = Body(default=None)):
        require_job(job_id, req)
        title = str((body or {}).get("title") or "").strip()[:60] or "新对话"
        sess = db.create_chat_session(job_id, title=title)
        return _chat_thread(job_id, sess["id"])

    @app.delete("/api/jobs/{job_id}/chat/sessions/{session_id}")
    def api_chat_delete_session(job_id: str, session_id: str, req: Request):
        require_job(job_id, req)
        if not db.get_chat_session(job_id, session_id):
            raise _bad("找不到该对话会话", 404)
        with state_lock:
            for m in db.all(
                "SELECT id FROM chat_messages WHERE job_id=? AND session_id=? AND state='running'",
                job_id,
                session_id,
            ):
                proc = chats.pop((job_id, m["id"]), None)
                chat_owners.pop((job_id, m["id"]), None)
                if proc is not None:
                    _kill_proc_group(proc)
            db.delete_chat_session(job_id, session_id)
        return _chat_thread(job_id)

    @app.post("/api/jobs/{job_id}/chat")
    def api_chat_post(job_id: str, req: Request, body: dict[str, Any] = Body()):
        jdir, row = require_job(job_id, req)
        user = _current_user(req)
        question = str(body.get("text") or "").strip()
        if not question or len(question) > 4000:
            raise _bad("请输入问题（1–4000 字）")

        hinfo = harnesses_info()
        if not hinfo.get("chat_available"):
            raise _bad("当前未配置可用的 AI Harness，无法开启问问 AI 对话", 503)

        ws = build_workspace(row)
        if not ws.get("report"):
            raise _bad("请等待核查完成后再发起对话", 409)

        with state_lock:
            req_sid = str(body.get("session_id") or "").strip() or None
            if req_sid:
                sess = db.get_chat_session(job_id, req_sid)
                if not sess:
                    raise _bad("找不到该对话会话", 404)
            else:
                existing = db.list_chat_sessions(job_id)
                sess = existing[0] if existing else db.create_chat_session(job_id)
            sid = sess["id"]

            if db.one("SELECT 1 FROM chat_messages WHERE job_id=? AND session_id=? AND state='running'", job_id, sid):
                raise _bad("上一条提问正在回答中，请稍候或先点击停止", 409)
            if len(chats) >= MAX_CHATS:
                raise _bad("当前并发提问数已满，请稍后再试", 429)
            if auth_on and user and user["role"] != "admin" and any(oid == user["id"] for oid in chat_owners.values()):
                raise _bad("您有一条提问正在回答中，请稍候完成后再继续提问", 429)

            fp = str(body.get("fingerprint") or "").strip() or None
            finding = (
                next((f for f in ws["findings"] + ws.get("verify_items", []) + ws.get("ai_excluded", []) if f["fingerprint"] == fp), None)
                if fp
                else None
            )
            page_hint = body.get("page")

            full_prompt = build_prompt(
                ws,
                page_texts(jdir / "paper.pdf"),
                question,
                finding=finding,
                page=int(page_hint) if str(page_hint or "").isdigit() else None,
                history=db.list_chat(job_id, sid),
            )
            allowed_ai = tuple(h for h in _effective_allowed_harnesses() if h != "program_only")
            req_harness = str(body.get("harness") or "").strip()
            if not req_harness or req_harness not in allowed_ai:
                req_harness = row["harness"] if row["harness"] in allowed_ai else hinfo["default_harness"]
            req_model = str(body.get("model") or row["model"] or "").strip()

            auto_title = " ".join(question.split())[:24] if sess.get("title") == "新对话" else None
            db.touch_chat_session(sid, title=auto_title)

            now = time.time()
            db.insert_id(
                "INSERT INTO chat_messages(job_id, session_id, role, text, fp, fp_title, state, ts) VALUES(?,?,?,?,?,?,?,?)",
                job_id,
                sid,
                "user",
                question,
                finding["fingerprint"] if finding else None,
                finding["title"] if finding else None,
                "done",
                now,
            )
            ai_mid = db.insert_id(
                "INSERT INTO chat_messages(job_id, session_id, role, text, fp, fp_title, state, ts) VALUES(?,?,?,?,?,?,?,?)",
                job_id,
                sid,
                "ai",
                "",
                finding["fingerprint"] if finding else None,
                finding["title"] if finding else None,
                "running",
                now,
            )

            cdir = jdir / "chat"
            cdir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                cdir / f"{ai_mid}.in.json",
                {
                    "harness": req_harness,
                    "model": req_model,
                    "prompt": full_prompt,
                    "repo_root": str(root_repo),
                },
            )
            py_bin = resolve_python(root_repo)
            env = {
                **os.environ,
                "OMP_NUM_THREADS": "2",
                "PYTHONPATH": str(root_repo) + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""),
            }
            log_fh = open(cdir / "chat.log", "a", encoding="utf-8")
            try:
                proc = subprocess.Popen(
                    [py_bin, "-m", "web.chat", str(jdir), str(ai_mid)],
                    stdout=log_fh,
                    stderr=log_fh,
                    cwd=str(root_repo),
                    env=env,
                    start_new_session=True,
                )
            finally:
                log_fh.close()
            chats[(job_id, ai_mid)] = proc
            if auth_on and user:
                chat_owners[(job_id, ai_mid)] = user["id"]

        return _chat_thread(job_id, sid)

    @app.post("/api/jobs/{job_id}/chat/stop")
    def api_chat_stop(job_id: str, req: Request, body: dict[str, Any] | None = Body(default=None)):
        require_job(job_id, req)
        req_sid = str((body or {}).get("session_id") or "").strip() or None
        with state_lock:
            if req_sid:
                running_rows = db.all(
                    "SELECT id FROM chat_messages WHERE job_id=? AND session_id=? AND state='running'",
                    job_id,
                    req_sid,
                )
            else:
                running_rows = db.all(
                    "SELECT id FROM chat_messages WHERE job_id=? AND state='running'",
                    job_id,
                )
            for m in running_rows:
                proc = chats.pop((job_id, m["id"]), None)
                chat_owners.pop((job_id, m["id"]), None)
                if proc is not None:
                    _kill_proc_group(proc)
                db.run("UPDATE chat_messages SET state='stopped', text='已停止回答' WHERE id=?", m["id"])
        return _chat_thread(job_id, req_sid)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def api_not_found(rest: str):
        raise _bad(f"未知接口：/api/{rest}", 404)

    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

    return app


def serve(
    data_dir: Path | str | None = None,
    host: str = "127.0.0.1",
    port: int = 8800,
    workers: int = 2,
    auth_enabled: bool | None = None,
    enabled_harnesses: Iterable[str] | None = None,
) -> None:
    import uvicorn

    load_local_env(REPO_ROOT)
    eff_auth = auth_enabled_from_env() if auth_enabled is None else bool(auth_enabled)
    eff_harnesses = enabled_harnesses if enabled_harnesses is not None else enabled_harnesses_from_env()
    app = create_app(
        data_dir=data_dir,
        workers=workers,
        auth_enabled=eff_auth,
        enabled_harnesses=eff_harnesses,
        local_only=not eff_auth and host.strip().lower() in LOCAL_NAMES,
    )
    shown_host = "127.0.0.1" if host == "0.0.0.0" else host
    print(f"Preflight: http://{shown_host}:{port} (bind={host})", flush=True)
    print(f"Data directory: {app.state.data_dir}", flush=True)
    print(f"Auth mode: {'ENABLED (multi-user)' if app.state.auth_enabled else 'DISABLED (local single-user)'}", flush=True)
    if not dblp_status()[0]:
        print("Reference lookup is slower without the DBLP index. To install it: uv run preflight dblp", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")
