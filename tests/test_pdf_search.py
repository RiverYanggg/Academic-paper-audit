"""PDF full-text search used by the viewer's ⌘F / Ctrl+F bar (the viewer shows page images)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from web.app import create_app
from web.config import REPO_ROOT

SAMPLE_PDF = REPO_ROOT / "tests" / "sample.pdf"


def test_search_returns_normalized_rects_and_snippets(tmp_path: Path):
    app = create_app(data_dir=tmp_path / "web_data", repo_root=REPO_ROOT, workers=1, start_worker_loop=False)
    with TestClient(app) as tc:
        r = tc.post(
            "/api/jobs",
            files={"file": ("sample.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")},
            data={"mode": "program_only", "online": "0"},
        )
        jid = r.json()["id"]
        d = tc.get(f"/api/jobs/{jid}/search", params={"q": "patients"}).json()
        assert len(d["hits"]) >= 3 and not d["truncated"]
        for hit in d["hits"]:
            assert hit["page"] == 1
            x0, y0, x1, y1 = hit["rect"]
            assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1
            assert "patients" in hit["snippet"].lower()
        # case-insensitive, whitespace-normalized
        assert len(tc.get(f"/api/jobs/{jid}/search", params={"q": "  RECOVERED   70 "}).json()["hits"]) == 1
        assert tc.get(f"/api/jobs/{jid}/search", params={"q": "zzqqxx"}).json()["hits"] == []
        assert tc.get(f"/api/jobs/{jid}/search", params={"q": ""}).json()["hits"] == []
        assert tc.get("/api/jobs/0123456789ab/search", params={"q": "x"}).status_code == 404
