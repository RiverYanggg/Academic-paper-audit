"""Web lookup of references: a page must be checked by the program, and a match only lowers the alert. All offline."""

import copy
import json
import sys
from types import SimpleNamespace

import pytest
from auditcore import webpage
from auditcore.refs import parse_ref

from harnesses import websearch as W

RAW = "Lee, A., Chen, B. (2016), ‘Changes in dorsal spot pattern in adult widgets’, Herpetozoa 28(3/4), 167–170."
TITLE = "Changes in dorsal spot pattern in adult widgets"


def page(title, body):
    return "text/html", f"<html><head><title>{title}</title></head><body>{body}</body></html>".encode()


def signals(title="检索不到该文献：Changes in dorsal…", severity="MEDIUM", offline=False):
    f = {
        "check": "citation.verify",
        "severity": severity,
        "severity_zh": "需核对",
        "title": title,
        "evidence": "e",
        "action": "a",
        "fingerprint": "f1",
    }
    return {
        "offline": offline,
        "checks": [{"check": "citation.verify", "status": "ok", "findings": [f | {"data": {"verdict": "missing", "raw": RAW}}]}],
    }


@pytest.fixture
def env(tmp_path):
    return {"PAPER_AUDIT_HOME": str(tmp_path), "PATH": ""}


@pytest.fixture
def root():
    from pathlib import Path

    return Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "title,body,want",
    [
        (TITLE + " | Herpetozoa", "Ann Lee and Bo Chen", "found"),
        ("某某学报", f'<h3>{TITLE}</h3><script>["LEE Ann","CHEN Bo"]</script>', "found"),  # a bilingual journal page
        (TITLE, "Someone Else", "listed"),  # right title, wrong authors
        ("A review of widgets", f"References: Lee A, Chen B. {TITLE}. 2016", "listed"),
        ("Widgets", "Lee Chen", ""),
    ],
)
def test_a_page_must_be_the_work_itself(title, body, want):
    assert webpage.match(parse_ref(0, RAW), *page(title, body)) == want


def test_private_addresses_are_never_opened(monkeypatch):
    monkeypatch.setattr(webpage.requests, "get", lambda *a, **k: pytest.fail("no request expected"))
    for u in ("http://127.0.0.1/x", "http://localhost:8000/", "http://192.168.1.1/", "http://169.254.169.254/", "file:///etc/passwd"):
        assert webpage.fetch(u) is None


def test_a_redirect_to_a_private_address_is_refused(monkeypatch):
    class Reply:
        is_redirect, status_code, headers = True, 302, {"Location": "http://127.0.0.1/secret"}
        __enter__ = lambda self: self
        __exit__ = lambda self, *a: None

    asked = []
    monkeypatch.setattr(webpage, "_public", lambda host: host != "127.0.0.1")
    monkeypatch.setattr(webpage.requests, "get", lambda url, **k: asked.append(url) or Reply())
    assert webpage.fetch("https://example.org/a") is None and asked == ["https://example.org/a"]


def test_next_engine_is_tried_and_the_answer_is_kept(monkeypatch, env, root):
    asked = []

    def ask(kind, entry, env, timeout):
        asked.append(kind)
        if kind == "codex":
            raise W.Unavailable("usage limit")
        return ["https://example.org/a"]

    monkeypatch.setattr(W, "ask", ask)
    monkeypatch.setattr(webpage, "fetch", lambda u: page(TITLE, "Lee Chen"))
    for _ in range(2):
        s = signals()
        assert W.update_signals(s, "codex", root, env)
        f = s["checks"][0]["findings"][0]
        assert (f["severity"], f["data"]["verdict"]) == ("LOW", "web_found") and "https://example.org/a" in f["evidence"]
    assert asked == ["codex", "claude"]  # the second run used the saved answer


def test_only_a_match_lowers_the_alert():
    f = signals("检索不到该文献，且编号对不上：Changes…", "BLOCKER")["checks"][0]["findings"][0]
    assert webpage.apply(f, {"status": "found", "by": "x", "url": "u"})["severity"] == "MEDIUM"  # the identifier is still wrong
    for s in ("listed", "none", "unread", "unavailable", "skipped"):
        g = webpage.apply(f, {"status": s, "by": "x", "url": "u"})
        assert (g["severity"], g["data"]["verdict"]) == ("BLOCKER", "missing")


def test_running_out_of_time_is_not_reported_as_not_found(monkeypatch, env):
    r = parse_ref(0, RAW)
    monkeypatch.setattr(W, "ask", lambda *a: pytest.fail("no time left"))
    assert W.lookup([r], "claude", env, webpage, budget=0) == [{"status": "skipped"}]
    monkeypatch.setattr(W, "ask", lambda *a: [])
    assert W.lookup([r], "claude", env, webpage)[0]["status"] == "none"  # a skipped entry is searched next time


def test_on_by_default_and_off_when_asked_or_offline(monkeypatch, env, root):
    monkeypatch.setattr(W, "ask", lambda *a: [])
    assert W.update_signals(signals(), "codex", root, env)
    for s, e in ((signals(), env | {"PREFLIGHT_WEB_SEARCH": "0"}), (signals(offline=True), env)):
        before = copy.deepcopy(s)
        assert not W.update_signals(s, "codex", root, e) and s == before


def test_a_server_allowlist_limits_the_engines():
    assert W._order("codex", {})[0] == "codex" and len(W._order("codex", {})) == 4
    assert W._order("codex", {"PAPER_AUDIT_ENABLED_HARNESSES": "codex,program_only"}) == ["codex"]


def test_only_the_entry_is_sent_from_an_empty_folder(monkeypatch):
    seen = {}

    def run(cmd, input, cwd, env, **k):
        import os

        seen.update(cmd=cmd, input=input, files=os.listdir(cwd), env=env)
        return SimpleNamespace(stdout=json.dumps({"result": '{"pages":[{"url":"https://a.org"}]}'}), stderr="", returncode=0)

    monkeypatch.setattr(W.subprocess, "run", run)
    monkeypatch.setattr(W.adapters, "resolve_claude_binary", lambda env: "/bin/claude")
    outer = {"ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic", "CLAUDECODE": "1", "PAPER_AUDIT_ADMIN_PASS": "x"}
    assert W.ask("claude", RAW, outer) == ["https://a.org"]
    assert seen["input"] == W.PROMPT + RAW and seen["files"] == [] and not set(outer) & set(seen["env"])
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == "WebSearch"
    W.ask("deepseek", RAW, outer | {"DEEPSEEK_API_KEY": "k"})
    assert seen["env"]["ANTHROPIC_AUTH_TOKEN"] == "k" and "CLAUDECODE" not in seen["env"]


def test_the_reading_engine_gets_the_results(monkeypatch, tmp_path, root):
    """Through the real entry point: the engine reads the updated signals, and a file passed in stays as it is."""
    import hashlib
    from pathlib import Path

    from harnesses import adapters

    pdf, given, out = Path(__file__).parent / "sample.pdf", tmp_path / "given.json", tmp_path / "out"
    given.write_text(json.dumps(signals() | {"pdf": hashlib.sha256(pdf.read_bytes()).hexdigest()}), encoding="utf-8")
    before, prompts = given.read_bytes(), []
    monkeypatch.setenv("PREFLIGHT_WEB_SEARCH", "1")
    monkeypatch.setenv("PAPER_AUDIT_HOME", str(tmp_path))
    monkeypatch.setattr(W, "ask", lambda *a: ["https://example.org/a"])
    monkeypatch.setattr(webpage, "fetch", lambda u: page(TITLE, "Lee Chen"))
    write = f'open({str(out / "review.json")!r}, \'w\').write(\'{{"summary": "", "issues": []}}\')'
    monkeypatch.setattr(
        adapters, "build_harness_command", lambda h, prompt, **k: prompts.append(prompt) or ([sys.executable, "-c", write], {}, [], "m")
    )
    adapters.run_harness_audit("claude", pdf, out, repo_root=root, signals_path=given, online=True, timeout_sec=60)
    f = json.loads((out / "signals.json").read_text(encoding="utf-8"))["checks"][0]["findings"][0]
    assert f["data"]["verdict"] == "web_found" and str(out / "signals.json") in prompts[1]
    assert "web_found" not in prompts[0] and len(prompts) == 2
    assert given.read_bytes() == before
