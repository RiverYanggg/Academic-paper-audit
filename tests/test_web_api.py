"""Backend API, DB, worker, locator, exporter, and security tests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.config import REPO_ROOT, redact_secrets
from web.worker import run_job, safe_locate_finding

SAMPLE_PDF = REPO_ROOT / "tests" / "sample.pdf"


@pytest.fixture()
def client(tmp_path: Path):
    app = create_app(data_dir=tmp_path / "web_data", repo_root=REPO_ROOT, workers=1, start_worker_loop=False)
    with TestClient(app) as tc:
        yield tc


def test_health_harnesses_and_secret_redaction(client: TestClient, monkeypatch):
    fake_secret = "sk-supersecretkey9876543210abcdef"
    monkeypatch.setenv("DEEPSEEK_API_KEY", fake_secret)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True
    assert r_health.headers["x-content-type-options"] == "nosniff"
    assert r_health.headers["x-frame-options"] == "DENY"
    assert "script-src 'self'" in r_health.headers["content-security-policy"]
    assert "no-store" in r_health.headers["cache-control"]

    r_h = client.get("/api/harnesses")
    assert r_h.status_code == 200
    body_text = r_h.text
    assert fake_secret not in body_text
    assert "sk-supersecret" not in body_text

    data = r_h.json()
    ids = {h["id"] for h in data["harnesses"]}
    assert {"codex", "antigravity", "claude", "deepseek", "program_only"}.issubset(ids)
    assert data["retraction_count"] >= 0

    assert fake_secret not in redact_secrets(f"Authorization: Bearer {fake_secret} DEEPSEEK_API_KEY={fake_secret}")


def test_benchmarks_and_path_traversal_protection(client: TestClient):
    r = client.get("/api/benchmarks")
    assert r.status_code == 200
    samples = r.json()["samples"]
    assert any(s["id"] == "sample" for s in samples)

    # Path traversal in benchmark_id
    r_bad = client.post("/api/jobs", json={"benchmark_id": "../../etc/passwd", "mode": "program_only"})
    assert r_bad.status_code == 400

    # Invalid job_id / page path traversal
    assert client.get("/api/jobs/..%2Fetc/pages/1.jpg").status_code in (400, 404)
    assert client.get("/api/jobs/notvalidid").status_code == 400
    assert client.get("/api/jobs/abcdef123456/pages/0.jpg").status_code == 404


def test_upload_validation_rejects_non_pdf(client: TestClient):
    r = client.post(
        "/api/jobs",
        files={"file": ("evil.pdf", b"NOT A PDF CONTENT", "application/pdf")},
        data={"mode": "program_only"},
    )
    assert r.status_code == 400


def test_full_program_only_job_lifecycle_exports_triage_sse(client: TestClient):
    # 1. Create job via upload
    r = client.post(
        "/api/jobs",
        files={"file": ("sample.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")},
        data={"mode": "program_only", "online": "0", "title": "Sample <script>alert(1)</script> Audit"},
    )
    assert r.status_code == 200
    jid = r.json()["id"]
    assert r.json()["job"]["state"] == "queued"

    # 2. Run worker synchronously on the job dir
    jdir = client.app.state.data_dir / "jobs" / jid
    (jdir / "job_config.json").write_text(
        json.dumps(
            {
                "id": jid,
                "mode": "program_only",
                "harness": "program_only",
                "model": "",
                "online": False,
                "repo_root": str(REPO_ROOT),
                "cache_db": str(client.app.state.data_dir / "http_cache.sqlite"),
            }
        ),
        encoding="utf-8",
    )
    rc = run_job(jdir)
    assert rc == 0
    client.app.state.db.update_job(jid, state="done", stage="done", finished=1700000010.0)

    # 3. Inspect job list & workspace
    jobs = client.get("/api/jobs").json()
    assert any(j["id"] == jid and j["state"] == "done" for j in jobs)

    ws = client.get(f"/api/jobs/{jid}").json()
    assert ws["job"]["state"] == "done"
    assert ws["report"] is not None
    assert len(ws["progress"]["pages"]) == 1
    assert len(ws["checks"]) >= 20
    assert ws["findings"], "sample.pdf should trigger at least 1 deterministic finding"

    # 4. Page image & PDF download
    r_img = client.get(f"/api/jobs/{jid}/pages/1.jpg")
    assert r_img.status_code == 200
    assert r_img.headers["content-type"].startswith("image/jpeg")

    r_pdf = client.get(f"/api/jobs/{jid}/paper.pdf")
    assert r_pdf.status_code == 200
    assert r_pdf.content.startswith(b"%PDF-")

    # 5. Triage persistence
    fp = ws["findings"][0]["fingerprint"]
    r_tr = client.post(f"/api/jobs/{jid}/triage", json={"fingerprint": fp, "status": "resolved", "note": "Verified in lab"})
    assert r_tr.status_code == 200
    assert r_tr.json()["triage"][fp]["status"] == "resolved"
    ws2 = client.get(f"/api/jobs/{jid}").json()
    assert ws2["findings"][0]["triage"]["status"] == "resolved"
    assert ws2["findings"][0]["triage"]["note"] == "Verified in lab"

    # 6. Multi-format exports & XSS escaping
    r_md = client.get(f"/api/jobs/{jid}/export?format=md")
    assert r_md.status_code == 200
    assert "Verified in lab" in r_md.text

    r_json = client.get(f"/api/jobs/{jid}/export?format=json")
    assert r_json.status_code == 200
    exp_json = r_json.json()
    assert exp_json["studio_meta"]["triage"][fp]["status"] == "resolved"

    r_html = client.get(f"/api/jobs/{jid}/export?format=html")
    assert r_html.status_code == 200
    assert "<script>alert(1)</script>" not in r_html.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r_html.text

    assert client.get(f"/api/jobs/{jid}/export?format=docx").status_code == 400

    # 7. SSE stream on completed job emits progress + done cleanly
    with client.stream("GET", f"/api/jobs/{jid}/events") as sresp:
        assert sresp.status_code == 200
        body = "".join(sresp.iter_text())
        assert "event: progress" in body
        assert "event: done" in body

    # 8. Delete job cleans DB and directory
    r_del = client.delete(f"/api/jobs/{jid}")
    assert r_del.status_code == 200
    assert not jdir.exists()
    assert client.get(f"/api/jobs/{jid}").status_code == 404


def test_cancel_retry_and_fallback_export(client: TestClient):
    r = client.post("/api/jobs", json={"benchmark_id": "sample", "mode": "full", "harness": "deepseek"})
    assert r.status_code == 200
    jid = r.json()["id"]

    # Cancel queued job
    rc = client.post(f"/api/jobs/{jid}/cancel")
    assert rc.status_code == 200
    assert rc.json()["job"]["state"] == "cancelled"

    # Retry with different mode/harness
    rr = client.post(f"/api/jobs/{jid}/retry", json={"mode": "citation_only", "online": False})
    assert rr.status_code == 200
    assert rr.json()["job"]["state"] == "queued"
    assert rr.json()["job"]["mode"] == "citation_only"
    assert rr.json()["job"]["harness"] == "program_only"

    # Simulate failed agent job that already produced signals.json -> test fallback-export
    jdir = client.app.state.data_dir / "jobs" / jid
    from scan import scan as skill_scan

    skill_scan(jdir / "paper.pdf", jdir / "signals.json", online=False)
    client.app.state.db.update_job(jid, state="failed", stage="failed", error="simulated agent timeout")

    rf = client.post(f"/api/jobs/{jid}/fallback-export")
    assert rf.status_code == 200
    assert rf.json()["job"]["state"] == "done"
    assert rf.json()["job"]["has_report"] is True


def test_safe_locate_finding_fixes_one_indexed_page_bug():
    from auditcore.context import Paper
    from auditcore.locate import Index

    ix = Index(Paper(pdf=SAMPLE_PDF))
    finding = {
        "check": "logic.agent",
        "location": "p.1 Table 1",
        "title": "合计错误",
        "evidence": "表格中写道“Recovered 70 patients”，但与分项不符。",
    }
    boxes = safe_locate_finding(ix, finding)
    assert boxes, "Should locate quoted text on stated page 1"
    assert boxes[0]["page"] == 1
    assert boxes[0]["rects"]


def test_precomputed_benchmark_import_if_available(client: TestClient):
    if not (REPO_ROOT / "benchmark" / "web" / "P057" / "report.json").is_file():
        pytest.skip("Local benchmark/web/P057 not present")
    r = client.post(
        "/api/jobs",
        json={"benchmark_id": "P057", "use_precomputed": True, "mode": "full"},
    )
    assert r.status_code == 200
    jid = r.json()["id"]
    ws = client.get(f"/api/jobs/{jid}").json()
    assert ws["job"]["state"] == "done"
    assert ws["job"]["source"] == "precomputed"
    assert ws["summary"]
    assert ws["findings"]
    assert client.get(f"/api/jobs/{jid}/pages/1.jpg").status_code == 200


def test_online_defaults_to_true_and_can_be_disabled(client: TestClient):
    # Omitting `online` in JSON defaults to True
    r_json = client.post("/api/jobs", json={"benchmark_id": "sample", "mode": "program_only"})
    assert r_json.status_code == 200
    assert r_json.json()["job"]["online"] is True

    # Omitting `online` in multipart upload defaults to True
    r_mp = client.post(
        "/api/jobs",
        files={"file": ("sample.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")},
        data={"mode": "program_only"},
    )
    assert r_mp.status_code == 200
    assert r_mp.json()["job"]["online"] is True

    # Explicit offline ("0" / False) is respected
    r_off = client.post("/api/jobs", json={"benchmark_id": "sample", "mode": "program_only", "online": False})
    assert r_off.status_code == 200
    assert r_off.json()["job"]["online"] is False


def test_examples_discovery_and_submission(tmp_path: Path):
    # Isolated repo_root with examples/*.pdf and tests/sample.pdf
    fake_repo = tmp_path / "repo"
    (fake_repo / "examples").mkdir(parents=True)
    (fake_repo / "tests").mkdir(parents=True)
    shutil.copyfile(SAMPLE_PDF, fake_repo / "tests" / "sample.pdf")
    shutil.copyfile(SAMPLE_PDF, fake_repo / "examples" / "01_demo_case.pdf")

    app = create_app(data_dir=tmp_path / "web_data", repo_root=fake_repo, workers=1, start_worker_loop=False)
    with TestClient(app) as tc:
        samples = tc.get("/api/benchmarks").json()["samples"]
        assert samples[0]["id"] == "example:01_demo_case"
        assert samples[0]["group"] == "内置演示样例"
        assert samples[0]["path"] == "examples/01_demo_case.pdf"
        assert samples[0]["pages"] == 1
        assert samples[1]["id"] == "sample"

        # Path traversal rejected
        assert tc.post("/api/jobs", json={"benchmark_id": "example:../tests/sample", "mode": "program_only"}).status_code == 400

        # Valid example submission works
        r = tc.post("/api/jobs", json={"benchmark_id": "example:01_demo_case", "mode": "program_only", "online": False})
        assert r.status_code == 200
        assert r.json()["job"]["source"] == "example"
        assert r.json()["job"]["benchmark_id"] == "example:01_demo_case"


def test_real_repo_examples_if_present(client: TestClient):
    ex_pdfs = sorted((REPO_ROOT / "examples").glob("*.pdf")) if (REPO_ROOT / "examples").is_dir() else []
    if not ex_pdfs:
        pytest.skip("examples/*.pdf not yet generated")
    samples = client.get("/api/benchmarks").json()["samples"]
    top = samples[: len(ex_pdfs)]
    top_ids = [s["id"] for s in top]
    assert top_ids == [f"example:{p.stem}" for p in ex_pdfs]
    assert all(s["group"] == "内置演示样例" for s in top)
    by_id = {s["id"]: s for s in top}
    assert by_id["example:01_fabricated_curves_and_citations"]["title"] == "伪随机曲线与虚假引用演示"
    assert "伪随机曲线" in by_id["example:01_fabricated_curves_and_citations"]["tags"]
    assert by_id["example:01_fabricated_curves_and_citations"]["description"]
    assert by_id["example:02_image_duplication_and_llm_residue"]["title"] == "图像复用与 AI 生成残留演示"
    assert by_id["example:03_clean_control_paper"]["title"] == "规范论文对照样本"
    assert by_id["example:04_citation_integrity_and_retraction"]["title"] == "参考文献失实与撤稿引用演示"
    assert "已撤稿文献" in by_id["example:04_citation_integrity_and_retraction"]["tags"]
    assert "虚假引用" in by_id["example:04_citation_integrity_and_retraction"]["tags"]
    assert len(ex_pdfs) >= 4

    r = client.post("/api/jobs", json={"benchmark_id": top_ids[0], "mode": "program_only", "online": False})
    assert r.status_code == 200
    assert r.json()["job"]["source"] == "example"


def test_queue_ahead_reporting(client: TestClient):
    r1 = client.post("/api/jobs", json={"benchmark_id": "sample", "mode": "program_only", "online": False})
    assert r1.status_code == 200
    j1 = r1.json()["job"]
    assert j1["state"] == "queued"
    assert j1["queue_ahead"] == 0

    r2 = client.post("/api/jobs", json={"benchmark_id": "sample", "mode": "program_only", "online": False})
    assert r2.status_code == 200
    j2 = r2.json()["job"]
    assert j2["queue_ahead"] == 1

    # Mark first job as running -> second job still sees 1 ahead, first job sees 0
    client.app.state.db.update_job(j1["id"], state="running", stage="program_scan")
    ws1 = client.get(f"/api/jobs/{j1['id']}").json()
    ws2 = client.get(f"/api/jobs/{j2['id']}").json()
    assert ws1["job"]["queue_ahead"] == 0
    assert ws2["job"]["queue_ahead"] == 1

    # Cancel first job -> second job is now at front of queue (0 ahead)
    client.post(f"/api/jobs/{j1['id']}/cancel")
    ws2_after = client.get(f"/api/jobs/{j2['id']}").json()
    assert ws2_after["job"]["queue_ahead"] == 0


def test_structured_calculations_preserved_in_workspace_and_exports(client: TestClient):
    from export import export as skill_export

    r = client.post("/api/jobs", json={"benchmark_id": "sample", "mode": "full", "online": False})
    assert r.status_code == 200
    jid = r.json()["id"]
    jdir = client.app.state.data_dir / "jobs" / jid
    review = {
        "summary": "ok",
        "limitations": "",
        "issues": [],
        "fallback": "",
        "status": "ok",
        "calculations": [
            {"target": "Table 1", "page": 1, "status": "consistent", "kind": "sum", "detail": "10+20=30 一致"},
            {
                "target": "Table 2",
                "page": 2,
                "status": "mismatch",
                "kind": "delta",
                "printed": "5.0",
                "computed": "6.0",
                "diff": "1.0",
                "detail": "差值不符",
            },
            {"target": "Table 3", "page": 3, "status": "uncertain", "detail": "缺原始分布"},
        ],
    }
    skill_export(jdir / "paper.pdf", {}, review, jdir, pages=False)
    client.app.state.db.update_job(jid, state="done", stage="done")

    ws = client.get(f"/api/jobs/{jid}").json()
    assert len(ws["calculations"]) == 3
    assert isinstance(ws["calculations"][0], dict)
    assert [c["status"] for c in ws["calculations"]] == ["consistent", "mismatch", "uncertain"]

    md = client.get(f"/api/jobs/{jid}/export?format=md").text
    assert "[符合] Table 1" in md
    assert "[不符合] Table 2" in md
    assert "[存疑] Table 3" in md
    html_text = client.get(f"/api/jobs/{jid}/export?format=html").text
    assert "AI 复算不符：Table 2" in html_text
    assert "<h3>Table 3</h3>" in html_text  # its own level, 待核实, next to the others
    counts = ws["job"]["counts"]
    still_open = len(ws["findings"]) + len(ws["verify_items"])
    assert counts["verify"] == len(ws["verify_items"]) == 1 and sum(counts["open"].values()) == still_open
    assert f'class="verdict">{still_open} 处待处理' in html_text


def test_retired_checks_filtered_from_legacy_saved_reports(client: TestClient):
    r = client.post("/api/jobs", json={"benchmark_id": "sample", "mode": "program_only", "online": False})
    assert r.status_code == 200
    jid = r.json()["id"]
    jdir = client.app.state.data_dir / "jobs" / jid

    legacy_report = {
        "version": "1.0.0-skill",
        "created": "2026-01-01 00:00:00 +0800",
        "pdf": "sample.pdf",
        "title": "Legacy Report",
        "inputs": {"pdf": "deadbeef"},
        "llm": "none",
        "offline": True,
        "sha": "legacysha",
        "checks": [
            {
                "check": "text.placeholder",
                "name": "正文占位",
                "status": "ok",
                "note": "",
                "required": True,
                "seconds": 0.1,
                "stats": {},
                "findings": [],
            },
            {
                "check": "figure.gallery",
                "name": "历史图库",
                "status": "partial",
                "note": "retired",
                "required": False,
                "seconds": 0.0,
                "stats": {},
                "findings": [],
            },
            {
                "check": "text.overlap",
                "name": "历史文本重叠",
                "status": "skipped",
                "note": "retired",
                "required": False,
                "seconds": 0.0,
                "stats": {},
                "findings": [],
            },
        ],
    }
    legacy_progress = {
        "stage": "done",
        "percent": 100,
        "pages": [[612, 792]],
        "steps": [
            {"id": "text.placeholder", "name": "正文占位", "state": "ok", "n": 0},
            {"id": "figure.gallery", "name": "历史图库", "state": "skipped", "n": 0},
            {"id": "text.overlap", "name": "历史文本重叠", "state": "skipped", "n": 0},
        ],
        "agent": {"state": "skipped", "act": "", "seconds": 0},
    }
    (jdir / "report.json").write_text(json.dumps(legacy_report, ensure_ascii=False), encoding="utf-8")
    (jdir / "progress.json").write_text(json.dumps(legacy_progress, ensure_ascii=False), encoding="utf-8")
    client.app.state.db.update_job(jid, state="done", stage="done", finished=1700000010.0)

    ws = client.get(f"/api/jobs/{jid}").json()
    check_ids = [c["check"] for c in ws["checks"]]
    assert check_ids == ["text.placeholder"]
    assert [c["check"] for c in ws["report"]["checks"]] == ["text.placeholder"]
    assert [s["id"] for s in ws["progress"]["steps"]] == ["text.placeholder"]
    assert ws["job"]["counts"]["gaps"] == 0

    with client.stream("GET", f"/api/jobs/{jid}/events") as sresp:
        body = "".join(sresp.iter_text())
        assert "figure.gallery" not in body
        assert "text.overlap" not in body


def test_chat_endpoints_validation(client: TestClient):
    r = client.post("/api/jobs", json={"benchmark_id": "sample", "mode": "program_only", "online": False})
    jid = r.json()["id"]

    rg = client.get(f"/api/jobs/{jid}/chat")
    assert rg.status_code == 200
    body = rg.json()
    assert body["messages"] == []
    assert body["sessions"] == []
    assert body["session_id"] is None

    # Empty message rejected
    rb = client.post(f"/api/jobs/{jid}/chat", json={"text": "   "})
    assert rb.status_code == 400

    # Backward-compatible no-body /chat/stop
    rs = client.post(f"/api/jobs/{jid}/chat/stop")
    assert rs.status_code == 200


def test_chat_multi_session_lifecycle_and_legacy_migration(tmp_path: Path, monkeypatch):
    import sqlite3
    import subprocess as _sp

    data_dir = tmp_path / "legacy_data"
    data_dir.mkdir(parents=True)
    db_path = data_dir / "studio.db"
    jid = "aabbccddeeff"

    # 1. Seed a legacy pre-session SQLite DB without chat_sessions or chat_messages.session_id
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE jobs (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, filename TEXT NOT NULL,
            pdf_sha256 TEXT NOT NULL DEFAULT '', pages INT NOT NULL DEFAULT 1,
            scanned_warning INT NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'sample',
            benchmark_id TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT 'program_only',
            harness TEXT NOT NULL DEFAULT 'program_only', model TEXT NOT NULL DEFAULT '',
            online INT NOT NULL DEFAULT 1, state TEXT NOT NULL DEFAULT 'done',
            stage TEXT NOT NULL DEFAULT 'done', created REAL NOT NULL,
            started REAL, finished REAL, error TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE finding_triage (
            job_id TEXT NOT NULL, fingerprint TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
            note TEXT NOT NULL DEFAULT '', updated REAL NOT NULL, PRIMARY KEY (job_id, fingerprint)
        );
        CREATE TABLE chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, role TEXT NOT NULL,
            text TEXT NOT NULL, fp TEXT, fp_title TEXT, state TEXT NOT NULL DEFAULT 'done', ts REAL NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO jobs(id,title,filename,created,started,finished) VALUES(?,?,?,?,?,?)",
        (jid, "Legacy Paper", "sample.pdf", 1700000000.0, 1700000001.0, 1700000010.0),
    )
    conn.execute(
        "INSERT INTO chat_messages(job_id,role,text,state,ts) VALUES(?,?,?,?,?)",
        (jid, "user", "第一条历史提问关于表1均值", "done", 1700000100.0),
    )
    conn.execute(
        "INSERT INTO chat_messages(job_id,role,text,state,ts) VALUES(?,?,?,?,?)",
        (jid, "ai", "这是历史回答", "done", 1700000105.0),
    )
    conn.commit()
    conn.close()

    # Seed minimal report.json so POST /chat is allowed
    jdir = data_dir / "jobs" / jid
    jdir.mkdir(parents=True)
    (jdir / "report.json").write_text(
        json.dumps(
            {
                "version": "1.0.0-skill",
                "created": "2026-01-01",
                "pdf": "sample.pdf",
                "title": "Legacy Paper",
                "inputs": {"pdf": "abc"},
                "llm": "none",
                "offline": True,
                "sha": "sha1",
                "checks": [],
            }
        ),
        encoding="utf-8",
    )

    class _DummyProc:
        pid = 999999

        def poll(self):
            return None

        def terminate(self):
            pass

    monkeypatch.setattr(_sp, "Popen", lambda *a, **kw: _DummyProc())
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-dummykey1234567890")

    app = create_app(data_dir=data_dir, repo_root=REPO_ROOT, workers=1, start_worker_loop=False)
    with TestClient(app) as tc:
        # Legacy migration backfilled 1 session with the 2 existing messages
        r0 = tc.get(f"/api/jobs/{jid}/chat")
        assert r0.status_code == 200
        d0 = r0.json()
        legacy_sid = d0["session_id"]
        assert legacy_sid == f"s_{jid[:8]}_0"
        assert len(d0["sessions"]) == 1
        assert d0["sessions"][0]["title"] == "第一条历史提问关于表1均值"
        assert d0["sessions"][0]["message_count"] == 2
        assert len(d0["messages"]) == 2

        # Create a new empty session
        r1 = tc.post(f"/api/jobs/{jid}/chat/sessions", json={})
        assert r1.status_code == 200
        d1 = r1.json()
        new_sid = d1["session_id"]
        assert new_sid != legacy_sid
        assert d1["messages"] == []
        assert len(d1["sessions"]) == 2
        assert any(s["id"] == new_sid and s["title"] == "新对话" and s["message_count"] == 0 for s in d1["sessions"])

        # Post a message into the new session -> auto-titles session and keeps legacy session isolated
        r2 = tc.post(f"/api/jobs/{jid}/chat", json={"session_id": new_sid, "text": "请解释图2的共享噪声问题详情"})
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["session_id"] == new_sid
        assert len(d2["messages"]) == 2  # user + running ai
        new_meta = next(s for s in d2["sessions"] if s["id"] == new_sid)
        assert new_meta["title"] == "请解释图2的共享噪声问题详情"
        assert new_meta["message_count"] == 2

        # Stop running message in new_sid specifically
        r_stop = tc.post(f"/api/jobs/{jid}/chat/stop", json={"session_id": new_sid})
        assert r_stop.status_code == 200
        assert r_stop.json()["messages"][-1]["state"] == "stopped"

        # Switching back to legacy_sid returns only the 2 legacy messages
        r_leg = tc.get(f"/api/jobs/{jid}/chat", params={"session_id": legacy_sid})
        assert r_leg.status_code == 200
        assert r_leg.json()["session_id"] == legacy_sid
        assert [m["text"] for m in r_leg.json()["messages"]] == ["第一条历史提问关于表1均值", "这是历史回答"]

        # Delete new_sid -> falls back cleanly to legacy_sid
        r_del = tc.delete(f"/api/jobs/{jid}/chat/sessions/{new_sid}")
        assert r_del.status_code == 200
        d_del = r_del.json()
        assert d_del["session_id"] == legacy_sid
        assert len(d_del["sessions"]) == 1
        assert len(d_del["messages"]) == 2
