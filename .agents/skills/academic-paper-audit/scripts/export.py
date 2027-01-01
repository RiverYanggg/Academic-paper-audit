import json
import sys
import time
from pathlib import Path

from auditcore import report
from auditcore.context import Paper, Project
from auditcore.gate import report_digest
from auditcore.locate import VERSION as LOCATE_VERSION
from auditcore.locate import Index, locate
from auditcore.models import CheckResult, Finding, Severity
from auditcore.registry import in_scope, load_all
from decisions import classify


def with_quotes(x):
    """锚点里的逐字引文写进证据末尾，报告、导出件和网页看到的是同一句原文。"""
    ev = x["evidence"].rstrip()
    for a in x.get("anchors") or []:
        q = " ".join(str(a.get("quote") or "").split())
        if q and q not in " ".join(ev.split()):
            ev += f"\n{'对照' if a.get('role') == 'contrast' else '原文'}「{q}」"
    return ev


def export(pdf, signals, review, out, pages=False, *, llm=None, harness=None):
    out.mkdir(exist_ok=True, parents=True)

    def save(name, obj):
        p = out / (name + ".json")
        p.with_suffix(".tmp").write_text(json.dumps(obj, ensure_ascii=False, indent=1))
        p.with_suffix(".tmp").replace(p)

    program_only = review is None
    if program_only:
        review = dict(model="none", issues=[], summary="", limitations="仅导出程序检查结果，未进行通读。", status="skipped")
    harness_name = harness or review.get("harness") or ("program_only" if program_only else "")
    llm_label = llm or review.get("model") or (harness_name if harness_name else "codex")
    p = Project(Paper(pdf=pdf.resolve()), scope="pdf", workdir=out, llm=llm_label, offline=signals.get("offline", True))
    if signals and signals["pdf"] != p.paper.sha256:
        raise ValueError("PDF digest mismatch")
    rows = {c["check"]: c for c in signals.get("checks", [])}
    checks = {}
    for k, c in load_all().items():
        if in_scope(k, "pdf"):
            r = rows.get(k, {})
            checks[k] = CheckResult(
                k,
                c.name,
                r.get("status", "error"),
                note=r.get("note", "无扫描结果"),
                required=c.required,
                stats=dict(r.get("stats", {}), candidates=len(r.get("findings", []))),
                seconds=r.get("seconds", 0),
            )
    agent_stats = {
        "summary": review["summary"],
        "fallback": review.get("fallback", ""),
        "calculations": review.get("calculations", []),
        "alerts": review.get("alerts", []),
    }
    if harness_name:
        agent_stats["harness"] = harness_name
    if llm_label:
        agent_stats["model"] = llm_label
    agent = checks["logic.agent"] = CheckResult(
        "logic.agent",
        "AI 通读复核",
        review.get("status", "partial"),
        note=review["limitations"],
        stats=agent_stats,
        seconds=review.get("elapsed_sec", 0),
        required=True,
    )
    if program_only:
        if not rows:
            raise ValueError("Program export requires scan results")
        from dataclasses import fields

        for k, c in checks.items():
            for item in rows.get(k, {}).get("findings", []):
                record = {a.name: item[a.name] for a in fields(Finding) if a.name in item}
                record["severity"] = Severity[item["severity"]]
                if record["check"] != k:
                    raise ValueError("check mismatch")
                c.findings.append(Finding(**record))
            if k not in rows and c is not agent:
                c.status = "skipped"
                c.note = "不在本次程序检查范围内"
    seen = set()
    for raw in review["issues"]:
        x = classify(raw)
        k = x.get("check", "logic.agent")
        if k not in checks:
            k = "logic.agent"
        loc = x["location"]
        if x["page"] > 0 and f"p.{x['page']}" not in loc:
            loc = f"p.{x['page']} " + loc
        f = Finding(
            k,
            Severity[x["severity"]],
            x["title"],
            with_quotes(x),
            loc,
            x.get("benign", ""),
            x.get("action", ""),
            data={
                "source": "agent",
                **{key: x[key] for key in ("certainty", "impact", "requires_correction", "anchors") if x.get(key) not in (None, [])},
            },
        )
        if f.fingerprint in seen:
            f.key = loc + "|" + f.title + "|" + f.evidence
        if f.fingerprint in seen:
            raise ValueError("duplicate")
        seen.add(f.fingerprint)
        checks[k].findings.append(f)
    rep = report.build(p, list(checks.values()))
    assert report_digest(rep) == rep["sha"]
    ix = Index(p.paper)
    boxes = {}
    live = []
    for c in rep["checks"]:
        for f in c["findings"]:
            try:
                b = locate(ix, f)
            except Exception:
                b = []
            boxes[f["fingerprint"]] = b
            if Severity[f["severity"]] >= 2:
                live.append(dict(f, locate=b))
    dims = []
    for j, q in enumerate(p.paper.doc, 1):
        dims.append([round(q.rect.width), round(q.rect.height)])
        if pages:
            z = min(2, 1500 / q.rect.width)
            import pymupdf

            q.get_pixmap(matrix=pymupdf.Matrix(z, z)).save(str(out / f"p{j}.jpg"), jpg_quality=82)
    save("locate", boxes)
    save("locate_meta", {"version": LOCATE_VERSION})
    save("live", live)
    save("report", rep)
    save(
        "progress",
        dict(
            started=signals.get("started", time.time()),
            finished=time.time(),
            pages=dims,
            steps=[
                dict(id=c.check, name=c.name, state=c.status, n=sum(f.severity >= 2 for f in c.findings))
                for c in list(checks.values())[:-1]
            ],
            agent=dict(state=agent.status, items={}, viewed=review.get("viewed", 0), act="", seconds=agent.seconds),
        ),
    )
    return rep


if __name__ == "__main__":
    args = sys.argv[1:]
    pages = False
    llm = None
    harness = None
    pos = []
    idx = 0
    while idx < len(args):
        a = args[idx]
        if a == "--pages":
            pages = True
            idx += 1
        elif a == "--llm" and idx + 1 < len(args):
            llm = args[idx + 1]
            idx += 2
        elif a == "--harness" and idx + 1 < len(args):
            harness = args[idx + 1]
            idx += 2
        else:
            pos.append(a)
            idx += 1
    pdf, s, r, d = map(Path, pos[:4])
    export(
        pdf,
        json.loads(s.read_text()) if str(s) != "-" else {},
        None if str(r) == "-" else json.loads(r.read_text()),
        d,
        pages,
        llm=llm,
        harness=harness,
    )
