"""Tests for Hugging Face citation verification, retry/circuit-breaker events, and live progress."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import requests

from auditcore.biblio import Biblio, Http, Rec, SourceDown, hf_clean_title
from auditcore.checks.citations import _verify, _verify_finding
from auditcore.refs import parse_ref


def test_hf_model_card_parsed_and_verified(tmp_path: Path):
    raw = "NVIDIA. GR00T N1.7 3B Model Card. Hugging Face, 2026. Accessed October 11, 2026. 5"
    r = parse_ref(38, raw, page=9)
    assert r.kind == "software"
    assert r.authors == ["nvidia"]
    assert hf_clean_title(r.title) == "GR00T N1.7 3B"

    bib = Biblio(tmp_path / "cache.sqlite")
    # Simulate HuggingFace returning nvidia/GR00T-N1.7-3B and DBLP unavailable
    hf_rec = Rec(
        "GR00T-N1.7-3B",
        ["nvidia"],
        2026,
        arxiv="2503.14734",
        source="HuggingFace",
        url="https://huggingface.co/nvidia/GR00T-N1.7-3B",
        names=["nvidia"],
    )
    with patch.object(bib, "dblp", side_effect=SourceDown("DBLP")), \
            patch.object(bib, "huggingface", return_value=[hf_rec]), \
            patch.object(bib, "crossref", return_value=[]):
        out = _verify(r, bib, {}, set())

    assert out["verdict"] == "ok"
    assert "HuggingFace" in out["tried"]
    assert out["best"].url == "https://huggingface.co/nvidia/GR00T-N1.7-3B"
    assert _verify_finding(out) is None


def test_hf_url_lookup_and_papers_parsing(tmp_path: Path):
    events: list[dict] = []
    bib = Biblio(tmp_path / "cache.sqlite", on_event=events.append)

    def fake_get(url: str, params=None, **kwargs):
        if url == "https://huggingface.co/api/models/nvidia/GR00T-N1.7-3B":
            return 200, json.dumps({
                "id": "nvidia/GR00T-N1.7-3B",
                "author": "nvidia",
                "tags": ["robotics", "arxiv:2503.14734"],
                "createdAt": "2026-02-25T00:00:00.000Z",
            })
        if url == "https://huggingface.co/api/models":
            return 200, "[]"
        if url == "https://huggingface.co/api/datasets":
            return 200, "[]"
        return 404, "{}"

    with patch.object(bib.h, "get", side_effect=fake_get):
        recs = bib.huggingface("GR00T N1.7 3B Model Card", url="https://huggingface.co/nvidia/GR00T-N1.7-3B")

    assert len(recs) == 1
    assert recs[0].title == "GR00T-N1.7-3B"
    assert recs[0].arxiv == "2503.14734"
    assert recs[0].source == "HuggingFace"
    assert recs[0].names == ["nvidia"]


def test_http_emits_retry_and_trips_on_quota_or_failures(tmp_path: Path):
    events: list[dict] = []
    h = Http(tmp_path / "cache.sqlite", on_event=events.append)

    class Resp:
        def __init__(self, status_code: int, text: str = "", headers=None):
            self.status_code = status_code
            self.text = text
            self.headers = headers or {}

    # 1. Quota exhausted 429 trips immediately with source_down event
    with patch.object(h.sess, "get", return_value=Resp(429, '{"error":"Rate limit exceeded","message":"Insufficient budget"}')):
        try:
            h.get("https://api.openalex.org/works", {"filter": "x"})
            assert False, "expected SourceDown"
        except SourceDown:
            pass
    assert any(e["kind"] == "source_down" and e["host"] == "api.openalex.org" for e in events)

    # 2. Connection timeout emits retry events and trips after _FAIL_TRIP consecutive failures
    events.clear()
    with patch("auditcore.biblio.time.sleep", return_value=None), \
            patch.object(h.sess, "get", side_effect=requests.ConnectTimeout("timed out")):
        for _ in range(4):
            try:
                h.get("https://api.crossref.org/works", {"query": str(_)}, tries=2)
            except SourceDown:
                pass
    assert any(e["kind"] == "retry" and e["host"] == "api.crossref.org" for e in events)
    assert any(e["kind"] == "source_down" and e["host"] == "api.crossref.org" for e in events)
    # Subsequent call fails immediately without hitting network
    with patch.object(h.sess, "get", side_effect=AssertionError("should be circuit-broken")):
        try:
            h.get("https://api.crossref.org/works", {"query": "after"})
            assert False, "expected SourceDown"
        except SourceDown:
            pass
