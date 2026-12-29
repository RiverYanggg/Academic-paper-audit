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


def test_verify_items_from_uncertain_calcs_and_unverified_refs():
    from web.app import _verify_items
    checks = [{"check": "citation.verify", "name": "参考文献联网核验", "stats": {
        "sources_down": ["api.crossref.org", "本地 DBLP 索引未安装"],
        "unverified_refs": [{"idx": 3, "label": "[3]", "location": "参考文献 [3] (p.11)", "raw": "A. Author. 2023. Some title."}],
        "id_unchecked_refs": [{"idx": 5, "label": "[5]", "arxiv": "2401.00001", "raw": "B. Author. 2024. Other."}]}}]
    calcs = [{"target": "Table 9 分箱", "status": "uncertain", "detail": "无法确证", "page": 18},
             {"target": "Table 3", "status": "consistent", "page": 6}, "legacy string"]
    items = _verify_items(checks, calcs, {})
    assert [x["verify_type"] for x in items] == ["calc", "ref", "ref"]
    calc, ref, idref = items
    assert calc["page"] == 18 and calc["title"] == "Table 9 分箱" and calc["triage"]["status"] == "open"
    assert ref["page"] == 11 and "api.crossref.org" in ref["evidence"] and "DBLP" not in ref["evidence"]
    assert idref["title"].startswith("arXiv 编号未核对") and idref["location"] == "参考文献 [5]"
    # fingerprints are stable, so triage survives a reload
    again = _verify_items(checks, calcs, {calc["fingerprint"]: {"status": "dismissed", "note": "已核对原始日志", "updated": 1.0}})
    assert again[0]["fingerprint"] == calc["fingerprint"] and again[0]["triage"]["status"] == "dismissed"

    ws = {"job": {"title": "T"}, "checks": checks, "findings": [], "calculations": calcs,
          "verify_items": again, "ai_excluded": [], "report": {"checks": []}}
    before = attest.report_digest({**ws, "verify_items": items})
    assert attest.report_digest(ws) != before                     # handling a verify item changes what is signed
    rep = attest.build_report(ws, attest.normalize_state(None))
    assert [x["status"] for x in rep["verify"]] == ["核实无误", "待核实", "待核实"]
    md = attest.export_markdown(rep)
    assert "需作者核实的事项（3）" in md and "已核对原始日志" in md
    assert "需作者核实的事项（3）" in attest.export_html(rep)


def test_every_calc_mismatch_reaches_the_issue_list():
    from web.app import _calc_mismatch_findings, _verify_items
    calcs = [
        {"target": "§3.1 时限", "status": "mismatch", "page": 3, "printed": "2-hour per-question time limit (1,800 s during RL rollouts)",
         "computed": "2 h = 7,200 s; 1,800 s = 30 min", "diff": "5,400 s (4 倍)", "detail": "不能等价换算"},
        {"target": "§5.2 增益", "status": "mismatch", "page": 8, "printed": "(+13.54 points)",
         "computed": "EASR-RL: 43.42−29.88=+13.54; SFT: 42.84−29.88=+12.96", "detail": "SFT 为 +12.96"},
        {"target": "Table 4 降幅", "status": "mismatch", "page": 7, "printed": "66.80%", "computed": "66.81%", "action": "改为 66.81%"},
        {"target": "Table 9", "status": "uncertain", "page": 18},
        {"target": "Table 3", "status": "consistent"},
        "legacy",
    ]
    findings = [
        {"fingerprint": "f18", "title": "同一协议句将 2 小时时限与 1,800 秒并置", "page": 18,
         "evidence": "原文「a 2-hour per-question time limit (1,800 s during RL rollouts); unanswered」，2 小时为 7,200 秒"},
        {"fingerprint": "f8", "title": "+13.54 同时归于 SFT 与 EASR-RL", "page": 8, "evidence": "SFT=42.84（+12.96），EASR-RL=43.42（+13.54）"},
        {"fingerprint": "f1", "title": "代码链接 404", "page": 1, "evidence": "2026-12-29 访问返回 HTTP 404"},
    ]
    extra, links = _calc_mismatch_findings(calcs, findings, {})
    assert [x and x["fp"] for x in links[:2]] == ["f18", "f8"]          # covered even when the pages differ
    assert len(extra) == 1 and extra[0]["title"] == "AI 复算不符：Table 4 降幅" and extra[0]["page"] == 7
    assert extra[0]["action"] == "改为 66.81%" and links[2] == {"fp": extra[0]["fingerprint"], "kind": "issue"}
    vfp = _verify_items([], calcs, {})[0]["fingerprint"]
    assert links[3] == {"fp": vfp, "kind": "verify"} and links[4] is None and links[5] is None
    # stable fingerprint, so triage on the generated card persists
    again, _ = _calc_mismatch_findings(calcs, findings, {extra[0]["fingerprint"]: {"status": "resolved", "note": "", "updated": 1.0}})
    assert again[0]["triage"]["status"] == "resolved"


def test_open_verify_items_block_signing():
    v = {"fingerprint": "v1", "kind": "verify", "title": "Table 9", "triage": {"status": "open", "note": ""}}
    ws = {"job": {"title": "T"}, "report": {"checks": []}, "checks": [], "findings": [], "verify_items": [v]}
    st = attest.apply_update(attest.normalize_state(None), {"answers": {"F1": {"value": "yes"}}})
    ev = attest.evaluate(st, ws)
    f1 = next(p for p in ev["problems"] if p["id"] == "F1")
    assert "1 项需你核实" in f1["text"] and ev["findings"]["verify_open"] == 1
    ws["verify_items"] = [{**v, "triage": {"status": "dismissed", "note": "已核对"}}]
    assert not any(p["id"] == "F1" for p in attest.evaluate(st, ws)["problems"])
