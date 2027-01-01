"""Tests for Hugging Face citation verification, retry/circuit-breaker events, and live progress."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import requests
from auditcore.biblio import Biblio, Http, Rec, SourceDown, hf_clean_title
from auditcore.checks.citations import _verify, _verify_finding
from auditcore.refs import _strip_margin_line_numbers, parse_ref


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
    with (
        patch.object(bib, "dblp", side_effect=SourceDown("DBLP")),
        patch.object(bib, "huggingface", return_value=[hf_rec]),
        patch.object(bib, "crossref", return_value=[]),
    ):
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
            return 200, json.dumps(
                {
                    "id": "nvidia/GR00T-N1.7-3B",
                    "author": "nvidia",
                    "tags": ["robotics", "arxiv:2503.14734"],
                    "createdAt": "2026-02-25T00:00:00.000Z",
                }
            )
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
            raise AssertionError("expected SourceDown")
        except SourceDown:
            pass
    assert any(e["kind"] == "source_down" and e["host"] == "api.openalex.org" for e in events)

    # 2. Connection timeout emits retry events and trips after _FAIL_TRIP consecutive failures
    events.clear()
    with (
        patch("auditcore.biblio.time.sleep", return_value=None),
        patch.object(h.sess, "get", side_effect=requests.ConnectTimeout("timed out")),
    ):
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
            raise AssertionError("expected SourceDown")
        except SourceDown:
            pass


def test_strip_narrow_margin_review_line_numbers():
    # Simulate 2-column review PDF (W=612) where line numbers sit 10-11.7pt outside body columns
    lines = [
        [49.0, 100.0, 300.0, 110.0, "Body text line in left column", 9.0, False],
        [49.0, 112.0, 300.0, 122.0, "Another body line", 9.0, False],
        [52.9, 130.0, 300.0, 140.0, "[3] S. Ding et al., Title A.", 9.0, False],
        [312.0, 100.0, 563.0, 110.0, "[37] S. Jiang et al., Active", 9.0, False],
        [312.0, 112.0, 563.0, 122.0, "search, in Proc. ICML, 2017.", 9.0, False],
    ]
    # Left margin line numbers (x0=30.7..39.0, 10pt away from body_left=49.0)
    for idx, y in enumerate([100.0, 112.0, 124.0, 136.0]):
        lines.append([30.7, y, 39.0, y + 5.0, str(390 + idx), 5.0, False])
    # Right margin line numbers (x0=574.7..583.0, 11.7pt away from body_right=563.0)
    for idx, y in enumerate([100.0, 112.0, 124.0, 136.0]):
        lines.append([574.7, y, 583.0, y + 5.0, str(465 + idx), 5.0, False])

    cleaned = _strip_margin_line_numbers(lines, 612.0)
    texts = [x[4] for x in cleaned]
    assert "390" not in texts and "393" not in texts
    assert "465" not in texts and "467" not in texts
    assert "[3] S. Ding et al., Title A." in texts


def test_strip_center_gutter_line_numbers_and_tex_surnames():
    # Two-column layout with center gutter line numbers between left col (x1<=290) and right col (x0>=320)
    lines = []
    for idx, y in enumerate([100.0, 112.0, 124.0, 136.0]):
        lines.append([45.0, y, 290.0, y + 9.0, f"Left column text line {idx}", 9.0, False])
        lines.append([320.0, y, 565.0, y + 9.0, f"Right column text line {idx}", 9.0, False])
        lines.append([301.0, y, 310.0, y + 5.0, str(200 + idx), 5.0, False])
    cleaned = _strip_margin_line_numbers(lines, 612.0)
    texts = [x[4] for x in cleaned]
    assert all(str(200 + i) not in texts for i in range(4))

    # Separated TeX accent at word end should not merge first and last name
    r = parse_ref(45, "Moritz Reuss, Marcel R¨uhle, ¨Omer Erdinc¸ Ya˘gmurlu, and Rudolf Lioutikov. FLOWER: Demo. arXiv:2509.04996, 2025.")
    assert "yagmurlu" in r.authors
    assert "erdincyagmurlu" not in r.authors
    assert "ruhle" in r.authors


def test_http_spaces_requests_as_each_site_allows(tmp_path: Path):
    for polite, gap in ((False, 1.05), (True, 0.35)):
        h = Http(tmp_path / f"{polite}.sqlite", polite=polite)
        # 时钟停住：三个请求同时到，依次排在 0、1、2 个间隔之后
        with patch("auditcore.biblio.time.time", return_value=1000.0), patch("auditcore.biblio.time.sleep") as sleep:
            for _ in range(3):
                h._pace("api.crossref.org")
        assert [round(c.args[0], 2) for c in sleep.call_args_list] == [gap, 2 * gap]


def test_http_runs_no_more_requests_at_once_than_each_site_allows(tmp_path: Path):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    class Resp:
        status_code, text, headers = 200, "{}", {}

    for polite, slots in ((False, 1), (True, 3)):
        h = Http(tmp_path / f"{polite}.sqlite", polite=polite)
        lock, now, peak = threading.Lock(), [0], [0]
        together = threading.Barrier(slots, timeout=30)  # 凑不齐 slots 个并发请求就会超时报错

        def get(*_, lock=lock, now=now, peak=peak, together=together, **__):
            with lock:
                now[0] += 1
                peak[0] = max(peak[0], now[0])
            together.wait()
            with lock:
                now[0] -= 1
            return Resp()

        with patch.object(h, "_pace"), patch.object(h.sess, "get", side_effect=get), ThreadPoolExecutor(6) as ex:
            list(ex.map(lambda i, h=h: h.get("https://api.crossref.org/works", {"query": str(i)}), range(6)))
        assert peak[0] == slots


def test_contact_address_and_key_do_not_split_the_cache(tmp_path: Path):
    h = Http(tmp_path / "cache.sqlite")

    class Resp:
        status_code, text, headers = 200, "{}", {}

    with patch.object(h.sess, "get", return_value=Resp()) as get:
        h.get("https://api.openalex.org/works", {"filter": "x"})
        h.get("https://api.openalex.org/works", {"filter": "x", "api_key": "k", "mailto": "a@example.org"})
        assert get.call_count == 1
        h.get("https://api.openalex.org/works", {"filter": "y"})
        assert get.call_count == 2
