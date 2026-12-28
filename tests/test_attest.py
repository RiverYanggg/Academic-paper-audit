"""Author self-check (一作自查) rules, signing, invalidation and signed-report export."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web import attest
from web.app import create_app
from web.config import REPO_ROOT
from web.worker import run_job

SAMPLE_PDF = REPO_ROOT / "tests" / "sample.pdf"
# 1x1 transparent PNG
SIG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="


@pytest.fixture()
def done_job(tmp_path: Path):
    app = create_app(data_dir=tmp_path / "web_data", repo_root=REPO_ROOT, workers=1, start_worker_loop=False)
    with TestClient(app) as tc:
        r = tc.post("/api/jobs", files={"file": ("sample.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")},
                    data={"mode": "program_only", "online": "0", "title": "Attest <b>Sample</b>"})
        jid = r.json()["id"]
        jdir = tc.app.state.data_dir / "jobs" / jid
        (jdir / "job_config.json").write_text(json.dumps({
            "id": jid, "mode": "program_only", "harness": "program_only", "model": "", "online": False,
            "repo_root": str(REPO_ROOT), "cache_db": str(tc.app.state.data_dir / "http_cache.sqlite"),
        }), encoding="utf-8")
        assert run_job(jdir) == 0
        tc.app.state.db.update_job(jid, state="done", stage="done", finished=1700000010.0)
        yield tc, jid


def _fill_all(tc: TestClient, jid: str) -> dict:
    answers = {}
    for it in attest.all_items():
        if not attest.is_required(it):
            continue
        note = "/data/archive/run1" if it.get("evidence") else ""
        answers[it["id"]] = {"value": "yes", "note": note}
    return tc.post(f"/api/jobs/{jid}/attest", json={"answers": answers, "ai_stages": ["润色翻译"]}).json()


def test_checklist_shape_and_levels():
    ids = [i["id"] for i in attest.all_items()]
    assert len(ids) == len(set(ids))
    assert {i["level"] for i in attest.all_items()} == {"L0", "L1", "L2"}
    assert [i["id"] for i in attest.all_items() if not attest.is_required(i)] == ["A5", "D3"]


def test_rules_block_signing_until_complete(done_job):
    tc, jid = done_job
    ev = tc.get(f"/api/jobs/{jid}/attest").json()
    assert not ev["can_sign"]
    assert ev["progress"] == {"done": 0, "total": 15, "optional_done": 0, "optional_total": 2}
    # Optional (L2) items never block
    assert not any(p["id"] in ("A5", "D3") for p in ev["problems"])
    assert tc.post(f"/api/jobs/{jid}/attest/sign", json={"image": SIG, "confirm": True}).status_code == 409
    assert tc.post(f"/api/jobs/{jid}/attest", json={"answers": {"ZZ9": {"value": "yes"}}}).status_code == 400

    ev = _fill_all(tc, jid)
    # Findings from sample.pdf are still open -> F1 (triage item) blocks, related items raise conflicts
    assert any(p["id"] == "F1" for p in ev["problems"])
    for f in tc.get(f"/api/jobs/{jid}").json()["findings"]:
        tc.post(f"/api/jobs/{jid}/triage", json={"fingerprint": f["fingerprint"], "status": "resolved"})
    ev = tc.get(f"/api/jobs/{jid}/attest").json()
    assert ev["can_sign"], ev["problems"]
    assert not ev["conflicts"]

    # 「否」 on a required item blocks; 「不适用」 needs a reason; evidence items need a note
    ev = tc.post(f"/api/jobs/{jid}/attest", json={"answers": {"A2": {"value": "no"}}}).json()
    assert any(p["id"] == "A2" for p in ev["problems"])
    ev = tc.post(f"/api/jobs/{jid}/attest", json={"answers": {"A2": {"value": "na", "note": ""}}}).json()
    assert any(p["id"] == "A2" and "理由" in p["text"] for p in ev["problems"])
    ev = tc.post(f"/api/jobs/{jid}/attest", json={"answers": {"A2": {"value": "yes"}, "A1": {"note": ""}}}).json()
    assert any(p["id"] == "A1" and "凭证" in p["text"] for p in ev["problems"])
    ev = tc.post(f"/api/jobs/{jid}/attest", json={"answers": {"A1": {"note": "nas://lab/paper"}}, "ai_stages": ["未使用 AI", "润色翻译"]}).json()
    assert any(p["id"] == "AI" for p in ev["problems"])
    ev = tc.post(f"/api/jobs/{jid}/attest", json={"ai_stages": ["润色翻译"]}).json()
    assert ev["can_sign"]


def test_sign_invalidate_and_export(done_job):
    tc, jid = done_job
    for f in tc.get(f"/api/jobs/{jid}").json()["findings"]:
        tc.post(f"/api/jobs/{jid}/triage", json={"fingerprint": f["fingerprint"], "status": "dismissed", "note": "误报 <x>"})
    _fill_all(tc, jid)
    assert tc.get(f"/api/jobs/{jid}/attest/export?format=md").status_code == 409
    assert tc.post(f"/api/jobs/{jid}/attest/sign", json={"image": SIG}).status_code == 400
    # A signature image is required, and must really be a bounded PNG/JPEG
    for bad in ("", "张三", "data:image/svg+xml;base64,PHN2Zz4=", "data:image/png;base64,R0lGODlhAQABAAAAACw=",
                "data:image/png;base64," + "A" * 600_000):
        assert tc.post(f"/api/jobs/{jid}/attest/sign", json={"image": bad, "confirm": True}).status_code == 409, bad[:40]

    ev = tc.post(f"/api/jobs/{jid}/attest/sign", json={"image": SIG, "confirm": True}).json()
    assert ev["sign_state"] == "valid" and ev["sign"]["report_id"].startswith("SC-")

    md = tc.get(f"/api/jobs/{jid}/attest/export?format=md")
    assert md.status_code == 200 and "论文投稿前核查与作者自查报告" in md.text and f"![签名]({SIG})" in md.text
    findings = tc.get(f"/api/jobs/{jid}").json()["findings"]
    checks = tc.get(f"/api/jobs/{jid}").json()["checks"]
    # Every automated finding with its handling status and the author's note; every check; the full checklist
    for f in findings:
        assert f["title"] in md.text
    assert md.text.count("— **误报**") == len(findings) and md.text.count("作者备注：误报 <x>") == len(findings)
    assert f"## 四、自动核查执行的检查项（{len(checks)}）" in md.text
    for it in attest.all_items():
        assert it["text"] in md.text
    assert "**未完成**" in md.text  # optional items left blank are still listed
    assert "attachment" in md.headers["content-disposition"]
    js = tc.get(f"/api/jobs/{jid}/attest/export?format=json").json()
    assert js["integrity"]["valid"] and js["overview"]["required"] == 15 and js["overview"]["optional_done"] == 0
    assert js["overview"]["findings"] == len(findings) == js["overview"]["dismissed"]
    assert len(js["checks"]) == len(checks) and all(f["note"] == "误报 <x>" for f in js["findings"])
    html = tc.get(f"/api/jobs/{jid}/attest/export?format=html&inline=1")
    assert html.status_code == 200 and "inline" in html.headers["content-disposition"]
    assert "<b>Sample</b>" not in html.text and "&lt;b&gt;Sample&lt;/b&gt;" in html.text
    assert "误报 &lt;x&gt;" in html.text
    assert f'<img class="sig" alt="签名" src="{SIG}">' in html.text

    # Any change after signing invalidates the signature and blocks export
    ev = tc.post(f"/api/jobs/{jid}/attest", json={"answers": {"E3": {"value": "na", "note": "未使用外部 AI"}}}).json()
    assert ev["sign_state"] == "stale"
    assert tc.get(f"/api/jobs/{jid}/attest/export?format=md").status_code == 409

    # Reverting restores validity (signature covers content, not edit history)
    ev = tc.post(f"/api/jobs/{jid}/attest", json={"answers": {"E3": {"value": "yes", "note": ""}}}).json()
    assert ev["sign_state"] == "valid"
    # The finding handling is part of the signed report: editing a note invalidates the signature too
    fp = findings[0]["fingerprint"]
    tc.post(f"/api/jobs/{jid}/triage", json={"fingerprint": fp, "status": "dismissed", "note": "改了备注"})
    assert tc.get(f"/api/jobs/{jid}/attest").json()["sign_state"] == "stale"
    tc.post(f"/api/jobs/{jid}/triage", json={"fingerprint": fp, "status": "dismissed", "note": "误报 <x>"})
    assert tc.get(f"/api/jobs/{jid}/attest").json()["sign_state"] == "valid"
    # unsign clears it
    assert tc.delete(f"/api/jobs/{jid}/attest/sign").json()["sign_state"] == "none"

    # Deleting the job removes its attestation
    tc.delete(f"/api/jobs/{jid}")
    assert tc.app.state.db.get_attest(jid) is None
