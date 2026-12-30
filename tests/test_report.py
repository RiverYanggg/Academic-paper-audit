"""The exported report: content, escaping, signature binding, and PDF printing."""
import base64
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web import report
from web.app import create_app
from web.worker import run_job

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
SIG = "data:image/png;base64," + base64.b64encode(PNG).decode()


@pytest.fixture()
def done_job(tmp_path):
    app = create_app(data_dir=tmp_path / "data", repo_root=ROOT, workers=1, start_worker_loop=False)
    with TestClient(app) as tc:
        jid = tc.post("/api/jobs", files={"file": ("sample.pdf", (ROOT / "tests/sample.pdf").read_bytes(), "application/pdf")},
                      data={"mode": "program_only", "online": "0", "title": "A <b>Sample</b>"}).json()["id"]
        jdir = tc.app.state.data_dir / "jobs" / jid
        (jdir / "job_config.json").write_text(json.dumps({"id": jid, "mode": "program_only", "harness": "program_only", "model": "",
                                                          "online": False, "repo_root": str(ROOT), "cache_db": ""}), encoding="utf-8")
        assert run_job(jdir) == 0
        tc.app.state.db.update_job(jid, state="done", stage="done", finished=1700000010.0)
        yield tc, jid


def test_report_lists_everything_and_escapes(done_job):
    tc, jid = done_job
    ws = tc.get(f"/api/jobs/{jid}").json()
    r = tc.get(f"/api/jobs/{jid}/export?format=html")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "A &lt;b&gt;Sample&lt;/b&gt;" in r.text and "<b>Sample</b>" not in r.text
    assert "<script" not in r.text                                   # the exported file is self-contained
    assert ws["findings"] and r.text.count("<article") == len(ws["findings"])
    assert r.text.count('<li class="ok">') + r.text.count('<li class="part">') == len(ws["checks"])
    inline = tc.get(f"/api/jobs/{jid}/export?format=html&inline=1&print=1")
    assert "inline" in inline.headers["content-disposition"] and "/js/report_print.js" in inline.text


def test_signature_binds_the_content(done_job):
    tc, jid = done_job
    url, export = f"/api/jobs/{jid}/sign", f"/api/jobs/{jid}/export?format=html"
    state = lambda: tc.get(f"/api/jobs/{jid}").json()["sign_state"]
    assert state() == "none" and "<img" not in tc.get(export).text
    for bad in ("", "张三", "data:image/svg+xml;base64,PHN2Zz4=", "data:image/png;base64,R0lGODlhAQABAAAAACw=",
                "data:image/png;base64," + "A" * 600_000):
        assert tc.post(url, json={"image": bad}).status_code == 400, bad[:40]
    assert tc.post(url, json={"image": SIG}).json()["sign_state"] == "valid"
    assert SIG in tc.get(export).text

    fp = tc.get(f"/api/jobs/{jid}").json()["findings"][0]["fingerprint"]
    triage = lambda st: tc.post(f"/api/jobs/{jid}/triage", json={"fingerprint": fp, "status": st, "note": ""})
    triage("dismissed")
    assert state() == "stale" and SIG not in tc.get(export).text     # an outdated signature is never printed
    triage("open")
    assert state() == "valid"
    assert tc.delete(url).json()["sign_state"] == "none"


def test_signing_keeps_older_self_check_records(done_job):
    tc, jid = done_job
    tc.app.state.db.set_attest(jid, {"answers": {"A1": {"value": "yes"}}, "sign": None})
    tc.post(f"/api/jobs/{jid}/sign", json={"image": SIG})
    assert tc.app.state.db.get_attest(jid)["answers"] == {"A1": {"value": "yes"}}


def test_evidence_and_levels():
    f = {"severity": "BLOCKER", "title": "t", "evidence": "说明一。原文「quoted <i>」 对照「other」", "page": 2, "triage": {"status": "dismissed", "note": "n"}}
    out = report._finding(1, f)
    assert out.count("<blockquote>") == 2 and "quoted &lt;i&gt;" in out and "严重" in out and "误报：n" in out


def test_pdf(done_job, monkeypatch):
    tc, jid = done_job
    monkeypatch.setenv("CHROME_BIN", "/nonexistent")
    assert tc.get(f"/api/jobs/{jid}/export?format=pdf").status_code == 501      # the page then prints from the user's browser
    monkeypatch.delenv("CHROME_BIN")
    if not report.find_browser():
        pytest.skip("no Chromium-family browser")
    r = tc.get(f"/api/jobs/{jid}/export?format=pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_citation_only_lists_only_its_own_checks(tmp_path):
    app = create_app(data_dir=tmp_path / "data", repo_root=ROOT, workers=1, start_worker_loop=False)
    with TestClient(app) as tc:
        jid = tc.post("/api/jobs", files={"file": ("sample.pdf", (ROOT / "tests/sample.pdf").read_bytes(), "application/pdf")},
                      data={"mode": "citation_only", "online": "0"}).json()["id"]
        jdir = tc.app.state.data_dir / "jobs" / jid
        (jdir / "job_config.json").write_text(json.dumps({"id": jid, "mode": "citation_only", "harness": "program_only", "model": "",
                                                          "online": False, "repo_root": str(ROOT), "cache_db": ""}), encoding="utf-8")
        assert run_job(jdir) == 0
        tc.app.state.db.update_job(jid, state="done", stage="done")
        ws = tc.get(f"/api/jobs/{jid}").json()
        assert ws["checks"] and all(c["check"].startswith("citation.") for c in ws["checks"])
        assert "不在本次程序检查范围内" not in tc.get(f"/api/jobs/{jid}/export?format=html").text
