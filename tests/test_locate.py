"""Precise PDF locating: every box must sit on the quoted text, and doubtful matches must say so."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest
from auditcore.context import Paper
from auditcore.locate import VERSION, Index, locate

from harnesses.adapters import validate_review_payload
from web.config import REPO_ROOT
from web.worker import enrich_locate_file, ensure_locate

SCRIPTS = REPO_ROOT / ".agents/skills/academic-paper-audit/scripts"
LEFT = [
    "We study routing under a fixed budget and re-",
    "port results on four tasks. The macro average",
    "reaches 86.4 percent, which is a gain of -3.2",
    "points over the dense baseline in Table 1. All",
    "runs share one seed and the same optimizer, and",
]
RIGHT = [
    "the schedule stays constant across runs. We then",
    "vary the budget from 10 to 50 and observe that",
    "accuracy saturates early. The dense model needs",
    "22.8 ms per sequence while ours needs 12.4 ms.",
]


def build(path: Path, *, numbers: bool = False, rotate: int = 0) -> Index:
    """Two columns, two pages; optionally with the line numbers that review templates print in the margins."""
    doc, n = pymupdf.open(), 0
    for p in range(2):
        page = doc.new_page(width=595, height=842)
        for x, col in ((70, LEFT), (320, RIGHT)):
            for r in range(3):
                for i, line in enumerate(col):
                    y = 90 + r * 210 + i * 14
                    body = line if r == p else f"Filler {p}{r}{i} {'left' if x == 70 else 'right'} text keeps the column full."
                    page.insert_text((x, y), body, fontsize=9)
                    if numbers:
                        n += 1
                        page.insert_text((40 if x == 70 else 560, y), f"{n:03d}", fontsize=6)
        page.insert_text((290, 820), str(p + 1), fontsize=9)
        if rotate:
            page.set_rotation(rotate)
    doc.save(path)
    return Index(Paper(pdf=path))


def under(ix: Index, item: dict) -> str:
    """Text whose characters lie in the item's boxes, read back independently of the locator."""
    page = pymupdf.open(ix.paper.pdf)[item["page"] - 1]
    out = []
    for x0, y0, x1, y1 in item["rects"]:
        r = pymupdf.Rect(x0 * page.rect.width, y0 * page.rect.height, x1 * page.rect.width, y1 * page.rect.height)
        chars = [
            (pymupdf.Rect(c["bbox"]) * page.rotation_matrix, c["c"])
            for b in page.get_text("rawdict")["blocks"]
            for ln in b.get("lines", [])
            for s in ln["spans"]
            for c in s["chars"]
        ]
        out.append("".join(c for box, c in chars if r.contains((box.tl + box.br) / 2)))
    return " ".join(out)


def quote(ix: Index, *quotes: str, location: str = "全文") -> list[dict]:
    return locate(
        ix,
        {
            "check": "logic.agent",
            "title": "t",
            "location": location,
            "evidence": "\n".join(f"原文「{q}」" for q in quotes),
            "data": {"source": "agent"},
        },
    )


@pytest.mark.parametrize("numbers", [False, True])
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_wrapped_hyphenated_sentence(tmp_path, numbers, rotate):
    ix = build(tmp_path / "p.pdf", numbers=numbers, rotate=rotate)
    (hit,) = quote(ix, "We study routing under a fixed budget and report results on four tasks.", location="p.1")
    assert hit["conf"] == "exact" and hit["page"] == 1 and len(hit["rects"]) == 2
    text = under(ix, hit)
    assert text.startswith("We study routing") and text.rstrip().endswith("four tasks.") and "macro" not in text
    assert not any(d in text for d in "0123456789"), "printed line numbers must stay outside the boxes"


@pytest.mark.parametrize("numbers", [False, True])
def test_sentence_across_columns(tmp_path, numbers):
    ix = build(tmp_path / "p.pdf", numbers=numbers)
    q = "All runs share one seed and the same optimizer, and the schedule stays constant across runs."
    hits = quote(ix, q, location="p.1")
    text = " ".join(under(ix, h) for h in hits)
    assert "All" in text and "same optimizer, and" in text and "constant across runs." in text and "Filler" not in text


def test_printed_line_numbers_are_detected_only_when_present(tmp_path):
    assert build(tmp_path / "a.pdf", numbers=True).map.line_number_pages
    assert not build(tmp_path / "b.pdf").map.line_number_pages


@pytest.mark.parametrize(
    "wrong",
    [
        "The macro average reaches 88.4 percent, which is a gain of -3.2 points over the dense baseline",
        "The macro average reaches 86.4 percent, which is a gain of 3.2 points over the dense baseline",
    ],
)
def test_changed_number_or_sign_is_never_exact(tmp_path, wrong):
    ix = build(tmp_path / "p.pdf")
    assert quote(ix, wrong.replace("88.4", "86.4").replace("of 3.2", "of -3.2"), location="p.1")[0]["conf"] == "exact"
    assert all(h["conf"] != "exact" for h in quote(ix, wrong, location="p.1"))


def test_fabricated_quote_gets_no_text_box(tmp_path):
    ix = build(tmp_path / "p.pdf")
    assert not [
        h for h in quote(ix, "Our clinical cohort enrolled ninety volunteers in three hospitals.") if h["conf"] in ("exact", "approx")
    ]


def test_anchor_picks_the_cell_and_focus(tmp_path):
    pdf = tmp_path / "t.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((70, 90), "Table 1: Accuracy of all models.", fontsize=9)
    for r, row in enumerate([("Dense", "80.6", "82.0"), ("Ours", "82.0", "80.6")]):
        for c, v in enumerate(row):
            page.insert_text((70 + 90 * c, 120 + 16 * r), v, fontsize=9)
    doc.save(pdf)
    ix = Index(Paper(pdf=pdf))
    want = [ln for ln in ix.map.lines if "80.6" in ln.text][-1]
    hit = locate(
        ix,
        {
            "check": "logic.agent",
            "title": "t",
            "location": "表1",
            "evidence": "",
            "data": {"source": "agent", "anchors": [{"role": "evidence", "line_ids": [want.id], "quote": "80.6", "focus": "80.6"}]},
        },
    )[0]
    assert hit["conf"] == "exact" and hit["rects"][0][1] * page.rect.height > 124 and under(ix, hit) == "80.6"


def test_anchor_cli_lists_lines_and_reports_bad_anchors(tmp_path):
    pdf, lines, review = tmp_path / "p.pdf", tmp_path / "l.txt", tmp_path / "r.json"
    ix = build(pdf, numbers=True)
    run = lambda *a: (
        subprocess.run([sys.executable, str(SCRIPTS / "anchors.py"), *map(str, a)], capture_output=True, text=True, check=True).stdout
    )
    run("lines", pdf, lines)
    row = next(x for x in lines.read_text(encoding="utf-8").splitlines() if "86.4 percent" in x)
    good = {"role": "evidence", "line_ids": [row[1 : row.index("]")]], "quote": "reaches 86.4 percent", "focus": "86.4"}
    review.write_text(
        json.dumps(
            {
                "issues": [
                    {
                        "title": "a",
                        "anchors": [good, dict(good, quote="reaches 88.4 percent", focus="88.4"), dict(good, line_ids=["p9-L999"])],
                    }
                ]
            }
        )
    )
    out = json.loads(run("check", pdf, review))
    assert out["anchors"] == 3 and [x["anchor"] for x in out["items"]] == [1, 2]
    assert ix.map.by_id[good["line_ids"][0]].page == 0


def test_review_payload_keeps_valid_anchors_and_drops_broken_ones():
    issue = {
        "severity": "HIGH",
        "category": "numbers",
        "title": "t",
        "evidence": "e",
        "location": "p.1",
        "suggestion": "s",
        "benign": "b",
        "certainty": "established",
        "impact": "i",
        "requires_correction": True,
    }
    base = {"summary": "s", "status": "ok", "calculations": []}
    ok = validate_review_payload(
        {**base, "issues": [{**issue, "anchors": ["junk", {"line_ids": "p1-L003", "quote": " q ", "role": "x", "box": 1}, {}]}]}
    )
    assert ok["issues"][0]["anchors"] == [{"role": "evidence", "line_ids": ["p1-L003"], "quote": "q"}]
    assert "anchors" not in validate_review_payload({**base, "issues": [issue]})["issues"][0]


def test_jobs_located_by_an_older_version_are_recomputed(tmp_path):
    build(tmp_path / "paper.pdf")
    report = {
        "checks": [
            {
                "check": "logic.agent",
                "findings": [
                    {
                        "check": "logic.agent",
                        "fingerprint": "f1",
                        "title": "t",
                        "location": "p.1",
                        "evidence": "原文「reaches 86.4 percent」",
                        "data": {"source": "agent"},
                    }
                ],
                "stats": {"calculations": [{"target": "avg", "status": "mismatch", "page": 1, "printed": "86.4", "detail": "d"}]},
            }
        ]
    }
    (tmp_path / "locate.json").write_text(json.dumps({"f1": [{"page": 2, "rects": [[0, 0, 1, 1]], "role": "a"}]}))
    loc = ensure_locate(tmp_path, report)
    assert loc["f1"][0]["page"] == 1 and loc["f1"][0]["conf"] == "exact"
    assert json.loads((tmp_path / "locate_meta.json").read_text())["version"] == VERSION
    assert [v for k, v in loc.items() if k != "f1" and v], "AI recalculation cards get boxes too"
    before = (tmp_path / "locate.json").stat().st_mtime_ns
    ensure_locate(tmp_path, report)
    assert (tmp_path / "locate.json").stat().st_mtime_ns == before
    assert enrich_locate_file(tmp_path / "paper.pdf", tmp_path, report)["f1"] == loc["f1"]


def test_find_bar_matches_across_line_breaks(tmp_path):
    ix = build(tmp_path / "p.pdf", numbers=True)
    spans, truncated = ix.map.search("budget and report results")
    assert len(spans) == 2 and not truncated
    assert len(ix.map.rects([spans[0]])[0][1]) == 2
