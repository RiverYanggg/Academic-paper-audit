"""Background audit worker: `python -m web.worker <job_dir>`.

Touches only files inside <job_dir> (never SQLite), writing atomic progress/live/report JSONs
and streaming log lines to worker.log so SSE clients see live execution state.
"""
from __future__ import annotations

import json
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .config import MAX_PDF_PAGES, REPO_ROOT, SKILL_SCRIPTS, load_local_env, redact_secrets

if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

_FILE_LOCK = threading.Lock()


def atomic_write_json(path: Path, obj: Any) -> None:
    with _FILE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)


def append_log(log_path: Path, line: str) -> None:
    clean = redact_secrets(str(line)).rstrip("\r\n")
    if not clean:
        return
    ts = time.strftime("%H:%M:%S")
    with _FILE_LOCK:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {clean}\n")
            fh.flush()


def safe_locate_finding(ix: Any, finding: dict[str, Any]) -> list[dict[str, Any]]:
    """Locate a finding on PDF pages, fixing auditcore.locate_review's 1-indexed page bug."""
    from auditcore.locate import _n, locate, locate_review

    loc = str(finding.get("location") or "")
    ev = str(finding.get("evidence") or "")
    out: list[dict[str, Any]] = []

    m = re.search(r"p\.(\d+)", loc)
    if m:
        idx0 = int(m.group(1)) - 1
        if 0 <= idx0 < len(ix.pages):
            for tag, num in re.findall(r"(?i)(图|表|\bfig(?:ure)?\.?|\btable)\s*([A-Z]?\d+(?:\.\d+)?)", loc):
                kind = "Table" if tag.lower() in ("表", "table") else "Figure"
                box = ix.graphic(idx0, kind, num)
                if box and box not in out:
                    out.append(box)
            # Match explicit 原文「…」 / 对照「…」 first
            for q_idx, q in enumerate(re.findall(r"(?:原文|对照)「(.+?)」(?=\n|$)", ev, re.S)):
                hit = ix.find(q, idx0 if q_idx == 0 else None)
                if hit:
                    item = {**hit, "role": "ab"[min(q_idx, 1)]}
                    if item not in out:
                        out.append(item)
            # Fallback to general quoted phrases on the stated page (fixing hit['page'] == idx0 + 1)
            if not any(o.get("role") in ("a", "b") for o in out):
                page_txt = ix.pages[idx0][0]
                for quote in re.findall(r"[「“\"《]([^」”\"》\n]{8,200})[」”\"》]", ev):
                    qn = _n(quote)
                    if len(qn) >= 8 and page_txt.count(qn) >= 1:
                        hit = ix.find(quote, idx0)
                        if hit and hit["page"] == idx0 + 1:
                            out.append({**hit, "role": "a"})
                            break
    if out:
        return out
    try:
        return locate_review(ix, finding) or locate(ix, dict(finding, check="logic.agent")) or []
    except Exception:
        return []


def render_page_images(pdf_path: Path, out_dir: Path, progress_cb=None) -> list[list[int]]:
    """Render PDF pages to p{i}.jpg (idempotent) and return [[width, height], ...]."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        if len(doc) > MAX_PDF_PAGES:
            raise ValueError(f"PDF 有 {len(doc)} 页，超过 {MAX_PDF_PAGES} 页上限")
        dims: list[list[int]] = []
        for i, page in enumerate(doc, 1):
            w, h = round(page.rect.width), round(page.rect.height)
            dims.append([w, h])
            jpg = out_dir / f"p{i}.jpg"
            if not jpg.is_file():
                zoom = min(2.0, 1500.0 / max(1.0, page.rect.width))
                page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).save(str(jpg), jpg_quality=82)
            if progress_cb and (i % 4 == 0 or i == len(doc)):
                progress_cb(dims, i, len(doc))
        return dims
    finally:
        doc.close()


def enrich_locate_file(pdf_path: Path, out_dir: Path, report_data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Recompute/fill missing locate bounding boxes with safe_locate_finding."""
    from auditcore.context import Paper
    from auditcore.locate import Index

    loc_path = out_dir / "locate.json"
    existing: dict[str, list[dict[str, Any]]] = {}
    if loc_path.is_file():
        try:
            existing = json.loads(loc_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    paper = Paper(pdf=pdf_path.resolve())
    ix = Index(paper)
    updated: dict[str, list[dict[str, Any]]] = {}
    for chk in report_data.get("checks", []):
        for f in chk.get("findings", []):
            fp = f["fingerprint"]
            rects = existing.get(fp)
            if not rects:
                try:
                    rects = safe_locate_finding(ix, f)
                except Exception:
                    rects = []
            updated[fp] = rects or []

    atomic_write_json(loc_path, updated)
    return updated


def run_program_export(pdf_path: Path, out_dir: Path, signals_path: Path | None = None, review_path: Path | None = None) -> dict[str, Any]:
    """Invoke skill export.py in-process to build report.json, live.json, locate.json, progress.json."""
    from export import export as skill_export

    signals = json.loads(signals_path.read_text(encoding="utf-8")) if signals_path and signals_path.is_file() else {}
    review = json.loads(review_path.read_text(encoding="utf-8")) if review_path and review_path.is_file() else None
    rep = skill_export(pdf_path.resolve(), signals, review, out_dir, pages=False)
    boxes = enrich_locate_file(pdf_path, out_dir, rep)

    # Refresh live.json with enriched locate boxes
    from auditcore.models import Severity

    live = []
    for c in rep.get("checks", []):
        for f in c.get("findings", []):
            if Severity[f["severity"]] >= Severity.MEDIUM:
                live.append({**f, "locate": boxes.get(f["fingerprint"], [])})
    atomic_write_json(out_dir / "live.json", live)
    return rep


def run_job(job_dir: Path) -> int:
    cfg = json.loads((job_dir / "job_config.json").read_text(encoding="utf-8"))
    repo_root = Path(cfg.get("repo_root") or REPO_ROOT).resolve()
    load_local_env(repo_root)

    pdf_path = (job_dir / "paper.pdf").resolve()
    mode = str(cfg.get("mode") or "full")
    harness = str(cfg.get("harness") or "program_only")
    model = str(cfg.get("model") or "")
    online = bool(cfg.get("online", True))
    cache_db = cfg.get("cache_db") or ""
    log_path = job_dir / "worker.log"
    progress_path = job_dir / "progress.json"
    live_path = job_dir / "live.json"
    signals_path = job_dir / "signals.json"

    cancel_event = threading.Event()

    def _on_term(_sig, _frame):
        cancel_event.set()
        append_log(log_path, "收到取消信号，正在停止任务…")

    signal.signal(signal.SIGTERM, _on_term)

    started = time.time()
    is_full = mode == "full" and harness != "program_only"
    pg: dict[str, Any] = {
        "stage": "render_pages",
        "percent": 2,
        "started": started,
        "finished": None,
        "pages": [],
        "steps": [],
        "agent": {"state": "wait" if is_full else "skipped", "act": "", "seconds": 0},
    }
    live: list[dict[str, Any]] = []
    atomic_write_json(progress_path, pg)
    atomic_write_json(live_path, live)
    append_log(log_path, f"任务启动：mode={mode}, harness={harness}, model={model or 'default'}, online={online}")

    # Stage 1: Render PDF page images
    append_log(log_path, "阶段 1/4：渲染 PDF 页面图像…")

    def _on_pages(dims: list[list[int]], cur: int, total: int):
        pg["pages"] = dims
        pg["percent"] = min(15, 2 + int(13 * cur / max(1, total)))
        atomic_write_json(progress_path, pg)

    dims = render_page_images(pdf_path, job_dir, progress_cb=_on_pages)
    pg["pages"] = dims
    pg["percent"] = 15
    atomic_write_json(progress_path, pg)
    append_log(log_path, f"已渲染 {len(dims)} 页图像。")

    if cancel_event.is_set():
        pg["stage"] = "cancelled"
        pg["finished"] = time.time()
        atomic_write_json(progress_path, pg)
        atomic_write_json(job_dir / "result.json", {"state": "cancelled", "error": "任务已取消"})
        return 143

    # Stage 2: Deterministic Program Scan
    pg["stage"] = "program_scan"
    append_log(log_path, "阶段 2/4：运行确定性程序核验 (scan)…")

    from auditcore import prng
    from auditcore.context import Paper, Project
    from auditcore.locate import Index
    from auditcore.registry import in_scope, load_all
    from auditcore.runner import run_checks

    only = ["citation"] if mode == "citation_only" else None
    all_checks = load_all()
    sel = [
        c
        for c in all_checks.values()
        if in_scope(c.id, "pdf") and (not only or any(c.id.startswith(o) for o in only))
    ]
    pg["steps"] = [{"id": c.id, "name": c.name, "state": "wait", "n": 0, "note": ""} for c in sel]
    atomic_write_json(progress_path, pg)

    paper = Paper(pdf=pdf_path)
    prj = Project(paper, scope="pdf", workdir=job_dir, offline=not online)
    if cache_db:
        prj.config["cache_db"] = str(cache_db)
    prng.search.__kwdefaults__["workers"] = 2

    ix = Index(paper)
    scan_lock = threading.Lock()
    done_steps = [0]
    last_ev_flush = [0.0]
    total_steps = max(1, len(sel))
    scan_span = 30 if is_full else 75

    def _on_check_start(chk):
        with scan_lock:
            step = next((s for s in pg["steps"] if s["id"] == chk.id), None)
            if step is not None and step["state"] == "wait":
                step["state"] = "running"
                atomic_write_json(progress_path, pg)

    def _on_check_event(chk_id: str, payload: dict[str, Any]):
        msg = str(payload.get("message") or "").strip()
        if not msg:
            return
        now = time.time()
        should_flush = False
        with scan_lock:
            step = next((s for s in pg["steps"] if s["id"] == chk_id), None)
            if step is not None and step["state"] in ("wait", "running"):
                step["state"] = "running"
                step["note"] = msg[:180]
                if payload.get("log") or (now - last_ev_flush[0] >= 1.0):
                    last_ev_flush[0] = now
                    should_flush = True
                    pg_snap = json.loads(json.dumps(pg))
        if should_flush:
            atomic_write_json(progress_path, pg_snap)
        if payload.get("log"):
            append_log(log_path, f"  [{chk_id}] {msg}")

    def _on_check_done(chk, res):
        with scan_lock:
            done_steps[0] += 1
            step = next((s for s in pg["steps"] if s["id"] == chk.id), None)
            n_med = sum(1 for f in res.findings if int(f.severity) >= 2)
            if step is not None:
                step["state"] = res.status
                step["n"] = n_med
                step["note"] = res.note or ""
            pg["percent"] = 15 + int(scan_span * done_steps[0] / total_steps)
            have = {x["fingerprint"] for x in live}
            added = 0
            for f in res.findings:
                fd = f.to_dict()
                if int(f.severity) >= 2 and fd["fingerprint"] not in have:
                    try:
                        fd["locate"] = safe_locate_finding(ix, fd)
                    except Exception:
                        fd["locate"] = []
                    live.append(fd)
                    have.add(fd["fingerprint"])
                    added += 1
            if added:
                atomic_write_json(live_path, live)
            atomic_write_json(progress_path, pg)
        append_log(log_path, f"  [{res.status}] {chk.name} ({res.seconds:.1f}s, {n_med} 条中高等级线索)")

    scan_started = time.time()
    check_results = [
        c.to_dict()
        for c in run_checks(
            prj,
            only=only,
            progress=_on_check_done,
            on_start=_on_check_start,
            on_event=_on_check_event,
        )
    ]
    for c in check_results:
        st = c.get("stats") or {}
        if c["check"] == "citation.verify" and c["status"] == "ok" and any(
            st.get(k) for k in ("unverified_refs", "unparsed_refs", "id_unchecked_refs")
        ):
            c["status"] = "partial"
            step = next((s for s in pg["steps"] if s["id"] == "citation.verify"), None)
            if step is not None:
                step["state"] = "partial"

    signals_data = {
        "pdf": paper.sha256,
        "started": scan_started,
        "offline": prj.offline,
        "checks": check_results,
    }
    atomic_write_json(signals_path, signals_data)
    append_log(log_path, f"程序扫描完成，已保存 signals.json（共 {len(live)} 条中高等级程序候选）。")

    if cancel_event.is_set():
        pg["stage"] = "cancelled"
        pg["finished"] = time.time()
        atomic_write_json(progress_path, pg)
        atomic_write_json(job_dir / "result.json", {"state": "cancelled", "error": "任务已取消"})
        return 143

    # Stage 3: Agent Review (Full Mode)
    actual_model = model
    if is_full:
        pg["stage"] = "agent_review"
        pg["percent"] = 48
        pg["agent"] = {"state": "running", "act": f"正在调用 {harness} 通读论文与复核信号…", "seconds": 0}
        atomic_write_json(progress_path, pg)
        append_log(log_path, f"阶段 3/4：启动 {harness} Agent 通读与复核…")

        from harnesses.adapters import run_harness_audit

        agent_t0 = time.time()
        last_pg_flush = [0.0]

        def _on_harness_log(line: str):
            clean = redact_secrets(str(line)).strip()
            if not clean:
                return
            append_log(log_path, clean)
            now = time.time()
            if now - last_pg_flush[0] >= 1.2:
                last_pg_flush[0] = now
                pg["agent"]["act"] = clean[:140]
                pg["agent"]["seconds"] = round(now - agent_t0, 1)
                # Gentle asymptotic progress between 50% and 88% during agent review
                elapsed = now - agent_t0
                pg["percent"] = min(88, 50 + int(38 * (1.0 - 1.0 / (1.0 + elapsed / 90.0))))
                atomic_write_json(progress_path, pg)

        res = run_harness_audit(
            harness,
            pdf_path,
            job_dir,
            repo_root=repo_root,
            signals_path=signals_path,
            model=model or None,
            online=online,
            timeout_sec=int(cfg.get("timeout_sec") or 1200),
            on_log=_on_harness_log,
            cancel_event=cancel_event,
        )
        pg["agent"]["seconds"] = round(time.time() - agent_t0, 1)

        if cancel_event.is_set():
            pg["stage"] = "cancelled"
            pg["agent"]["state"] = "error"
            pg["finished"] = time.time()
            atomic_write_json(progress_path, pg)
            atomic_write_json(job_dir / "result.json", {"state": "cancelled", "error": "任务已取消"})
            return 143

        if not res.get("ok"):
            err = redact_secrets(str(res.get("error") or "Agent 审核失败"))
            pg["stage"] = "failed"
            pg["agent"]["state"] = "error"
            pg["agent"]["act"] = err[:200]
            pg["finished"] = time.time()
            atomic_write_json(progress_path, pg)
            (job_dir / "error.txt").write_text(err, encoding="utf-8")
            atomic_write_json(job_dir / "result.json", {"state": "failed", "error": err})
            append_log(log_path, f"Agent 审核失败：{err}")
            return 1

        actual_model = str(res.get("model") or model)
        pg["agent"]["state"] = "ok"
        pg["agent"]["act"] = "通读复核完成"
        append_log(log_path, f"Agent 通读完成（耗时 {pg['agent']['seconds']}s，模型 {actual_model or harness}）。")

    # Stage 4: Export & Enrich Locate
    pg["stage"] = "export"
    pg["percent"] = 92
    atomic_write_json(progress_path, pg)
    append_log(log_path, "阶段 4/4：生成结构化报告与原文高亮定位…")

    report_path = job_dir / "report.json"
    review_path = job_dir / "review.json"
    if not is_full or not report_path.is_file():
        rep = run_program_export(pdf_path, job_dir, signals_path, review_path if is_full and review_path.is_file() else None)
    else:
        rep = json.loads(report_path.read_text(encoding="utf-8"))
        boxes = enrich_locate_file(pdf_path, job_dir, rep)
        from auditcore.models import Severity

        final_live = []
        for c in rep.get("checks", []):
            for f in c.get("findings", []):
                if Severity[f["severity"]] >= Severity.MEDIUM:
                    final_live.append({**f, "locate": boxes.get(f["fingerprint"], [])})
        atomic_write_json(live_path, final_live)

    # Refresh final progress.json preserving full pages/steps/agent stats
    pg["stage"] = "done"
    pg["percent"] = 100
    pg["finished"] = time.time()
    pg["steps"] = [
        {
            "id": c["check"],
            "name": c["name"],
            "state": c["status"],
            "n": sum(1 for f in c.get("findings", []) if f.get("severity") in ("MEDIUM", "HIGH", "BLOCKER")),
            "note": c.get("note", ""),
        }
        for c in rep.get("checks", [])
        if c["check"] != "logic.agent"
    ]
    agent_chk = next((c for c in rep.get("checks", []) if c["check"] == "logic.agent"), None)
    if agent_chk:
        pg["agent"]["state"] = agent_chk.get("status", pg["agent"]["state"])
    atomic_write_json(progress_path, pg)

    title = str(rep.get("title") or "").strip()
    atomic_write_json(
        job_dir / "result.json",
        {"state": "done", "title": title, "model": actual_model or str(rep.get("llm") or ""), "error": ""},
    )
    append_log(log_path, "报告导出完成。")
    return 0


if __name__ == "__main__":
    jdir = Path(sys.argv[1]).resolve()
    try:
        rc = run_job(jdir)
        sys.exit(rc)
    except Exception as exc:
        import traceback

        msg = redact_secrets(str(exc) if isinstance(exc, (ValueError, FileNotFoundError)) else f"{type(exc).__name__}: {exc}")
        append_log(jdir / "worker.log", f"任务异常终止：{msg}")
        traceback.print_exc()
        (jdir / "error.txt").write_text(msg, encoding="utf-8")
        atomic_write_json(jdir / "result.json", {"state": "failed", "error": msg})
        try:
            pg_path = jdir / "progress.json"
            pg = json.loads(pg_path.read_text(encoding="utf-8")) if pg_path.is_file() else {}
            pg["stage"] = "failed"
            pg["finished"] = time.time()
            atomic_write_json(pg_path, pg)
        except Exception:
            pass
        sys.exit(1)
