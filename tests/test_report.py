"""The exported report: content, escaping, signature binding, and PDF printing."""

import base64
import json
import os
import sys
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
        jid = tc.post(
            "/api/jobs",
            files={"file": ("sample.pdf", (ROOT / "tests/sample.pdf").read_bytes(), "application/pdf")},
            data={"mode": "program_only", "online": "0", "title": "A <b>Sample</b>"},
        ).json()["id"]
        jdir = tc.app.state.data_dir / "jobs" / jid
        (jdir / "job_config.json").write_text(
            json.dumps(
                {
                    "id": jid,
                    "mode": "program_only",
                    "harness": "program_only",
                    "model": "",
                    "online": False,
                    "repo_root": str(ROOT),
                    "cache_db": "",
                }
            ),
            encoding="utf-8",
        )
        assert run_job(jdir) == 0
        tc.app.state.db.update_job(jid, state="done", stage="done", finished=1700000010.0)
        yield tc, jid


def test_report_lists_everything_and_escapes(done_job):
    tc, jid = done_job
    ws = tc.get(f"/api/jobs/{jid}").json()
    r = tc.get(f"/api/jobs/{jid}/export?format=html")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "A &lt;b&gt;Sample&lt;/b&gt;" in r.text and "<b>Sample</b>" not in r.text
    assert "<script" not in r.text  # the exported file is self-contained
    assert ws["findings"] and r.text.count("<article") == len(ws["findings"])
    assert sum(r.text.count(f'<li class="{c}"><span>') for c in ("ok", "part", "high", "mid", "low")) == len(ws["checks"])
    inline = tc.get(f"/api/jobs/{jid}/export?format=html&inline=1&print=1")
    assert "inline" in inline.headers["content-disposition"] and "/js/report_print.js" in inline.text


def test_signature_binds_the_content(done_job):
    tc, jid = done_job
    url, export = f"/api/jobs/{jid}/sign", f"/api/jobs/{jid}/export?format=html"
    state = lambda: tc.get(f"/api/jobs/{jid}").json()["sign_state"]
    assert state() == "none" and "<img" not in tc.get(export).text
    for bad in (
        "",
        "张三",
        "data:image/svg+xml;base64,PHN2Zz4=",
        "data:image/png;base64,R0lGODlhAQABAAAAACw=",
        "data:image/png;base64," + "A" * 600_000,
    ):
        assert tc.post(url, json={"image": bad}).status_code == 400, bad[:40]
    assert tc.post(url, json={"image": SIG}).json()["sign_state"] == "valid"
    assert SIG in tc.get(export).text

    fp = tc.get(f"/api/jobs/{jid}").json()["findings"][0]["fingerprint"]
    triage = lambda st: tc.post(
        f"/api/jobs/{jid}/triage", json={"fingerprint": fp, "status": st, "note": "原文无误" if st == "dismissed" else ""}
    )
    triage("dismissed")
    assert state() == "stale" and SIG not in tc.get(export).text  # an outdated signature is never printed
    triage("open")
    assert state() == "valid"
    assert tc.delete(url).json()["sign_state"] == "none"


def test_signing_keeps_older_self_check_records(done_job):
    tc, jid = done_job
    tc.app.state.db.set_attest(jid, {"answers": {"A1": {"value": "yes"}}, "sign": None})
    tc.post(f"/api/jobs/{jid}/sign", json={"image": SIG})
    assert tc.app.state.db.get_attest(jid)["answers"] == {"A1": {"value": "yes"}}


def test_finding_layout_and_unfinished_text():
    f = {
        "severity": "BLOCKER",
        "title": "t",
        "page": 2,
        "triage": {"status": "resolved", "note": "已补 <数据>"},
        "evidence": "正文写作XX.X%。原文「an increase of XX.X% relative to <i>baseline</i> (see Section ??)」 对照「Viability (%)」 对照「Intensity」",
    }
    out = report._finding(1, f)
    assert out.count("<mark>") == 3 and "<mark>XX.X%</mark>" in out and "<mark>??</mark>" in out
    assert (
        "&lt;i&gt;baseline" in out
        and "<i>baseline" not in out
        and "已补 &lt;数据&gt;" in out
        and '<span class="pill high">严重</span>' in out
    )
    assert "<span>Viability (%)</span><span>Intensity</span>" in out  # table cells share one line
    for ordinary in ("Exxon and the XX chromosome", "why? because", "a TODOlist"):
        assert "<mark>" not in report._t(ordinary)


def test_unrecognisable_characters():
    assert report.plain("正\u2f42 \u2eda e\ufb03cient \U0001d465\u200b") == "正文 页 efficient x"
    assert report.plain("a \ue001\ue002 b (cid:12)") == "a [符号] b [符号]"
    assert report.plain("10⁻⁵ λτ̂ ≥ 37°C") == "10⁻⁵ λτ̂ ≥ 37°C"


def test_false_alarm_needs_a_reason_and_is_listed_apart(done_job):
    tc, jid = done_job
    f = tc.get(f"/api/jobs/{jid}").json()["findings"][0]
    mark = lambda note: tc.post(f"/api/jobs/{jid}/triage", json={"fingerprint": f["fingerprint"], "status": "dismissed", "note": note})
    before = tc.get(f"/api/jobs/{jid}/export?format=html").text
    assert mark("").status_code == 400 and mark("  ").status_code == 400
    assert mark("图 2 是示意图 <x>").status_code == 200
    after = tc.get(f"/api/jobs/{jid}/export?format=html").text
    assert after.count("<article") == before.count("<article") - 1
    code = lambda t: t.split("报告校验码 <code>")[1][:16]
    assert code(before) != code(after)  # the printed code covers notes and handling
    assert "误报</span>" in after and "图 2 是示意图 &lt;x&gt;" in after


def test_handling_moves_every_count(done_job):
    """List, history and report agree: numbers are what is still open."""
    import re

    tc, jid = done_job
    job = lambda: next(j for j in tc.get("/api/jobs").json() if j["id"] == jid)["counts"]
    page = lambda: tc.get(f"/api/jobs/{jid}/export?format=html").text
    headline = lambda: int(re.search(r'class="verdict">(\d+) 处待处理', page())[1]) if "处待处理" in page() else 0
    findings = tc.get(f"/api/jobs/{jid}").json()["findings"]
    n = len(findings)
    assert n and headline() == sum(job()["open"].values()) == n
    set_ = lambda f, st, note="": tc.post(f"/api/jobs/{jid}/triage", json={"fingerprint": f["fingerprint"], "status": st, "note": note})
    set_(findings[0], "resolved", "已改")
    assert headline() == sum(job()["open"].values()) == n - 1 and ("处待处理" in page()) == (n > 1) and "已改" in page()
    for f in findings:
        set_(f, "dismissed", "原文无误")
    assert headline() == sum(job()["open"].values()) == 0 and job()["total"] == n
    assert not re.search(r"\d+ 处</b>", page())  # nothing left to point at in the checklist
    set_(findings[0], "open")
    assert headline() == 1


def test_unfinished_check_never_reads_as_passed():
    f = {"check": "citation.verify", "severity": "HIGH", "triage": {"status": "resolved"}}
    row = lambda status, live, fixed: report._checklist([{"check": "citation.verify", "status": status}], live, fixed)
    assert "已处理" in row("ok", [], [f]) and "1 处" in row("partial", [f], [])
    assert "未完成" in row("partial", [], [f]) and "已处理" not in row("partial", [], [f])


def test_saved_signature_can_be_read_back(done_job):
    tc, jid = done_job
    assert tc.get(f"/api/jobs/{jid}/sign").json() == {"sign_state": "none", "image": None}
    tc.post(f"/api/jobs/{jid}/sign", json={"image": SIG})
    assert tc.get(f"/api/jobs/{jid}/sign").json() == {"sign_state": "valid", "image": SIG}


def test_pdf(done_job, monkeypatch):
    tc, jid = done_job
    monkeypatch.setenv("CHROME_BIN", "/nonexistent")
    assert tc.get(f"/api/jobs/{jid}/export?format=pdf").status_code == 501  # the page then prints from the user's browser
    monkeypatch.delenv("CHROME_BIN")
    if not report.find_browser():
        pytest.skip("no Chromium-family browser")
    r = tc.get(f"/api/jobs/{jid}/export?format=pdf")
    if r.status_code == 501 and sys.platform == "linux" and not os.environ.get("CI"):
        pytest.skip("no Chinese font")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    import re

    import pymupdf

    with pymupdf.open(stream=r.content, filetype="pdf") as doc:
        assert "论文核查报告" in doc[0].get_text()
        maps = b"".join(doc.xref_stream(x) or b"" for x in range(1, doc.xref_length()) if doc.xref_is_stream(x))
    assert not re.search(rb"<2[EeFf][0-9A-Fa-f]{2}>", b"".join(re.findall(rb"beginbf.*?endbf", maps, re.S)))  # copy and search work


def test_a_pdf_with_missing_characters_is_refused():
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "\0文核查报告", fontname="china-s")
    assert not report.readable(doc.tobytes())
    page.insert_text((50, 90), "论文核查报告", fontname="china-s")
    assert report.readable(doc.tobytes())


def test_text_layer_ranges():
    import pymupdf

    doc = pymupdf.open()
    doc.new_page()
    x = doc.get_new_xref()
    doc.update_object(x, "<<>>")
    doc.update_stream(
        x, b"begincmap\n1 beginbfchar\n<01> <2F42>\nendbfchar\n1 beginbfrange\n<10> <12> <2F00>\n<20> <21> <4E00>\nendbfrange\nendcmap"
    )
    doc.xref_set_key(doc[0].xref, "Extra", f"{x} 0 R")
    with pymupdf.open(stream=report.fix_text_layer(doc.tobytes()), filetype="pdf") as out:
        cmap = next(s for i in range(1, out.xref_length()) if out.xref_is_stream(i) and b"begincmap" in (s := out.xref_stream(i)))
    assert b"<01> <6587>" in cmap and b"<10> <12> [<4E00> <4E28> <4E36>]" in cmap and b"<20> <21> <4E00>" in cmap


def test_citation_only_lists_only_its_own_checks(tmp_path):
    app = create_app(data_dir=tmp_path / "data", repo_root=ROOT, workers=1, start_worker_loop=False)
    with TestClient(app) as tc:
        jid = tc.post(
            "/api/jobs",
            files={"file": ("sample.pdf", (ROOT / "tests/sample.pdf").read_bytes(), "application/pdf")},
            data={"mode": "citation_only", "online": "0"},
        ).json()["id"]
        jdir = tc.app.state.data_dir / "jobs" / jid
        (jdir / "job_config.json").write_text(
            json.dumps(
                {
                    "id": jid,
                    "mode": "citation_only",
                    "harness": "program_only",
                    "model": "",
                    "online": False,
                    "repo_root": str(ROOT),
                    "cache_db": "",
                }
            ),
            encoding="utf-8",
        )
        assert run_job(jdir) == 0
        tc.app.state.db.update_job(jid, state="done", stage="done")
        ws = tc.get(f"/api/jobs/{jid}").json()
        assert ws["checks"] and all(c["check"].startswith("citation.") for c in ws["checks"])
        assert "不在本次程序检查范围内" not in tc.get(f"/api/jobs/{jid}/export?format=html").text
