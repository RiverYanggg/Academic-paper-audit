"""Author self-check (一作自查) checklist, signing rules and the signed attestation report.

The automated audit only sees the PDF. Everything it cannot see — raw data, code, how AI was
used — is confirmed here by the first author, item by item, and signed. The signature binds the
answers, the PDF hash and the audit report; changing any of them invalidates it.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import time
from typing import Any

LEVELS = {
    "L0": {"name": "红线", "rule": "必须确认；确实不适用时写明理由", "required": True},
    "L1": {"name": "规范", "rule": "必须确认；确实不适用时写明理由", "required": True},
    "L2": {"name": "加分", "rule": "选做，重要成果建议完成", "required": False},
}


# auto: check-id prefixes whose findings relate to the item (shown beside it, used for conflicts).
# kind=triage: confirming requires every finding in the issue list to be handled.
SECTIONS: list[dict[str, Any]] = [
    {"id": "A", "name": "数据与结果真实性", "items": [
        {"id": "A1", "level": "L0", "text": "论文中的每张图、每个表都能对应到原始实验数据或日志，且已归档保存。",
         "evidence": "归档位置（服务器路径、网盘链接等）"},
        {"id": "A2", "level": "L0", "text": "没有遗留的模拟、占位或“预期”数据；确实使用仿真数据的，已在论文中明确标注。",
         "auto": ["randomness", "text.placeholder"]},
        {"id": "A3", "level": "L0", "text": "没有手工改动或拼凑结果，没有为了结果好看而剔除样本、失败运行或随机种子。",
         "auto": ["numeric.row_reuse", "numeric.bold_best", "randomness.typed_digits"]},
        {"id": "A4", "level": "L1", "text": "摘要、正文、图表与结论中的数字互相一致；种子数、误差棒含义与实际实验一致。",
         "auto": ["numeric.table_mean", "numeric.partition_sum", "numeric.abstract_trace", "numeric.stat_recheck", "logic"]},
        {"id": "A5", "level": "L2", "text": "至少一位合作者独立查看过原始数据，并抽查了 3 个以上数字。",
         "evidence": "抽查人与抽查的数字"},
    ]},
    {"id": "B", "name": "图像与文字原创性", "items": [
        {"id": "B1", "level": "L0", "text": "没有未说明的图片复用、裁剪、翻转或拼接；实验结果图均由真实数据生成，未用 AI 生成或修改。",
         "auto": ["figure", "randomness.shared_noise", "randomness.prng_figure"]},
        {"id": "B2", "level": "L1", "text": "已用正式查重工具检查全文，引用他人的文字和观点均注明出处。",
         "evidence": "查重工具与相似度", "auto": ["text.tortured"]},
    ]},
    {"id": "C", "name": "参考文献", "items": [
        {"id": "C1", "level": "L0", "text": "每条参考文献都真实存在、内容支持文中的表述，且没有误引已撤稿论文。",
         "auto": ["citation"]},
    ]},
    {"id": "D", "name": "代码与可复现性", "items": [
        {"id": "D1", "level": "L1", "text": "产生论文结果的代码已归档到固定版本，核心图表可由脚本从原始日志重新生成。",
         "evidence": "仓库地址与 commit"},
        {"id": "D2", "level": "L1", "text": "不存在测试集泄露：没有用测试集做归一化、选特征、调参或挑选模型。"},
        {"id": "D3", "level": "L2", "text": "另一位合作者在干净环境中独立复现过至少一个主要结果。",
         "evidence": "复现人与复现结果"},
    ]},
    {"id": "E", "name": "AI 使用与数据安全", "items": [
        {"id": "E1", "level": "L0", "text": "AI 参与过的代码、数据分析和文字，本人均已逐项复核；论文中没有 AI 编造的数字、引用或实验现象。",
         "auto": ["text.llm_residue"]},
        {"id": "E2", "level": "L0", "text": "论文及附件中没有针对审稿人或审稿 AI 的隐藏文字或指令。",
         "auto": ["text.hidden"]},
        {"id": "E3", "level": "L0", "text": "没有把保密数据、他人未公开的稿件或个人隐私上传给未经许可的 AI 服务。"},
        {"id": "E4", "level": "L1", "text": "已按目标会议或期刊的政策写明 AI 使用声明。",
         "auto": ["text.ai_disclosure"]},
    ]},
    {"id": "F", "name": "投稿确认", "items": [
        {"id": "F1", "level": "L1", "text": "本报告「问题清单」中的问题和需你核实的事项已逐条处理（已修改、确认为误报或核实无误）。",
         "kind": "triage"},
        {"id": "F2", "level": "L1", "text": "所有作者都有实质贡献，已阅读这一版并同意投稿；涉及人类受试者、动物或受限数据的，已获伦理审批或使用许可。"},
    ]},
]

AI_STAGES = ["文献检索", "想法讨论", "代码编写", "自动跑实验", "数据分析", "作图脚本", "示意图生成",
             "初稿写作", "润色翻译", "公式推导", "整理参考文献", "未使用 AI"]
NO_AI = "未使用 AI"

STATEMENT = "我确认：以上自查如实填写，所填凭证真实可查；论文中的数据、图表与引用真实可靠。我对这一版 PDF 负责。"
ANSWER_ZH = {"yes": "已确认", "no": "未做到", "na": "不适用"}
SEV_ZH = {"BLOCKER": "底线", "HIGH": "高危", "MEDIUM": "需核对", "LOW": "轻微", "INFO": "提示"}

MAX_NOTE = 1000
MAX_NAME = 40
MAX_SIGNATURE_BYTES = 400_000
_SIG_RE = re.compile(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/]+={0,2})")
_SIG_MAGIC = {"png": b"\x89PNG\r\n\x1a\n", "jpeg": b"\xff\xd8\xff"}


def check_signature_image(data: Any) -> str:
    """Accept only a base64 PNG/JPEG data URL of bounded size with matching magic bytes."""
    m = _SIG_RE.fullmatch(str(data or "").strip())
    if not m:
        raise ValueError("请先手写签名，或上传电子签名图片")
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except ValueError as e:
        raise ValueError("签名图片无法识别") from e
    if len(raw) > MAX_SIGNATURE_BYTES:
        raise ValueError("签名图片过大，请控制在 400 KB 以内")
    if not raw.startswith(_SIG_MAGIC[m.group(1)]):
        raise ValueError("签名图片格式不正确，仅支持 PNG 或 JPG")
    return m.group(0)


def all_items() -> list[dict[str, Any]]:
    return [{**i, "section": s["id"], "section_name": s["name"]} for s in SECTIONS for i in s["items"]]


def is_required(item: dict[str, Any]) -> bool:
    return LEVELS[item["level"]]["required"]


def default_state() -> dict[str, Any]:
    return {"answers": {}, "ai_stages": [], "ai_note": "", "sign": None, "updated": None}


def normalize_state(raw: Any) -> dict[str, Any]:
    st = default_state()
    if isinstance(raw, dict):
        st.update({k: raw[k] for k in st if k in raw})
    if not isinstance(st["answers"], dict):
        st["answers"] = {}
    if not isinstance(st["ai_stages"], list):
        st["ai_stages"] = []
    return st


def apply_update(st: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """Merge a partial update from the client, validating every field."""
    st = normalize_state(st)
    known = {i["id"] for i in all_items()}
    for iid, ans in (body.get("answers") or {}).items():
        if iid not in known or not isinstance(ans, dict):
            raise ValueError(f"未知的清单条目：{iid}")
        cur = dict(st["answers"].get(iid) or {})
        if "value" in ans:
            v = ans.get("value")
            if v not in (None, "", "yes", "no", "na"):
                raise ValueError("回答只能是 是 / 否 / 不适用")
            cur["value"] = v or None
        if "note" in ans:
            cur["note"] = str(ans.get("note") or "").strip()[:MAX_NOTE]
        cur["ts"] = time.time()
        st["answers"][iid] = cur
    if "ai_stages" in body:
        stages = [s for s in (body.get("ai_stages") or []) if s in AI_STAGES]
        st["ai_stages"] = list(dict.fromkeys(stages))
    if "ai_note" in body:
        st["ai_note"] = str(body.get("ai_note") or "").strip()[:MAX_NOTE]
    st["updated"] = time.time()
    return st


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def answers_digest(st: dict[str, Any]) -> str:
    """What the signature covers: every answer and the AI-use declaration."""
    known = {i["id"] for i in all_items()}
    ans = {k: {"value": v.get("value"), "note": v.get("note", "")} for k, v in st["answers"].items() if k in known}
    return _sha([ans, sorted(st["ai_stages"]), st["ai_note"]])


def report_digest(ws: dict[str, Any]) -> str:
    """The audit report plus how the author handled each finding (status + note): all of it is in the signed report."""
    triage = {f.get("fingerprint", ""): [_status(f), ((f.get("triage") or {}).get("note") or "").strip()]
              for f in (ws.get("findings") or []) + (ws.get("verify_items") or [])}
    return _sha([ws.get("report") or {}, triage])


def _related(item: dict[str, Any], findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if item.get("kind") == "triage":
        return findings
    prefixes = item.get("auto") or []
    return [f for f in findings if any(str(f.get("check", "")).startswith(p) for p in prefixes)]


def _status(f: dict[str, Any]) -> str:
    return (f.get("triage") or {}).get("status") or "open"


def evaluate(st: dict[str, Any], ws: dict[str, Any]) -> dict[str, Any]:
    """Per-item status, blocking problems, non-blocking conflicts, and signature validity."""
    st = normalize_state(st)
    findings = ws.get("findings") or []
    verify = ws.get("verify_items") or []
    open_all = [f for f in findings if _status(f) == "open"]
    open_verify = [f for f in verify if _status(f) == "open"]
    items, problems, conflicts = [], [], []

    for i in all_items():
        req = is_required(i)
        a = st["answers"].get(i["id"]) or {}
        v, note = a.get("value"), (a.get("note") or "").strip()
        rel = _related(i, findings + verify if i.get("kind") == "triage" else findings)
        rel_open = [f for f in rel if _status(f) == "open"]
        issue = ""
        if not v:
            issue = "未确认" if req else ""
        elif v == "no":
            issue = "请先修正论文，再回来确认" if req else ""
        elif v == "na" and not note:
            issue = "请写明不适用的理由"
        elif v == "yes" and i.get("evidence") and not note:
            issue = f"请填写凭证：{i['evidence']}"
        elif v == "yes" and i.get("kind") == "triage" and (open_all or open_verify):
            issue = "问题清单中还有" + "、".join(x for x in (
                f" {len(open_all)} 个问题" if open_all else "", f" {len(open_verify)} 项需你核实" if open_verify else "") if x) + "未处理"
        conflict = ""
        if v == "yes" and rel_open and i.get("kind") != "triage":
            conflict = f"确认时，相关自动检查仍有 {len(rel_open)} 个问题未处理"
            conflicts.append({"id": i["id"], "text": conflict})
        if issue:
            problems.append({"id": i["id"], "text": issue})
        items.append({
            **i,
            "answer": {"value": v, "note": a.get("note", "")},
            "related": {"total": len(rel), "open": len(rel_open),
                        "checks": sorted({f.get("check", "") for f in rel})} if (i.get("auto") or i.get("kind")) else None,
            "required": req,
            "issue": issue,
            "conflict": conflict,
            "done": bool(v) and not issue,
        })

    stages = st["ai_stages"]
    ai_issue = ""
    if not stages:
        ai_issue = "请勾选 AI 参与了哪些环节（没用过 AI 请选「未使用 AI」）"
    elif NO_AI in stages and len(stages) > 1:
        ai_issue = "「未使用 AI」不能与具体环节同时勾选"
    if ai_issue:
        problems.append({"id": "AI", "text": ai_issue})

    has_report = bool(ws.get("report"))
    if not has_report:
        problems.insert(0, {"id": "REPORT", "text": "核查报告尚未生成，完成核查后才能签署"})

    digest = answers_digest(st)
    rdig = report_digest(ws)
    pdf_sha = (ws.get("job") or {}).get("pdf_sha256", "")
    sign = st.get("sign")
    sign_state = "none"
    if sign:
        same = sign.get("answers_digest") == digest and sign.get("report_digest") == rdig and sign.get("pdf_sha256") == pdf_sha
        sign_state = "valid" if same else "stale"

    req_items = [x for x in items if x["required"]]
    opt_items = [x for x in items if not x["required"]]
    return {
        "levels": LEVELS,
        "sections": [{"id": s["id"], "name": s["name"]} for s in SECTIONS],
        "items": items,
        "ai_stages_all": AI_STAGES,
        "ai_stages": stages,
        "ai_note": st["ai_note"],
        "ai_issue": ai_issue,
        "progress": {
            "done": sum(1 for x in req_items if x["done"]), "total": len(req_items),
            "optional_done": sum(1 for x in opt_items if x["done"]), "optional_total": len(opt_items),
        },
        "findings": {"total": len(findings), "open": len(open_all),
                     "verify_total": len(verify), "verify_open": len(open_verify)},
        "problems": problems,
        "conflicts": conflicts,
        "can_sign": not problems,
        "statement": STATEMENT,
        "sign": sign,
        "sign_state": sign_state,
        "answers_digest": digest,
        "report_digest": rdig,
        "updated": st.get("updated"),
    }


def make_signature(st: dict[str, Any], ws: dict[str, Any], image: str, role: str = "") -> dict[str, Any]:
    ev = evaluate(st, ws)
    if not ev["can_sign"]:
        raise ValueError("还有未完成的项目：" + "；".join(f"{p['id']} {p['text']}" for p in ev["problems"][:4]))
    image = check_signature_image(image)
    ts = time.time()
    job_id = (ws.get("job") or {}).get("id", "")
    report_id = "SC-" + hashlib.sha256(f"{job_id}|{ts}|{ev['answers_digest']}".encode()).hexdigest()[:10].upper()
    return {
        "image": image,
        "image_sha256": hashlib.sha256(image.encode("ascii")).hexdigest(),
        "role": (str(role or "").strip() or "第一作者")[:MAX_NAME],
        "ts": ts,
        "statement": STATEMENT,
        "report_id": report_id,
        "answers_digest": ev["answers_digest"],
        "report_digest": ev["report_digest"],
        "pdf_sha256": (ws.get("job") or {}).get("pdf_sha256", ""),
    }


# ---------------------------------------------------------------------------- Final report export
# One document for the submission record: everything the automated audit checked (every finding with
# the author's handling and note, every check, every recomputation), then the author's self-check
# exactly as answered, then the handwritten signature.
TRIAGE_FULL_ZH = {"open": "待处理", "resolved": "已解决", "dismissed": "误报"}
VERIFY_ZH = {"open": "待核实", "resolved": "已修改", "dismissed": "核实无误"}
CHECK_STATUS_ZH = {"ok": "已完成", "partial": "部分完成", "skipped": "未执行", "error": "执行出错"}
CALC_STATUS_ZH = {"consistent": "一致", "mismatch": "不一致", "uncertain": "存疑"}
MODE_ZH = {"full": "深度审稿", "program_only": "快速体检", "citation_only": "只查参考文献"}
ENGINE_ZH = {"program_only": "规则引擎", "codex": "Codex", "claude": "Claude", "deepseek": "DeepSeek",
             "antigravity": "Antigravity", "precomputed": "预存报告"}
READINESS_ZH = {"attention": "高危待修", "review": "需复核", "incomplete": "覆盖不全", "pass": "可提交"}
SEV_RANK = {"BLOCKER": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}


def _fmt_ts(ts: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))
    except (TypeError, ValueError):
        return "—"


def _auto_text(it: dict[str, Any]) -> str:
    r = it.get("related")
    if not r:
        return "—"
    if it.get("kind") == "triage":
        return f"共 {r['total']} 个问题，未处理 {r['open']}"
    if not r["total"]:
        return "未发现问题"
    return f"{r['total']} 个问题" + (f"，{r['open']} 个未处理" if r["open"] else "，均已处理")


def _calc_row(c: Any) -> dict[str, str]:
    if isinstance(c, dict):
        detail = " · ".join(x for x in (
            f"原文 {c['printed']}" if c.get("printed") else "",
            f"复算 {c['computed']}" if c.get("computed") else "",
            str(c.get("detail") or ""),
        ) if x)
        return {"status": CALC_STATUS_ZH.get(str(c.get("status") or ""), "—"), "target": str(c.get("target") or "复算项"),
                "page": str(c.get("page") or ""), "detail": detail}
    return {"status": "—", "target": str(c), "page": "", "detail": ""}


def build_report(ws: dict[str, Any], st: dict[str, Any]) -> dict[str, Any]:
    ev = evaluate(st, ws)
    job = ws.get("job") or {}
    checks = ws.get("checks") or []
    check_name = {c.get("check"): c.get("name") or c.get("check") for c in checks}
    findings = sorted(ws.get("findings") or [], key=lambda f: (SEV_RANK.get(f.get("severity"), 9), f.get("page") or 9999))

    tri = {"open": 0, "resolved": 0, "dismissed": 0}
    for f in findings:
        tri[_status(f)] = tri.get(_status(f), 0) + 1
    na = sum(1 for it in ev["items"] if it["required"] and it["answer"]["value"] == "na")
    sign = ev["sign"] or {}

    def answer_zh(it: dict[str, Any]) -> str:
        v = it["answer"]["value"]
        if not v:
            return "未完成" if not it["required"] else "未确认"
        return ANSWER_ZH.get(v, v)

    return {
        "kind": "final_audit_report",
        "title": "论文投稿前核查与作者自查报告",
        "report_id": sign.get("report_id", ""),
        "paper": {"title": job.get("title", ""), "filename": job.get("filename", ""),
                  "pages": job.get("pages", 0), "pdf_sha256": job.get("pdf_sha256", "")},
        "audit": {
            "mode": MODE_ZH.get(job.get("mode", ""), job.get("mode", "")),
            "engine": ENGINE_ZH.get(job.get("harness", ""), job.get("harness", "")) + (f"（{job['model']}）" if job.get("model") else ""),
            "online": bool(job.get("online")),
            "finished": _fmt_ts(job.get("finished")),
            "readiness": READINESS_ZH.get(job.get("readiness", ""), job.get("readiness", "")),
        },
        "overview": {
            "checks": len(checks), "checks_complete": sum(1 for c in checks if c.get("status") == "ok"),
            "findings": len(findings), "resolved": tri["resolved"], "dismissed": tri["dismissed"], "open": tri["open"],
            "required": ev["progress"]["total"], "required_done": ev["progress"]["done"], "na": na,
            "optional_done": ev["progress"]["optional_done"], "optional_total": ev["progress"]["optional_total"],
            "conflicts": len(ev["conflicts"]),
        },
        "findings": [
            {"no": i, "severity": SEV_ZH.get(f.get("severity", ""), f.get("severity", "")), "severity_code": f.get("severity", ""),
             "title": f.get("title", ""), "page": f.get("page"), "location": f.get("location", ""),
             "check": check_name.get(f.get("check"), f.get("check", "")), "evidence": (f.get("evidence") or "").strip(),
             "action": (f.get("action") or "").strip(),
             "status": TRIAGE_FULL_ZH.get(_status(f), _status(f)), "status_code": _status(f),
             "note": ((f.get("triage") or {}).get("note") or "").strip()}
            for i, f in enumerate(findings, 1)
        ],
        "checks": [
            {"name": c.get("name") or c.get("check", ""), "status": CHECK_STATUS_ZH.get(c.get("status", ""), c.get("status", "")),
             "status_code": c.get("status", ""), "findings": int(c.get("finding_count") or 0), "note": (c.get("note") or "").strip()}
            for c in sorted(checks, key=lambda c: ({"error": 0, "partial": 1, "skipped": 2}.get(c.get("status"), 3)))
        ],
        "calculations": [_calc_row(c) for c in ws.get("calculations") or []],
        "verify": [
            {"title": f.get("title", ""), "type": "AI 复算存疑" if f.get("verify_type") == "calc" else "参考文献未核验",
             "location": f.get("location", "") or (f"第 {f['page']} 页" if f.get("page") else ""),
             "evidence": (f.get("evidence") or "").strip(),
             "status": VERIFY_ZH.get(_status(f), _status(f)), "status_code": _status(f),
             "note": ((f.get("triage") or {}).get("note") or "").strip()}
            for f in ws.get("verify_items") or []
        ],
        "excluded": [
            {"severity": SEV_ZH.get(f.get("severity", ""), f.get("severity", "")), "severity_code": f.get("severity", ""),
             "title": f.get("title", ""), "location": f.get("location", "") or (f"第 {f['page']} 页" if f.get("page") else ""),
             "check": check_name.get(f.get("check"), f.get("check", "")),
             "reason": (f.get("ai_reason") or "").strip() or "AI 复核后判为误报，未列入问题清单。"}
            for f in ws.get("ai_excluded") or []
        ],
        "self_check": {
            "sections": [
                {"name": s["name"], "items": [
                    {"id": it["id"], "level": it["level"], "text": it["text"], "answer": answer_zh(it),
                     "answer_code": it["answer"]["value"] or "", "note": it["answer"]["note"],
                     "auto": _auto_text(it), "conflict": it["conflict"]}
                    for it in ev["items"] if it["required"] and it["section"] == s["id"]]}
                for s in SECTIONS if any(it["required"] and it["section"] == s["id"] for it in ev["items"])
            ] + [{"name": "加分项（选做）", "items": [
                {"id": it["id"], "level": it["level"], "text": it["text"], "answer": answer_zh(it),
                 "answer_code": it["answer"]["value"] or "", "note": it["answer"]["note"],
                 "auto": _auto_text(it), "conflict": it["conflict"]}
                for it in ev["items"] if not it["required"]]}],
            "ai_stages": ev["ai_stages"],
            "ai_note": ev["ai_note"],
            "levels": {k: f"{v['name']}：{v['rule']}" for k, v in LEVELS.items()},
        },
        "signature": sign and {
            "role": sign.get("role", "第一作者"), "signed_at": _fmt_ts(sign.get("ts")), "statement": sign.get("statement", ""),
            "image": sign.get("image", ""), "image_sha256": sign.get("image_sha256", ""),
        },
        "integrity": {"answers_digest": ev["answers_digest"], "audit_report_digest": ev["report_digest"],
                      "pdf_sha256": job.get("pdf_sha256", ""), "valid": ev["sign_state"] == "valid"},
        "generated_at": _fmt_ts(time.time()),
    }


def export_json(rep: dict[str, Any]) -> bytes:
    return (json.dumps(rep, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _md_cell(s: Any) -> str:
    return str(s if s not in (None, "") else "—").replace("|", "\\|").replace("\n", " ").strip()


def export_markdown(rep: dict[str, Any]) -> str:
    p, au, ov, sc = rep["paper"], rep["audit"], rep["overview"], rep["self_check"]
    sg = rep["signature"] or {}
    L = [
        f"# {rep['title']}", "",
        f"> 报告编号 {rep['report_id'] or '—'} · 签署于 {sg.get('signed_at', '—')} · 生成于 {rep['generated_at']}", "",
        "## 一、基本信息", "",
        "| 项目 | 内容 |", "|---|---|",
        f"| 论文标题 | {_md_cell(p['title'])} |",
        f"| 文件 | {_md_cell(p['filename'])}（{p['pages']} 页） |",
        f"| PDF SHA-256 | `{p['pdf_sha256']}` |",
        f"| 自动核查 | {au['mode']} · {au['engine']} · {'联网核验文献' if au['online'] else '离线'} · 完成于 {au['finished']} |",
        f"| 签署人 | {_md_cell(sg.get('role'))}（手写签名见第六部分） |", "",
        "## 二、结论概览", "",
        f"- 自动核查：执行 {ov['checks']} 项检查（{ov['checks_complete']} 项完整完成），发现 {ov['findings']} 个问题："
        f"已解决 {ov['resolved']}，误报 {ov['dismissed']}，待处理 {ov['open']}。",
        f"- 作者自查：必选项 {ov['required_done']}/{ov['required']} 已确认（其中不适用 {ov['na']} 项，均附理由）；"
        f"加分项 {ov['optional_done']}/{ov['optional_total']}；与自动核查的冲突提示 {ov['conflicts']} 条。", "",
        f"## 三、自动核查发现的问题（{ov['findings']}）", "",
    ]
    if not rep["findings"]:
        L += ["自动核查未发现问题。", ""]
    for f in rep["findings"]:
        L += [f"### {f['no']}. [{f['severity']}] {f['title']}　— **{f['status']}**", "",
              f"- 位置：{'第 ' + str(f['page']) + ' 页' if f['page'] else (f['location'] or '—')} · 检查项：{f['check']}"]
        if f["evidence"]:
            L += ["- 证据：", "", "> " + f["evidence"].replace("\n", "\n> "), ""]
        if f["action"]:
            L.append(f"- 修改建议：{f['action']}")
        L.append(f"- 作者备注：{f['note'] or '—'}")
        L.append("")
    if rep.get("verify"):
        L += [f"### 需作者核实的事项（{len(rep['verify'])}）", "",
              "程序或 AI 未能确证、需作者自行核对的内容（不计入问题数）。", "",
              "| 类型 | 事项 | 位置 | 核实结果 | 作者备注 |", "|---|---|---|---|---|"]
        for x in rep["verify"]:
            L.append(f"| {x['type']} | {_md_cell(x['title'])} | {_md_cell(x['location']) or '—'} | **{x['status']}** | {_md_cell(x['note']) or '—'} |")
        L.append("")
    if rep.get("excluded"):
        L += [f"### AI 复核后排除的程序报警（{len(rep['excluded'])}）", "",
              "程序规则报出、经 AI 复核判为误报，未计入上述问题。", "",
              "| 等级 | 报警 | 位置 | AI 复核理由 |", "|---|---|---|---|"]
        for x in rep["excluded"]:
            L.append(f"| {x['severity']} | {_md_cell(x['title'])} | {_md_cell(x['location']) or '—'} | {_md_cell(x['reason'])} |")
        L.append("")
    L += [f"## 四、自动核查执行的检查项（{ov['checks']}）", "", "| 检查项 | 结果 | 发现问题 | 说明 |", "|---|---|---|---|"]
    for c in rep["checks"]:
        L.append(f"| {_md_cell(c['name'])} | {c['status']} | {c['findings']} | {_md_cell(c['note'])} |")
    L.append("")
    if rep["calculations"]:
        L += ["### AI 数值复算", "", "| 结果 | 复算项 | 页码 | 说明 |", "|---|---|---|---|"]
        for c in rep["calculations"]:
            L.append(f"| {c['status']} | {_md_cell(c['target'])} | {c['page'] or '—'} | {_md_cell(c['detail'])} |")
        L.append("")
    L += ["## 五、作者自查清单", "", "级别说明：" + "；".join(f"{k} {v}" for k, v in sc["levels"].items()), ""]
    for s in sc["sections"]:
        L += [f"### {s['name']}", "", "| 编号 | 级别 | 事项 | 回答 | 说明 / 凭证 | 自动核查 |", "|---|---|---|---|---|---|"]
        for it in s["items"]:
            note = it["note"] + (f"（⚠ {it['conflict']}）" if it["conflict"] else "")
            L.append(f"| {it['id']} | {it['level']} | {_md_cell(it['text'])} | **{it['answer']}** | {_md_cell(note)} | {_md_cell(it['auto'])} |")
        L.append("")
    L += ["### AI 使用声明", "", f"- 参与环节：{'、'.join(sc['ai_stages']) or '未填写'}"]
    if sc["ai_note"]:
        L.append(f"- 补充说明：{sc['ai_note']}")
    ig = rep["integrity"]
    L += [
        "", "## 六、声明与签署", "",
        f"> {sg.get('statement', '')}", "",
        f"签署人（{sg.get('role', '—')}）：", "",
        f"![签名]({sg.get('image', '')})" if sg.get("image") else "（无签名）", "",
        f"签署时间：{sg.get('signed_at', '—')}　签名指纹：`{sg.get('image_sha256', '')[:16]}`", "",
        "---", "",
        f"校验信息：自查清单摘要 `{ig['answers_digest'][:16]}` · 核查报告摘要 `{ig['audit_report_digest'][:16]}` · "
        f"签名状态：{'有效' if ig['valid'] else '已失效'}。签署后修改任何回答、问题处理状态或重新核查，签名即失效。", "",
        "*自动核查仅基于 PDF 内容，可能存在遗漏或误报；原始数据、代码与 AI 使用情况由作者自查确认。*", "",
    ]
    return "\n".join(L)


def _e(v: Any) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


_HTML_CSS = """
@page { size: A4; margin: 16mm 15mm 18mm;
  @bottom-center { content: counter(page) " / " counter(pages); font-size: 9px; color: #84908a; } }
* { box-sizing: border-box; }
body { margin: 0; background: #f3f4f1; color: #1b231f; font: 13px/1.6 "PingFang SC","Hiragino Sans GB","Noto Sans SC","Microsoft YaHei",system-ui,sans-serif; }
.sheet { max-width: 840px; margin: 24px auto; background: #fff; padding: 40px 48px 36px; border: 1px solid #e2e5e0; border-radius: 10px; }
.tip { max-width: 840px; margin: 16px auto 0; color: #5b6760; font-size: 12px; }
header { border-bottom: 2px solid #1b231f; padding-bottom: 12px; margin-bottom: 18px; }
h1 { font-size: 22px; margin: 0 0 4px; letter-spacing: .02em; }
.meta { color: #5b6760; font-size: 12px; display: flex; gap: 18px; flex-wrap: wrap; }
.stamp { float: right; border: 2px solid #0b6b4f; color: #0b6b4f; border-radius: 6px; padding: 4px 10px; font-weight: 700; font-size: 13px; transform: rotate(-4deg); }
.stamp.bad { border-color: #b42318; color: #b42318; }
h2 { font-size: 15px; margin: 26px 0 10px; padding-left: 8px; border-left: 4px solid #0b6b4f; break-after: avoid; }
h3 { font-size: 13.5px; margin: 16px 0 6px; break-after: avoid; }
table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
th, td { border: 1px solid #dfe3de; padding: 6px 8px; text-align: left; vertical-align: top; }
th { background: #f5f6f3; font-weight: 600; }
table.kv th { width: 8.5em; white-space: nowrap; }
table.fx { table-layout: fixed; }
.mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 11.5px; word-break: break-all; }
.lv { display: inline-block; font-size: 10.5px; font-weight: 700; border-radius: 3px; padding: 0 5px; }
.lv.L0 { background: #fdecea; color: #b42318; } .lv.L1 { background: #fef4e6; color: #b45309; } .lv.L2 { background: #eef4fc; color: #255ca8; }
.ans { font-weight: 700; white-space: nowrap; } .ans.yes { color: #0b6b4f; } .ans.na { color: #5b6760; } .ans.no { color: #a3aca6; font-weight: 500; }
.warn { color: #b45309; font-size: 11.5px; }
.muted { color: #a3aca6; }
.sum { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 8px; }
.sum div { border: 1px solid #e2e5e0; border-radius: 6px; padding: 8px 10px; }
.sum b { display: block; font-size: 18px; }
.sum span { color: #5b6760; font-size: 11.5px; }
.sum .open b { color: #b45309; }
.line { margin: 4px 0; color: #333f39; }
.fd { border: 1px solid #dfe3de; border-radius: 8px; padding: 10px 12px; margin: 8px 0; break-inside: avoid; }
.fd-h { display: flex; gap: 8px; align-items: baseline; }
.fd-h b { flex: 1; font-size: 13px; }
.fd-m { color: #5b6760; font-size: 11.5px; margin: 2px 0 6px; }
.sev { font-size: 10.5px; font-weight: 700; border-radius: 3px; padding: 1px 5px; background: #eef1ed; color: #475569; white-space: nowrap; }
.sev.BLOCKER { background: #b42318; color: #fff; } .sev.HIGH { background: #fef4e6; color: #b45309; } .sev.MEDIUM { background: #fcf7dc; color: #9a6b00; }
.st { font-size: 11px; font-weight: 700; border-radius: 99px; padding: 1px 8px; white-space: nowrap; }
.st.resolved { background: #e6f3ee; color: #0b6b4f; } .st.dismissed { background: #eef1ed; color: #5b6760; } .st.open { background: #fef4e6; color: #b45309; }
.ev { white-space: pre-wrap; overflow-wrap: anywhere; background: #f7f8f6; border-left: 3px solid #dfe3de; padding: 6px 9px; margin: 4px 0; font-size: 12px; color: #333f39; }
.kvp { margin: 4px 0; font-size: 12.5px; }
.kvp.note { background: #eef6f2; border-radius: 5px; padding: 5px 8px; }
.kvp.note.empty { background: none; padding: 0; color: #a3aca6; }
.cst { font-weight: 600; white-space: nowrap; } .cst.ok { color: #0b6b4f; } .cst.partial, .cst.skipped, .cst.error { color: #b45309; }
.sign { margin-top: 10px; border: 1px solid #dfe3de; border-radius: 8px; padding: 14px 16px; break-inside: avoid; }
.sign blockquote { margin: 0 0 12px; color: #333f39; }
.sign .who { display: flex; gap: 40px; align-items: flex-end; }
.sig-cell { display: flex; align-items: flex-end; gap: 10px; }
.sig { height: 64px; max-width: 240px; object-fit: contain; border-bottom: 1px solid #1b231f; padding: 0 8px 2px; }
footer { margin-top: 22px; padding-top: 10px; border-top: 1px solid #e2e5e0; color: #84908a; font-size: 11px; }
.c { width: 3.8em; } .a { width: 6.4em; } .n { width: 28%; } .w { width: 7.4em; } .k { width: 6.2em; }
.toolbar { max-width: 840px; margin: 16px auto 0; display: flex; align-items: center; gap: 12px; color: #5b6760; font-size: 12px; }
.toolbar span { flex: 1; }
.toolbar button { font: inherit; font-size: 13px; font-weight: 600; color: #fff; background: #0b6b4f; border: 0; border-radius: 7px; padding: 7px 14px; cursor: pointer; }
.toolbar button:hover { background: #08543d; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
thead { display: table-header-group; }
@media print {
  body { background: #fff; font-size: 12px; }
  .sheet { border: 0; border-radius: 0; margin: 0; padding: 0; max-width: none; }
  .tip, .toolbar { display: none; }
  tr, .fd, .sign, .sum, table.kv { break-inside: avoid; }
  h2, h3 { break-after: avoid; }
  .sign-wrap { break-inside: avoid; }
}
"""


def export_html(rep: dict[str, Any], interactive: bool = False) -> str:
    p, au, ov, sc, ig = rep["paper"], rep["audit"], rep["overview"], rep["self_check"], rep["integrity"]
    sg = rep["signature"] or {}
    dash = "<span class='muted'>—</span>"

    cards = []
    for f in rep["findings"]:
        where = f"第 {f['page']} 页" if f["page"] else (f["location"] or "—")
        cards.append(
            f"<div class='fd'><div class='fd-h'><span class='sev {_e(f['severity_code'])}'>{_e(f['severity'])}</span>"
            f"<b>{f['no']}. {_e(f['title'])}</b><span class='st {_e(f['status_code'])}'>{_e(f['status'])}</span></div>"
            f"<div class='fd-m'>{_e(where)} · 检查项：{_e(f['check'])}</div>"
            + (f"<div class='ev'>{_e(f['evidence'])}</div>" if f["evidence"] else "")
            + (f"<p class='kvp'><b>修改建议：</b>{_e(f['action'])}</p>" if f["action"] else "")
            + (f"<p class='kvp note'><b>作者备注：</b>{_e(f['note'])}</p>" if f["note"] else "<p class='kvp note empty'>作者备注：—</p>")
            + "</div>")
    findings_html = "".join(cards) or "<p>自动核查未发现问题。</p>"
    if rep.get("verify"):
        vst = {"open": "open", "resolved": "resolved", "dismissed": "dismissed"}
        rows = "".join(
            f"<tr><td>{_e(x['type'])}</td><td>{_e(x['title'])}</td><td>{_e(x['location']) or dash}</td>"
            f"<td><span class='st {vst.get(x['status_code'], '')}'>{_e(x['status'])}</span></td><td>{_e(x['note']) or dash}</td></tr>"
            for x in rep["verify"])
        findings_html += (f"<h3>需作者核实的事项（{len(rep['verify'])}）</h3>"
                          "<p class='line'>程序或 AI 未能确证、需作者自行核对的内容（不计入问题数）。</p>"
                          f"<table class='fx'><thead><tr><th class='k'>类型</th><th>事项</th><th class='c'>位置</th>"
                          f"<th class='k'>核实结果</th><th class='n'>作者备注</th></tr></thead><tbody>{rows}</tbody></table>")
    if rep.get("excluded"):
        rows = "".join(
            f"<tr><td><span class='sev {_e(x['severity_code'])}'>{_e(x['severity'])}</span></td><td>{_e(x['title'])}</td>"
            f"<td>{_e(x['location']) or dash}</td><td>{_e(x['reason'])}</td></tr>" for x in rep["excluded"])
        findings_html += (f"<h3>AI 复核后排除的程序报警（{len(rep['excluded'])}）</h3>"
                          "<p class='line'>程序规则报出、经 AI 复核判为误报，未计入上述问题。</p>"
                          f"<table class='fx'><thead><tr><th class='k'>等级</th><th>报警</th><th class='c'>位置</th>"
                          f"<th class='n'>AI 复核理由</th></tr></thead><tbody>{rows}</tbody></table>")

    check_rows = "".join(
        f"<tr><td>{_e(c['name'])}</td><td><span class='cst {_e(c['status_code'])}'>{_e(c['status'])}</span></td>"
        f"<td>{c['findings'] or dash}</td><td>{_e(c['note']) or dash}</td></tr>" for c in rep["checks"])
    calc_html = ""
    if rep["calculations"]:
        rows = "".join(
            f"<tr><td class='cst'>{_e(c['status'])}</td><td>{_e(c['target'])}</td><td>{_e(c['page']) or dash}</td><td>{_e(c['detail']) or dash}</td></tr>"
            for c in rep["calculations"])
        calc_html = (f"<h3>AI 数值复算（{len(rep['calculations'])}）</h3><table class='fx'><thead><tr><th class='k'>结果</th><th>复算项</th>"
                     f"<th class='c'>页码</th><th class='n'>说明</th></tr></thead><tbody>{rows}</tbody></table>")

    ans_cls = {"yes": "yes", "na": "na", "": "no", "no": "no"}
    sc_html = []
    for s in sc["sections"]:
        rows = []
        for it in s["items"]:
            note = _e(it["note"]) or dash
            if it["conflict"]:
                note += f"<div class='warn'>⚠ {_e(it['conflict'])}</div>"
            rows.append(
                f"<tr><td><span class='lv {_e(it['level'])}'>{_e(it['level'])}</span><br>{_e(it['id'])}</td><td>{_e(it['text'])}</td>"
                f"<td><span class='ans {ans_cls.get(it['answer_code'], '')}'>{_e(it['answer'])}</span></td><td>{note}</td><td>{_e(it['auto'])}</td></tr>")
        sc_html.append(f"<h3>{_e(s['name'])}</h3><table class='fx'><thead><tr><th class='c'>编号</th><th>事项</th><th class='a'>回答</th>"
                       f"<th class='n'>说明 / 凭证</th><th class='w'>自动核查</th></tr></thead><tbody>{''.join(rows)}</tbody></table>")

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{_e(rep['title'])} · {_e(p['title'])}</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>{_HTML_CSS}</style></head>
<body>
{'<div class="toolbar"><span>在打印窗口中选择「存储为 PDF」即可得到签署版 PDF（含作者自查清单与签名）。</span><button type="button" id="print-btn">打印 / 存为 PDF</button></div>' if interactive else '<p class="tip">提示：使用浏览器的「打印」（⌘P / Ctrl+P）并选择「存储为 PDF」，即可得到签署版 PDF。</p>'}
<main class="sheet">
<header>
  <span class="stamp{'' if ig['valid'] else ' bad'}">{'已签署' if ig['valid'] else '签名已失效'}</span>
  <h1>{_e(rep['title'])}</h1>
  <div class="meta"><span>报告编号 {_e(rep['report_id'] or '—')}</span><span>签署时间 {_e(sg.get('signed_at', '—'))}</span><span>生成时间 {_e(rep['generated_at'])}</span></div>
</header>

<h2>一、基本信息</h2>
<table class="kv">
<tr><th>论文标题</th><td>{_e(p['title'])}</td></tr>
<tr><th>文件</th><td>{_e(p['filename'])}（{_e(p['pages'])} 页）</td></tr>
<tr><th>PDF SHA-256</th><td class="mono">{_e(p['pdf_sha256'])}</td></tr>
<tr><th>自动核查</th><td>{_e(au['mode'])} · {_e(au['engine'])} · {'联网核验文献' if au['online'] else '离线'} · 完成于 {_e(au['finished'])}</td></tr>
<tr><th>签署人</th><td>{_e(sg.get('role', '—'))}（手写签名见第六部分）</td></tr>
</table>

<h2>二、结论概览</h2>
<div class="sum">
  <div><b>{ov['checks']}</b><span>项自动检查（{ov['checks_complete']} 项完整完成）</span></div>
  <div><b>{ov['findings']}</b><span>个问题被发现</span></div>
  <div><b>{ov['resolved'] + ov['dismissed']}</b><span>已处理（已解决 {ov['resolved']} · 误报 {ov['dismissed']}）</span></div>
  <div class="{'open' if ov['open'] else ''}"><b>{ov['open']}</b><span>待处理</span></div>
</div>
<p class="line">作者自查：必选项 {ov['required_done']}/{ov['required']} 已确认（其中不适用 {ov['na']} 项，均附理由）；加分项 {ov['optional_done']}/{ov['optional_total']}；与自动核查的冲突提示 {ov['conflicts']} 条。</p>

<h2>三、自动核查发现的问题（{ov['findings']}）</h2>
{findings_html}

<h2>四、自动核查执行的检查项（{ov['checks']}）</h2>
<table class="fx"><thead><tr><th>检查项</th><th class="k">结果</th><th class="k">发现问题</th><th class="n">说明</th></tr></thead><tbody>{check_rows}</tbody></table>
{calc_html}

<h2>五、作者自查清单</h2>
<p style="color:#5b6760;font-size:12px">{_e('；'.join(f'{k} {v}' for k, v in sc['levels'].items()))}</p>
{''.join(sc_html)}
<h3>AI 使用声明</h3>
<table class="kv"><tr><th>参与环节</th><td>{_e('、'.join(sc['ai_stages']) or '未填写')}</td></tr>{f"<tr><th>补充说明</th><td>{_e(sc['ai_note'])}</td></tr>" if sc['ai_note'] else ''}</table>

<div class="sign-wrap"><h2>六、声明与签署</h2>
<div class="sign">
  <blockquote>{_e(sg.get('statement', ''))}</blockquote>
  <div class="who">
    <div class="sig-cell"><span>签名</span>{f'<img class="sig" alt="签名" src="{_e(sg.get("image", ""))}">' if sg.get("image") else '—'}</div>
    <div>身份　{_e(sg.get('role', '—'))}</div><div>日期　{_e(sg.get('signed_at', '—'))}</div>
  </div>
</div></div>
<footer>
  校验信息：自查清单摘要 <span class="mono">{_e(ig['answers_digest'][:16])}</span> · 核查报告摘要 <span class="mono">{_e(ig['audit_report_digest'][:16])}</span> · 签名指纹 <span class="mono">{_e(sg.get('image_sha256', '')[:16])}</span><br>
  自动核查仅基于 PDF 内容，可能存在遗漏或误报；原始数据、代码与 AI 使用情况由作者自查确认。签署后修改任何回答、问题处理状态或重新核查，签名即失效。由 Academic Paper Audit 生成。
</footer>
</main>
{'<script src="/static/js/report_print.js"></script>' if interactive else ''}
</body></html>
"""
