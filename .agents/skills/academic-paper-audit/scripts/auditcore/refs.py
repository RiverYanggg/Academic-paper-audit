"""参考文献抽取与解析（.bib 优先，其次 PDF 版面）。"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field

# 旧式编号只认真实的分类名，否则 sciencedirect.com/…/abs/pii/0167278… 也会被当成 arXiv 编号
_OLD = r"(?:astro-ph|cond-mat|gr-qc|hep-(?:ex|lat|ph|th)|math-ph|nlin|nucl-(?:ex|th)|physics|quant-ph|math|cs|q-bio|q-fin|stat|alg-geom|adap-org|chao-dyn|chem-ph|cmp-lg|comp-gas|dg-ga|funct-an|mtrl-th|patt-sol|plasm-ph|q-alg|solv-int|supr-con|acc-phys|ao-sci|atom-ph|bayes-an)"
ARXIV = re.compile(
    r"(?i)(?:arxiv(?:\s*preprint)?(?:\s*arxiv)?\s*[:.\s/]\s*(?:abs/|pdf/)?|abs/|CoRR,?\s*abs/)\s*(\d{4}\.\s?\d{4,5}|"
    + _OLD
    + r"(?:\.[A-Z]{2})?/\d{7})"
)
DOI = re.compile(r"(?i)\b(10\.\d{4,9}/[^\s\"<>{}]+)")
YEAR = re.compile(r"\b(19[4-9]\d|20[0-4]\d)[a-z]?\b")


@dataclass
class Ref:
    idx: int
    raw: str
    pdf_only: bool = field(default=False, kw_only=True)  # 只出现在 PDF、.bib 里没有对应条目
    title: str = ""
    authors: list[str] = field(default_factory=list)  # 姓氏（小写、去音标）
    author_text: str = ""
    etal: bool = False
    year: int | None = None
    doi: str = ""
    arxiv: str = ""
    url: str = ""
    key: str = ""
    page: int = -1
    kind: str = "paper"  # paper | web | book | software
    venue: str = ""  # 出处原文；.bib 取 journal/booktitle，PDF 取题名之后的部分，切不准时为空

    @property
    def label(self) -> str:
        return self.key or f"[{self.idx}]"


def norm(s: str) -> str:
    s = re.sub(r"\\(?:text\w*|mbox|math\w+|operatorname|rm|bf|it|em)\b", " ", s)  # 登记题名里的 LaTeX 排版命令：$\text{ID}^3$
    s = unicodedata.normalize("NFKD", s.replace("ɛ", "ε").replace("∊", "ε"))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    for g, a in zip("αβγδεκλμω", ("alpha", "beta", "gamma", "delta", "epsilon", "kappa", "lambda", "mu", "omega")):
        s = s.replace(g, a)
    s = s.replace("ß", "ss").replace("ø", "o").replace("ł", "l").replace("đ", "d").replace("ı", "i")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# ------------------------------------------------------------- PDF 切分
STOP = re.compile(
    r"(?i)^\s*(appendix\b|appendices\b|supplementary|supporting information|[A-Z]\.?\s+[A-Z][a-z]+.*(details|proof|results|experiment|implementation|setup)|"
    r"neurips paper checklist|author biograph|publisher.s note|acknowledg|附录)"
)


_ZW, _LIG = re.compile("[\u200b-\u200d\u2060\ufeff]"), re.compile("[\ufb00-\ufb06]")
HEAD = re.compile(r"(?i)^(\d+\.?\s*)?(references|bibliography|literature cited|works cited|参考文献)\s*:?$")
SECT = re.compile(
    r"(?i)^(acknowledge?ments?|funding|author contributions?|data availability.*|ethics statement|conflicts? of interest.*|competing interests?|supplementary materials?|supporting information|abbreviations|publisher.s note)$"
)


def _strip_margin_line_numbers(lines: list[list], W: float) -> list[list]:
    """剔除左右外页边栏的递增纯数字审稿行号（ACL/ARR/NeurIPS 审稿版常见），避免与正文或标题合并。"""
    is_num = lambda l: bool(re.fullmatch(r"\d{1,4}", l[4].strip()))  # noqa: E731
    body = [l for l in lines if not is_num(l)]
    nums = [l for l in lines if is_num(l)]
    if not body or not nums:
        return lines
    xs0 = sorted(l[0] for l in body)
    xs1 = sorted(l[2] for l in body)
    body_left = xs0[max(0, len(xs0) // 20)]
    body_right = xs1[min(len(xs1) - 1, len(xs1) * 19 // 20)]
    buckets: dict[int, list] = {}
    for l in nums:
        buckets.setdefault(round(l[0] / 6), []).append(l)
    clusters: list[list] = []
    prev_b = None
    for b in sorted(buckets):
        if prev_b is not None and b - prev_b <= 1:
            clusters[-1].extend(buckets[b])
        else:
            clusters.append(list(buckets[b]))
        prev_b = b
    drop: set[int] = set()
    for cl in clusters:
        cl.sort(key=lambda l: l[1])
        vals = [int(l[4].strip()) for l in cl]
        inc = sum(1 for a, b in zip(vals, vals[1:]) if 0 < b - a <= 5)
        inc_ratio = inc / max(1, len(vals) - 1)
        if inc_ratio < 0.6:
            continue
        c_min_x0 = min(l[0] for l in cl)
        c_max_x1 = max(l[2] for l in cl)
        narrow = (c_max_x1 - c_min_x0) <= 32.0
        diffs = sorted(b[1] - a[1] for a, b in zip(cl, cl[1:]) if b[1] - a[1] > 0)
        med_dy = diffs[len(diffs) // 2] if diffs else 999.0
        # 右外页边栏：行号位于正文右侧之外（允许窄边距，如审稿模板 4-12pt 间距）
        if len(cl) >= 3 and narrow and c_min_x0 > max(body_right + 4, W * 0.85):
            drop.update(id(l) for l in cl)
            continue
        # 左外页边栏：行号位于正文左侧之外，且行距紧凑（兼容逐行或隔行审稿号）
        if len(cl) >= 4 and narrow and c_max_x1 < min(body_left - 4, W * 0.16) and med_dy <= 26.0:
            drop.update(id(l) for l in cl)
            continue
        # 双栏中间夹缝（gutter）行号：左栏右界与右栏左界之间的独立紧凑数字列
        if len(cl) >= 4 and narrow and W * 0.38 < c_min_x0 and c_max_x1 < W * 0.62 and med_dy <= 26.0:
            left_col_r = [l[2] for l in body if l[2] < c_min_x0 - 2 and l[0] < W * 0.45]
            right_col_l = [l[0] for l in body if l[0] > c_max_x1 + 2 and l[0] > W * 0.45]
            if len(left_col_r) >= 4 and len(right_col_l) >= 4:
                drop.update(id(l) for l in cl)
    if not drop:
        return lines
    return [l for l in lines if id(l) not in drop]


def _ref_lines(paper):
    """参考文献区的行：(page, col, x0, y, text)。"""
    out = []
    start = paper.ref_page
    doc = paper.doc
    if start >= len(doc):
        return out
    active = False
    size0 = None
    heads: dict[str, int] = {}  # 各页顶部重复出现的行 = 页眉
    for pno in range(len(doc)):
        for t in {
            norm(x)
            for b in doc[pno].get_text("blocks")
            if b[3] < 90 and len(b[4]) < 400
            for x in (b[4], *b[4].split("\n"))
            if len(x.strip()) > 3
        }:
            heads[t] = heads.get(t, 0) + 1
    foot: dict[str, int] = {}  # 各页底部重复出现的行（数字不计）= 页脚
    nod = lambda t: re.sub(r"\d+", "", norm(t)).strip()  # noqa: E731
    for pno in range(len(doc)):
        h = doc[pno].rect.height
        for t in {nod(x) for b in doc[pno].get_text("blocks") if b[3] > h - 70 for x in b[4].split("\n") if len(x) < 160}:
            foot[t] = foot.get(t, 0) + 1
    own = (
        {re.sub(r"[.,;)\]]+$", "", m.group(1)).lower() for m in DOI.finditer(paper.pages[0])} if paper.pages else set()
    )  # 本文自己的 DOI（页脚/引用格式框）
    own = {d for d in own if sum(d in p.lower() for p in paper.pages) >= 3}
    for pno in range(start, len(doc)):
        page = doc[pno]
        W = page.rect.width
        lines = []
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                if abs(l["dir"][1]) > 0.1:
                    continue
                t = _LIG.sub(lambda m: unicodedata.normalize("NFKC", m.group(0)), _ZW.sub("", "".join(s["text"] for s in l["spans"])))
                if t.strip():
                    x0, y0, x1, y1 = l["bbox"]
                    sz = max(s["size"] for s in l["spans"])
                    bold = all(s["flags"] & 16 or re.search("Bold|Medi|CMBX", s["font"]) for s in l["spans"] if s["text"].strip())
                    lines.append([x0, y0, x1, y1, t, sz, bold])
        if not lines:
            continue
        lines = _strip_margin_line_numbers(lines, W)
        # 同一行的碎片合并（编号与正文常是两个 line）
        lines.sort(key=lambda l: (round(l[1] / 3), l[0]))
        right = [l for l in lines if l[0] > W / 2 - 5]
        aligned = sum(1 for l in right if l[0] < W / 2 + 26)  # 右栏行首对齐在中线附近（末页右栏可能很短）
        two = (
            len(right) >= 3
            and (len(right) > 0.25 * len(lines) or aligned >= 0.6 * len(right))
            and sum(1 for l in lines if l[0] < W / 2 - 30 and l[2] > W / 2 + 30) < 0.15 * len(lines)
        )
        two = two or any(HEAD.match(l[4].strip()) and l[0] > W / 2 - 12 for l in lines)  # 标题在右侧栏
        lab = [l[0] for l in lines if re.match(r"\[\d{1,3}\]\s*\S", l[4].strip())]  # 末页下半是附录表格时，看编号是否分列两栏
        two = two or sum(x < W / 2 - 60 for x in lab) >= 2 and sum(W / 2 - 12 < x < W / 2 + 26 for x in lab) >= 2
        split = W / 2 - 12
        xs = [round(l[0] / 3) for l in right]
        if xs and not two:  # 双栏但中线不在页面正中（eLife 左侧留白）
            m = max(set(xs), key=xs.count)
            c2 = m * 3 - 8
            if sum(abs(x - m) <= 1 for x in xs) >= 0.2 * len(lines) and sum(
                1 for l in lines if l[0] < c2 - 20 and l[2] > c2 + 20
            ) < 0.15 * len(lines):
                two, split = True, c2
        for l in lines:
            l.append(1 if two and l[0] > split else 0)
        # 先按竖直中心聚成行，行内再按 x 排序（斜体/正体片段的 y0 会有细微差别）
        lines.sort(key=lambda l: (l[7], (l[1] + l[3]) / 2))
        rows, last = [], None
        for l in lines:
            c = (l[1] + l[3]) / 2
            if last is not None and rows[-1][0][7] == l[7] and abs(c - last) < 3.5:
                rows[-1].append(l)
            else:
                rows.append([l])
                last = c
        lines = [l for r in rows for l in sorted(r, key=lambda l: l[0])]
        merged = []
        for l in lines:
            m = merged[-1] if merged else None
            if m and m[7] == l[7] and abs((m[1] + m[3]) / 2 - (l[1] + l[3]) / 2) < 3.6 and l[0] >= m[0]:
                gap = l[0] - m[2]
                m_outer_num = bool(re.fullmatch(r"\d{1,4}", m[4].strip())) and m[2] < W * 0.14
                l_outer_num = bool(re.fullmatch(r"\d{1,4}", l[4].strip())) and l[0] > W * 0.85
                if gap > 28 and (m_outer_num or l_outer_num):
                    merged.append(l)
                else:
                    m[4] += " " + l[4]
                    m[2] = max(m[2], l[2])
                    m[6] = m[6] and l[6]
            else:
                merged.append(l)
        H = page.rect.height
        hd = next((l for l in merged if HEAD.match(l[4].strip())), None) if not active else None
        if hd and hd[7] == 0:
            # 参考文献标题在左栏下半、右栏上半仍是致谢等章节：右栏标题以上的部分不属于参考文献
            above = [l for l in merged if l[7] == 1 and l[3] < hd[1] + 2]
            if sum(bool(re.match(r"\[\d{1,3}\]\s", l[4].strip())) for l in above) < 2 and any(
                SECT.match(l[4].strip()) or l[5] > hd[5] - 0.6 and len(l[4]) < 60 for l in above
            ):
                merged = [l for l in merged if l not in above]
        for x0, y0, x1, y1, t, sz, bold, col in merged:
            ts = t.strip()
            if not active:
                if HEAD.match(ts):
                    active = True
                continue
            if y0 > H - 45 and re.fullmatch(r"[\d\s/ofpage]+", ts, re.I) or y1 < 45 and len(ts) < 120 and size0 and abs(sz - size0) > 0.3:
                continue
            if re.fullmatch(r"\d{1,4}", ts) or re.match(
                r"(?i)^(published as a conference paper|under review as|preprint\b|preprint\. under|proceedings of the .{5,80}$|\d+(st|nd|rd|th) conference on)",
                ts,
            ):
                continue
            if y1 < 90 and heads.get(norm(ts), 0) >= 2 or any(d in ts.lower() for d in own):
                continue
            if y1 > H - 70 and len(nod(ts)) >= 4 and foot.get(nod(ts), 0) >= 3 and len(ts) < 160:
                continue
            if len(out) > 3 and re.match(
                r"(?i)^(conflicts? of interest|competing interests?|publisher.s note|disclaimer|copyright)\b\s*(:|©|\(c\)|statement|$)", ts
            ):
                return out
            if re.match(r"(?i)^PLOS [\w ]{3,40}\|", ts) or y0 > H - 60 and re.search(r"\b\d{1,3}\s*(/|of)\s*\d{1,3}$", ts):
                continue
            size0 = size0 or sz
            if STOP.match(ts) and (bold or sz > size0 + 0.8) and len(out) > 5:
                return out
            if (bold and sz > size0 + 0.8) and len(out) > 5 and len(ts) < 90:
                return out
            out.append((pno, col, x0, y0, x1, ts))
    return out


def _join_ref_parts(parts: list[str]) -> str:
    s = ""
    for p in parts:
        end = s[-400:]  # 只看末尾：长条目每接一行都从头扫一遍会慢到卡住
        if re.search(r"(https?://\S*|\b10\.\d{4,5}/\S*)-$", end) and re.match(r"^[\w.\-/]+", p):  # 编号里的连字符是真的，不是断词
            s += p
        elif s.endswith("-") and p[:1].islower():
            s = (
                s[:-1] + p
                if not re.search(r"\b(self|multi|pre|non|semi|co|cross|end|text|zero|few|long|large|fine|high|low)-$", end, re.I)
                else s + p
            )
        elif (
            re.search(r"(https?://\S*|10\.\d{4,5}/\S*)$", end)
            and not s.endswith(",")
            and re.match(r"^[\w\-./%?=&#]+[.,]?(\s|$)", p)
            and (re.search(r"[-/_=?&%]$", end) or re.match(r"^[a-z\-./%?=&#]*[\d\-./_%?=&#][\w\-./%?=&#]*[.,]?(\s|$)", p))
        ):
            s += p
        elif re.search(r"[a-z]-$", end) and p[:1].isupper():  # Warde-/Farley
            s += p
        else:
            s += (" " if s else "") + p
    return re.sub(r"\s+", " ", re.sub("\u00ad\\s*", "", s)).strip()


def _raw_ref_text_lines(paper, allow_scan: bool = False) -> list[tuple[int, str]]:
    """从纯文本流截取参考文献区的行，自动剥离独立行号并在附录/致谢处停止。"""
    if not paper.pages:
        return []
    start = paper.ref_page
    if start >= len(paper.pages):
        if not allow_scan:
            return []
        start = max(0, int(len(paper.pages) * 0.6))
    active = False
    out: list[tuple[int, str]] = []
    for pno in range(start, len(paper.pages)):
        for ln in paper.pages[pno].splitlines():
            ts = _LIG.sub(lambda m: unicodedata.normalize("NFKC", m.group(0)), _ZW.sub("", ln)).strip()
            if not ts:
                continue
            if not active:
                if HEAD.match(ts) or paper._REF_HEAD.match(ts):
                    active = True
                continue
            if re.fullmatch(r"\d{1,4}", ts):
                continue
            if len(ts) < 60 and STOP.match(ts) and len(out) > 5:
                return out
            out.append((pno, ts))
    return out


def estimate_ref_count(paper) -> int:
    """粗估论文中参考文献的预期条数，用于判断切分或兜底是否完整。"""
    if not paper.pages or paper.ref_page >= len(paper.pages):
        return 0
    top = 0
    for p in paper.pages[paper.ref_page :]:
        for k in map(int, re.findall(r"(?m)^\s*\[(\d{1,3})\]\s+\S", p)):
            top = k if top < k <= top + 3 else top
    lines = _raw_ref_text_lines(paper, allow_scan=False)
    yr_est = 0
    for _, ts in lines:
        cleaned = re.sub(r"\d{4}\.\d{4,5}", "", ts)
        if re.search(r"(?:^|[\s.,;(])(?:19[4-9]\d|20[0-4]\d)[a-z]?(?:[\s.,;):]|$)", cleaned):
            yr_est += 1
        elif ARXIV.search(ts) or DOI.search(ts):
            yr_est += 1
    return max(top, yr_est)


def _fallback_text_refs(paper) -> list[tuple[int, str]]:
    """版面切分失败时的纯文本兜底提取：按编号或作者/年份边界切分参考文献条目。"""
    raw_lines = _raw_ref_text_lines(paper, allow_scan=True)
    if not raw_lines:
        return []
    # 先尝试编号式
    for pat, need in ((r"^\[(\d{1,3})\]\s*", 2), (r"^(\d{1,3})\.\s+(?=[A-Z])", 2)):
        heads = [i for i, (_, t) in enumerate(raw_lines) if re.match(pat, t)]
        if len(heads) < need:
            continue
        good, exp = [], None
        for i in heads:
            k = int(re.match(pat, raw_lines[i][1]).group(1))
            if exp is None and k <= 3 or exp is not None and exp <= k <= exp + 2:
                good.append(i)
                exp = k + 1
        if len(good) >= need:
            out = []
            for a, b in zip(good, good[1:] + [min(len(raw_lines), good[-1] + 8)]):
                txt = _join_ref_parts([re.sub(pat, "", raw_lines[a][1])] + [x[1] for x in raw_lines[a + 1 : b]])
                if len(txt) > 25 and (YEAR.search(txt) or ARXIV.search(txt) or DOI.search(txt)):
                    out.append((raw_lines[a][0], txt))
            if out:
                return out
    # 再按“条目结束（含年份/编号且句末/括号收尾）+ 下一行像作者开头”切分
    author_start = re.compile(
        r"^(?:(?:van|von|de|der|di|del|el|al|le|la|ten|ter)[ -])*[A-Z][^\W\d_'\-]*[\w'’\-]*(?:,\s|\s+(?:[A-Z]\.|[A-Z][a-z]))"
    )
    out, cur, curp = [], [], 0
    for p, t in raw_lines:
        if cur:
            ended = cur[-1].endswith((".", ")", "?", "!")) or bool(re.search(r"(?i)(?:arxiv:\S+|10\.\d{4,9}/\S+)[.,]?$", cur[-1]))
            if ended and author_start.match(t):  # 先看这两个便宜的条件，满足了才拼接
                joined = _join_ref_parts(cur)
                has_id = bool(YEAR.search(re.sub(r"\d{4}\.\d{4,5}", "", joined)) or ARXIV.search(joined) or DOI.search(joined))
                if has_id and len(joined) > 40:
                    out.append((curp, joined))
                    cur = []
        if not cur:
            curp = p
        cur.append(t)
    if cur:
        out.append((curp, _join_ref_parts(cur)))
    return [(p, t) for p, t in out if len(t) > 25 and (YEAR.search(t) or ARXIV.search(t) or DOI.search(t))]


def split_pdf_refs(paper) -> list[tuple[int, str]]:
    res = _split_pdf_refs_layout(paper)
    est = estimate_ref_count(paper)
    has_glued = any(len(t) > 900 or len(re.findall(r"(?:^|\s)\[\d{1,3}\]\s+[A-Z]", t)) >= 2 for _, t in res)
    if not res or (len(res) < 3 and est >= 6) or (est >= 6 and (has_glued or len(res) + 1 < est)):
        fb = _fallback_text_refs(paper)
        if len(fb) > len(res):
            return fb
    return res


def _split_pdf_refs_layout(paper) -> list[tuple[int, str]]:
    L = _ref_lines(paper)
    if not L:
        return []

    join = _join_ref_parts

    # 编号式
    for pat, need in (
        (r"^\[(\d{1,3})\]\s*", 1),
        (r"^\[([A-Za-z¨´`ˆ˜¸ˇ˘][\w+\-¨´`ˆ˜¸ˇ˘]{1,14}\d{2}[a-z]?)\]\s*", 2),
        (r"^(\d{1,3})\.\s+(?=\S)", 2),
        (r"^(\d{1,3})\s+(?=[A-Z])", 5),
    ):
        heads = [i for i, l in enumerate(L) if re.match(pat, l[5])]
        if len(heads) < need:
            continue
        if pat.startswith(r"^(\d") or pat.startswith(r"^\[(\d"):
            # 序号须大致递增
            good, exp = [], None
            for i in heads:
                k = int(re.match(pat, L[i][5]).group(1))
                if exp is None and k <= 3 or exp is not None and exp <= k <= exp + 2:
                    good.append(i)
                    exp = k + 1
            heads = good
        if len(heads) >= need and len(heads) >= 0.08 * len(L):
            out = []
            for a, b in zip(heads, heads[1:] + [min(len(L), heads[-1] + 6)]):
                txt = join([re.sub(pat, "", L[a][5])] + [x[5] for x in L[a + 1 : b]])
                out.append((L[a][0], txt))
            return out
    # 悬挂缩进式：同页同栏内的最左 x 为条目首行
    out, cur, curp = [], [], 0
    # 首行缩进（Frontiers 等）与悬挂缩进相反：看哪一组行更像以作者开头
    begin = re.compile(
        r"^(?:(?:van|von|de|der|di|del|el|al|le|la|ten|ter)[ -])*[A-Z][\w'’\-]+(?: [A-Z][\w'’\-]+)?,? (?:[A-Z]\.|[A-Z]{1,3}\b[,.])"
    )
    left: dict[tuple, float] = {}
    for k in {x[:2] for x in L}:
        xs = sorted((x[2], x[5]) for x in L if x[:2] == k)
        left[k] = next(
            (x for x, t in xs if begin.match(t) or sum(abs(x - y) < 1.5 for y, _ in xs) >= max(2, 0.04 * len(xs))), xs[0][0]
        )  # 个别越界行（残留页脚）不算左边界
    ind = [x0 - left[(p, c)] for p, c, x0, *_ in L]
    hanging = sum(1 for v in ind if 5 < v < 40) > 0.25 * len(L)
    sets = [[bool(begin.match(x[5])) for x, v in zip(L, ind) if (v < 3) == left_] for left_ in (True, False)]
    rate = [sum(v) / len(v) if v else 0.0 for v in sets]
    first_indent = bool(sets[1]) and len(sets[1]) >= 0.12 * len(L) and rate[1] > 0.5 and rate[1] > 2 * rate[0]
    for i, (p, c, x0, y, x1, t) in enumerate(L):
        if first_indent:
            new = 3 <= ind[i] < 40
        elif hanging:
            new = ind[i] < 3
        else:
            prev = L[i - 1] if i else None
            gap = prev and (prev[0], prev[1]) == (p, c) and y - prev[3] > 1.35 * _lead(L)
            new = (
                not prev
                or bool(gap)
                or bool(
                    prev[5].endswith((".", ")"))
                    and re.match(r"^(?:van |von |de |der |di |del |el |al-)?[A-Z][\w\-’' ]+,|^[A-Z][a-z]+ [A-Z]", t)
                    and prev[4] < x1 - 25
                )
            )
        if new and cur:
            out.append((curp, join(cur)))
            cur = []
        if not cur:
            curp = p
        cur.append(t)
    if cur:
        out.append((curp, join(cur)))
    body = re.compile(r"\([A-Z][\w\-]+(?: and [A-Z][\w\-]+| et al\.?),? (?:19|20)\d\d[a-z]?\)")  # 正文混入：含括号式引用
    out = [
        (p, t)
        for p, t in out
        if not body.search(t)
        and not re.match(r"^(?!van\b|von\b|de[rn]?\b|d['’]|di\b|del\b|el\b|al\b|le\b|la\b|ten\b|ter\b|pandas)[a-z]{3,}\s", t)
    ]
    # 无年份的期刊条目仍可用卷(期)与文章号或页码范围识别。
    locator = re.compile(r"\b\d{1,4}\(\d{1,3}\)\s*:\s*(?:e\d{4,}|\d+[-–]\d+)\.?$", re.I)
    return [(p, t) for p, t in out if ARXIV.search(t) or len(t) > 25 and (YEAR.search(t) or DOI.search(t) or locator.search(t))]


def coverage(paper) -> tuple[int, int]:
    """(单独切出的条目数, 估计粘连在一起没切开的条目数)。粘连段落里年份密集才算文献，附录正文不算。"""
    n = glued = 0
    for _, t in split_pdf_refs(paper):
        y = len(re.findall(r"\((?:19|20)\d\d[a-z]?\)|[.,;] (?:19|20)\d\d[a-z]?[.;:]|, (?:19|20)\d\d[a-z]?\.", t))
        if len(t) > 900 and y >= 3 and len(t) / y < 450:
            glued += y
        else:
            n += 1
    top = 0  # 行首的 [1] [2] … 连续编号到了多少，就应该切出多少条
    for p in paper.pages[paper.ref_page :]:
        for k in map(int, re.findall(r"(?m)^\s*\[(\d{1,3})\]\s+\S", p)):
            top = k if top < k <= top + 3 else top
    return n, max(glued, top - n)


def _lead(L) -> float:
    d = sorted(b[3] - a[3] for a, b in zip(L, L[1:]) if a[:2] == b[:2] and 5 < b[3] - a[3] < 30)
    return d[len(d) // 4] if d else 11.0


# ------------------------------------------------------------- 字段解析
_INIT = r"(?:[A-Z]\.[\s\-]?)+"


def join_accents(t: str) -> str:
    """PDF 里与字母分离的音标：H´enaff / G¨uler / Sa´nchez-Buso´ L。"""
    # 音标在词尾时保留词间空格（Erdinc¸ Ya˘gmurlu / Buso´ L / Erdinc¸ and），在词内时把字母接回去（Bal´ azs）
    t = re.sub(r"(?<=[a-zA-Z])[¨´`ˆ˜¸ˇ˚˘]\s+(?=[A-Z]|(?:and|et|de|van|von)\b)", " ", t)
    return re.sub(r"([a-zA-Z]?)\s?[¨´`ˆ˜¸ˇ˚˘]\s?(?=[a-zA-Z])", r"\1", t)


def _surnames(text: str) -> list[str]:
    """从作者串取姓氏。兼容 "Smith, J." / "J. Smith" / "John A. Smith" / "Smith J"。"""
    t = join_accents(re.sub(r"\(.*?\)", " ", text))
    t = re.sub(r"(?<=[.,;\s])(and|&)(?=[A-Z][a-z])", r"\1 ", t)  # 排版丢了空格："Ö.andSharma, K."
    t = re.sub(r"(?<=\.)and\s", " and ", t)
    t = re.sub(r"(?i)(?<=[a-z])et al\b\.?|\bet\.?\s+al\b\.?|\band (\d+ )?others\b|\betc\b\.?|[“”\"]", "", t)
    ch = [c.strip(" ,.") for c in re.split(r"\s+and\s+|;", t) if c.strip(" ,.")]
    if len(ch) >= 2 and all(c.count(",") == 1 for c in ch) and any(re.search(r",\s*[A-Z][a-z]{2,}", c) for c in ch):
        return [n for n in (norm(c.split(",")[0]) for c in ch) if len(n) > 1][:60]  # Polyak, Boris T and Juditsky, Anatoli B
    t = re.sub(r"\s*(?:&|\band\b|;)\s*", ", ", t)
    parts = [p.strip(" .,*†‡:") for p in t.split(",")]
    parts = [p for p in parts if p]
    # 生物医学/APA 常见："Li M-J" / "Lock J.V." / "Choo B. C." / "Dayang Radiah A. B."
    van = [
        re.fullmatch(
            r"(?![A-Z]\.)((?:[^\W\d_][^\W\d_'’\-]*[\s'’\-]+){0,4}?[^\W\d_][\w'’\-]*[^\W\d_A-Z][\w'’\-]*)\s+(?:[A-Z][a-z]?\.[\s\-]*|[A-Z][\s\-]*){1,4}(?:\s(?:Jr|Sr|II|III))?",
            p,
        )
        for p in parts
    ]
    if parts and sum(map(bool, van)) >= 0.5 * len(parts):
        return [
            n
            for n in (
                norm(m.group(1)) if m else norm(p).split()[-1] if norm(p) and not re.fullmatch(r"[A-Z.\s\-]{1,6}", p) else ""
                for p, m in zip(parts, van)
            )
            if len(n) > 1 and not n.isdigit()
        ][:60]
    # "Smith, J., Lee, K." 形式：一半左右片段是纯缩写
    init = [
        bool(
            re.fullmatch(
                r"(?:[A-Za-z]\.[\s\-]*){0,5}[A-Za-z]\.?|(?:[A-Z][a-z]?\.[\s\-]*){1,5}|[A-Z]{1,3}|[A-Z](?:[\s\-][A-Z]){1,3}|(?:[A-Z]\.?[\s\-]*){1,4}",
                p,
            )
        )
        for p in parts
    ]
    out = []
    if parts and sum(init) >= 0.35 * len(parts):
        out = [p for p, i in zip(parts, init) if not i]
        out = [re.sub(rf"^{_INIT}\s*", "", p) for p in out]
    else:
        # "Lastname, Firstname and Lastname, Firstname"（bibtex）由调用者处理；这里是 "First Last"
        for p in parts:
            w = p.split()
            if not w:
                continue
            if len(w) >= 2 and re.fullmatch(r"[A-Z]{1,3}", w[-1]):  # Smith JA
                out.append(" ".join(w[:-1]))
            else:
                out.append(w[-1] if w[-1].lower() not in {"jr", "sr", "ii", "iii"} else (w[-2] if len(w) > 1 else w[-1]))
    res = []
    for s in out:
        n = re.sub(r"\s(jr|sr|ii|iii|iv)$", "", norm(s))
        if n and len(n) > 1 and not n.isdigit():
            res.append(n)
    return res[:60]


def parse_ref(idx: int, raw: str, page: int = -1) -> Ref:
    raw = html.unescape(raw)  # 有的出版方 PDF 里直接印着 &#947; 之类
    raw = re.sub(r"\b([A-Za-z]\d)\. (\d)(?=[:\s])", r"\1.\2", raw)  # "Kimi k1. 5:" 是版本号，不是句末
    r = Ref(idx, raw, page=page)
    m = ARXIV.search(raw)
    if m:
        r.arxiv = re.sub(r"\s", "", m.group(1))
    m = DOI.search(raw.replace("doi. org", "doi.org").replace("/ ", "/"))
    if m and "::AID" not in raw:  # Wiley 旧式 SICI DOI 含尖括号，排版后无法可靠还原
        r.doi = re.sub(r"[.,;)\]]+$", "", m.group(1)).lower()
        if "arxiv" in r.doi:
            k = re.search(r"arxiv\.(\d{4}\.\d{4,5})", r.doi)
            r.arxiv, r.doi = (k.group(1) if k else r.arxiv), ""
    m = re.search(r"https?:\s?//\s?\S+", raw)
    if m:
        r.url = m.group(0).replace(" ", "").rstrip(".,)")
    ys = [int(y) for y in YEAR.findall(re.sub(r"\d{4}\.\d{4,5}", "", raw)) if int(y) <= 2035]
    r.year = ys[-1] if ys else None
    r.etal = bool(re.search(r"(?i)\bet\.?\s*al\b|and others|, \.\.\.|…", raw))
    a, t = _split_author_title(raw)
    r.author_text, r.title = a, t
    r.authors = _surnames(a)
    k = raw.find(t) if len(t) >= 8 else -1
    if k >= 0 and len(raw) < 900:  # 粘连的条目后面是别的文献，不能当成这条的出处
        r.venue = re.sub(r"^[\s.,:;”\"’')\]]+", "", raw[k + len(t) :])[:300]
    low = raw.lower()
    if r.url and not (r.doi or r.arxiv) and re.search(r"(?i)\baccessed\b|\bretrieved\b|last visited|访问", raw):
        r.kind = "software" if ("github" in low or "huggingface" in low or "hugging face" in low) else "web"
    elif not (r.doi or r.arxiv) and _LAW.search(raw):
        r.kind = "web"
    elif (
        r.url
        and not (r.doi or r.arxiv)
        and not re.search(r"(?i)proceedings|conference|journal|transactions|advances in|openreview|aclanthology|arxiv|proc\.", raw)
    ):
        r.kind = "software" if ("github" in low or "huggingface" in low or "hugging face" in low) else "web"
    elif re.search(r"(?i)\bzenodo\b|github\.com|\bversion:? v?\d+\.", raw):
        r.kind = "software"
    elif (
        re.search(r"(?i)hugging\s*face|huggingface\.co|hf\.co/", raw)
        and not (r.doi or r.arxiv)
        and not re.search(r"(?i)proceedings|conference|journal|transactions|advances in|openreview|arxiv|proc\.", raw)
    ):
        r.kind = "software"
    elif not (r.doi or r.arxiv) and _CARD.search(raw):
        r.kind = "web"
    elif re.search(r";\s*[A-Z][^;:]{2,60}:\s*[A-Z][^;:]{2,60},\s*(19|20)\d\d", raw):
        r.kind = "book"
    elif re.search(
        r"(?i)\b(press|springer|wiley|publisher|publishing|o.reilly|cengage|mcgraw|elsevier science|edition|edn\.?|\d(?:st|nd|rd|th) ed\.?|assessment resources|ph\.?d\.? thesis|thesis|dissertation|technical report|tech\. rep|white paper|blog|manual)\b",
        raw,
    ):
        r.kind = "book"
    elif not (r.doi or r.arxiv) and not re.search(
        r"(?i)proceedings|proc\.|conference|conf\.|journal|\bj\.|transactions|trans\.|advances in|openreview|arxiv|corr|workshop|symposium|letters|\breview\b|\bnature\b|\bscience\b|"
        r"\b(icml|iclr|neurips|nips|cvpr|iccv|eccv|acl|emnlp|naacl|aaai|ijcai|kdd|www|sigir|icra|iros|rss|corl|colm|tmlr|jmlr|tacl|siggraph|interspeech|icassp|miccai|plos|ieee|acm)\b|"
        r"\d+\s*\(\d+\)|\b\d+:\s?e?\d+|:\s*\d+\s*[–-]\s*\d+|vol\.|pp\.",
        raw,
    ):
        r.kind = "misc"  # 没有任何出版信息：数据集 / 软件 / 博客
    return r


# 法规和标准：学术库不收录，查不到不说明问题
_CARD = re.compile(r"(?i)\b(?:model|system|dataset) card\b")  # 发布在官网或 Hugging Face，文献库一般不收
_LAW = re.compile(
    r"\b(European Parliament|Council of the European Union|Regulation \(E[UC]\)|Directive \d+/\d+|Public Law \d|Executive Order \d|ISO(?:/IEC)? \d{3,5}|IEEE Std)\b"
)
_VENUE = re.compile(
    r"(?i)^(in[: ]|proceedings|proc\b|advances in|arxiv|corr\b|https?:|journal|ieee|acm|siam|springer|(mit|cambridge|oxford|academic) press|[A-Z][\w ]{2,40} university press|athena|nature\b|science\b|"
    r"(the )?(\w+ ){0,3}(international )?(conference|symposium|workshop|journal|transactions|letters|review)\b|machine learning, ?\d|physical review|neural computation|"
    r"technical report|tech\.? rep|ph\.?d|master|cour?sera|citeseer|(19|20)\d\d\b|\d+[\s,(:])"
)
_ABBR = re.compile(
    r"(?:[A-Z][\w\-]* ){0,3}(?i:project|technical|course|research) (?i:report)\b|(?:[Tt]he )?[A-Z][\w&\-]*\.?\s+(?:(?:[A-Z][\w&\-]*\.?|&|of|the|and|on|in|for|de)\s+){0,7}\d+\s*\("
)  # "Pattern Recognit. 12 (2012)"
_PART = {
    "and",
    "van",
    "von",
    "der",
    "den",
    "de",
    "la",
    "di",
    "del",
    "da",
    "dos",
    "el",
    "al",
    "bin",
    "ten",
    "ter",
    "le",
    "jr",
    "sr",
    "et",
    "others",
}


def _namelike(t: str) -> bool:
    """剩余部分是否还是作者名（如 "Kingma and Max Welling"、"Lee, Kate Smith"）。"""
    head = t.split(":")[0]
    w = re.findall(r"[^\s,;&]+", head)
    if not w:
        return True
    if any(x[:1].islower() and x.lower().strip(".") not in _PART for x in w):
        return False
    if any(len(c.split()) > 4 for c in re.split(r",\s|\band\b|&", head)):  # 首字母大写的题名
        return False
    return (" and " in f" {head} " or "," in head) and ":" not in t


# 网址、DOI、访问日期这些套话，连同前面的引导词
_LINK = re.compile(
    r"(?:\b(?i:url|doi|available (?:at|from|online(?: at)?)|retrieved from):?\s*)?https?:\s?//\s?\S+|\b(?i:doi):?\s*10\.\s?\d{4,9}/\s?\S+"
)
_TAIL = re.compile(
    r"(?i)[\s(\[,;]*(?:\b(?:last )?(?:accessed|retrieved|visited)\b[^.]{0,40}|\barxiv:\S+(?:\s*\[[^\]]*\])?|\bpublisher:.*)\.?(?:\s*\d{1,3})?\s*$"
)
_NOT_TITLE = re.compile(r"(?i)(?:url|doi|available (?:at|from|online)|(?:last )?(?:accessed|retrieved))\b(?!\s+(?:[a-z]+\s+){3})")


def _split_author_title(raw: str) -> tuple[str, str]:
    a, t = _split(raw)
    if not _NOT_TITLE.match(t):
        return a, t
    a, t = _split(_TAIL.sub("", _TAIL.sub("", _LINK.sub("", raw).strip())))  # 切出来的是套话：去掉它们再切一次
    return ("", "") if _NOT_TITLE.match(t) else (a, t)


def _split(raw: str) -> tuple[str, str]:
    s = re.sub(r"https?:\s?//\s?\S+", "", raw).strip()
    if "“" not in s:  # 有的排版把左引号也印成 ”
        s = re.sub(r"(?<=[\s,.:])”(?=[\w‘'’])", "“", s, count=1)
    m = re.search(r"[“\"«„](.{8,300}?)[,.]?[”\"»]", s) or re.search(r"(?<=[.,:)] )[‘’'](.{20,300}?)[,.]?[’'](?=[,.]\s)", s)
    if m and (m.start() == 0 or s[: m.start()].rstrip()[-1:] in ".,:;)" or re.search(r"\bal\.?\s*$", s[: m.start()])):
        return s[: m.start()], m.group(1).strip()
    # Authors (2020). Title. / Authors, 2020. Title.
    m = re.match(
        r"^(.{3,900}?)[\s,.]*\(?\b((?:19|20)\d\d)[a-z]?(?!\.\d)(?:\)\s*[.:,]?|\s*[.:,])(?!\s*\d+\s*[(:,;])\s*(.{8,}?)(?:[.?!]\s|$)", s
    )
    if (
        m
        and len(re.findall(r"[a-z]{3,} [a-z]{3,} [a-z]{3,}", m.group(1))) == 0
        and not re.search(
            r"(?i)[.?!] In[: ]|proceedings|conference|journal|arxiv|transactions|advances in|press|[a-z]{3,}\. [A-Z][a-z]+ [a-z]{3,}|\bet al\.?,?\s+\S+\s+\S+\s+\S",
            m.group(1),
        )
    ):
        return m.group(1), _clean_title(m.group(3) + ("?" if s[m.end(3) : m.end(3) + 1] == "?" else ""))
    # LNCS: "Smith, J., Lee, K.: Title. In:"
    q = s.find(": ")
    if (
        4 < q < 700
        and all(re.fullmatch(r"[^\W\d_][\w'’\- ]* [A-Z]{1,3}|et al\.?|[A-Z]{1,3}|[A-Z][\w'’\-]+", x.strip()) for x in s[:q].split(","))
        and re.search(r"\s[A-Z]{1,3}$|et al\.?$", s[:q])
    ):
        return s[:q], _clean_title(re.split(r"[.?!]\s", s[q + 2 :])[0])  # "Smith JA, Lee K: Title. J Abbrev."
    if 4 < q < 700 and re.search(r"([A-Z]\.|et al\.?)\s*$", s[:q]):
        return s[:q], _clean_title(re.split(r"[.?!]\s", s[q + 2 :])[0])
    # 按句点切段：∘ = 姓名缩写后的点，• = 其他缩写的点
    un = lambda x: x.replace("∘", ".").replace("•", ".")
    t = re.sub(r"\b(et al|Jr|Sr|St|vs|No|Vol|pp|Proc|Conf|Int|Trans|Mr|Dr|al)\.", r"\1•", s)
    t = re.sub(r"\b([A-Z][a-z]?|[a-z])\.(?=[\s\-,]|[A-Z]\.|[a-z]\.)", r"\1∘", t)
    seg = [x.strip() for x in re.split(r"(?<=\.)\s+|(?<=[?!])\s+(?![a-z])", t) if x.strip()]  # "Make up your mind! adversarial ..." 不断开
    if len(seg) >= 2 or "∘" in t:
        # "et al. Title" 粘连
        m = re.match(r"^(.*?\bet al•)\s+(\S.{10,})$", seg[0])
        if m:
            return un(m.group(1)), _clean_title(un(m.group(2)))
        # "Smith, J., Lee, K. Title ..."：最后一个姓名缩写之后的部分
        k = seg[0].rfind("∘")
        if k > 0:
            tail = re.sub(r"^[,&;\s]*(and\s+)?(et al•?[,;.\s]*)?", "", seg[0][k + 1 :])
            # "J. Smith, K. Lee, Title"：名在前时，最后一个缩写后面先是姓，再是题名
            m = re.match(r"^((?:(?:van|von|de|der|den|di|la|le|el|al) )*[A-Z][\w'’\-]+(?:,? et al•?)?),\s+(?=\S)", tail)
            if m and re.match(r"[A-Z]\w?∘", seg[0]) and len(tail[m.end() :].split()) >= 3 and not _namelike(tail[m.end() :]):
                t = un(tail[m.end() :])
                cut = next(
                    (
                        c.start()
                        for c in re.finditer(r",\s+", t)
                        if len(t[: c.start()].split()) >= 3 and (_VENUE.match(t[c.end() :]) or _ABBR.match(t[c.end() :]))
                    ),
                    len(t),
                )
                return un(seg[0][: k + 1] + " " + m.group(1)), _clean_title(t[:cut])
            nxt = seg[1] if len(seg) > 1 else ""
            venue = not nxt or bool(_VENUE.match(nxt))
            if len(tail) >= 4 and not _namelike(tail) and (len(tail) >= 16 and len(tail.split()) >= 4 or venue):
                return un(seg[0][: k + 1]), _clean_title(un(tail))
        if len(seg) >= 2:
            ti = 1
            if len(seg) > 2 and (re.fullmatch(r"\(?(19|20)\d\d[a-z]?\)?\.?", seg[1]) or len(seg[1]) < 6):
                ti = 2
            return un(seg[0]), _clean_title(un(seg[ti]))
    # "J. Smith, K. Lee, Title, Venue, year"（Elsevier）
    parts = s.split(", ")
    for i, p in enumerate(parts):
        if len(p.split()) >= 4 and not re.match(_INIT, p):
            return ", ".join(parts[:i]), _clean_title(p)
    return "", _clean_title(s[:200])


def _clean_title(t: str) -> str:
    t = re.sub(r"^\(?(?:19|20)\d\d[a-z]\)?[.,:]?\s+", "", t)  # 作者-年份消歧后缀 "2024b."
    t = re.sub(r"[’'”\"]?,\s+in:?\s+[‘'“\"][A-Z0-9].*$", "", t)  # 哈佛格式："Title, in ‘Proceedings of …’"
    t = re.sub(r"[\s.,]+$", "", t)
    t = re.sub(r";\s*[A-Z][^;:]{2,60}(:\s*[^;]{2,60})?$", "", t)  # MDPI 书籍："Title; Publisher: City, Country"
    t = re.sub(r"(?i),?\s*(volume|vol\.?)\s*\d+$", "", t)
    t = re.sub(r"(?i)[,.]?\s*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*)?\(?(?:19|20)\d\d\)?\s*$", "", t)
    t = re.sub(r"(?i)\s*(arxiv preprint.*|arxiv:.*|corr,? abs.*|\bIn: .*|\bIn Proc.*|\[(J|C|M|EB/OL|D|R|A)\].*)$", "", t)
    t = t.strip(' .,:;"“”')
    return "" if re.match(r"(?i)(pages?|pp\.?)\s*\d+", t) else t  # 断行后只剩页码和地点，不是题名


# ------------------------------------------------------------- bib
def parse_bib(text: str) -> list[dict]:
    out = []
    i = 0
    while True:
        m = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,").search(text, i)
        if not m:
            break
        depth, j = 1, m.end()
        while j < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            j += 1
        body = text[m.end() : j - 1]
        i = j
        if m.group(1).lower() in {"string", "comment", "preamble"}:
            continue
        f = {"_type": m.group(1).lower(), "_key": m.group(2)}
        k = 0
        while True:
            fm = re.compile(r"(\w[\w\-]*)\s*=\s*").search(body, k)
            if not fm:
                break
            p = fm.end()
            if p < len(body) and body[p] == "{":
                d, q = 1, p + 1
                while q < len(body) and d:
                    d += {"{": 1, "}": -1}.get(body[q], 0)
                    q += 1
                v = body[p + 1 : q - 1]
            elif p < len(body) and body[p] == '"':
                q = body.find('"', p + 1)
                q = len(body) if q < 0 else q + 1
                v = body[p + 1 : q - 1]
            else:
                q = body.find(",", p)
                q = len(body) if q < 0 else q
                v = body[p:q]
            f[fm.group(1).lower()] = _detex(v)
            k = q
        out.append(f)
    return out


_ACC = {
    '"': "\u0308",
    "'": "\u0301",
    "`": "\u0300",
    "^": "\u0302",
    "~": "\u0303",
    "=": "\u0304",
    ".": "\u0307",
    "c": "\u0327",
    "v": "\u030c",
    "u": "\u0306",
    "H": "\u030b",
    "r": "\u030a",
    "k": "\u0328",
}


def _detex(v: str) -> str:
    v = re.sub(
        r"\\([\"'`^~=.]|[cvuHrk](?=[\s{]))\s*\{?\\?([A-Za-z])\}?", lambda m: unicodedata.normalize("NFC", m.group(2) + _ACC[m.group(1)]), v
    )
    v = v.replace("\\o", "ø").replace("\\l", "ł").replace("\\ss", "ß").replace("\\&", "&")
    v = re.sub(r"\\[a-zA-Z]+\s*", "", v)
    return re.sub(r"\s+", " ", v.replace("{", "").replace("}", "").replace("\\", "")).strip()


def refs_from_bib(bibs: dict, cited: set[str] | None) -> list[Ref]:
    out, seen = [], set()
    for path, txt in bibs.items():
        if path.suffix != ".bib":
            continue
        for f in parse_bib(txt):
            k = f["_key"]
            if k in seen or (cited and "*" not in cited and k not in cited):
                continue
            seen.add(k)
            au = f.get("author", "")
            names = [a.strip() for a in re.split(r"\s+and\s+", au) if a.strip()]
            sur = []
            for a in names:
                if a.lower() == "others":
                    continue
                sur.append(norm(a.split(",")[0] if "," in a else a.split()[-1]))
            venue = f.get("journal") or f.get("booktitle") or f.get("publisher") or f.get("howpublished") or ""
            raw = f"{' and '.join(names)}. {f.get('title', '')}. {venue}, {f.get('year', '')}. {f.get('eprint', '')} {f.get('doi', '')} {f.get('url', '')} {f.get('note', '')}"
            r = Ref(len(out) + 1, raw.strip(), f.get("title", ""), [s for s in sur if s], au, "others" in [n.lower() for n in names], key=k)
            ym = YEAR.search(f.get("year", "") or f.get("date", ""))
            r.year = int(ym.group(1)) if ym else None
            r.doi = re.sub(r"(?i)^https?://(dx\.)?doi\.org/", "", f.get("doi", "")).lower()
            am = ARXIV.search(raw) or re.search(r"\b(\d{4}\.\d{4,5})\b", f.get("eprint", ""))
            r.arxiv = am.group(1) if am else ""
            r.url = f.get("url", "")
            r.venue = f.get("booktitle") or f.get("journal") or f.get("journaltitle") or ""
            t = f["_type"]
            if t in {"misc", "online", "software", "manual"} and not (r.doi or r.arxiv):
                r.kind = "software" if "github" in raw.lower() else "web"
            elif t in {"book", "phdthesis", "mastersthesis", "techreport", "inbook", "report"}:
                r.kind = "book"
            out.append(r)
    return out


def _title_links(paper, refs: list[Ref]) -> None:
    """读取题名上的 arXiv 编号与 Hugging Face 链接，不访问其他任意外部 URL。可见编号优先。"""
    for p in {r.page for r in refs if r.page >= 0 and (not r.arxiv or not r.url)}:
        page = paper.doc[p]
        titles = [(r, norm(r.title)) for r in refs if r.page == p]
        matches = {}
        hf_matches: dict[int, set[str]] = {}
        words = None
        try:
            links = page.get_links()
        except (RuntimeError, ValueError):
            continue
        for link in links:
            uri = (link.get("uri") or "").strip()
            m_ax = re.fullmatch(r"https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?/?", uri, re.I)
            m_hf = None if m_ax else re.fullmatch(r"https?://(?:www\.)?(?:huggingface\.co|hf\.co)/([^\s?#]+)", uri, re.I)
            if not m_ax and not m_hf:
                continue
            if words is None:
                words = page.get_text("words")
            box = link["from"]
            anchor = norm(" ".join(w[4] for w in words if box.x0 <= (w[0] + w[2]) / 2 <= box.x1 and box.y0 <= (w[1] + w[3]) / 2 <= box.y1))
            if m_ax:
                if len(anchor) < 15 or len(anchor.split()) < 3:
                    continue
                hits = [r for r, title in titles if f" {anchor} " in f" {title} "]
                if len(hits) == 1:
                    matches.setdefault(hits[0].idx, set()).add(m_ax[1])
            elif m_hf and len(anchor) >= 4:
                hits = [r for r, title in titles if (f" {anchor} " in f" {title} " or f" {anchor} " in f" {norm(r.raw)} ")]
                if len(hits) == 1:
                    hf_matches.setdefault(hits[0].idx, set()).add(uri.rstrip("/"))
        for r, _ in titles:
            ids = matches.get(r.idx, set())
            if not r.arxiv and len(ids) == 1:
                r.arxiv = next(iter(ids))
            hfs = hf_matches.get(r.idx, set())
            if not r.url and len(hfs) == 1:
                r.url = next(iter(hfs))


def extract_refs(paper) -> tuple[list[Ref], str]:
    if paper.bib_files:
        cited = set()
        for t in paper.tex_files.values():
            t = re.sub(r"(?<!\\)%.*", "", t)
            for m in re.finditer(r"\\(?:no)?cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}", t):
                cited |= {k.strip() for k in m.group(1).split(",")}
        refs = refs_from_bib(paper.bib_files, cited or None)
        if refs:
            return refs + _pdf_only(paper, refs), "bib"
    refs = [parse_ref(i + 1, t, p) for i, (p, t) in enumerate(split_pdf_refs(paper))]
    _title_links(paper, refs)
    return refs, "pdf"


def _pdf_only(paper, refs: list[Ref]) -> list[Ref]:
    """投出去的是 PDF：PDF 里有、.bib 里对不上的条目也要核验，不能只信源码。"""
    sq = lambda s: re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", re.sub(r"\\[a-zA-Z]+|[{}$\\]", "", s)).lower())  # noqa: E731
    known = [(sq(r.title), [sq(x) for x in r.authors[:3]]) for r in refs if len(sq(r.title)) >= 8]
    out = []
    for p, t in split_pdf_refs(paper):
        raw = sq(t)
        if len(raw) < 30 or any(k in raw and all(s in raw for s in su) for k, su in known):
            continue
        r = parse_ref(len(refs) + len(out) + 1, t, p)
        if len(sq(r.title)) >= 12 and not any(k in raw for k, _ in known) and any(sq(r.title) in k for k, _ in known):
            continue  # 标题被截断
        r.pdf_only = True
        out.append(r)
    return out
