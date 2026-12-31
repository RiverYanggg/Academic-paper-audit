"""Configuration, path resolution, secret-safe environment checks, and benchmark discovery."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / ".agents" / "skills" / "academic-paper-audit"
SKILL_SCRIPTS = SKILL_DIR / "scripts"
DEFAULT_DATA_DIR = REPO_ROOT / ".local" / "web_data"
MAX_PDF_BYTES = 80 << 20  # 80 MB
MAX_PDF_PAGES = 300


def default_daily_quota() -> int:
    """Full checks per member in 24 hours, for new accounts; 0 means no limit."""
    return max(0, int(os.environ.get("PAPER_AUDIT_DAILY_FULL_QUOTA") or "10"))


def max_user_active_jobs() -> int:
    """Unfinished checks a member can have at once; 0 means no limit."""
    return max(0, int(os.environ.get("PAPER_AUDIT_MAX_USER_ACTIVE") or "2"))


def auth_enabled_from_env() -> bool:
    return (os.environ.get("PAPER_AUDIT_AUTH") or "").strip().lower() in ("1", "true", "yes", "on")


def enabled_harnesses_from_env() -> frozenset[str] | None:
    """Return allowed harness IDs when `PAPER_AUDIT_ENABLED_HARNESSES` is set, else None (all)."""
    raw = (os.environ.get("PAPER_AUDIT_ENABLED_HARNESSES") or "").strip()
    if not raw:
        return None
    items = {x.strip().lower() for x in re.split(r"[\s,;]+", raw) if x.strip()}
    if not items:
        return None
    items.add("program_only")
    return frozenset(items)


# Ensure skill scripts (auditcore, decisions, etc.) are importable when needed.
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"\b(?:ANTHROPIC_AUTH_TOKEN|ANTHROPIC_API_KEY|DEEPSEEK_API_KEY|OPENAI_API_KEY)\s*=\s*[^\s\"']+", re.I),
]

CATEGORIES_ZH = {
    "citation": "参考文献",
    "randomness": "随机数与曲线取证",
    "numeric": "表格与统计一致性",
    "figure": "图像完整性",
    "text": "正文与文本风险",
    "logic": "论文逻辑与论证",
}

EXAMPLE_CATALOG: dict[str, dict[str, Any]] = {
    "01_fabricated_curves_and_citations": {
        "title": "伪随机曲线与虚假引用演示",
        "description": "内置伪随机学习曲线、克隆曲线共享噪声、3 处虚假/错配参考文献，以及表格均值、比例和与公式矛盾。",
        "tags": ["伪随机曲线", "共享噪声", "虚假引用", "表格算术"],
    },
    "02_image_duplication_and_llm_residue": {
        "title": "图像复用与 AI 生成残留演示",
        "description": "演示跨图翻转复用、白色隐藏提示词注入、大模型对话残留文本、未填占位符及失效图表引用。",
        "tags": ["图像复用", "隐藏白字", "AI 残留", "占位符"],
    },
    "03_clean_control_paper": {
        "title": "规范论文对照样本",
        "description": "全部参考文献可联网核验、曲线独立平滑、表格计算准确并含 AI 声明，用于验证零高危误报。",
        "tags": ["干净对照", "零高危误报"],
    },
    "04_citation_integrity_and_retraction": {
        "title": "参考文献失实与撤稿引用演示",
        "description": "聚焦书目真实性专项：涵盖虚构论文、真实题名配伪造作者、arXiv 编号错指他文、真实已撤稿文献与占位条目，正文表格零干扰。",
        "tags": ["虚假引用", "编号错配", "已撤稿文献", "引用占位符"],
    },
}

_BENCHMARK_CACHE: dict[str, Any] = {"key": None, "samples": []}


def redact_secrets(text: str) -> str:
    """Remove accidental API keys or credential tokens from logs/errors/notes."""
    if not text:
        return text
    out = text
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    for key in ("DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY"):
        val = os.environ.get(key, "")
        if val and len(val) >= 8:
            out = out.replace(val, "[REDACTED]")
    return out


def load_local_env(repo_root: Path = REPO_ROOT) -> None:
    """Load optional untracked .env or .local/.env into os.environ (setdefault only)."""
    candidates = [
        repo_root / ".local" / ".env",
        repo_root / ".env",
        Path.home() / ".config" / "academic-paper-audit" / "env",
        Path.home() / ".config" / "preflight" / "env",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                line = line.removeprefix("export ").strip()
                k, sep, v = line.partition("=")
                k = k.strip()
                if not sep or not k or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                    continue
                v = v.strip().strip("'\"")
                if v:
                    os.environ.setdefault(k, v)
        except OSError:
            continue


def resolve_python(repo_root: Path = REPO_ROOT) -> str:
    """Prefer the repository .venv Python so all skill dependencies are present."""
    venv_py = repo_root / ".venv" / "bin" / "python"
    if venv_py.is_file() and os.access(venv_py, os.X_OK):
        return str(venv_py)
    return sys.executable


def dblp_status() -> tuple[bool, str]:
    """Check whether optional local DBLP SQLite index is available."""
    try:
        from auditcore import dblp_local

        return bool(dblp_local.available()), str(dblp_local.DEFAULT)
    except Exception:
        home = Path(os.environ.get("PAPER_AUDIT_HOME") or "~/.cache/academic-paper-audit").expanduser()
        p = home / "dblp.sqlite"
        return p.is_file() and p.stat().st_size > 0, str(p)


def retraction_count() -> int:
    try:
        from auditcore import retraction

        return int(retraction.size())
    except Exception:
        return 0


def ocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401

        return True
    except Exception:
        return False


def _fallback_probe_harnesses(repo_root: Path) -> list[dict[str, Any]]:
    """Safe fallback harness probe if harnesses.adapters is not yet importable."""
    has_ds = bool(os.environ.get("DEEPSEEK_API_KEY"))
    has_anth = has_ds or bool(os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY"))
    codex_bin = shutil.which("codex") or ""
    agy_bin = shutil.which("agy") or ""
    claude_bin = shutil.which("claude") or ""
    dsh_candidates = [
        os.environ.get("DSH_BIN", ""),
        shutil.which("dsh") or "",
        "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh",
    ]
    dsh_bin = next((c for c in dsh_candidates if c and Path(c).is_file()), "")
    return [
        {
            "id": "codex",
            "name": "Codex",
            "available": bool(codex_bin),
            "binary": codex_bin,
            "version": "",
            "models": ["gpt-6.3-astra"],
            "default_model": "gpt-6.3-astra",
            "api_configured": bool(codex_bin),
            "requires_api_key": False,
            "env_var": "",
            "note": "" if codex_bin else "未在 PATH 中找到 codex CLI",
        },
        {
            "id": "antigravity",
            "name": "AntiGravity",
            "available": bool(agy_bin),
            "binary": agy_bin,
            "version": "",
            "models": ["gemini-4-neon-high", "gemini-4-neon-medium"],
            "default_model": "gemini-4-neon-high",
            "api_configured": bool(agy_bin),
            "requires_api_key": False,
            "env_var": "",
            "note": "" if agy_bin else "未在 PATH 中找到 agy CLI",
        },
        {
            "id": "claude",
            "name": "Claude Code (DeepSeek)",
            "available": bool(claude_bin and has_anth),
            "binary": claude_bin,
            "version": "",
            "models": ["deepseek-flash", "deepseek-v4-pro"],
            "default_model": "deepseek-flash",
            "api_configured": has_anth,
            "requires_api_key": True,
            "env_var": "DEEPSEEK_API_KEY",
            "note": "" if (claude_bin and has_anth) else ("缺少 DEEPSEEK_API_KEY" if claude_bin else "未找到 claude CLI"),
        },
        {
            "id": "deepseek",
            "name": "DeepSeek Harness",
            "available": bool(dsh_bin and has_ds),
            "binary": dsh_bin,
            "version": "",
            "models": ["deepseek-flash", "deepseek-v4-pro"],
            "default_model": "deepseek-flash",
            "api_configured": has_ds,
            "requires_api_key": True,
            "env_var": "DEEPSEEK_API_KEY",
            "note": "" if (dsh_bin and has_ds) else ("缺少 DEEPSEEK_API_KEY" if dsh_bin else "未找到 dsh CLI"),
        },
        {
            "id": "program_only",
            "name": "纯程序核验（无 AI）",
            "available": True,
            "binary": resolve_python(repo_root),
            "version": f"Python {sys.version.split()[0]}",
            "models": [],
            "default_model": "",
            "api_configured": True,
            "requires_api_key": False,
            "env_var": "",
            "note": "仅运行 Python 程序检查（离线/联网书目），无需模型密钥",
        },
    ]


_HARNESS_PROBE_CACHE: dict[tuple[str, ...], tuple[float, dict[str, Any]]] = {}


def get_harnesses_info(
    repo_root: Path = REPO_ROOT,
    *,
    force: bool = False,
    allowed_harnesses: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Return secret-safe harness & environment status for /api/harnesses (cached 30s unless force=True)."""
    load_local_env(repo_root)
    eff_allowed = allowed_harnesses
    allowed_key = ",".join(sorted(eff_allowed)) if eff_allowed is not None else "*"
    cache_key = (
        str(Path(repo_root).resolve()),
        os.environ.get("DEEPSEEK_API_KEY", ""),
        os.environ.get("PAPER_AUDIT_HARNESS", ""),
        os.environ.get("CODEX_HOME", ""),
        os.environ.get("CODEX_BIN", ""),
        allowed_key,
    )
    now = time.time()
    if not force and cache_key in _HARNESS_PROBE_CACHE:
        ts, cached = _HARNESS_PROBE_CACHE[cache_key]
        if now - ts < 30.0:
            return cached

    try:
        from harnesses.adapters import probe_harnesses

        raw = probe_harnesses(repo_root, force=force)
    except Exception:
        raw = _fallback_probe_harnesses(repo_root)

    cleaned: list[dict[str, Any]] = []
    for h in raw:
        hid = str(h.get("id", ""))
        if eff_allowed is not None and hid not in eff_allowed:
            continue
        cleaned.append(
            {
                "id": hid,
                "name": str(h.get("name", hid)),
                "available": bool(h.get("available", False)),
                "binary": str(h.get("binary", "")),
                "version": str(h.get("version", "")),
                "models": [str(m) for m in (h.get("models") or [])],
                "default_model": str(h.get("default_model", "")),
                "api_configured": bool(h.get("api_configured", False)),
                "requires_api_key": bool(h.get("requires_api_key", False)),
                "env_var": str(h.get("env_var", "")),
                "note": redact_secrets(str(h.get("note", ""))),
            }
        )

    dblp_ok, dblp_path = dblp_status()
    ai_harnesses = [h for h in cleaned if h["id"] != "program_only" and h["available"]]
    env_pref = (os.environ.get("PAPER_AUDIT_HARNESS") or "").strip().lower()
    preferred = (env_pref, "deepseek", "claude", "codex", "antigravity")
    default_h = next(
        (hid for hid in preferred if hid and any(h["id"] == hid and h["available"] for h in cleaned)),
        "program_only",
    )
    allow_ds_fallback = eff_allowed is None or "deepseek" in eff_allowed or "claude" in eff_allowed
    chat_ok = bool(ai_harnesses) or (allow_ds_fallback and bool(os.environ.get("DEEPSEEK_API_KEY")))

    from . import __version__

    res = {
        "version": __version__,
        "harnesses": cleaned,
        "dblp_available": dblp_ok,
        "dblp_path": dblp_path,
        "retraction_count": retraction_count(),
        "ocr_available": ocr_available(),
        "default_harness": default_h,
        "chat_available": chat_ok,
    }
    _HARNESS_PROBE_CACHE[cache_key] = (now, res)
    return res


def _example_pdf_meta(pdf: Path) -> tuple[str, int]:
    """Read page count and clean title from an example PDF (fast, single-open)."""
    fallback = pdf.stem.replace("_", " ").strip()
    try:
        import pymupdf

        doc = pymupdf.open(str(pdf))
        try:
            pages = len(doc)
            meta_title = str((doc.metadata or {}).get("title") or "").strip()
            if 4 <= len(meta_title) <= 200:
                return meta_title, pages
            if pages > 0:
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
                    if 6 <= len(cand) <= 220:
                        return cand, pages
            return fallback, pages
        finally:
            doc.close()
    except Exception:
        return fallback, 0


def list_benchmarks(repo_root: Path = REPO_ROOT) -> list[dict[str, Any]]:
    """Discover examples/*.pdf, tests/sample.pdf, local benchmark/blind/P*, and out/harness_tests."""
    examples_dir = repo_root / "examples"
    blind_dir = repo_root / "benchmark" / "blind"
    web_dir = repo_root / "benchmark" / "web"
    harness_out = repo_root / "out" / "harness_tests"

    # Lightweight cache key based on repo root + directory/file mtimes
    mtimes = [
        examples_dir.stat().st_mtime if examples_dir.exists() else 0.0,
        blind_dir.stat().st_mtime if blind_dir.exists() else 0.0,
        web_dir.stat().st_mtime if web_dir.exists() else 0.0,
        harness_out.stat().st_mtime if harness_out.exists() else 0.0,
    ]
    if examples_dir.is_dir():
        for pdf in examples_dir.glob("*.pdf"):
            if pdf.is_file():
                mtimes.append(pdf.stat().st_mtime)
    if harness_out.is_dir():
        for sub in harness_out.iterdir():
            if sub.is_dir():
                mtimes.append(sub.stat().st_mtime)
                for leaf in sub.iterdir():
                    if leaf.is_dir():
                        mtimes.append(leaf.stat().st_mtime)
    cache_key = (str(repo_root.resolve()), len(mtimes), sum(mtimes))
    if _BENCHMARK_CACHE["samples"] and _BENCHMARK_CACHE["key"] == cache_key:
        return _BENCHMARK_CACHE["samples"]

    samples: list[dict[str, Any]] = []

    # 1. Built-in demo PDFs under examples/*.pdf (always at the very top)
    if examples_dir.is_dir():
        for pdf in sorted(examples_dir.glob("*.pdf")):
            if not pdf.is_file() or not re.fullmatch(r"[A-Za-z0-9_\-]+", pdf.stem):
                continue
            pdf_title, pages = _example_pdf_meta(pdf)
            catalog = EXAMPLE_CATALOG.get(pdf.stem) or {}
            samples.append(
                {
                    "id": f"example:{pdf.stem}",
                    "group": "内置演示样例",
                    "title": catalog.get("title") or pdf_title,
                    "description": catalog.get("description", ""),
                    "tags": list(catalog.get("tags") or []),
                    "path": f"examples/{pdf.name}",
                    "filename": pdf.name,
                    "pages": pages,
                    "size_bytes": pdf.stat().st_size,
                    "has_precomputed": False,
                }
            )

    # 2. Minimal synthetic test sample

    sample_pdf = repo_root / "tests" / "sample.pdf"
    if sample_pdf.is_file():
        samples.append(
            {
                "id": "sample",
                "group": "sample",
                "title": "Synthetic Sample PDF (快速演练样例)",
                "path": "tests/sample.pdf",
                "filename": "sample.pdf",
                "pages": 1,
                "size_bytes": sample_pdf.stat().st_size,
                "has_precomputed": False,
            }
        )

    if blind_dir.is_dir():
        for d in sorted(blind_dir.iterdir()):
            if not d.is_dir() or not re.fullmatch(r"P\d{3}", d.name):
                continue
            pdf = d / "paper.pdf"
            if not pdf.is_file():
                continue
            pre_rep = web_dir / d.name / "report.json"
            pre_prog = web_dir / d.name / "progress.json"
            has_pre = pre_rep.is_file()
            title = d.name
            pages = 0
            if has_pre:
                try:
                    rj = json.loads(pre_rep.read_text(encoding="utf-8"))
                    t = str(rj.get("title") or "").strip()
                    if t:
                        title = f"{d.name} · {t}"
                except Exception:
                    pass
            if pre_prog.is_file():
                try:
                    pj = json.loads(pre_prog.read_text(encoding="utf-8"))
                    pages = len(pj.get("pages") or [])
                except Exception:
                    pass
            samples.append(
                {
                    "id": d.name,
                    "group": "benchmark",
                    "title": title,
                    "path": f"benchmark/blind/{d.name}/paper.pdf",
                    "filename": "paper.pdf",
                    "pages": pages,
                    "size_bytes": pdf.stat().st_size,
                    "has_precomputed": has_pre,
                }
            )

    if harness_out.is_dir():
        for hdir in sorted(harness_out.iterdir()):
            if not hdir.is_dir() or not re.fullmatch(r"[A-Za-z0-9_\-]+", hdir.name):
                continue
            for pdir in sorted(hdir.iterdir()):
                if not pdir.is_dir() or not re.fullmatch(r"P\d{3}", pdir.name):
                    continue
                rep_f = pdir / "report.json"
                pdf_f = blind_dir / pdir.name / "paper.pdf"
                if not rep_f.is_file() or not pdf_f.is_file():
                    continue
                title = f"[{hdir.name}] {pdir.name}"
                pages = 0
                try:
                    rj = json.loads(rep_f.read_text(encoding="utf-8"))
                    t = str(rj.get("title") or "").strip()
                    if t:
                        title = f"[{hdir.name}] {pdir.name} · {t}"
                except Exception:
                    pass
                prog_f = pdir / "progress.json"
                if prog_f.is_file():
                    try:
                        pages = len(json.loads(prog_f.read_text(encoding="utf-8")).get("pages") or [])
                    except Exception:
                        pass
                samples.append(
                    {
                        "id": f"harness:{hdir.name}/{pdir.name}",
                        "group": "harness_test",
                        "title": title,
                        "path": f"out/harness_tests/{hdir.name}/{pdir.name}",
                        "filename": "paper.pdf",
                        "pages": pages,
                        "size_bytes": pdf_f.stat().st_size,
                        "has_precomputed": True,
                    }
                )

    _BENCHMARK_CACHE["key"] = cache_key
    _BENCHMARK_CACHE["samples"] = samples
    return samples


def resolve_benchmark_entry(benchmark_id: str, repo_root: Path = REPO_ROOT) -> tuple[Path, Path | None, str]:
    """Resolve a safe benchmark_id to (pdf_path, precomputed_dir_or_None, source_label).

    Strictly prevents path traversal.
    """
    bid = (benchmark_id or "").strip()
    m_ex = re.fullmatch(r"example:([A-Za-z0-9_\-]+)", bid)
    if m_ex:
        ex_root = (repo_root / "examples").resolve()
        pdf = (ex_root / f"{m_ex.group(1)}.pdf").resolve()
        if not pdf.is_file() or not pdf.is_relative_to(ex_root):
            raise FileNotFoundError(f"找不到内置演示样例 {bid}")
        return pdf, None, "example"

    if bid == "sample":
        p = (repo_root / "tests" / "sample.pdf").resolve()
        if not p.is_file():
            raise FileNotFoundError("找不到示例文件 tests/sample.pdf")
        return p, None, "sample"

    if re.fullmatch(r"P\d{3}", bid):
        pdf = (repo_root / "benchmark" / "blind" / bid / "paper.pdf").resolve()
        if not pdf.is_file() or not pdf.is_relative_to((repo_root / "benchmark").resolve()):
            raise FileNotFoundError(f"找不到基准论文 {bid}")
        pre = (repo_root / "benchmark" / "web" / bid).resolve()
        return pdf, (pre if (pre / "report.json").is_file() else None), "benchmark"

    # Support importing out/harness_tests/<harness>/<PXXX> runs safely
    m = re.fullmatch(r"harness:([A-Za-z0-9_\-]+)/(P\d{3})", bid)
    if m:
        hname, pid = m.group(1), m.group(2)
        pre = (repo_root / "out" / "harness_tests" / hname / pid).resolve()
        pdf = (repo_root / "benchmark" / "blind" / pid / "paper.pdf").resolve()
        if not pre.is_relative_to((repo_root / "out" / "harness_tests").resolve()) or not (pre / "report.json").is_file():
            raise FileNotFoundError(f"找不到预导出的测试结果 {bid}")
        if not pdf.is_file():
            raise FileNotFoundError(f"找不到对应论文 PDF {pid}")
        return pdf, pre, "precomputed"

    raise ValueError("无效的 benchmark_id")
