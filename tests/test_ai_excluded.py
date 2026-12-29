"""Program alerts that the AI review dropped must stay visible (问题清单 › AI 复核后排除) and in the final report."""
from web import attest
from web.app import _ai_excluded, _split_points


def _sig(*findings):
    by = {}
    for f in findings:
        by.setdefault(f["check"], []).append(f)
    return {"checks": [{"check": c, "name": c, "findings": fs} for c, fs in by.items()]}


CIT = {"check": "citation.verify", "severity": "MEDIUM", "fingerprint": "fpcit", "location": "参考文献 [54] (p.12)",
       "title": "题名真实，但作者名单有出入：LlamaFactory: Unified efficient fine-tuning of 1…",
       "evidence": "Yaowei Zheng … 在真实作者表中找不到：ye", "data": {"raw": "Yaowei Zheng. 2024. LlamaFactory: Unified"}}
AID = {"check": "text.ai_disclosure", "severity": "LOW", "fingerprint": "fpai", "location": "", "title": "论文中未发现 AI 使用声明"}
INFO = {"check": "text.ai_disclosure", "severity": "INFO", "fingerprint": "fpinfo", "location": "", "title": "info"}
FALLBACK = ("已针对 signals.json 的线索完成主动补查：1）citation.verify 报出的 LlamaFactory 作者差异（[54]）经 ACL Anthology 核对为误报；"
            "其余文献无异常。2）text.ai_disclosure 告警经通读判断不成立：Ethical Considerations 已披露。3）其他。")


def test_split_points():
    pts = _split_points(FALLBACK)
    assert any(p.startswith("citation.verify 报出") for p in pts)
    assert any(p.startswith("text.ai_disclosure") for p in pts)


def test_dropped_alerts_are_listed_with_reason():
    restored, excluded = _ai_excluded(_sig(CIT, AID, INFO), [], {}, {}, [FALLBACK])
    assert restored == []
    assert [f["fingerprint"] for f in excluded] == ["fpcit", "fpai"]          # INFO stays out
    assert "ACL Anthology" in excluded[0]["ai_reason"] and "LlamaFactory" in excluded[0]["ai_reason"]
    assert "Ethical Considerations" in excluded[1]["ai_reason"]
    assert all(f["ai_excluded"] for f in excluded)


def test_adopted_alerts_are_not_listed():
    final = [{"fingerprint": "x1", "check": "citation.verify", "location": "参考文献 [54] (p.12)", "page": 12},
             {"fingerprint": "x2", "check": "text.ai_disclosure", "location": "", "page": None}]
    assert _ai_excluded(_sig(CIT, AID), final, {}, {}, [FALLBACK]) == ([], [])
    # same fingerprint carried through
    assert _ai_excluded(_sig(CIT), [{"fingerprint": "fpcit", "check": "logic.agent"}], {}, {}, []) == ([], [])
    # another reference in the same check does not count as adopted
    other = [{"fingerprint": "x3", "check": "citation.verify", "location": "参考文献 [3] (p.12)", "page": 12}]
    assert [f["fingerprint"] for f in _ai_excluded(_sig(CIT), other, {}, {}, [])[1]] == ["fpcit"]


def test_restore_moves_alert_back_into_findings():
    tri = {"fpcit": {"status": "open", "note": "", "updated": 1.0}}
    restored, excluded = _ai_excluded(_sig(CIT, AID), [], tri, {}, [FALLBACK])
    assert [f["fingerprint"] for f in restored] == ["fpcit"] and restored[0]["page"] == 12
    assert [f["fingerprint"] for f in excluded] == ["fpai"]


def test_final_report_lists_excluded():
    _, excluded = _ai_excluded(_sig(CIT), [], {}, {}, [FALLBACK])
    ws = {"job": {"title": "T"}, "checks": [], "findings": [], "calculations": [], "ai_excluded": excluded, "report": {"checks": []}}
    rep = attest.build_report(ws, attest.normalize_state(None))
    assert rep["excluded"][0]["location"] == "参考文献 [54] (p.12)"
    md = attest.export_markdown(rep)
    assert "AI 复核后排除的程序报警（1）" in md and "ACL Anthology" in md
    html = attest.export_html(rep)
    assert "AI 复核后排除的程序报警（1）" in html
