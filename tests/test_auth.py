"""Multi-user auth, tenancy isolation, quotas, admin controls, CSRF guard, and Codex-only mode tests."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from harnesses import adapters
from web.app import create_app
from web.config import REPO_ROOT
from web.worker import run_job

SAMPLE_PDF = REPO_ROOT / "tests" / "sample.pdf"


def _make_auth_app(tmp_path: Path, **kwargs):
    return create_app(
        data_dir=tmp_path / "web_data",
        repo_root=REPO_ROOT,
        workers=1,
        start_worker_loop=False,
        auth_enabled=True,
        **kwargs,
    )


def test_bootstrap_and_unauthenticated_lockdown(tmp_path: Path):
    app = _make_auth_app(tmp_path)
    # Seed an orphan pre-auth job to verify bootstrap assigns it to the first admin.
    app.state.db.create_job(
        {
            "id": "abcdef123456",
            "title": "Legacy Job",
            "filename": "sample.pdf",
            "mode": "program_only",
            "harness": "program_only",
            "state": "done",
            "stage": "done",
            "owner_id": "",
        }
    )

    with TestClient(app) as c:
        h = c.get("/api/health")
        assert h.status_code == 200
        hdata = h.json()
        assert hdata["auth_enabled"] is True
        assert hdata["has_users"] is False
        assert "data_dir" not in hdata
        idx = c.get("/")
        assert idx.status_code == 200
        assert idx.headers.get("cache-control") == "no-cache"
        js_main = c.get("/js/main.js")
        assert js_main.status_code == 200
        assert js_main.headers.get("cache-control") == "no-cache"

        me = c.get("/api/auth/me").json()
        assert me["auth_enabled"] is True
        assert me["authenticated"] is False
        assert me["needs_bootstrap"] is True

        for path in ("/api/jobs", "/api/harnesses", "/api/benchmarks", "/api/admin/users", "/api/jobs/abcdef123456"):
            assert c.get(path).status_code == 401, f"expected 401 for {path}"

        # Short password rejected
        assert c.post("/api/auth/bootstrap", json={"username": "admin", "password": "short"}).status_code == 400

        # Bootstrap admin succeeds
        rb = c.post("/api/auth/bootstrap", json={"username": "admin", "display_name": "组长", "password": "AdminPassword123"})
        assert rb.status_code == 200
        assert rb.json()["user"]["role"] == "admin"
        assert "pa_session" in c.cookies

        # Second bootstrap rejected
        assert c.post("/api/auth/bootstrap", json={"username": "admin2", "password": "AdminPassword123"}).status_code == 409

        # Admin sees orphan job and health data_dir
        jobs = c.get("/api/jobs").json()
        assert any(j["id"] == "abcdef123456" for j in jobs)
        assert "data_dir" in c.get("/api/health").json()


def test_invite_registration_and_strict_cross_user_isolation(tmp_path: Path):
    app = _make_auth_app(tmp_path)

    with TestClient(app) as admin, TestClient(app) as alice, TestClient(app) as bob:
        assert admin.post("/api/auth/bootstrap", json={"username": "admin", "password": "AdminPassword123"}).status_code == 200

        # Admin creates single-use invite
        rinv = admin.post("/api/admin/invites", json={"max_uses": 1, "expires_days": 7, "daily_full_quota": 5, "note": "组内"})
        assert rinv.status_code == 200
        code = rinv.json()["invite"]["code"]

        # Alice registers with invite
        r_reg = alice.post(
            "/api/auth/register",
            json={"invite_code": code, "username": "alice", "display_name": "Alice", "password": "AlicePassword123"},
        )
        assert r_reg.status_code == 200
        assert r_reg.json()["user"]["role"] == "member"

        # Exhausted invite fails for Bob
        assert (
            bob.post(
                "/api/auth/register",
                json={"invite_code": code, "username": "bob", "password": "BobPassword123"},
            ).status_code
            == 400
        )

        # Admin creates Bob directly, Bob logs in
        assert (
            admin.post(
                "/api/admin/users",
                json={"username": "bob", "display_name": "Bob", "password": "BobPassword123", "daily_full_quota": 1},
            ).status_code
            == 200
        )
        assert bob.post("/api/auth/login", json={"username": "bob", "password": "BobPassword123"}).status_code == 200

        # Alice uploads and runs a program_only job
        rj = alice.post(
            "/api/jobs",
            files={"file": ("sample.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")},
            data={"mode": "program_only", "online": "0", "title": "Alice Secret Paper"},
        )
        assert rj.status_code == 200
        jid = rj.json()["id"]

        jdir = app.state.data_dir / "jobs" / jid
        (jdir / "job_config.json").write_text(
            json.dumps(
                {
                    "id": jid,
                    "mode": "program_only",
                    "harness": "program_only",
                    "model": "",
                    "online": False,
                    "repo_root": str(REPO_ROOT),
                    "cache_db": str(app.state.data_dir / "http_cache.sqlite"),
                }
            ),
            encoding="utf-8",
        )
        assert run_job(jdir) == 0
        app.state.db.update_job(jid, state="done", stage="done", finished=1700000010.0)

        # Alice can access her job and all assets
        assert len(alice.get("/api/jobs").json()) == 1
        assert alice.get(f"/api/jobs/{jid}").status_code == 200
        assert alice.get(f"/api/jobs/{jid}/pages/1.jpg").status_code == 200
        assert alice.get(f"/api/jobs/{jid}/paper.pdf").status_code == 200
        assert alice.get(f"/api/jobs/{jid}/search?q=patients").status_code == 200
        assert alice.get(f"/api/jobs/{jid}/export?format=md").status_code == 200
        assert alice.get(f"/api/jobs/{jid}/export?format=html").status_code == 200
        assert alice.get(f"/api/jobs/{jid}/sign").status_code == 200

        # Bob sees NO jobs and gets 404 on every single Alice job endpoint
        assert bob.get("/api/jobs").json() == []
        assert bob.get("/api/jobs?scope=all").json() == []  # non-admin cannot use scope=all
        for method, path, payload in (
            ("GET", f"/api/jobs/{jid}", None),
            ("GET", f"/api/jobs/{jid}/events", None),
            ("GET", f"/api/jobs/{jid}/pages/1.jpg", None),
            ("GET", f"/api/jobs/{jid}/paper.pdf", None),
            ("GET", f"/api/jobs/{jid}/search?q=patients", None),
            ("GET", f"/api/jobs/{jid}/export?format=md", None),
            ("GET", f"/api/jobs/{jid}/export?format=html", None),
            ("GET", f"/api/jobs/{jid}/sign", None),
            ("POST", f"/api/jobs/{jid}/sign", {"image": "data:image/png;base64,AA=="}),
            ("DELETE", f"/api/jobs/{jid}/sign", None),
            ("GET", f"/api/jobs/{jid}/chat", None),
            ("POST", f"/api/jobs/{jid}/chat/sessions", {}),
            ("POST", f"/api/jobs/{jid}/triage", {"fingerprint": "abc", "status": "resolved", "note": ""}),
            ("POST", f"/api/jobs/{jid}/cancel", {}),
            ("POST", f"/api/jobs/{jid}/retry", {}),
            ("POST", f"/api/jobs/{jid}/fallback-export", {}),
            ("DELETE", f"/api/jobs/{jid}", None),
        ):
            r = bob.request(method, path, json=payload) if payload is not None else bob.request(method, path)
            assert r.status_code == 404, f"Bob should get 404 on {method} {path}, got {r.status_code}"

        # Non-admin blocked from /api/admin/*
        assert bob.get("/api/admin/users").status_code == 403
        assert bob.post("/api/admin/invites", json={}).status_code == 403

        # Admin sees empty default scope=mine, sees Alice's job on scope=all
        assert admin.get("/api/jobs").json() == []
        all_jobs = admin.get("/api/jobs?scope=all").json()
        assert len(all_jobs) == 1
        assert all_jobs[0]["owner_name"] == "Alice"


def test_quotas_disable_revokes_session_and_csrf_guard(tmp_path: Path):
    app = _make_auth_app(tmp_path)

    with TestClient(app) as admin, TestClient(app) as bob:
        assert admin.post("/api/auth/bootstrap", json={"username": "admin", "password": "AdminPassword123"}).status_code == 200
        ru = admin.post(
            "/api/admin/users",
            json={"username": "bob", "password": "BobPassword123", "daily_full_quota": 1},
        )
        bob_id = ru.json()["user"]["id"]
        assert bob.post("/api/auth/login", json={"username": "bob", "password": "BobPassword123"}).status_code == 200

        # Origin mismatch rejected with 403
        r_csrf = bob.post(
            "/api/jobs",
            json={"benchmark_id": "sample", "mode": "program_only"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_csrf.status_code == 403

        # Daily full quota (1) enforced
        r1 = bob.post("/api/jobs", json={"benchmark_id": "sample", "mode": "full", "harness": "codex"})
        assert r1.status_code == 200
        r2 = bob.post("/api/jobs", json={"benchmark_id": "sample", "mode": "full", "harness": "codex"})
        assert r2.status_code == 429

        # Admin cannot disable self
        me_admin = admin.get("/api/auth/me").json()["user"]
        assert admin.patch(f"/api/admin/users/{me_admin['id']}", json={"enabled": False}).status_code == 400
        assert admin.patch(f"/api/admin/users/{me_admin['id']}", json={"role": "member"}).status_code == 400

        # Disabling Bob revokes his live session immediately
        assert admin.patch(f"/api/admin/users/{bob_id}", json={"enabled": False}).status_code == 200
        assert bob.get("/api/jobs").status_code == 401


def test_password_change_and_login_rate_limit(tmp_path: Path):
    app = _make_auth_app(tmp_path)

    with TestClient(app) as c:
        assert c.post("/api/auth/bootstrap", json={"username": "admin", "password": "OldPassword123"}).status_code == 200
        assert c.post("/api/auth/password", json={"old_password": "wrong", "new_password": "NewPassword456"}).status_code == 400
        assert c.post("/api/auth/password", json={"old_password": "OldPassword123", "new_password": "NewPassword456"}).status_code == 200
        assert c.post("/api/auth/logout").status_code == 200
        assert c.post("/api/auth/login", json={"username": "admin", "password": "OldPassword123"}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "admin", "password": "NewPassword456"}).status_code == 200

        # Rate limit after repeated failures
        assert c.post("/api/auth/logout").status_code == 200
        statuses = [c.post("/api/auth/login", json={"username": "admin", "password": f"WrongPass{i}"}).status_code for i in range(12)]
        assert 429 in statuses


def test_enabled_harnesses_codex_only_and_codex_home(tmp_path: Path, monkeypatch):
    fake_home = tmp_path / "codex_home"
    fake_home.mkdir()
    (fake_home / "auth.json").write_text('{"tokens":{}}', encoding="utf-8")
    (fake_home / "config.toml").write_text('model = "gpt-6.3-astra"\n', encoding="utf-8")
    fake_bin = tmp_path / "codex"
    fake_bin.write_text("#!/bin/sh\necho codex-cli 0.180.0\n", encoding="utf-8")
    fake_bin.chmod(0o755)

    monkeypatch.setenv("CODEX_HOME", str(fake_home))
    monkeypatch.setenv("CODEX_BIN", str(fake_bin))

    probed = adapters.probe_harnesses(REPO_ROOT, env={"CODEX_HOME": str(fake_home), "CODEX_BIN": str(fake_bin), "PATH": "/usr/bin"})
    codex_row = next(h for h in probed if h["id"] == "codex")
    assert codex_row["available"] is True
    assert codex_row["default_model"] == "gpt-6.3-astra"

    cmd, _, _, _ = adapters.build_harness_command(
        "codex",
        "audit paper",
        repo_root=REPO_ROOT,
        pdf_path=SAMPLE_PDF,
        out_dir=tmp_path,
        env={"CODEX_HOME": str(fake_home), "CODEX_BIN": str(fake_bin), "PATH": "/usr/bin"},
    )
    assert 'approval_policy="never"' in cmd

    app = create_app(
        data_dir=tmp_path / "web_data",
        repo_root=REPO_ROOT,
        workers=1,
        start_worker_loop=False,
        auth_enabled=False,
        enabled_harnesses=["codex", "program_only"],
    )
    with TestClient(app) as c:
        info = c.get("/api/harnesses?refresh=1").json()
        ids = {h["id"] for h in info["harnesses"]}
        assert ids == {"codex", "program_only"}
        assert info["default_harness"] == "codex"

        assert c.post("/api/jobs", json={"benchmark_id": "sample", "mode": "full", "harness": "claude"}).status_code == 400
        assert c.post("/api/jobs", json={"benchmark_id": "sample", "mode": "full", "harness": "deepseek"}).status_code == 400
        assert c.post("/api/jobs", json={"benchmark_id": "sample", "mode": "full", "harness": "codex"}).status_code == 200


def test_rate_limit_cannot_be_dodged_with_a_forged_header(tmp_path: Path):
    def statuses(folder: str, peer: str, forwarded) -> set[int]:
        with TestClient(_make_auth_app(tmp_path / folder), client=(peer, 5000)) as c:
            body = {"username": "x", "password": "nope"}
            return {c.post("/api/auth/login", json=body, headers={"x-forwarded-for": forwarded(i)}).status_code for i in range(12)}

    assert 429 in statuses("direct", "198.51.100.7", lambda i: f"203.0.113.{i}")  # no proxy: the header is ignored
    assert 429 in statuses("proxied", "127.0.0.1", lambda i: f"203.0.113.{i}, 198.51.100.7")  # only the proxy's own entry counts
    assert 429 not in statuses("many", "127.0.0.1", lambda i: f"203.0.113.{i}")  # separate visitors behind a proxy stay separate


def test_other_web_pages_cannot_use_the_local_app(tmp_path: Path):
    app = create_app(data_dir=tmp_path / "data", repo_root=REPO_ROOT, workers=1, start_worker_loop=False, local_only=True)
    pdf = {"file": ("a.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")}
    form = {"mode": "program_only", "online": "0"}
    with TestClient(app, base_url="http://127.0.0.1:8800") as c:
        send = lambda **headers: c.post("/api/jobs", files=pdf, data=form, headers=headers).status_code
        assert send(origin="https://evil.example") == send(origin="null") == 403
        assert send(origin="http://evil.example:8800", host="evil.example:8800") == 403  # a name that was pointed at this machine
        assert c.get("/api/jobs", headers={"host": "evil.example:8800"}).status_code == 403
        assert c.get("/api/jobs").json() == []
        assert send(origin="http://127.0.0.1:8800") == 200 and send() == 200
        assert c.get("/api/health", headers={"host": "localhost:8800"}).status_code == 200


def test_settings_in_the_env_file_are_used(monkeypatch, tmp_path: Path):
    from web import __main__, config

    (tmp_path / ".env").write_text("PAPER_AUDIT_AUTH=1\nPAPER_AUDIT_DAILY_FULL_QUOTA=3\n", encoding="utf-8")
    for k in ("PAPER_AUDIT_AUTH", "PAPER_AUDIT_DAILY_FULL_QUOTA"):
        monkeypatch.setenv(k, "")  # so that both are restored afterwards
        monkeypatch.delenv(k)
    load, seen = config.load_local_env, {}
    monkeypatch.setattr(__main__, "load_local_env", lambda: load(tmp_path))
    monkeypatch.setattr(__main__, "serve", lambda **kw: seen.update(kw))
    __main__.main(["--port", "1"])
    assert seen["auth_enabled"] is True and config.default_daily_quota() == 3
