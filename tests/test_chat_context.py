"""What 问问 AI is told: the paper text, all findings with the reader's handling, and what was not covered."""

from web.chat_context import MAX_BYTES, build_prompt, pick_pages


def ws(**kw):
    f = {
        "fingerprint": "a",
        "severity": "HIGH",
        "title": "均值不符",
        "page": 7,
        "location": "表 1",
        "evidence": "81.6",
        "benign": "",
        "action": "改",
        "triage": {"status": "dismissed", "note": "加权平均"},
    }
    return {
        "job": {"title": "T", "pages": 9},
        "findings": [f],
        "verify_items": [{"title": "待查项"}],
        "checks": [{"name": "文献真实性", "status": "partial", "note": "3 条未核实"}],
        "summary": "S",
        "limitations": "L",
        **kw,
    }


def test_prompt_has_paper_findings_handling_and_gaps():
    w = ws()
    out = build_prompt(
        w,
        ["page one text", "page two text"],
        "为什么？",
        finding=w["findings"][0],
        page=2,
        history=[{"role": "user", "state": "done", "text": "上一问"}, {"role": "ai", "state": "failed", "text": "坏回答"}],
    )
    for x in ("page one text", "=== p.2 ===", "均值不符", "加权平均", "待查项", "3 条未核实", "上一问", "第 2 页"):
        assert x in out
    assert "坏回答" not in out and out.endswith("【用户提问】\n为什么？")


def test_long_paper_keeps_focus_named_and_matching_pages():
    pages = [f"filler {i} " * 100 for i in range(1, 41)]
    pages[29] += "ablation temperature"
    got = pick_pages(pages, "第 12 页的 ablation 对吗", [20], limit=8000)
    assert {12, 20, 30} <= set(got) and len(got) < 12 and got == sorted(got)
    assert sum(len(pages[p - 1]) for p in got) <= 8000


def test_prompt_never_exceeds_the_argument_limit_and_keeps_the_question():
    out = build_prompt(ws(), ["中" * 47_000], "问题" * 2000)
    assert len(out.encode()) <= MAX_BYTES and out.endswith("问题" * 2000)
