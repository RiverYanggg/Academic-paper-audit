"""参考文献真实性、元数据一致性、撤稿筛查。"""

from __future__ import annotations

import datetime
import os
import re
import sqlite3
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

from rapidfuzz import fuzz

from .. import retraction
from ..biblio import KEYS, Biblio, Rec, SourceDown, bibtex, hf_clean_title, title_diff, title_flip, title_sim
from ..context import Project
from ..models import CheckResult, Finding, Severity
from ..refs import Ref, coverage, extract_refs, join_accents, norm
from ..registry import Skip, check
from ..venues import BY_STREAM, PREPRINT, SIDE, VENUES, canon, label, related, spelled_out

PLACEHOLDER = [
    (r"\b(?:John|Jane)\s+(?:Doe|Smith)\b.*\b(?:Jane|John)\s+(?:Doe|Smith)\b|\b(?:John|Jane)\s+Doe\b|\bDoe,\s*J(?:ohn|ane|\.)", "占位人名"),
    (
        r"(?i)\bfirst\s*name\b|\blast\s*name\b|\bauthor\s*(?:one|two|name|1|2|a|b)\b(?!s| (?:disambig|ambigu))|\bauthors?\s+(?:unknown|tbd)\b",
        "占位作者",
    ),
    (r"(?i)\b\d{4}\.x{4,5}\b|arxiv[:\s]*(?:\d{2})?x{2,}|\bdoi[:\s]*(?:10\.)?x{3,}|10\.\d{4,5}/x{3,}|\bx{4,}\b", "占位编号"),
    (r"\bTODO\b|(?i:\b(?:TBD|FIXME|citation needed|placeholder|insert (?:reference|citation)|to be added)\b)|\?\?\?", "待填内容"),
    (r"(?:(?<=(?i:arxiv)\.)|(?<=abs/)|(?<=pdf/)|(?<![\w./]))(?:1234\.5678\d?|\d{4}\.(?:12345|00000|99999))\b", "疑似占位 arXiv 编号"),
    (r"(?i)\burl\s+to\s+be\b|example\.com", "占位链接"),
]


def get_refs(prj: Project) -> tuple[list[Ref], str]:
    c = prj.__dict__.get("_refs")
    if c is None:
        c = prj.__dict__["_refs"] = extract_refs(prj.paper)
    return c


def _covered(prj, res, src):
    """条目没切全时必须说出来，否则“只核了三条”也会显示成已执行。"""
    if src == "pdf" and (g := coverage(prj.paper))[1] >= 3:
        res.status, res.note = (
            "partial",
            res.note + f"参考文献版式没有完全切开：约 {g[1]} 条粘连在一起未核验（已核 {g[0]} 条），请提供 .bib（tex:）",
        )


def _loc(r: Ref) -> str:
    return f"参考文献 {r.label}" + (f" (p.{r.page + 1})" if r.page >= 0 else "")


@check("citation.placeholder", "参考文献占位符")
def placeholder(prj: Project, res: CheckResult):
    refs, src = get_refs(prj)
    res.stats.update(references=len(refs), source=src)
    if not refs:
        raise Skip("未能从 PDF 中切分出参考文献；请提供 .bib（tex:）")
    for r in refs:
        for pat, name in PLACEHOLDER:
            m = re.search(pat, r.raw)
            if m and not (
                name == "占位编号" and "xxx" in m.group(0).lower() and re.search(r"(?i)\bXXXX\b(?=.{0,3}(challenge|dataset))", r.raw)
            ):
                res.findings.append(
                    Finding(
                        "citation.placeholder",
                        Severity.BLOCKER,
                        f"参考文献含{name}“{m.group(0)[:40]}”",
                        r.raw[:400],
                        location=_loc(r),
                        benign="极少数情况下真实作者确叫该名字。",
                        action="找到真实文献并从出版方页面重新导出 BibTeX；找不到则删除引用及依赖它的论断。",
                        confidence=0.95,
                        key=r.title[:60] or r.raw[:60],
                    )
                )
                break


def _main_title(r: Ref, c: Rec) -> bool:
    """引用只写了主标题、省略了副标题，且作者全部对得上。"""
    main, _, sub = c.title.partition(":")
    return bool(sub and r.authors) and norm(main) == norm(r.title) and author_overlap(r, c)[0] == 1.0


def _in_raw(r: Ref, c: Rec) -> bool:
    """数据库题名完整出现在条目原文里（弥补题名切分错误）；太短的泛题名（如 "Pre-trained Language Models"）不算。"""
    nt = norm(c.title)
    return len(nt.split()) >= 4 and nt in norm(r.raw) and len(nt) >= 0.6 * len(norm(r.title))


def _first_ok(a: str, toks: set) -> bool:
    return a.split()[-1] in toks


def author_overlap(r: Ref, c: Rec) -> tuple[float, list[str]]:
    """参考文献所列作者中，有多少能在真实作者表中找到。"""
    if not r.authors or not c.authors:
        return 1.0, []
    full = {norm(n) for n in c.names} | set(c.authors)
    toks = set(" ".join(full).split())
    cj = {x.replace(" ", "") for x in full}
    miss = []
    au = [a for a in r.authors if len(a.split()) <= 5] or r.authors  # 换页时混进来的页眉，不是人名
    inc = len(c.authors) <= 2 and len(au) >= 3 and _first_ok(au[0], toks)  # 数据库只收了第一作者：无从比对其余人
    if (
        inc
        or len(au) <= 2
        and re.search(rf"\b{re.escape(au[0].split()[-1])}\b", norm(c.title))
        and not re.search(rf"\b{re.escape(au[0].split()[-1])}\b", norm(r.title))
    ):
        return 1.0, []  # 后者：命中的是该书的书评条目，题名里带着原作者
    for a in au:
        w = a.split()
        ok = (
            a in full
            or a.replace(" ", "") in cj
            or w[-1] in toks
            or all(x in toks for x in w)
            or any(len(a) > 4 and (a.replace(" ", "") in t or (len(t) > 4 and _close(a, t))) for t in toks)
        )
        if not ok:
            miss.append(a)
    if miss:  # "Jiang Kaiyuan" 之类姓在前、无逗号：改为反查真实姓氏是否都写在条目里
        raw = set(norm(r.author_text).split())
        if sum(all(w in raw for w in s.split()) for s in set(c.authors)) >= len(au):
            return 1.0, []
    return 1 - len(miss) / len(au), miss


def _close(a: str, b: str) -> bool:
    from rapidfuzz.distance import Levenshtein

    return Levenshtein.distance(a.replace(" ", ""), b) <= (1 if len(b) < 7 else 2)


def _near(a: str, b: str) -> bool:
    """姓氏拼写接近（含相邻字母互换）。"""
    from rapidfuzz.distance import DamerauLevenshtein as D

    return a != b and len(a) > 2 and D.distance(a, b) <= (1 if len(a) < 6 else 2)


_KNOWN = None


def _known(r: Ref) -> str:
    """真实但数据库常不收录的高频文献（课程讲义、技术报告、研讨会）。"""
    global _KNOWN
    if _KNOWN is None:
        t = (Path(__file__).parent.parent / "data/known_unindexed.tsv").read_text(encoding="utf-8")
        _KNOWN = [ln.split("\t") for ln in t.splitlines() if ln.strip() and not ln.startswith("#")]
    for a, title, note in _KNOWN:
        if r.authors and a in r.authors[0].split() and title_sim(r.title, title) >= 92:
            return note
    return ""


_ORG = re.compile(
    r"\b(team|developers?|collaboration|consortium|group|foundation|openai|computer|inc|google|meta|microsoft|ai|centers? for|ministry|institute|association|society|committee|organi[sz]ation|department|agency|council|federation)\b"
)
# 收录近乎完整的出处：在这些地方"查无此文"才是强证据。地区性期刊、译名题目常不登记 DOI，只能请作者核对
_COVERED = re.compile(
    r"(?i)\b(arxiv|corr|icml|iclr|neurips|nips|cvpr|iccv|eccv|acl|emnlp|naacl|coling|aaai|ijcai|kdd|sigir|www|jmlr|tmlr|tacl|icra|iros|corl|colm|interspeech|icassp|miccai|ieee|acm|usenix|lncs|"
    r"nature|science|cell|pnas|plos|lancet|elife|frontiers|sensors|bioinformatics|neurocomputing|neural networks|pattern recognition)\b|"
    r"neural information processing|machine learning|computer vision|computational linguistics|artificial intelligence|learning representations|knowledge discovery|language processing|proceedings of the national academy"
)
# “城市: 出版机构; 年份” 或出版社字样：书籍、政府报告、机构出版物，学术库多半不收录
_PRESS = re.compile(
    r"\b[A-Z][\w.'’-]+(?: [A-Z][\w.'’-]+)?(?:, [A-Z]{2})?: ?(?!.{0,60}\b(?:IEEE|ACM|Springer|ACL|PMLR))[A-Z][^:]{3,110}?[;,] ?(?:19|20)\d\d|: ?(?:Elsevier|Springer|Wiley|Routledge|Sage)[;,] ?(?:19|20)\d\d|(?i:\buniversity press\b|\bpublish(?:er|ing)\b|\bpress\b(?! release))|\bEds?\.|\beditors?\b"
)
_BADTITLE = re.compile(r"(?i)^\W*(doi\b|https?:|www\.|org/|arxiv\s*:|pmid|[\d\W]+$)|\bPMID\b|^[\w .&]{2,40},?\s*\d+\s*(\(\d+\))?\s*:\s*\d+")
_GREY = re.compile(
    r"(?i)\bnews\b|\btimes\b|magazine|press release|anonymous|workshop|lecture|tech(nical|\.)? ?rep|report|national conference|summer school|working paper|thesis|submitted to|under review|manuscript|in preparation|forthcoming|to appear"
)


# 可能只登记在 DataCite 的东西：数据集、软件存档、学位论文、机构报告
_DEPOSIT = re.compile(
    r"(?i)\bzenodo|\bfigshare|dryad|dataverse|\bosf\b|\b10\.5281/|\bdata ?sets?\b|\bthes[ie]s\b|\bdissertation\b|\btech(nical|\.)? ?rep|\breport\b"
)


def _in_datacite(r: Ref) -> bool:
    """DataCite 一次检索要十几秒。写明出自主流会议、期刊或 arXiv 的，别的库收得更全，不必去等它。"""
    rest = re.sub(r"https?:\S+|www\.\S+", " ", r.raw.replace(r.title, " ") if r.title else r.raw)
    return bool(_DEPOSIT.search(rest)) or not (r.arxiv or canon(r.venue) or _COVERED.search(rest))


def _misspelt(r: Ref, c: Rec) -> list[str]:
    """姓氏与真实作者只差一两个字母（对得上人，但写错了）。"""
    toks = set(" ".join({norm(n) for n in c.names} | set(c.authors)).split())
    joined = {norm(n).replace(" ", "") for n in c.names} | {x.replace(" ", "") for x in c.authors}
    bad = []
    for a in r.authors:
        w = a.split()[-1]
        if len(w) >= 5 and w not in toks and a.replace(" ", "") not in joined and not any(w in j for j in joined):
            hit = [t for t in toks if len(t) >= 5 and _near(w, t)]
            if hit:
                bad.append(f"{w}→{hit[0]}")
    return bad


def _is_hf_ref(r: Ref) -> bool:
    low = r.raw.lower()
    ulow = (r.url or "").lower()
    return "huggingface" in low or "hugging face" in low or "huggingface.co" in ulow or "hf.co/" in ulow


def _cand_title_sim(r: Ref, c: Rec) -> float:
    s = title_sim(r.title, c.title)
    if c.source == "HuggingFace":
        core = hf_clean_title(r.title)
        if core:
            s = max(s, title_sim(core, c.title))
            if c.names:
                s = max(s, title_sim(core, f"{c.names[0]} {c.title}"))
    return s


def _cand_title_diff(r: Ref, c: Rec) -> list[str]:
    if c.source == "HuggingFace":
        core = hf_clean_title(r.title)
        if core:
            return title_diff(core, c.title)
    return title_diff(r.title, c.title)


def _verify(r: Ref, bib: Biblio, ax: dict, down: set, quick: bool = False) -> dict:
    """返回 verdict: ok | authors | altered | missing | wrong_id | web | unverified。quick 只问 DBLP 和 OpenAlex"""
    out = {"ref": r, "cands": [], "tried": [], "id_rec": None, "id_issue": ""}
    if _BADTITLE.search(r.title):  # 物理类文献常不写题名，解析到的其实是编号、网址或卷页
        r.title = ""
    cands: list[Rec] = []

    def attempt(name, fn, *a):
        try:
            v = fn(*a)
            out["tried"].append(name)
            return v
        except SourceDown as e:
            down.add(str(e).split(":")[0])
        except (KeyError, ValueError, TypeError) as e:
            down.add(f"{name}({type(e).__name__})")
        return None

    out["id_unchecked"] = bool(r.arxiv and r.arxiv not in ax)
    if r.arxiv and r.arxiv in ax:
        rec = ax[r.arxiv]
        out["id_kind"] = f"arXiv:{r.arxiv}"
        if rec is None:
            out["id_issue"] = "编号不存在"
        else:
            out["id_rec"] = rec
            ts = title_sim(r.title, rec.title) if r.title else 100.0
            ov_id = author_overlap(r, rec)[0] if r.authors and rec.authors else 1.0
            mismatch = r.title and (
                (ts < 70 and norm(rec.title)[:40] not in norm(r.raw)) or (ts < 85 and r.authors and rec.authors and ov_id < 0.25)
            )
            if mismatch:
                if r.authors and ov_id >= 0.6:
                    out["renamed"] = rec  # 作者一致、题名不同：多为预印本改过名
                    cands.append(rec)
                else:
                    out["id_issue"] = "编号指向另一篇论文"
            else:
                cands.append(rec)
    if r.doi:
        n0 = len(out["tried"])
        rec = attempt("DOI", bib.doi, r.doi)
        if len(out["tried"]) > n0:
            if rec is None and re.search(re.escape(r.doi) + r"[.\s]\s?[a-z0-9]", r.raw.lower()):
                pass  # DOI 在 PDF 换行处被截断，不能据此下结论
            elif rec is None:
                out["id_issue"] = out["id_issue"] or "DOI 不存在"
                out["id_kind"] = f"doi:{r.doi}"
            elif rec.title and r.title:
                ts = title_sim(r.title, rec.title)
                ov_id = author_overlap(r, rec)[0] if r.authors and rec.authors else 1.0
                if (ts < 65 and norm(rec.title)[:40] not in norm(r.raw)) or (ts < 85 and r.authors and rec.authors and ov_id < 0.25):
                    out["id_issue"] = out["id_issue"] or "DOI 指向另一篇论文"
                    out["id_kind"], out["id_rec"] = f"doi:{r.doi}", rec
                else:
                    cands.append(rec)
            elif rec is not None:  # 编号有效，但题名无从比对：看作者是否对得上
                out["doi_ok"] = not rec.names or not r.authors or any(len(a) > 2 and a in norm(r.raw) for a in rec.authors)
                if out["doi_ok"]:
                    out["id_rec"] = rec

    def good():
        g = [c for c in cands if _cand_title_sim(r, c) >= 90 or _in_raw(r, c)]
        need = 0.75 if len(set(out["tried"])) >= 3 else 1.0  # 作者没有全部对上时多问几个库：预印本与正式版的作者表可能不同
        return any(author_overlap(r, c)[0] >= need for c in g)

    # 没写出处、但明显是论文（多位作者 + 长题名）：仍按论文核验
    hf_ref = _is_hf_ref(r)
    hf_card_hint = hf_ref or bool(re.search(r"(?i)\b(?:model|dataset|system)\s+card\b", r.raw))
    paperlike = r.kind == "misc" and len(r.authors) >= 2 and len(norm(r.title).split()) >= 5
    if (len(norm(r.title).split()) >= 2 or hf_ref) and not good():
        # 本地 DBLP 最快且不外发；Hugging Face 明确来源先查 HF Hub / Papers；其余按覆盖面与限额排序
        lead = r.authors[0].split()[-1] if r.authors else ""
        plan = [("DBLP", bib.dblp, r.title)]
        if hf_ref:
            plan.append(("HuggingFace", lambda t: bib.huggingface(t, r.raw, r.url), r.title))
        plan += [
            ("Crossref", bib.crossref, r.raw if len(r.raw) < 400 else r.title),
            ("arXiv", lambda t: bib.arxiv_title(t, lead), r.title),
            ("OpenReview", bib.openreview, r.title),
            ("OpenAlex", bib.openalex, r.title),
            ("SemanticScholar", bib.s2, r.title),
        ]
        if _in_datacite(r):
            plan.append(("DataCite", bib.datacite, r.title))
        # OpenLibrary、EuropePMC、DataCite 只补正面证据，不计入“查够了几个库”
        if r.kind == "book":
            plan.insert(2, ("OpenLibrary", lambda t: bib.openlibrary(t, lead), r.title))
        elif r.kind == "paper" and not canon(r.venue) and not r.arxiv:
            plan.insert(3, ("EuropePMC", bib.europepmc, r.title))
        if not hf_ref and hf_card_hint:
            plan.append(("HuggingFace", lambda t: bib.huggingface(t, r.raw, r.url), r.title))
        light = r.kind in ("web", "software") or r.kind == "misc" and not paperlike
        if quick:
            plan = [x for x in plan if x[0] in ("DBLP", "OpenAlex")]
        for name, fn, arg in plan:
            titled = any(_cand_title_sim(r, c) >= 90 for c in cands)
            if titled and name in ("EuropePMC", "OpenReview", "OpenAlex", "SemanticScholar", "DataCite") and len(out["tried"]) >= 3:
                break  # 题名已确认存在，只是作者不符，三个源足够
            if light and name in ("OpenReview", "OpenAlex", "SemanticScholar", "DataCite"):
                break
            v = attempt(name, fn, arg)
            if v:
                # 无作者的论文集名称也会出现在引用里，不能用它提前结束单篇检索。
                cands.extend(c for c in v if c.names)
                if good():
                    break
    if (
        out["tried"]
        and not any(_cand_title_sim(r, c) >= 90 for c in cands)
        and "Crossref" in out["tried"]
        and len(r.raw) < 400
        and not (r.kind in ("web", "software") or r.kind == "misc" and not paperlike)
    ):
        cands += attempt("Crossref", bib.crossref, r.title) or []  # 整条检索没中，再按题名查一次，避免误判
    out["tried"] = list(dict.fromkeys(out["tried"]))
    cands = [c for c in cands if c.names or c is out.get("id_rec")]  # 论文集条目没有作者，不参与比对
    out["cands"] = cands
    # 选最佳
    best, bs = None, (-1.0, -1.0)
    for c in cands:
        s = _cand_title_sim(r, c)
        ov = author_overlap(r, c)[0]
        nt = norm(c.title)
        if _in_raw(r, c) or _main_title(r, c) or nt in norm(r.raw) and len(nt) >= 8 and ov >= 0.75 and r.authors:
            s = max(s, 97.0)
        k = (float(s >= 90) * 100 + float(s >= 90) * ov * 10 + s / 100, ov)
        if k > bs:
            best, bs = c, k
            out["sim"], out["ov"] = s, ov
    out["best"] = best
    s, ov = out.get("sim", 0), out.get("ov", 0)
    T = set(out["tried"])
    # "查无此文"必须建立在足够覆盖面上：综合库（Crossref/OpenAlex/S2）+ 计算机/预印本库（DBLP/arXiv/OpenReview）
    enough = (
        bool(T & {"Crossref", "OpenAlex", "SemanticScholar"})
        and len(T & {"DBLP", "arXiv", "OpenReview"}) >= 1
        and len(T & {"Crossref", "OpenAlex", "SemanticScholar", "DBLP", "arXiv", "OpenReview"}) >= 3
    )

    def tsim(c):  # 与上面同一口径：题名完整出现在条目原文里也算吻合
        return 97.0 if _in_raw(r, c) or _main_title(r, c) else _cand_title_sim(r, c)

    if "Crossref" not in T and not r.arxiv and not _COVERED.search(r.raw.replace(r.title, " ")):
        enough = False  # 期刊文章以 Crossref 收录最全，它没响应时不能说“查无此文”
    known = _known(r)
    if out.get("doi_ok") and (not r.title or not (best and s >= 90)):
        out["verdict"] = "ok"
    elif not r.title and not out["id_issue"]:
        out["verdict"] = "unparsed"
    elif known:
        out["verdict"], out["known"], out["best"] = "ok", known, None
    elif not out["tried"] and not best and not out["id_issue"]:
        out["verdict"] = "unparsed" if r.kind not in ("web", "software") else "web"
    elif best and s >= 90 and not (ov < 0.5 and r.authors and s < 97 and _cand_title_diff(r, best)):
        org = len(best.names) == 1 and (
            _ORG.search(norm(best.names[0])) or len(norm(best.names[0]).split()) >= 4 or norm(best.names[0]) in norm(best.title)
        )
        same_id = out.get("id_rec") is not None and not out["id_issue"] and title_sim(out["id_rec"].title, best.title) >= 90
        team = same_id and len(r.authors) == 1 and _ORG.search(norm(r.author_text or ""))  # "Qwen Team"：编号和题名都对，署团队名是常见写法
        out["verdict"] = "ok" if ov >= 0.5 or not r.authors or org or team else "authors"  # 数据库只登记了机构作者，无从比对
        # 列出的作者大多对，但混入多个不存在的人
        miss = author_overlap(r, best)[1]
        if out["verdict"] == "ok" and len(miss) >= 2 and ov < 0.75:
            out["verdict"] = "authors_partial"
        out["miss"] = miss
        if out["verdict"] == "ok":
            same = [c for c in cands if tsim(c) >= 90]
            out["diff"] = min((_cand_title_diff(r, c) for c in same), key=len, default=[])
            full = [c for c in same if len(c.names) >= len(r.authors)]  # 数据库作者表至少和引用一样长才可比
            one = min((author_overlap(r, c)[1] for c in full), key=len, default=[])
            flips = [title_flip(r.title, c.title) for c in same if c.source != "HuggingFace"]
            out["flip"] = "" if not all(flips) else min(flips, key=len, default="")
            if out["diff"] and s < 97 or out["flip"]:
                out["verdict"] = "altered"
            elif one and not team:
                names = [x for c in full for x in c.authors]
                typo = all(any(_near(a.split()[-1], n) for n in names) for a in one)
                out["verdict"], out["miss"] = ("typo" if typo else "authors_partial"), one
            else:
                near = min((_misspelt(r, c) for c in full), key=len, default=[])
                if near:
                    out["verdict"], out["miss"] = "typo", near
    elif (r.kind in ("web", "software") or r.kind == "misc" and not paperlike) and not r.arxiv and not out["id_issue"]:
        out["verdict"] = "web"
    elif any(c is out.get("id_rec") for c in cands) and title_sim(r.title, out["id_rec"].title) >= 80:
        # 编号对得上、题名只差个别词：文献存在，是题名写错，不能说“检索不到”
        out["verdict"], out["best"], out["sim"] = "altered", out["id_rec"], title_sim(r.title, out["id_rec"].title)
        out["diff"] = title_diff(r.title, out["id_rec"].title)
    elif out.get("renamed"):
        out["verdict"], out["best"], out["sim"] = "altered", out["renamed"], title_sim(r.title, out["renamed"].title)
        out["diff"] = title_diff(r.title, out["renamed"].title)
    elif not enough:
        out["verdict"] = "unverified"
    elif best and (s >= 75 and ov >= 0.5):
        out["verdict"] = "altered"
        out["diff"] = title_diff(r.title, best.title)
    else:
        out["verdict"] = "missing"
    if r.doi and "DOI" not in T and out["verdict"] in ("missing", "authors"):
        out["verdict"] = "unverified"  # 条目带 DOI，但 DOI 服务当时没响应
    elif out["verdict"] == "authors" and len(norm(best.title)) > 1.4 * len(norm(r.title)) and not r.arxiv:
        out["verdict"], out["loose"] = (
            ("web" if r.kind in ("web", "software") else "missing" if enough else "unverified"),
            True,
        )  # 只是题名开头相同的另一篇
    if best and best.source == "HuggingFace" and out["verdict"] in ("authors", "authors_partial", "typo"):
        out["verdict"] = "web"  # 同名仓库的上传者未必是作者，不能拿来比对
    return out


# ------------------------------------------------------------- 文献真实存在之后：出处、年份、作者名单、题名用词
def _norm_last(name: str) -> str:
    return (norm(re.sub(r"\s+\d{4}$", "", name)).split() or [""])[-1]


def _same_people(a: Rec, b: Rec) -> float:
    """按全名比，不按姓氏：中文大姓在同一届会议里到处都是。"""
    A, B = ({"".join(sorted(norm(re.sub(r"\s+\d{4}$", "", n)).replace(" ", ""))) for n in c.names} for c in (a, b))
    return len(A & B) / max(1, min(len(A), len(B)))


_COMMON = set(
    "learning learn deep neural network networks model models modeling language large data method methods approach approaches framework efficient robust training train based reinforcement "
    "machine representation representations analysis system systems toward towards improving improved general generalized understanding study".split()
)


def _same_topic(a: str, b: str, published: bool) -> bool:
    """同一批作者的两个题名是不是同一篇改了名。已经在别处发表过的，再改名发一次的可能性很小，要求几乎相同。"""
    if fuzz.ratio(norm(a), norm(b)) >= 75:
        return True
    A, B = ({w for w in norm(x).split() if len(w) > 3 and w not in _COMMON} for x in (a, b))
    return not published and len(A & B) >= max(1, 0.5 * min(len(A), len(B)))


def _word_changes(cited: str, true: str) -> list[str]:
    """题名里换掉的一两个词；拼写变体、单复数、冠词、连字符和省略副标题都不算。"""
    if re.search(r"[$\\^_{}]|[^\W\d_a-zA-Z\u00c0-\u024f]", cited + true):  # 公式、希腊字母、中文：排版差异太多
        return []
    skip = {"a", "an", "the", "and"}
    A, B = ([w for w in norm(x).split() if w not in skip] for x in (cited, true))
    if len(A) < 4 or "".join(A) == "".join(B):
        return []
    out, n = [], 0
    for op, i, j, k, m in SequenceMatcher(None, A, B, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        a, b = "".join(A[i:j]), "".join(B[k:m])
        if op != "replace" or j - i > 2 or m - k > 2:
            return []  # 增删整段多半是副标题或切分问题，不是换词
        if not re.search(r"\d", a + b) and _close(a, b) and min(len(a), len(b)) >= 5:
            continue
        n += max(j - i, m - k)
        out.append(f"{' '.join(A[i:j])} → {' '.join(B[k:m])}")
    return out if n <= 2 else []


def _venue_name(r: Ref) -> str:
    """参考文献里写的会议名；PDF 条目只认“In 某某会议, 年份”这种明确写法。"""
    if r.page < 0 and r.key:
        return r.venue
    m = re.match(r"In:?\s+(?:Proceedings of (?:the )?)?(.{8,140}?)(?=[,.;(]|\s(?:19|20)\d\d|$)", r.venue)
    return m.group(1) if m else ""


def _venue_issue(r: Ref, o: dict, bib: Biblio, same: list[Rec], pubs: list[Rec]) -> tuple | None:
    """出处写错的三种情况：写成别的会议、预印本写成已发表、会议根本不存在。拿不准一律不报。"""
    cited = canon(r.venue)
    real = "、".join(dict.fromkeys(f"{label(c.stream) if c.stream else c.venue[:80]} {c.year or ''}".strip() for c in pubs))
    said = f" {norm(r.venue)} "
    if any(f" {norm(x)} " in said for c in pubs for x in (label(c.stream) if c.stream else "", c.venue) if len(norm(x)) >= 3):
        cited = cited & {BY_STREAM[c.stream].id for c in pubs if c.stream in BY_STREAM}  # 条目里已写明登记的出处，其他会议名只是顺带提到
        if not cited:
            return None
    if cited and not SIDE.search(r.venue):
        have = {BY_STREAM[c.stream].id for c in pubs if c.stream in BY_STREAM} | {i for c in pubs for i in canon(c.venue)}
        name = "/".join(VENUES[i].name for i in sorted(cited))
        if cited & have:
            conf = [c for c in pubs if c.stream in BY_STREAM and BY_STREAM[c.stream].id in cited and c.year]
            gap = min((abs(c.year - r.year) for c in conf), default=0) if r.year else 0
            if gap >= (1 if any(c.stream.startswith("conf/") for c in conf) else 2) and not any(
                c.year == r.year for c in pubs
            ):  # 论文集次年出版的，两个年份都算对
                return (
                    "year" if gap >= 2 else "year1",
                    Severity.LOW,
                    "年份",
                    f"写的是 {name} {r.year}，登记的是 {'、'.join(sorted({f'{label(c.stream)} {c.year}' for c in conf}))}",
                )
            return None
        if r.year and len(cited) == 1 and bib.venue_not_held(VENUES[next(iter(cited))].stream, r.year):
            return (
                "venue",
                Severity.MEDIUM,
                "出处",
                f"写的是 {name} {r.year}，但 {name} 这一年没有举办" + (f"；登记的出处是 {real}" if real else "；各库只查到预印本"),
            )
        if not r.year or not all(bib.venue_covered(VENUES[i].stream, r.year) for i in cited):
            return None  # 当年论文集没有收全，不能说“里面没有这篇”
        for i in cited:  # 正式发表时改过题名的，不能报成没发表
            for c in bib.renamed([a.split()[-1] for a in r.authors[:8]], VENUES[i].stream, r.year):
                if _same_people(o["best"], c) >= 0.5 and _same_topic(r.title, c.title, bool(pubs)):
                    return None
        if pubs:
            return "venue", Severity.MEDIUM, "出处", f"写的是 {name} {r.year}，当年论文集里没有这篇；登记的出处是 {real}"
        return "unpublished", Severity.MEDIUM, "出处", f"写的是 {name} {r.year}，当年论文集里没有这篇；各库只查到预印本"
    name = _venue_name(r)
    if cited or not name or PREPRINT.search(name) or not spelled_out(name):
        return None
    known = [bib.venue_names(c) for c in same if c.venue]
    if not all(known) or any(related(name, v) for vs in known for v in vs):
        return None  # 只有简称，无从比较；或者确实写的是同一处
    if bib.venue_exists(name) is False:
        side = bool(re.search(r"(?i)workshop", name))  # 研讨会常不进目录
        return (
            "novenue",
            Severity.LOW if side else Severity.MEDIUM,
            "出处",
            f"会议与期刊目录里都查不到“{name[:100]}”" + (f"；登记的出处是 {real}" if real else "；各库只查到预印本"),
        )
    return None


def _distinct(names: list[str]) -> list[str]:
    """聚合库会把同一个人登记两次："M.R. Warburg, Michael R. Warburg"。同姓、首字母相同、其中一个只有缩写的算一个人。"""
    out, seen = [], []
    for n in names:
        *given, last = norm(n).split() or [""]
        short = all(len(g) == 1 for g in given)
        if any(last == l and given[:1] and g[:1] and given[0][0] == g[0][0] and short != s for g, l, s in seen):
            continue
        out.append(n)
        seen.append((given, last, short))
    return out


def _author_issue(r: Ref, b: Rec, same: list[Rec]) -> tuple | None:
    """作者名单被截断却没写 et al.，或第一作者写成了别人。各版本都对不上才报。"""
    full = [c for c in same if c.names and (r.kind != "book" or c.whole or not c.venue)]  # 期刊上同名的书评不是这本书
    if not full or not r.authors or len(r.authors) >= 40 or _ORG.search(" ".join(r.authors)):
        return None
    raw = f" {norm(join_accents(r.raw))} "
    if len(r.authors) >= 2 and all(author_overlap(r, c)[0] == 1.0 for c in full):
        fa, firsts = r.authors[0].split()[-1], {_norm_last(c.names[0]) for c in full}
        if (
            fa not in firsts
            and not any(_close(fa, x) for x in firsts)
            and all(fa in {_norm_last(n) for n in c.names[1:]} for c in full)
            and all(f" {x} " in raw for x in firsts)
        ):
            return "first", Severity.LOW, "作者顺序", f"第一作者写的是 {fa}，登记的是 {'、'.join(sorted({c.names[0] for c in full}))}"
    if r.etal or re.search(r"(?i)\bothers\b|\bet\.? ?al|\.\s?\.\s?\.|…", r.raw):
        return None
    names = min((_distinct(c.names) for c in full), key=len)
    left, lost = Counter(raw.split()), []
    for n in names:  # 同姓作者要按人数算，不能一个姓抵两个人
        k = _norm_last(n)
        if k and left[k] <= 0:
            lost.append(n)
        left[k] -= 1
    stray = set(norm(r.title).split()) - set(norm(b.title).split())
    if stray & set(norm(" ".join(lost)).split()):
        return None  # 作者被切进了题名，是解析问题
    if len(names) > len(r.authors) and len(lost) >= len(names) - len(r.authors) and any(author_overlap(r, c)[0] == 1.0 for c in full):
        return (
            "short",
            Severity.LOW,
            "作者名单",
            f"只列了 {len(r.authors)} 位且没有写 et al.，登记的有 {len(names)} 位"
            + (f"；缺 {'、'.join(lost[:6])}{' 等' if len(lost) > 6 else ''}" if len(lost) == len(names) - len(r.authors) else ""),
        )
    return None


def _metadata(r: Ref, o: dict, bib: Biblio) -> list[tuple]:
    """(类别, 级别, 简称, 说明)。只在文献已确认存在时比对，依据是同一篇文献的全部登记版本。"""
    issues = []
    if r.year and r.year > datetime.date.today().year + 1:
        issues.append(("future", Severity.MEDIUM, "年份", f"年份写的是 {r.year}，还没有到"))
    b = o.get("best")
    if o["verdict"] not in ("ok", "altered", "typo", "authors_partial") or not b or not b.title or o.get("loose"):
        return issues
    if o["verdict"] == "altered" and o.get("sim", 100) < 95:  # 题名都没对上，可能是另一篇，再比出处和作者没有意义
        return issues
    mine = lambda c: author_overlap(r, c)[0] >= 0.5  # noqa: E731
    same = [c for c in o["cands"] if title_sim(b.title, c.title) >= 95 and mine(c)]
    try:
        same += [c for c in bib.versions(b.title) if mine(c) and c.url not in {x.url for x in same}]
        o["versions"], pubs = same, [c for c in same if c.venue and not PREPRINT.search(c.venue)]
        if o["verdict"] in ("typo", "authors_partial") and any(
            len(c.names) >= len(r.authors)
            and author_overlap(r, c)[0] == 1.0
            and not _misspelt(r, c)
            and all(any(a.split()[-1] == _norm_last(n) for n in c.names) for a in r.authors)
            for c in same
        ):
            o["verdict"], o["miss"] = "ok", []  # 是某个库自己登记错了名字，另一个库与引用一致
        if x := _venue_issue(r, o, bib, same, pubs):
            if not (x[0].startswith("year") and issues):
                issues.append(x)
    except (sqlite3.Error, OSError):  # 本地索引损坏：存在性已经核过，这一步放弃
        return issues
    if x := _author_issue(r, b, same):
        issues.append(x)
    if o["verdict"] == "ok" and not any(_in_raw(r, c) for c in same):
        ch = [_word_changes(r.title, c.title) for c in same]
        if ch and all(ch):
            issues.append(("title", Severity.LOW, "题名用词", f"与登记的题名差了词：{'；'.join(min(ch, key=len))}"))
    return issues


def _examine(r: Ref, bib: Biblio, ax: dict, down: set) -> dict:
    """先确认文献存在，再比对出处、年份和作者名单。

    Crossref 每秒只许查一次，论文多的时候都在排队。有 OpenAlex 密钥时先问 OpenAlex，题名、作者全部吻合就不必再排；
    只要有一处疑点，就按完整的顺序从头核一遍。
    """
    if bib.oakey and r.kind in ("paper", "misc") and not (r.arxiv or r.doi):
        o = _verify(r, bib, ax, down, quick=True)
        if o["verdict"] == "ok" and o.get("ov") == 1.0:
            o["meta"] = _metadata(r, o, bib)
            if o["verdict"] == "ok" and not o["meta"]:
                return o
    o = _verify(r, bib, ax, down)
    o["meta"] = _metadata(r, o, bib)
    return o


def _official(o: dict) -> Rec | None:
    """这条文献最权威的登记记录：正式发表的优先于预印本。"""
    b = o.get("best")
    if not b or not b.title or not b.names:
        return None
    same = [c for c in o.get("versions") or [] if c.names]
    return next((c for c in same if c.stream), None) or next((c for c in same if c.venue and c.source == "Crossref"), None) or b


def _with_bibtex(f: Finding, o: dict) -> Finding:
    """附上由登记记录生成的 BibTeX，作者可以直接替换。查无此文的没有正确答案，不附。"""
    if o["verdict"] not in ("missing", "unverified", "unparsed", "web") and (c := _official(o)):
        f.data["bibtex"] = bibtex(c, o["ref"].key, o["ref"].arxiv if not o.get("id_issue") else "")
    return f


def _meta_finding(o: dict) -> Finding | None:
    r, issues = o["ref"], o.get("meta") or []
    if all(x[0] == "year1" for x in issues):  # 只差一年的太常见（检索网站导出的 NeurIPS 条目就是这样），由“参考文献规范”归并成一条
        return None
    what = "、".join(dict.fromkeys(x[2] for x in issues))
    vs = [
        f"{c.title}（{', '.join(c.names[:4])}{' 等' if len(c.names) > 4 else ''}，{label(c.stream) if c.stream else c.venue[:60] or '预印本'} {c.year or ''}，{c.source}）{c.url}"
        for c in o.get("versions") or []
    ]
    return Finding(
        "citation.verify",
        max(x[1] for x in issues),
        ("年份不可能" if issues[0][0] == "future" and len(issues) == 1 else f"文献真实，但{what}与登记的不符")
        + (f"：{r.title[:48]}{'…' if len(r.title) > 48 else ''}" if r.title else ""),
        f"{r.raw[:380]}\n"
        + "\n".join(f"{x[2]}：{x[3]}。" for x in issues)
        + ("\n登记的版本：" + "；".join(dict.fromkeys(vs[:4])) if vs else ""),
        location=_loc(r),
        benign="正式发表时改过题名；预印本早期版本作者较少；研讨会或附属论文集没有单独登记；数据库作者表或年份有误。",
        action="按出版方页面更正；没有正式发表的，改引预印本并写明 arXiv 编号。"
        if any(x[0] == "unpublished" for x in issues)
        else "从出版方页面重新导出 BibTeX。",
        confidence=0.8,
        key=(r.title[:60] or r.raw[:60]) + "|meta",
        data={"verdict": "metadata", "issues": [x[0] for x in issues], "raw": r.raw[:500]},
    )


_LOCK = threading.Lock()


def verify_all(prj: Project, res: CheckResult):
    with _LOCK:  # 两个检查共用一次核验
        return _verify_all(prj)


def _bib(prj, on_event=None) -> Biblio:
    return Biblio(Path(prj.config["cache_db"]) if prj.config.get("cache_db") else prj.workdir / "biblio_cache.sqlite", on_event=on_event)


def _verify_all(prj: Project):
    c = prj.__dict__.get("_verified")
    if c is not None:
        return c
    refs, _ = get_refs(prj)
    cb = prj.__dict__.get("_progress_cb")
    total = len(refs)
    prog_lock = threading.Lock()
    t0 = time.time()
    state = {"done": 0, "last_emit": 0.0, "last_log": t0, "last_retry": {}, "finished": False}

    def emit(kind: str, message: str, log: bool = False) -> None:
        if cb is None:
            return
        try:
            cb("citation.verify", {"kind": kind, "message": message, "done": state["done"], "total": total, "log": log})
        except Exception:
            pass

    def _net_down() -> list[str]:
        return sorted(d for d in down if "DBLP" not in d)

    def _format_progress(done_n: int) -> str:
        elapsed = int(time.time() - t0)
        parts = [f"核验进度 {done_n}/{total}（{elapsed}s）"]
        active = sorted(bib.h.inflight.keys())
        if active:
            parts.append(f"正在等待：{'、'.join(active)}")
        nd = _net_down()
        if nd:
            parts.append(f"已熔断跳过：{'、'.join(nd)}")
        return " · ".join(parts)

    def on_http_event(ev: dict) -> None:
        kind = ev.get("kind")
        host = ev.get("host", "")
        if kind == "retry":
            now = time.time()
            with prog_lock:
                prev = state["last_retry"].get(host, 0.0)
                if now - prev < 8.0 and ev.get("attempt", 0) <= 2:
                    return
                state["last_retry"][host] = now
                state["last_log"] = now
            msg = f"来源 {host} 响应异常（{ev.get('reason', '')}），正等待 {ev.get('wait', 0):.0f}s 后第 {ev.get('attempt')}/{ev.get('tries')} 次重试…"
            emit("retry", f"已核 {state['done']}/{total} · {msg}", log=True)
        elif kind == "source_down":
            with prog_lock:
                state["last_log"] = time.time()
            msg = f"来源 {host} 已自动熔断（{ev.get('reason', '不可达')}），剩余文献将跳过该来源并继续使用其他数据源"
            emit("source_down", f"已核 {state['done']}/{total} · {msg}", log=True)

    bib = _bib(prj, on_event=on_http_event)
    down: set = set()
    ax: dict = {}
    emit("start", f"开始联网核验 {total} 条参考文献…", log=total >= 10)
    ids = [r.arxiv for r in refs if r.arxiv]
    if ids:
        emit("progress", f"正在批量核验 {len(ids)} 条 arXiv 编号…", log=True)
        try:
            ax = bib.arxiv_ids(ids)
        except SourceDown as e:
            down.add(str(e).split(":")[0])

    # 后台看门狗：即使某一步卡在慢请求里（如 Crossref 连续等待），每 10 秒也会同步一次当前等待来源与耗时
    stop_watch = threading.Event()

    def _watchdog() -> None:
        while not stop_watch.wait(5.0):
            now = time.time()
            with prog_lock:
                if state["finished"]:
                    return
                due_log = (now - state["last_log"]) >= 12.0
                due_note = (now - state["last_emit"]) >= 4.0
                if due_log:
                    state["last_log"] = now
                if due_note:
                    state["last_emit"] = now
                d = state["done"]
            if due_log or due_note:
                emit("progress", _format_progress(d), log=due_log)

    if cb is not None and total > 0:
        threading.Thread(target=_watchdog, daemon=True, name="citation-progress-watch").start()

    def run_one(r: Ref) -> dict:
        res_one = _examine(r, bib, ax, down)
        if _needs_notice(res_one):  # “引用已撤稿文献”随后要用：边核验边取，不另排一次队
            notices.submit(_notice, res_one, bib)
        now = time.time()
        with prog_lock:
            state["done"] += 1
            d = state["done"]
            due_log = d < total and (now - state["last_log"]) >= 12.0
            should_note = d == total or due_log or (now - state["last_emit"]) >= 2.0
            if due_log:
                state["last_log"] = now
            if should_note:
                state["last_emit"] = now
        if should_note:
            emit("progress", _format_progress(d), log=due_log)
        return res_one

    try:
        with ThreadPoolExecutor(3) as notices, ThreadPoolExecutor(6) as ex:
            out = list(ex.map(run_one, refs))
    finally:
        with prog_lock:
            state["finished"] = True
        stop_watch.set()
    prj.__dict__["_verified"] = (out, down)
    return out, down


def _needs_notice(o: dict) -> bool:
    """还没向 Crossref 问过、但应当问有没有撤稿的：期刊文章，以及别的库说已撤稿的。"""
    if any(c.retracted == {} for c in _same_work(o["ref"], o)):
        return True
    return bool(o.get("best") and "Crossref" not in o["tried"] and "DOI" not in o["tried"] and _JOURNAL.search(o["ref"].raw))


def _notice(o: dict, bib: Biblio) -> None:
    """撤稿以 Crossref 登记为准，取它的记录；没查成的留 None。"""
    o["notice"] = None
    hint = [c.doi for c in _same_work(o["ref"], o) if c.retracted == {} and c.doi]
    try:
        o["notice"] = [x for d in hint if (x := bib.doi(d))] or bib.crossref(o["ref"].title)
    except (SourceDown, KeyError, ValueError):
        pass


def _placeholder_hit(r: Ref) -> str:
    for pat, name in PLACEHOLDER:
        m = re.search(pat, r.raw)
        if m and not (
            name == "占位编号" and "xxx" in m.group(0).lower() and re.search(r"(?i)\bXXXX\b(?=.{0,3}(challenge|dataset))", r.raw)
        ):
            return f"{name}“{m.group(0)[:40]}”"
    return ""


def _retraction_hit(o: dict) -> dict | None:
    r, b = o["ref"], o.get("best")
    if hit := _retraction_index_hit(r, b, o):
        return hit
    gone = next((c for c in (o.get("id_rec"), b) if c and c.note and c.arxiv and not (c is o.get("id_rec") and o.get("id_issue"))), None)
    return (
        {"nature": "Withdrawn", "date": "", "reason": gone.note[:300], "notice": gone.arxiv, "matched_by": "arXiv 备注"} if gone else None
    )


def _same_work(r: Ref, o: dict) -> list[Rec]:
    """候选里能确认就是所引这篇的记录。"""
    return [c for c in o.get("cands", []) if title_sim(_RETRACTED.sub("", c.title), r.title) >= 95 and author_overlap(r, c)[0] >= 0.5]


def _retraction_index_hit(r: Ref, b: Rec | None, o: dict) -> dict | None:
    if not retraction.size():
        return None
    hit = retraction.lookup(r.doi) if r.doi else None
    if not hit and b and o.get("sim", 0) >= 90 and o.get("ov", 0) >= 0.5:
        for c in [b] + [c for c in o.get("cands", []) if title_sim(c.title, r.title) >= 95 and author_overlap(r, c)[0] >= 0.5]:
            hit = hit or (retraction.lookup(c.doi) if c.doi else None)
    if not hit and r.title:
        h = retraction.lookup(title=r.title)
        hit = h if h and (not r.year or r.year <= int(h["date"].split("/")[-1])) else None
    if not hit:  # 本地撤稿库有滞后：新撤稿的以 Crossref 登记为准
        c = next((c for c in _same_work(r, o) if c.retracted), None)
        if c:
            hit = {
                "nature": "Retraction",
                "date": c.retracted["date"],
                "reason": "见撤稿通告",
                "notice": c.retracted["notice"],
                "matched_by": "Crossref 登记",
            }
    if not hit:  # 都没有登记，但出版方已发撤稿通告（题名带 Retraction Note / RETRACTED 前缀）
        for c in o.get("cands", []):
            t = _RETRACTED.sub("", c.title)
            if t != c.title and title_sim(t, r.title) >= 95 and author_overlap(r, c)[0] >= 0.5 and "retract" not in r.raw.lower():
                hit = {
                    "nature": "Retraction",
                    "date": str(c.year or ""),
                    "reason": f"出版方题名为《{c.title[:120]}》",
                    "notice": c.doi,
                    "matched_by": "撤稿通告题名",
                }
                break
    return hit if hit and hit["nature"] != "Correction" else None


def _verify_finding(o: dict) -> Finding | None:
    r, v, b = o["ref"], o["verdict"], o.get("best")
    ph = any(re.search(p, r.raw) for p, _ in PLACEHOLDER)
    merged = len(re.findall(r"[.;,] \(?(?:19|20)\d\d[a-z]?\)?\. ", r.raw)) >= 2  # 两条文献粘在一起：解析不可靠
    nm = f"：{r.title[:48]}{'…' if len(r.title) > 48 else ''}" if r.title else ""
    near = (
        f"\n最接近的真实文献：{b.title}（{', '.join(b.names[:4])}{' 等' if len(b.names) > 4 else ''}，{b.year}，{b.source}）{b.url}"
        if b and b.title and o.get("sim", 0) > 55
        else ""
    )
    idtxt = ""
    if o.get("id_issue"):
        idtxt = f"\n{o.get('id_kind', '')} {o['id_issue']}" + (f"：《{o['id_rec'].title}》" if o.get("id_rec") else "")
    parsed_ok = len(norm(r.title).split()) >= 3 and len(r.raw) < 900 and not merged
    # 题名中的冒号不能当作“出版地: 出版社”。会议论文集也常列出出版社。
    venue = r.raw.replace(r.title, " ") if r.title else r.raw
    proceedings = re.search(r"(?i)\bin (?:the )?(?:proceedings of\b|advances in neural information processing systems\b)", venue)
    press = bool(_PRESS.search(venue))
    if v == "missing":
        bookish = not proceedings and (r.kind == "book" or press and not _COVERED.search(_PRESS.sub(" ", venue)))
        wrongid = bool(o.get("id_issue"))
        sev = (
            Severity.MEDIUM
            if o.get("loose") and not wrongid
            else Severity.BLOCKER
            if wrongid and parsed_ok and not bookish and len(norm(r.title).split()) >= 5
            else Severity.MEDIUM
            if wrongid and parsed_ok and not bookish
            else Severity.MEDIUM
            if r.kind == "misc" or parsed_ok and not bookish and (_GREY.search(r.raw) or (r.year or 2020) < 1995)
            else Severity.LOW
            if bookish or not parsed_ok
            else Severity.BLOCKER
            if (_COVERED.search(r.raw.replace(r.title, " ")) and not re.search(r"\[Internet\]|Available from", r.raw)) or r.arxiv or r.doi
            else Severity.MEDIUM
        )
        return Finding(
            "citation.verify",
            sev,
            "检索不到该文献" + ("，且编号对不上" if wrongid else "") + nm,
            f"{r.raw[:380]}\n已查：{'、'.join(o.get('tried', []))}；题名“{r.title[:120]}”无匹配。{idtxt}{near}",
            location=_loc(r),
            benign="书籍、技术报告、非英文期刊（题名为译名）或极新的文献可能未被收录；PDF 断行也可能导致题名解析错误。",
            action="打开出版方页面确认文献存在并附链接；确认不存在则删除，并检查依赖它的论断。",
            confidence=0.9 if wrongid else 0.75 if parsed_ok else 0.4,
            key=r.title[:60] or r.raw[:60],
            data={"verdict": v, "raw": r.raw[:500], "placeholder": ph},
        )
    if v in ("authors", "authors_partial"):
        full = v == "authors"
        covered_paper = bool(_COVERED.search(r.raw.replace(r.title, " ")) or r.arxiv or r.doi)
        titled_cands = [c for c in o.get("cands", []) if title_sim(r.title, c.title) >= 90]
        all_disagree = bool(titled_cands) and all(author_overlap(r, c)[0] < 0.25 for c in titled_cands)
        # 题名很短（易重名）、书籍/研讨会/90 年代以前/机构作者：只能说"没对上"，不足以判断作者造假
        weak = (
            len(norm(r.title).split()) <= 4
            or r.kind in ("book", "software", "misc")
            or bool(_GREY.search(r.raw))
            or (r.year or 2020) < 1995
            or bool(_ORG.search(" ".join(r.authors)))
        )
        enough = (len(r.authors) >= 2 or not r.etal) and not weak and not merged
        book_or_press = not proceedings and (r.kind == "book" or press)
        short_title_ambig = full and len(norm(r.title).split()) <= 3 and not (covered_paper and all_disagree)
        short = (
            not full and r.doi and b and b.source == "Crossref" and r.doi.lower() in (b.url or "").lower() and len(b.names) < len(r.authors)
        )  # DOI 对得上，只是登记的作者没列全
        publisher = len(r.authors) == 1 and re.search(
            r"\b(consortium|foundation|institute|association|society|committee|organi[sz]ation|ministry|agency|council|federation|university)\b",
            norm(r.author_text or ""),
        )
        if full and titled_cands and all(c.source == "DataCite" for c in titled_cands) and not publisher:
            sev = Severity.MEDIUM  # 数据集登记的常是上传者或联系人
        elif full and publisher:  # 数据集、报告写发布机构而不是个人作者，是常见写法
            sev = Severity.LOW
        elif full and covered_paper and all_disagree and len(r.authors) >= 1 and not merged and not book_or_press:
            sev = Severity.BLOCKER if (len(r.authors) >= 2 or r.arxiv or r.doi) else Severity.MEDIUM
        else:
            sev = (
                Severity.LOW
                if r.kind == "web" or book_or_press or short_title_ambig or short
                else Severity.BLOCKER
                if full and enough
                else Severity.MEDIUM
            )
        return Finding(
            "citation.verify",
            sev,
            "题名真实，但作者" + ("对不上" if full else "名单有出入") + nm,
            f"{r.raw[:380]}\n在真实作者表中找不到：{', '.join(o.get('miss', [])[:10])}{near}{idtxt}",
            location=_loc(r),
            benign="同名文献；数据库作者表不全；预印本与正式版作者有变动。",
            action="从出版方页面重新导出 BibTeX。",
            confidence=0.85 if full else 0.65,
            key=r.title[:60],
            data={"verdict": v, "raw": r.raw[:500]},
        )
    if v == "typo":
        return Finding(
            "citation.verify",
            Severity.LOW,
            f"作者姓名疑似拼写错误：{', '.join(o.get('miss', [])[:4])}",
            f"{r.raw[:300]}{near}",
            location=_loc(r),
            benign="录入笔误；姓名转写差异。",
            action="从出版方页面重新导出 BibTeX。",
            confidence=0.6,
            key=r.title[:60],
            data={"verdict": v, "raw": r.raw[:500]},
        )
    if v == "altered":
        same_id = o.get("renamed") or bool(r.doi and b and r.doi.lower() in (b.url or "").lower() and o.get("ov", 0) >= 0.75)
        return Finding(
            "citation.verify",
            Severity.LOW if same_id else Severity.MEDIUM,
            ("题名与登记的不同，编号和作者都对" if same_id else "题名与真实文献有出入") + nm,
            f"{r.raw[:380]}\n引用的题名：{r.title[:160]}{'；真实题名中没有：' + '、'.join(o['diff'][:6]) if o.get('diff') else ''}{'；' + o['flip'] if o.get('flip') else ''}{near}{idtxt}",
            location=_loc(r),
            benign="预印本改名、副标题省略、排版断词。",
            action="核对并更正题名。",
            confidence=0.6,
            key=r.title[:60],
            data={"verdict": v, "raw": r.raw[:500], "sim": o.get("sim")},
        )
    if o.get("id_issue") and o.get("id_rec") and o["id_rec"].whole:
        return Finding(
            "citation.verify",
            Severity.MEDIUM,
            "DOI 是整本书的编号，不是这一篇的" + nm,
            f"{r.raw[:380]}{idtxt}{near}",
            location=_loc(r),
            benign="所引的是这本书里的一章，用了整本书的 DOI。",
            action="确认这一章在这本书里，并改用这一章自己的 DOI。",
            confidence=0.8,
            key=r.title[:60],
            data={"verdict": "wrong_id", "raw": r.raw[:500]},
        )
    if o.get("id_issue"):
        return Finding(
            "citation.verify",
            Severity.BLOCKER if o.get("id_rec") else Severity.MEDIUM,
            ("文献存在，但编号指向另一篇论文" if o.get("id_rec") else "文献存在，但 DOI/arXiv 编号是错的") + nm,
            f"{r.raw[:380]}{idtxt}{near}",
            location=_loc(r),
            benign="手工录入编号时笔误。",
            action="更正编号。",
            confidence=0.85,
            key=r.title[:60],
            data={"verdict": "wrong_id", "raw": r.raw[:500]},
        )
    if (
        v == "ok"
        and r.kind != "book"
        and not any(x[0] in ("year", "future") for x in o.get("meta") or [])
        and b
        and r.year
        and b.year
        and abs(r.year - b.year) > 3
        and len(o.get("cands", []))
        and min(
            (abs(r.year - c.year) for c in o["cands"] + (o.get("versions") or []) if title_sim(c.title, r.title) >= 90 and c.year),
            default=0,
        )
        > 3
    ):
        return Finding(
            "citation.verify",
            Severity.LOW,
            f"年份相差较大：引用写 {r.year}，数据库为 {b.year}",
            r.raw[:300] + near,
            location=_loc(r),
            benign="再版或后续收录。",
            action="核对年份。",
            confidence=0.6,
            key=r.title[:60],
        )
    return None


def finding_from_verified(o: dict) -> list[Finding]:
    """将单条核验结果转为权威 Finding 列表（覆盖占位符、联网核验、撤稿三类检查）。"""
    out: list[Finding] = []
    r = o["ref"]
    ph = o.get("placeholder") or _placeholder_hit(r)
    if ph:
        out.append(
            Finding(
                "citation.placeholder",
                Severity.BLOCKER,
                f"参考文献含{ph}",
                r.raw[:400],
                location=_loc(r),
                benign="极少数情况下真实作者确叫该名字。",
                action="找到真实文献并从出版方页面重新导出 BibTeX；找不到则删除引用及依赖它的论断。",
                confidence=0.95,
                key=r.title[:60] or r.raw[:60],
            )
        )
    out += _reference_findings(o)
    hit = o.get("retracted") if "retracted" in o else _retraction_hit(o)
    if hit:
        out.append(_retraction_finding(r, hit))
    return out


def _reference_findings(o: dict) -> list[Finding]:
    return [_with_bibtex(f, o) for f in (_verify_finding(o), _meta_finding(o)) if f]


def _retraction_finding(r: Ref, hit: dict) -> Finding:
    if hit["nature"] == "Withdrawn":
        return Finding(
            "citation.retracted",
            Severity.MEDIUM,
            "引用的 arXiv 论文已被撤回",
            f"{r.raw[:350]}\narXiv:{hit['notice']} 的备注：{hit['reason']}",
            location=_loc(r),
            benign="因重复投稿或已有新版本而撤回，内容本身没有问题。",
            action="看撤回原因；有正式版的改引正式版，因错误撤回的删除引用。",
            confidence=0.9,
            key=r.title[:60] or r.arxiv,
        )
    ret = hit["nature"] == "Retraction"
    aware = bool(re.search(r"(?i)retract", r.raw))  # 引用时已知其撤稿并讨论的情形
    notice = bool(
        re.match(r"(?i)\W*(notice of )?retract", r.title or "")
    )  # 出版方把题名改成了“Notice of Retraction: …”，多半是从检索网站照抄，不代表作者知情
    return Finding(
        "citation.retracted",
        Severity.MEDIUM if aware and notice else Severity.LOW if aware else Severity.HIGH if ret else Severity.MEDIUM,
        "引用了已撤稿的文献" if ret else "引用的文献附有关注声明（Expression of Concern）",
        f"{r.raw[:350]}\n{hit['nature']}：{hit['date']}；原因：{hit['reason']}；通告 doi:{hit['notice'] or '—'}（按{hit['matched_by']}匹配）",
        location=_loc(r),
        benign="论文正是在讨论该撤稿事件；或撤稿原因与所引内容无关。",
        action="删除或替换该引用；若必须保留，在正文注明其已撤稿，并确认结论不依赖它。",
        confidence=0.95 if hit["matched_by"] == "DOI" else 0.75,
        key=r.title[:60] or r.doi,
    )


def verify_raw_entries(prj: Project, entries: list[str], start_idx: int = 1) -> tuple[list[dict], set[str]]:
    """供 Agent 兜底调用：直接核验原始文献文本列表（占位符 + 多源联网 + 撤稿 + 同作者真实论文）。"""
    from ..refs import parse_ref

    clean = [re.sub(r"\s+", " ", e or "").strip() for e in entries if (e or "").strip()]
    refs = [parse_ref(start_idx + i, raw) for i, raw in enumerate(clean)]
    if not refs:
        return [], set()
    bib = _bib(prj)
    down: set[str] = set()
    ax: dict = {}
    ids = [r.arxiv for r in refs if r.arxiv]
    if ids:
        try:
            ax = bib.arxiv_ids(ids)
        except SourceDown as e:
            down.add(str(e).split(":")[0])
    with ThreadPoolExecutor(6) as ex:
        out = list(ex.map(lambda r: _examine(r, bib, ax, down), refs))
    for o in out:
        r = o["ref"]
        o["placeholder"] = _placeholder_hit(r)
        o["retracted"] = _retraction_hit(o)
        o["author_works"] = []
        if o["verdict"] in ("missing", "altered", "authors", "unverified") and r.authors:
            try:
                o["author_works"] = bib.author_works(r.authors[0], r.year, r.title)
            except (SourceDown, KeyError, ValueError, TypeError):
                pass
    return out, down


def _tidy(out: list[dict]) -> list[Finding]:
    """不影响真伪的整理建议，各归并成一条，免得淹没真正的问题。"""
    found: list[Finding] = []
    pub, seen, dup, off = [], {}, [], []
    for o in out:
        r, b = o["ref"], o.get("best")
        if o["verdict"] not in ("ok", "typo") or o.get("id_issue") or not b or not b.title:
            continue
        c = _official(o)
        if (
            c
            and c.stream
            and (r.arxiv or PREPRINT.search(r.venue))
            and not canon(r.venue)
            and not re.search(r"\d+\s*\(\d+\)|\bvol\b|\bIn:? [A-Z]", r.venue)
            and title_sim(r.title, c.title) >= 95
        ):
            pub.append((r, c))
        off += [(r, x[3]) for x in o.get("meta") or [] if x[0] == "year1" and len(o["meta"]) == 1]
        k = norm(b.title)
        if len(k.split()) >= 4 and k in seen and title_sim(seen[k].title, r.title) >= 95:
            dup.append((seen[k], r))
        seen.setdefault(k, r)
    if pub:
        found.append(
            Finding(
                "citation.verify",
                Severity.LOW,
                f"{len(pub)} 篇引作预印本的文献已正式发表",
                "\n".join(f"{r.label} {r.title[:110]} → {label(c.stream)} {c.year} {c.url}" for r, c in pub[:60]),
                location="参考文献",
                benign="所引内容只在预印本版本里有；投稿模板不要求引正式版。",
                action="改引正式发表的版本，可保留 arXiv 编号。",
                confidence=0.9,
                key="published",
                data={"bibtex": "\n\n".join(bibtex(c, r.key, r.arxiv) for r, c in pub[:60])},
            )
        )
    if off:
        found.append(
            Finding(
                "citation.verify",
                Severity.LOW,
                f"{len(off)} 篇会议文献的年份与届次差一年",
                "\n".join(f"{r.label} {r.title[:110]}：{why}" for r, why in off[:60]),
                location="参考文献",
                benign="论文集次年才出版，检索网站导出的条目常用出版年。",
                action="统一写会议举办的年份。",
                confidence=0.85,
                key="year1",
            )
        )
    if dup:
        found.append(
            Finding(
                "citation.verify",
                Severity.LOW,
                f"{len(dup)} 篇文献在文献表里出现了两次",
                "\n".join(f"{a.label} 与 {b.label}：{b.title[:120]}" for a, b in dup[:30]),
                location="参考文献",
                benign="确实要分别引用预印本和正式版。",
                action="合并重复条目，并统一正文里的引用编号。",
                confidence=0.85,
                key="duplicate",
            )
        )
    return found


@check("citation.verify", "参考文献联网核验", network=True)
def verify(prj: Project, res: CheckResult):
    refs, src = get_refs(prj)
    if not refs:
        raise Skip("未能从 PDF 中切分出参考文献；请提供 .bib（tex:）")
    out, down = verify_all(prj, res)
    cnt: dict[str, int] = {}
    _covered(prj, res, src)
    for o in out:
        v = o["verdict"]
        cnt[v] = cnt.get(v, 0) + 1
        if v not in ("missing", "authors", "authors_partial", "typo", "altered") and o["id_issue"]:
            cnt["wrong_id"] = cnt.get("wrong_id", 0) + 1
        cnt["metadata"] = cnt.get("metadata", 0) + bool(o.get("meta"))
        res.findings += _reference_findings(o)
    res.findings += _tidy(out)
    res.stats.update(
        references=len(refs),
        source=src,
        verdicts=cnt,
        sources_down=sorted(down),
        unverified_refs=[
            {"idx": o["ref"].idx, "label": o["ref"].label, "location": _loc(o["ref"]), "raw": o["ref"].raw[:200]}
            for o in out
            if o["verdict"] == "unverified"
        ][:40],
        unparsed_refs=[
            {"idx": o["ref"].idx, "label": o["ref"].label, "raw": o["ref"].raw[:200]} for o in out if o["verdict"] == "unparsed"
        ][:40],
        id_unchecked_refs=[
            {"idx": o["ref"].idx, "label": o["ref"].label, "location": _loc(o["ref"]), "arxiv": o["ref"].arxiv, "raw": o["ref"].raw[:200]}
            for o in out
            if o.get("id_unchecked")
        ][:40],
    )
    cnt = {k: n for k, n in cnt.items() if n}
    nu = cnt.get("unverified", 0)
    if quota := [
        f"{KEYS[k][0]}（{k}）"
        for k, host in (("OPENALEX_API_KEY", "openalex"), ("S2_API_KEY", "semanticscholar"))
        if any(host in d for d in down) and not os.environ.get(k)
    ]:
        res.note += f"{'、'.join(quota)} 的匿名额度已用完或被限流，设置免费密钥后可查得更全。"
    if cnt.get("unparsed"):
        res.note += f"{cnt['unparsed']} 条未能解析出题名，请人工核对。"
    if nu:
        res.note += f"{nu}/{len(refs)} 条因数据源不可用未能核验（{'、'.join(sorted(down)) or '限流'}），请稍后重跑。"
        # 哪怕只有一条没查到也不能算“已完成”：超过 10% 判为出错，否则为部分完成
        if nu > 0.1 * len(refs):
            res.status = "error"
        elif res.status == "ok":
            res.status = "partial"
    miss = sum(bool(o.get("id_unchecked")) for o in out)
    if miss:  # 文献本身能从别的库确认，但编号有没有张冠李戴没查，不能算查过
        res.note += f"arXiv 当时没有响应，{miss} 条文献的 arXiv 编号没有核对，请稍后重跑。"
        if miss > 0.1 * len(refs) and res.status == "ok":
            res.status = "partial"


_JOURNAL = re.compile(
    r"(?i)journal|\bj\.|trans(actions|\.)|letters|access|science|review|\d+\s*\(\d+\)\s*[:,]|vol\b|sensors|electronics|computing|medicine|\d+\s*:\s*\d+"
)
_RETRACTED = re.compile(r"(?i)^\W*(retraction note( to)?|retraction|retracted( article| paper)?)\s*[:.]\s*")


@check("citation.retracted", "引用已撤稿文献", network=True, offline_ok=True)
def retracted(prj: Project, res: CheckResult):
    refs, _ = get_refs(prj)
    if not refs:
        raise Skip("未能从 PDF 中切分出参考文献；请提供 .bib（tex:）")
    res.stats["retraction_index"] = retraction.size()
    if not res.stats["retraction_index"]:
        raise Skip("撤稿索引缺失，请重新安装本技能")
    if prj.offline:
        out = [{"ref": r} for r in refs]
        res.note = "离线模式：只按参考文献自带的 DOI 与题名比对撤稿库。"
    else:
        out, _ = verify_all(prj, res)
    _covered(prj, res, get_refs(prj)[1])
    if not prj.offline:  # DBLP 先命中时不会再查 Crossref，而撤稿通告只有 Crossref 有：核验时已顺带补查
        asked = [o for o in out if "notice" in o]
        for o in asked:
            o["cands"] = o["cands"] + (o["notice"] or [])
        res.stats["crossref_extra"] = len(asked)
        if dead := sum(o["notice"] is None for o in asked):
            res.note += f"{dead} 条期刊文献因 Crossref 不可用，只比对了本地撤稿库。"
    for o in out:
        if hit := _retraction_hit(o):
            res.findings.append(_retraction_finding(o["ref"], hit))
