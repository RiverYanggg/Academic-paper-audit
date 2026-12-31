"""Unit tests for multi-harness adapters, secret redaction, review extraction, and locate_review fix."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / ".agents/skills/academic-paper-audit/scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from auditcore.context import Paper
from auditcore.locate import Index, locate_review
from export import export

from harnesses import adapters

SAMPLE_PDF = Path(__file__).parent / "sample.pdf"


def test_secret_redaction_never_leaks():
    fake_key = "sk-1234567890abcdef1234567890abcdef"
    raw = f"ANTHROPIC_AUTH_TOKEN={fake_key} Bearer eyJhbGciOiJIUzI1NiJ9.abcdefg {fake_key}"
    redacted = adapters.redact_secrets(raw, extra_secrets=[fake_key])
    assert fake_key not in redacted
    assert "sk-1234" not in redacted
    assert "eyJhbGciOi" not in redacted
    assert "***REDACTED***" in redacted


def test_probe_harnesses_shape_and_secret_safety(tmp_path):
    fake_key = "sk-testsecretvalue9876543210"
    rows = adapters.probe_harnesses(REPO_ROOT, env={"PATH": "", "DEEPSEEK_API_KEY": fake_key})
    assert [r["id"] for r in rows] == list(adapters.HARNESS_IDS)
    serialized = json.dumps(rows, ensure_ascii=False)
    assert fake_key not in serialized
    assert "sk-test" not in serialized
    required_keys = {
        "id",
        "name",
        "available",
        "binary",
        "version",
        "models",
        "default_model",
        "api_configured",
        "requires_api_key",
        "env_var",
        "note",
    }
    for row in rows:
        assert required_keys.issubset(row.keys())
    by_id = {r["id"]: r for r in rows}
    assert by_id["program_only"]["available"] is True
    assert by_id["claude"]["default_model"] in ("sonnet", "deepseek-flash")
    assert by_id["deepseek"]["default_model"] == "deepseek-flash"
    assert by_id["deepseek"]["models"] == ["deepseek-flash", "deepseek-v4-pro"]


def test_build_claude_command_isolates_env_and_setting_sources(monkeypatch, tmp_path):
    monkeypatch.setattr(adapters, "resolve_claude_binary", lambda env=None: "/usr/local/bin/claude")
    fake_key = "sk-deepseekfakekey1234567890"
    base_env = {
        "PATH": "/usr/bin",
        "CLAUDECODE": "1",
        "ANTHROPIC_BASE_URL": "https://wrong.example.com",
        "ANTHROPIC_AUTH_TOKEN": "sk-wrongtoken9999999999",
        "ANTHROPIC_MODEL": "claude-opus-5",
        "DEEPSEEK_API_KEY": fake_key,
    }
    cmd, child_env, temp_files, eff_model = adapters.build_harness_command(
        "claude",
        "audit this paper",
        repo_root=REPO_ROOT,
        pdf_path=SAMPLE_PDF,
        out_dir=tmp_path,
        model="deepseek-flash",
        env=base_env,
    )
    assert eff_model == "deepseek-flash"
    assert temp_files == []
    assert "--setting-sources" in cmd
    idx = cmd.index("--setting-sources")
    assert cmd[idx + 1] == "project,local"
    assert "--bare" not in cmd
    assert "--dangerously-skip-permissions" in cmd
    assert "CLAUDECODE" not in child_env
    assert child_env["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"
    assert child_env["ANTHROPIC_AUTH_TOKEN"] == fake_key
    assert child_env["ANTHROPIC_MODEL"] == "deepseek-flash"
    assert child_env["CLAUDE_CODE_SUBAGENT_MODEL"] == "deepseek-flash"


def test_build_deepseek_command_with_custom_model_patch(monkeypatch, tmp_path):
    monkeypatch.setattr(adapters, "resolve_dsh_command", lambda env=None: (["/opt/dsh"], "/opt/dsh"))
    fake_key = "sk-deepseekfakekey1234567890"
    cmd, child_env, temp_files, eff_model = adapters.build_harness_command(
        "deepseek",
        "audit this paper",
        repo_root=REPO_ROOT,
        pdf_path=SAMPLE_PDF,
        out_dir=tmp_path,
        model="deepseek-v4-pro",
        env={"DEEPSEEK_API_KEY": fake_key},
    )
    assert eff_model == "deepseek-v4-pro"
    assert child_env["DEEPSEEK_API_KEY"] == fake_key
    assert cmd[:2] == ["/opt/dsh", "headless"]
    assert "--patch" in cmd
    assert "--json" in cmd
    assert len(temp_files) == 1
    assert "deepseek-v4-pro" in temp_files[0].read_text(encoding="utf-8")


def test_build_codex_and_antigravity_commands(monkeypatch, tmp_path):
    monkeypatch.setattr(adapters, "resolve_codex_binary", lambda env=None: "/opt/codex")
    monkeypatch.setattr(adapters, "resolve_agy_binary", lambda env=None: "/opt/agy")

    codex_cmd, _, _, _ = adapters.build_harness_command(
        "codex",
        "audit paper",
        repo_root=REPO_ROOT,
        pdf_path=SAMPLE_PDF,
        out_dir=tmp_path,
        model="gpt-6.3-astra",
        env={"PATH": "/usr/bin"},
    )
    assert codex_cmd[:4] == ["/opt/codex", "exec", "--ephemeral", "--json"]
    assert "sandbox_workspace_write.network_access=true" in codex_cmd
    assert "--model" in codex_cmd

    agy_cmd, _, _, eff_agy = adapters.build_harness_command(
        "antigravity",
        "audit paper",
        repo_root=REPO_ROOT,
        pdf_path=SAMPLE_PDF,
        out_dir=tmp_path,
        model="gemini-4-neon-high",
        timeout_sec=300,
        env={"PATH": "/usr/bin"},
    )
    assert eff_agy == "gemini-4-neon-high"
    assert agy_cmd[:2] == ["/opt/agy", "-p"]
    assert "--dangerously-skip-permissions" in agy_cmd
    assert "--output-format" in agy_cmd
    assert "stream-json" in agy_cmd


def test_extract_and_validate_review_json(tmp_path):
    schema_path = REPO_ROOT / ".agents/skills/academic-paper-audit/review.schema.json"
    fenced = """Here is the audit output:
```json
{
  "summary": "Found one table arithmetic issue.",
  "limitations": "Offline run.",
  "issues": [
    {
      "location": "p.1 Table 1",
      "page": 1,
      "severity": "high",
      "title": "Sum mismatch",
      "evidence": "原文「Recovered 70 patients」",
      "check": "numeric.table_mean",
      "action": "Fix sum",
      "benign": "",
      "certainty": "confirmed",
      "impact": "high",
      "requires_correction": true,
      "extra_field_should_be_stripped": 123
    }
  ],
  "fallback": "",
  "status": "ok",
  "calculations": ["Table 1: 30+35=65 != 70"],
  "model": "deepseek-flash"
}
```
"""
    extracted = adapters.extract_review_json(tmp_path / "missing.json", final_text=fenced)
    assert extracted is not None
    cleaned = adapters.validate_review_payload(extracted, schema_path=schema_path)
    assert set(cleaned.keys()) == {"summary", "limitations", "issues", "fallback", "status", "calculations"}
    assert cleaned["issues"][0]["severity"] == "HIGH"
    assert "extra_field_should_be_stripped" not in cleaned["issues"][0]


def test_locate_review_one_indexed_page_fix():
    paper = Paper(pdf=SAMPLE_PDF)
    ix = Index(paper)
    # Quote-only finding stating p.1 (no Figure/Table caption, no 原文 prefix)
    quote_only = {
        "check": "logic.agent",
        "location": "p.1 Results",
        "title": "Sum mismatch",
        "evidence": "表格中记录了「Recovered 70 patients」但分项之和不符。",
    }
    hits = locate_review(ix, quote_only)
    assert len(hits) == 1
    assert hits[0]["page"] == 1
    assert hits[0]["role"] == "a"
    assert len(hits[0]["rects"]) >= 1

    # Table + quote finding returns both fig box and quote box on p.1
    table_and_quote = {
        "check": "numeric.table_mean",
        "location": "p.1 Table 1",
        "title": "Sum mismatch",
        "evidence": "表格中记录了「Recovered 70 patients」但分项之和不符。",
    }
    hits2 = locate_review(ix, table_and_quote)
    roles = {h["role"] for h in hits2}
    assert {"fig", "a"}.issubset(roles)
    assert all(h["page"] == 1 for h in hits2)


def test_export_preserves_harness_and_llm_metadata(tmp_path):
    review = json.loads((Path(__file__).parent / "example.json").read_text(encoding="utf-8"))
    rep = export(SAMPLE_PDF, {}, review, tmp_path, pages=False, llm="deepseek/deepseek-flash", harness="deepseek")
    assert rep["llm"] == "deepseek/deepseek-flash"
    agent_check = [c for c in rep["checks"] if c["check"] == "logic.agent"][0]
    assert agent_check["stats"]["harness"] == "deepseek"
    assert agent_check["stats"]["model"] == "deepseek/deepseek-flash"


def test_claude_skill_symlink_exists():
    link = REPO_ROOT / ".claude/skills/academic-paper-audit"
    assert link.is_symlink()
    assert (link / "SKILL.md").is_file()
    assert (link / "review.schema.json").is_file()


def test_timeout_recovers_valid_review_json(monkeypatch, tmp_path):
    """If a harness writes a valid review.json before timing out on final prose, adapter recovers & exports."""
    review_obj = {
        "summary": "Recovered after timeout.",
        "limitations": "Offline test.",
        "issues": [
            {
                "location": "p.1 Table 1",
                "page": 1,
                "severity": "HIGH",
                "title": "合计错误",
                "evidence": "原文「Recovered 70 patients」",
                "check": "numeric.table_mean",
                "action": "修正合计",
                "benign": "",
                "certainty": "confirmed",
                "impact": "HIGH",
                "requires_correction": True,
            }
        ],
        "fallback": "",
        "status": "ok",
        "calculations": ["Table 1: 30+35=65 != 70"],
    }
    monkeypatch.setattr(
        adapters,
        "build_harness_command",
        lambda *a, **kw: (["/bin/true"], {}, [], "deepseek-flash"),
    )

    real_run = adapters._run_subprocess_streaming

    def fake_run(cmd, **kwargs):
        if cmd == ["/bin/true"]:
            (tmp_path / "review.json").write_text(json.dumps(review_obj, ensure_ascii=False), encoding="utf-8")
            return 124, "", "", False, True
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(adapters, "_run_subprocess_streaming", fake_run)
    res = adapters.run_harness_audit(
        "deepseek",
        SAMPLE_PDF,
        tmp_path,
        repo_root=REPO_ROOT,
        timeout_sec=120,
    )
    assert res["ok"] is True
    assert Path(res["report_path"]).is_file()
    rep = json.loads(Path(res["report_path"]).read_text(encoding="utf-8"))
    assert rep["llm"] == "deepseek/deepseek-flash"


def test_structured_calculations_validation_and_export(tmp_path):
    schema_path = REPO_ROOT / ".agents/skills/academic-paper-audit/review.schema.json"
    payload = {
        "summary": "Structured calc test.",
        "limitations": "",
        "issues": [],
        "fallback": "",
        "status": "ok",
        "calculations": [
            {
                "target": "Table 1",
                "page": 2,
                "status": "符合",
                "kind": "mean",
                "detail": "均值 (10+20)/2 = 15.0，与表载一致",
                "extra": "drop me",
            },
            {
                "target": "Table 2 增益",
                "page": 4,
                "status": "mismatch",
                "kind": "delta",
                "printed": "+16.9",
                "computed": "+18.9",
                "diff": "2.0 pp",
                "detail": "64.1 - 45.2 = 18.9，文中印为 +16.9",
                "action": "将 +16.9 更正为 +18.9",
            },
            {
                "target": "Table 3 置信区间",
                "page": 5,
                "status": "存疑",
                "detail": "未提供原始采样分布，无法复算 95% CI",
            },
        ],
    }
    cleaned = adapters.validate_review_payload(payload, schema_path=schema_path)
    assert [c["status"] for c in cleaned["calculations"]] == ["consistent", "mismatch", "uncertain"]
    assert "extra" not in cleaned["calculations"][0]
    rep = export(SAMPLE_PDF, {}, cleaned, tmp_path, pages=False)
    agent = [c for c in rep["checks"] if c["check"] == "logic.agent"][0]
    assert isinstance(agent["stats"]["calculations"][1], dict)
    assert agent["stats"]["calculations"][1]["status"] == "mismatch"


def test_claude_native_auth_probe_and_dual_routing(monkeypatch, tmp_path):
    monkeypatch.setattr(adapters, "resolve_claude_binary", lambda env=None: "/usr/local/bin/claude")
    monkeypatch.setattr(adapters, "_probe_version", lambda cmd, timeout=3.0: "2.1.0")
    monkeypatch.setattr(adapters, "_probe_claude_native_auth", lambda *a, **kw: (True, "oauth_token"))

    # 1. Native-only user (no DEEPSEEK_API_KEY)
    rows = adapters.probe_harnesses(REPO_ROOT, env={"PATH": "/usr/bin"})
    cl = {r["id"]: r for r in rows}["claude"]
    assert cl["available"] is True
    assert cl["name"] == "Claude Code"
    assert cl["default_model"] == "sonnet"
    assert cl["models"] == ["sonnet", "opus"]
    assert cl["requires_api_key"] is False

    cmd, child_env, _, eff_model = adapters.build_harness_command(
        "claude",
        "audit paper",
        repo_root=REPO_ROOT,
        pdf_path=SAMPLE_PDF,
        out_dir=tmp_path,
        model="sonnet",
        env={"PATH": "/usr/bin", "CLAUDECODE": "1", "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic"},
    )
    assert eff_model == "sonnet"
    assert "CLAUDECODE" not in child_env
    assert "ANTHROPIC_BASE_URL" not in child_env
    idx = cmd.index("--setting-sources")
    assert cmd[idx + 1] == "user,project,local"

    # 2. DeepSeek-only user (no native Claude login, only DEEPSEEK_API_KEY)
    monkeypatch.setattr(adapters, "_probe_claude_native_auth", lambda *a, **kw: (False, ""))
    rows_ds = adapters.probe_harnesses(REPO_ROOT, env={"PATH": "/usr/bin", "DEEPSEEK_API_KEY": "sk-ds1234567890"})
    cl_ds = {r["id"]: r for r in rows_ds}["claude"]
    assert cl_ds["available"] is True
    assert cl_ds["name"] == "Claude Code (DeepSeek)"
    assert cl_ds["default_model"] == "deepseek-flash"
    assert cl_ds["models"] == ["deepseek-flash", "deepseek-v4-pro"]

    # 3. Both native auth and DEEPSEEK_API_KEY -> offers both model families
    monkeypatch.setattr(adapters, "_probe_claude_native_auth", lambda *a, **kw: (True, "oauth_token"))
    rows_both = adapters.probe_harnesses(REPO_ROOT, env={"PATH": "/usr/bin", "DEEPSEEK_API_KEY": "sk-ds1234567890"})
    cl_both = {r["id"]: r for r in rows_both}["claude"]
    assert cl_both["models"] == ["sonnet", "opus", "deepseek-flash", "deepseek-v4-pro"]
    assert cl_both["default_model"] == "sonnet"


def _review(*titles, calcs=(), **extra):
    issue = dict(
        location="Table 1",
        page=1,
        severity="MEDIUM",
        evidence="原文",
        check="logic.agent",
        action="",
        benign="",
        certainty="confirmed",
        impact="MEDIUM",
        requires_correction=True,
    )
    return (
        dict(
            summary="第一遍摘要",
            limitations="范围说明",
            fallback="",
            status="ok",
            calculations=list(calcs),
            issues=[{**issue, "title": t} for t in titles],
        )
        | extra
    )


def _run_passes(monkeypatch, tmp_path, replies, harness="codex"):
    """Run the audit with scripted sessions; each reply is a review to write, or an exit code to fail with."""
    prompts, passes = [], []
    monkeypatch.setattr(adapters, "build_harness_command", lambda h, prompt, **kw: (["fake", prompt], {}, [], "m"))
    real_run = adapters._run_subprocess_streaming

    def fake_run(cmd, **kwargs):
        if cmd[0] != "fake":
            return real_run(cmd, **kwargs)
        assert not (tmp_path / "review.json").exists(), "a session must not see the previous one's file"
        reply = replies[len(prompts)]
        prompts.append(cmd[1])
        if isinstance(reply, int):
            return reply, "", "", reply == 130, reply == 124
        (tmp_path / "review.json").write_text(json.dumps(reply, ensure_ascii=False), encoding="utf-8")
        return 0, "", "", False, False

    monkeypatch.setattr(adapters, "_run_subprocess_streaming", fake_run)
    res = adapters.run_harness_audit(harness, SAMPLE_PDF, tmp_path, repo_root=REPO_ROOT, timeout_sec=120, on_pass=passes.append)
    agent = {}
    if res["report_path"]:
        rep = json.loads(Path(res["report_path"]).read_text(encoding="utf-8"))
        agent = next(c for c in rep["checks"] if c["check"] == "logic.agent")
    return res, agent, prompts, passes


def test_second_pass_adds_only_new_findings(monkeypatch, tmp_path):
    calc = lambda target, status: dict(target=target, status=status, detail=target)
    res, agent, prompts, passes = _run_passes(
        monkeypatch,
        tmp_path,
        [
            _review("合计错误", "引用错位", calcs=[calc("表 1", "consistent")]),
            _review(
                "合计 错误",
                "图注矛盾",
                calcs=[calc("表 1", "mismatch"), calc("表 2", "consistent"), calc("表 3", "mismatch")],
                summary="第二遍摘要",
                limitations="另一份说明",
            ),
        ],
    )
    assert res["ok"] and passes == [2] and len(prompts) == 2
    assert [f["title"] for f in agent["findings"]] == ["合计错误", "引用错位", "图注矛盾"]
    assert [c["target"] for c in agent["stats"]["calculations"]] == ["表 1", "表 3"]
    assert agent["stats"]["summary"] == "第一遍摘要" and agent["note"] == "范围说明" and agent["status"] == "ok"
    assert prompts[1].startswith(prompts[0]) and "第二遍查漏" not in prompts[0]
    seen = json.loads(prompts[1].split("第一遍已报：\n")[1])
    assert seen == [{"page": 1, "location": "Table 1", "title": t} for t in ("合计错误", "引用错位")]


@pytest.mark.parametrize("code", [1, 124])
def test_failed_second_pass_keeps_the_first_review(monkeypatch, tmp_path, code):
    res, agent, _, _ = _run_passes(monkeypatch, tmp_path, [_review("合计错误"), code])
    assert res["ok"] and [f["title"] for f in agent["findings"]] == ["合计错误"]
    assert agent["status"] == "partial" and "第二遍查漏未完成" in agent["note"]


def test_second_pass_may_find_nothing(monkeypatch, tmp_path):
    res, agent, _, _ = _run_passes(monkeypatch, tmp_path, [_review("合计错误"), _review()])
    assert res["ok"] and agent["status"] == "ok" and len(agent["findings"]) == 1


def test_second_pass_cancel_and_other_harnesses(monkeypatch, tmp_path):
    for d in "ab":
        (tmp_path / d).mkdir()
    with monkeypatch.context() as m:
        res, _, prompts, _ = _run_passes(m, tmp_path / "a", [_review("合计错误"), 130])
    assert not res["ok"] and res["exit_code"] == 130 and len(prompts) == 2
    with monkeypatch.context() as m:
        res, _, prompts, passes = _run_passes(m, tmp_path / "b", [_review("合计错误")], harness="deepseek")
    assert res["ok"] and len(prompts) == 1 and passes == []


def test_results_of_an_earlier_run_are_not_reused(tmp_path):
    from harnesses.adapters import run_harness_audit

    old = {"summary": "old"}
    for name in ("review.json", "report.json", "signals.json"):
        (tmp_path / name).write_text(json.dumps(old), encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    res = run_harness_audit("program_only", root / "tests/sample.pdf", tmp_path, repo_root=root, timeout_sec=120)
    assert res["ok"] and not (tmp_path / "review.json").exists()
    assert json.loads((tmp_path / "signals.json").read_text(encoding="utf-8"))["pdf"]
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8")) != old
