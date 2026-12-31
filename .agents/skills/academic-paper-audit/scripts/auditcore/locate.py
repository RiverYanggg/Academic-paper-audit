"""把一条发现对应到 PDF 页面上的矩形，供网页高亮。找不到就不画框，绝不猜一个位置。

返回 [{"page": 9, "rects": [[x0,y0,x1,y1], ...], "role": "a"|"b"|"fig", "conf": ..., "part": 0, ...}]，坐标为占页宽/页高的比例。
conf 说明这个框有多可靠：
  exact   引文与原文逐字一致（含数字、正负号、比较符号），且位置唯一或由行编号/页码确定
  approx  引文有出入、被公式图表隔开，或原文有多处相同文字而无法区分
  region  只能定位到整行、整条文献、章节标题或整张图表
同一处证据跨栏跨页时拆成多条，part 相同，后续条目带 cont。focus 是其中最关键的片段。
"""

from __future__ import annotations

import re
import unicodedata

import pymupdf
from rapidfuzz import fuzz

from .textmap import _DASH, TextMap, norm, raw

_n = norm
_TEX = {
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "varepsilon": "ε",
    "theta": "θ",
    "lambda": "λ",
    "mu": "μ",
    "pi": "π",
    "rho": "ρ",
    "sigma": "σ",
    "tau": "τ",
    "phi": "φ",
    "varphi": "φ",
    "omega": "ω",
    "eta": "η",
    "kappa": "κ",
    "chi": "χ",
    "psi": "ψ",
    "le": "≤",
    "leq": "≤",
    "ge": "≥",
    "geq": "≥",
    "ne": "≠",
    "neq": "≠",
    "approx": "≈",
    "pm": "±",
    "times": "×",
    "infty": "∞",
    "sum": "",
    "prod": "",
}
_ELLIPSIS = re.compile(r"\s*(?:\[\s*(?:…+|\.{3,})\s*\]|…+|\.{3,}|⋯+)\s*")
VERSION = 2  # 算法版本：旧任务的 locate.json 据此重算
MAX_GAP = 6000  # 被图表、脚注、页眉隔开时，中间最多允许的字符数


def _clean(q: str) -> str:
    """模型引文里的 LaTeX / Markdown 痕迹。"""
    q = re.sub(r"\\(?:text|math|operator)\w*\s*(?=\{)|\\(?:left|right|big|Big|quad|displaystyle)(?![A-Za-z])|\\[,;!]", "", q)
    q = re.sub(r"\\([A-Za-z]+)", lambda m: _TEX.get(m[1], m[1]), q)
    return re.sub(r"\*\*|(?<!\w)\$|\$(?!\w)|(?<=\W)`|`(?=\W)", "", q).strip()


def _signature(s: str) -> list[str]:
    """核对用：依次列出数字（含正负号）与比较符号。"""
    s = unicodedata.normalize("NFKC", s).translate(_DASH)
    s = re.sub(r"[\^_{}\\$]", " ", s)
    out = []
    for m in re.finditer(r"(?<![\w.)\]])[-±]\s?(?=\.?\d)|[<>≤≥≠±]|\d[\d,]*(?:\.\d+)?|\.\d+", s):
        t = m[0].strip().replace(",", "")
        if out and out[-1] == "-" and t[:1].isdigit():
            out[-1] = "-" + t
        else:
            out.append(t)
    return out


class Hit:
    __slots__ = ("spans", "conf", "score")

    def __init__(self, spans, conf, score=100.0):
        self.spans, self.conf, self.score = spans, conf, score


class Index:
    def __init__(self, paper):
        self.paper = paper
        self.map = TextMap(paper.doc)

    # ---------- 引文 → 字符区间 ----------
    def _exact(self, q: str) -> list[int]:
        T, out, k = self.map, [], self.map.buf.find(q)
        while k >= 0 and len(out) < 300:
            a, b = T.own[k], T.own[k + len(q) - 1]
            if not ((len(q) < 12 or q[0].isdigit()) and T.inside_word(a, -1) or (len(q) < 12 or q[-1].isdigit()) and T.inside_word(b, 1)):
                out.append(k)
            k = T.buf.find(q, k + 1)
        return out

    def _span(self, k: int, n: int) -> tuple[int, int]:
        """buf 区间 → 字符区间，两端补上紧贴的符号（负号、百分号、括号），中间的符号自然包含在内。"""
        T = self.map
        return T.own[k], T.own[k + n - 1] + 1

    def _grow(self, span: tuple[int, int], quote: str) -> tuple[int, int]:
        """引文首尾是符号时把它们也框进来，例如 “−0.5”“(n = 36)”“3.2%”。"""
        T, (a, b), r = self.map, span, raw(quote)
        lead = re.match(r"[^\w]*", r)[0]
        tail = re.search(r"[^\w]*$", r)[0]
        for ch in reversed(lead):
            j = a - 1
            while j >= 0 and T.chars[j][1] == T.chars[a][1] and T.chars[j][6].isspace():
                j -= 1
            if j < 0 or T.chars[j][1] != T.chars[a][1] or raw(T.chars[j][6]) != ch:
                break
            a = j
        for ch in tail:
            j = b
            while j < len(T.chars) and T.chars[j][1] == T.chars[b - 1][1] and T.chars[j][6].isspace():
                j += 1
            if j >= len(T.chars) or T.chars[j][1] != T.chars[b - 1][1] or raw(T.chars[j][6]) != ch:
                break
            b = j + 1
        return a, b

    def _verified(self, spans, quote: str) -> bool:
        T = self.map
        wide = [(max(T.line_at(a).a, a - 2), b) for a, b in spans[:1]] + spans[1:]  # 多看两个字符，才能发现原文前面还有负号
        want, got = _signature(quote), _signature(T.text(spans))
        if want != got:
            return False
        near = _signature(T.text(wide))
        return not (near and want and near[-len(want) :] != want and near[-len(want)] == "-" + want[0])

    def _segments(self, q: str, starts: tuple[int, int]) -> list[tuple[int, int]] | None:
        """句子被图表、公式、脚注或页眉隔开：按顺序找到几段，拼起来必须等于整句。"""
        buf = self.map.buf

        def go(q, lo, hi, left):
            if len(q) < 6:
                return None
            k = buf.find(q, lo, hi)
            if k >= 0:
                return [(k, len(q))]
            if not left or buf.find(q[:6], lo, hi) < 0:
                return None
            x, y = 6, len(q) - 6
            while x < y:
                m = (x + y + 1) // 2
                if buf.find(q[:m], lo, hi) >= 0:
                    x = m
                else:
                    y = m - 1
            for cut in range(min(x, len(q) - 6), max(5, x - 4), -1):
                h = buf.find(q[:cut], lo, hi)
                r = go(q[cut:], h + cut, min(len(buf), h + cut + MAX_GAP), left - 1)
                if r:
                    return [(h, cut)] + r
            return None

        segs = go(q, *starts, 4)
        if segs:  # 前段文字重复出现时（页眉）取离后段最近的一处
            for i in range(len(segs) - 2, -1, -1):
                k, n = segs[i]
                near = buf.rfind(q[sum(m for _, m in segs[:i]) :][:n], k, segs[i + 1][0])
                segs[i] = (max(k, near), n)
        return segs

    def _natural_break(self, segs) -> bool:
        """断开处必须一边是行尾、一边是行首，且确实换了栏或页；否则只是引文漏了字。"""
        T = self.map
        for (k, n), (k2, _) in zip(segs, segs[1:]):
            a, b = T.own[k + n - 1], T.own[k2]
            la, lb = T.line_at(a), T.line_at(b)
            if any(T.chars[i][6].isalnum() for i in range(a + 1, la.b) if i not in T.skip) or any(
                T.chars[i][6].isalnum() for i in range(lb.a, b) if i not in T.skip
            ):
                return False
            if la.page == lb.page and min(la.bbox[2], lb.bbox[2]) - max(la.bbox[0], lb.bbox[0]) > 0 and lb.bbox[1] > la.bbox[1]:
                return False
        return True

    def resolve(self, quote: str, page: int | None = None, line_ids=(), lo_page: int = 0) -> Hit | None:
        """引文 → 位置。page 为 0 起的页码提示，line_ids 为模型给出的行编号。"""
        quote = _clean(quote)
        parts = [p for p in _ELLIPSIS.split(quote) if len(norm(p)) >= 6]
        if len(parts) > 1 or parts and _ELLIPSIS.search(quote) and parts[0] != quote:
            return self._elided(parts, page, line_ids)
        T = self.map
        lines = [T.by_id[x] for x in line_ids if x in T.by_id]
        q = norm(quote)
        if len(q) < 6:
            return self._short(quote, page, lines)

        found = [k for k in self._exact(q) if T.page_of(k) >= lo_page]
        if found:

            def near(k):
                a, b = self._span(k, len(q))
                on_line = any(a < ln.b and b > ln.a for ln in lines)
                gap = min((abs(T.chars[a][1] - T.chars[ln.a][1]) for ln in lines), default=0)
                return (on_line, page is not None and T.page_of(k) == page, -gap)

            keys = sorted(((near(k), -k) for k in found), reverse=True)
            best = -keys[0][1]
            spans = [self._grow(self._span(best, len(q)), quote)]
            on_line, on_page, _ = keys[0][0]
            sure = (
                len(found) == 1 or on_line and sum(k[0][0] for k in keys) == 1 or not lines and on_page and sum(k[0][1] for k in keys) == 1
            )
            return Hit(spans, "exact" if sure and self._verified(spans, quote) else "approx")

        windows = []
        if lines:
            windows.append(
                (max(0, T.buf_range(lines[0].a, lines[0].b)[0] - 400), min(len(T.buf), T.buf_range(lines[-1].a, lines[-1].b)[1] + 400))
            )
        if page is not None and 0 <= page < len(T.page_rect):
            windows.append((T.page_buf(page - 1)[0] if page else 0, T.page_buf(page + 1)[1]))
        windows.append((T.page_buf(lo_page)[0], len(T.buf)))
        for w in windows:
            segs = self._segments(q, w)
            if segs:
                spans = [self._span(k, n) for k, n in segs]
                spans[0] = (self._grow(spans[0], quote)[0], spans[0][1])
                spans[-1] = (spans[-1][0], self._grow(spans[-1], quote)[1])
                ok = len(q) >= 24 and min(n for _, n in segs) >= 6 and self._natural_break(segs) and self._verified(spans, quote)
                if ok or self._dense(segs, len(q)):
                    return Hit(spans, "exact" if ok else "approx", 95)
        if len(q) >= 14:
            for i, (a, b) in enumerate(windows):
                al = fuzz.partial_ratio_alignment(q, T.buf[a:b], score_cutoff=86 if i < len(windows) - 1 else 90)
                if al and al.dest_end - al.dest_start >= 0.7 * len(q):
                    return Hit([self._snap(a + al.dest_start, a + al.dest_end)], "approx", al.score)
        return None

    @staticmethod
    def _dense(segs, n) -> bool:
        """漏字的引文：各段必须挨得很近，不能把相隔很远的零散片段拼成一句。"""
        return segs[-1][0] + segs[-1][1] - segs[0][0] <= 1.5 * n + 20

    def _snap(self, a: int, b: int) -> tuple[int, int]:
        """模糊对齐的边界收放到整词。"""
        T = self.map
        x, y = T.own[a], T.own[b - 1]
        while T.inside_word(x, -1):
            x -= 1
        while T.inside_word(y, 1):
            y += 1
        return x, y + 1

    def _short(self, quote: str, page, lines) -> Hit | None:
        """单元格数字、“??” 等短片段：必须有行编号，或在所给页上只出现一次。"""
        T, r = self.map, raw(quote)
        if not r:
            return None
        hits, k = [], T.rbuf.find(r)
        while k >= 0 and len(hits) < 2000:
            a, b = T.rown[k], T.rown[k + len(r) - 1]
            if not (T.inside_word(a, -1) or T.inside_word(b, 1)):
                hits.append((a, b + 1))
            k = T.rbuf.find(r, k + 1)
        if lines:
            hits = [h for h in hits if any(h[0] < ln.b and h[1] > ln.a for ln in lines)]
        elif page is not None and len(r) >= 2:
            hits = [h for h in hits if T.chars[h[0]][0] == page]
            if len(hits) != 1:
                return None
        else:
            return None
        if not hits:
            return None
        return Hit([hits[0]], "exact" if len(hits) == 1 and self._verified([hits[0]], quote) else "approx")

    def _elided(self, parts, page, line_ids) -> Hit | None:
        """引文自带省略号：逐段定位，只框引到的部分。"""
        hits = [self.resolve(p, page, line_ids) for p in parts]
        got = [h for h in hits if h]
        if not got:
            return None
        spans = [s for h in got for s in h.spans]
        close = max(s[1] for s in spans) - min(s[0] for s in spans) < 8000
        ordered = all(a[0] < b[0] for a, b in zip(spans, spans[1:]))
        if not (close and ordered):
            return Hit(got[0].spans, "approx")
        return Hit(spans, "exact" if len(got) == len(parts) and all(h.conf == "exact" for h in got) else "approx")

    # ---------- 字符区间 → 输出 ----------
    def items(self, hit: Hit, role: str = "a", part: int = 0, focus: str = "", quote: str = "", tight: bool = False) -> list[dict]:
        T = self.map
        fspan = self._focus(hit, focus) if focus else None
        spans = [fspan] if tight and fspan else hit.spans
        foc = dict(T.rects([fspan])) if fspan else {}
        out = []
        for i, (p, rs) in enumerate(T.rects(spans)):
            x = {"page": p + 1, "rects": rs, "role": role, "conf": hit.conf, "part": part}
            if i:
                x["cont"] = True
            if foc.get(p) and not tight:
                x["focus"] = foc[p]
            if not i:
                x["text"] = T.text(hit.spans)[:400]
            out.append(x)
        return out

    def _focus(self, hit: Hit, focus: str) -> tuple[int, int] | None:
        """关键片段在引文范围内的位置；出现多次就不标，避免标错。"""
        T, r = self.map, raw(_clean(focus))
        got = []
        for a, b in hit.spans:
            idx = [i for i in range(a, b) if i not in T.skip for _ in raw(T.chars[i][6])]
            s = "".join(raw(T.chars[i][6]) for i in range(a, b) if i not in T.skip)
            k = s.find(r) if r else -1
            while k >= 0:
                x, y = idx[k], idx[k + len(r) - 1]
                if not (T.inside_word(x, -1) or T.inside_word(y, 1)):
                    got.append((x, y + 1))
                k = s.find(r, k + 1)
        if len(got) == 1:
            return got[0]
        if not got and len(norm(focus)) >= 4:  # 关键片段自身跨行断词
            ks = [k for k in self._exact(norm(_clean(focus))) if any(a <= T.own[k] < b for a, b in hit.spans)]
            if len(ks) == 1:
                return self._span(ks[0], len(norm(_clean(focus))))
        return None

    def find(self, q: str, first: int | None = None, lo: int = 0) -> dict | None:
        """旧接口：返回第一页的框。"""
        h = self.resolve(q, first, lo_page=lo)
        got = self.items(h) if h else []
        return {k: got[0][k] for k in ("page", "rects", "conf")} if got else None

    # ---------- 整块区域 ----------
    def lines_region(self, line_ids, role="a", part=0) -> list[dict]:
        T = self.map
        lines = [T.by_id[x] for x in line_ids if x in T.by_id][:12]
        return self.items(Hit([(ln.a, ln.b) for ln in lines], "region"), role, part) if lines else []

    def graphic(self, page: int, kind: str, num: str) -> dict | None:
        """图/表整体：标题块 + 紧邻的图片与矢量内容。"""
        C = [c for c in self.paper.captions() if c["page"] == page and c["kind"] == kind and c["num"] == num]
        c = next(
            (c for c in C if re.search(r"^\S+\s*\S+\s*[:.|：]", c["text"])), C[0] if C else None
        )  # “Table 5 reports …” 是正文，不是表题
        if not c:
            return None
        p = self.paper.doc[page]
        full = p.rect * p.derotation_matrix  # 文字与图形坐标都在未旋转的页面里
        box, cap = pymupdf.Rect(c["bbox"]), pymupdf.Rect(c["bbox"])
        try:
            parts = [pymupdf.Rect(x["bbox"]) for x in p.get_image_info()] + [
                pymupdf.Rect(d) for d in p.cluster_drawings(x_tolerance=12, y_tolerance=12)
            ]
        except Exception:
            parts = []
        area = full.width * full.height
        parts = [q & full for q in parts if q.width > 25 and (q.height > 8 or kind == "Table") and abs(q.width * q.height) < 0.85 * area]
        up = kind == "Figure"
        near = [
            q
            for q in parts
            if min(q.x1, cap.x1 + 20) - max(q.x0, cap.x0 - 20) > 0 and ((q.y1 <= cap.y0 + 12) if up else (q.y0 >= cap.y1 - 12))
        ]
        near.sort(key=lambda q: -q.y1 if up else q.y0)
        edge = cap.y0 if up else cap.y1
        for q in near:
            if (edge - q.y1 if up else q.y0 - edge) > (45 if box == cap else 28):
                break
            box |= q
            edge = min(edge, q.y0) if up else max(edge, q.y1)
        return {"page": page + 1, "rects": [self.map.rel(page, box)], "role": "fig", "conf": "region"}

    def equation(self, page: int, num: str) -> list[dict]:
        """带编号的公式：编号在行尾的那一视觉行。"""
        T = self.map
        tag = [ln for ln in T.lines if ln.id and ln.page == page and re.search(rf"\(\s*{re.escape(num)}\s*\)\s*$", ln.text)]
        tag = [ln for ln in tag if len(ln.text) < 12] or [ln for ln in tag if re.search(r"[=<>≤≥∼~→∈]", ln.text)]
        if len(tag) != 1:
            return []
        t = tag[0]
        mid = (t.bbox[1] + t.bbox[3]) / 2
        w = T.page_rect[page].width
        row = [
            ln
            for ln in T.lines
            if ln.id
            and ln.page == page
            and ln.bbox[1] - 3 <= mid <= ln.bbox[3] + 3
            and t.bbox[0] - 0.5 * w < ln.bbox[0] <= t.bbox[2]
            and (ln.bbox[0] > w / 2 - 12 or t.bbox[0] < w / 2 + 12 or ln.bbox[2] > w / 2)
        ]
        return self.items(Hit([(ln.a, ln.b) for ln in row], "region"), "a")

    def heading(self, num: str, page: int | None) -> list[dict]:
        """章节标题。"""
        pat = re.compile(rf"^(?:Appendix\s+|附录\s*|第\s*)?{re.escape(num)}(?:\.|\s*[节章])?(?:\s+\S|$)", re.I)
        T = self.map
        c = [i for i, ln in enumerate(T.lines) if ln.id and (page is None or ln.page == page) and len(ln.text) < 90 and pat.match(ln.text)]
        out = []
        for i in c:
            ln, spans = T.lines[i], [(T.lines[i].a, T.lines[i].b)]
            title = ln.text[len(num) :].strip(" .")
            if not title and i + 1 < len(T.lines) and T.lines[i + 1].page == ln.page and abs(T.lines[i + 1].bbox[1] - ln.bbox[1]) < 6:
                spans.append((T.lines[i + 1].a, T.lines[i + 1].b))
                title = T.lines[i + 1].text
            if re.match(r"[A-Z\u4e00-\u9fff]", title) and not re.search(r"\d\s*$|[,;]$", title):
                out.append(spans)
        return self.items(Hit(out[0], "region"), "a") if len(out) == 1 else []

    def reference(self, num: str) -> list[dict]:
        """参考文献条目 [n]：从该编号到下一个编号之前。"""
        T, start = self.map, min(self.paper.ref_page, len(self.map.page_rect))
        at = {}
        for i, ln in enumerate(T.lines):
            m = ln.id and ln.page >= start and re.match(r"\[(\d+)\]|(\d{1,3})\.(?=\s|$)", ln.text)
            if m:
                at.setdefault(m[1] or m[2], i)
        i = at.get(num)
        if i is None:
            return []
        j = at.get(str(int(num) + 1), i + 6)
        j = min(j if j > i else i + 6, i + 10)
        return self.items(Hit([(ln.a, ln.b) for ln in T.lines[i:j] if ln.id], "region"), "a")

    # ---------- 表格单元格 ----------
    def cells(self, page: int, values: list[str], extra: str = "", label: str = "") -> tuple[list, list] | None:
        """同一行或同一列里的一串数值。返回 (字符区间, 关键值区间)；不唯一就放弃。"""
        W = [w for w in self.map.page_words[page] if w[5] not in self.map.skip]
        key = [raw(v) for v in values]
        lab = norm(label)
        if not key or not all(key):
            return None

        def same(w, v):
            t = raw(w[4]).strip("*†‡()[]§¶,;")
            return t == v or re.sub(r"[±(].*", "", t) == re.sub(r"[±(].*", "", v) and "±" not in v

        got = []
        for w in (w for w in W if same(w, key[0])):
            for axis in (0, 1):  # 0 同一行，1 同一列

                def aligned(x):
                    c = (x[1] + x[3]) / 2 if axis == 0 else (x[0] + x[2]) / 2
                    lo, hi = (w[1], w[3]) if axis == 0 else (w[0] - 3, w[2] + 3)
                    return lo <= c <= hi

                line = sorted((x for x in W if aligned(x)), key=lambda x: x[axis])
                pos, chain = line.index(w), [w]
                for v in key[1:]:
                    nxt = next((i for i in range(pos + 1, len(line)) if same(line[i], v)), None)
                    if nxt is None:
                        break
                    pos = nxt
                    chain.append(line[nxt])
                if len(chain) < len(key):
                    continue
                foc = [x for x in line if same(x, raw(extra)) and x not in chain] if extra else []
                if extra and not foc:
                    continue
                if lab and axis == 0 and len(key) == 1:
                    head = norm("".join(x[4] for x in line if x[2] <= w[0] + 1))
                    if lab not in head and not (len(head) >= 3 and head in lab):
                        continue
                got.append(([(x[5], x[6]) for x in chain], [(x[5], x[6]) for x in foc[-1:]]))
        uniq = {tuple(a): (a, b) for a, b in got}
        return next(iter(uniq.values())) if len(uniq) == 1 else None


# ---------- 发现 → 位置 ----------
_LABELED = re.compile(r"(原文|对照)\s*[:：]?\s*「([^「」]+)」")
_QUOTED = re.compile(r"「([^「」\n]{4,300})」|“([^”\n]{6,300})”|\"([^\"\n]{8,300})\"|《([^》\n]{8,200})》")
_PAGE = re.compile(r"(?:\bp\.?\s*|第\s*)(\d+)(?=\s*页|\b)", re.I)
_GRAPHIC = re.compile(r"(?i)(图|表|\bfig(?:ure)?s?\.?|\btab(?:le)?s?\.?)\s*([A-Z]?\.?\d+)")


def _merge(out: list[dict], new: list[dict]) -> bool:
    if not new or any(o["page"] == new[0]["page"] and o["rects"] == new[0]["rects"] for o in out):
        return False
    part = 1 + max((o.get("part", -1) for o in out), default=-1)
    out += [{**x, "part": part} for x in new]
    return True


def _anchors(ix: Index, anchors: list, first: int | None) -> list[dict]:
    """模型按格式给出的锚点：行编号 + 逐字引文 + 关键片段，两路互相印证。"""
    out: list[dict] = []
    for a in anchors:
        if not isinstance(a, dict):
            continue
        ids = [str(x).strip().strip("[]") for x in a.get("line_ids") or []]
        known = [x for x in ids if x in ix.map.by_id]
        page = ix.map.by_id[known[0]].page if known else first
        role = "b" if a.get("role") == "contrast" else "a"
        quote = str(a.get("quote") or "")
        h = ix.resolve(quote, page, known) if quote.strip() else None
        new = ix.items(h, role, focus=str(a.get("focus") or "")) if h else ix.lines_region(known, role)
        _merge(out, new)
    return out


def _numeric(ix: Index, f: dict, first: int | None) -> list[dict]:
    """程序数值检查：从证据里的单元格数值回到表格中的具体格子。"""
    out: list[dict] = []

    def add(page, vals, extra="", label="", role="a"):
        r = ix.cells(page, vals, extra, label) if page is not None and 0 <= page < len(ix.map.page_rect) else None
        if not r:
            return False
        new = ix.items(Hit(r[0] + r[1], "exact"), role)
        if r[1]:
            foc = dict(ix.map.rects(r[1]))
            new = [{**x, "focus": foc[x["page"] - 1]} if x["page"] - 1 in foc else x for x in new]
        return _merge(out, new)

    pages = [int(x) - 1 for x in re.findall(r"p\.(\d+)", f["location"])]
    for ln in f["evidence"].split("\n")[:40]:
        m = re.search(r"p\.(\d+)", ln)
        pg = int(m[1]) - 1 if m else first
        if m := re.search(r"单元格 \[(.+?)\] 的均值为 .+?表中印的是 (\S+?)（", ln):
            add(pg, m[1].split(", "), m[2])
        elif m := re.search(r"加粗 (.*?)=([^=，]+)，但最大为 (.*?)=([^=、]+)、最小为 (.*?)=(\S+)", ln):
            if add(pg, [m[2]], label=m[1]):
                bold = out[-1]["rects"][0]
                for lab, v in ((m[3], m[4]), (m[5], m[6])):  # 真正的最优值在同一列
                    n = len(out)
                    if add(pg, [v], label=lab, role="b") and not (out[n]["rects"][0][0] < bold[2] and out[n]["rects"][0][2] > bold[0]):
                        del out[n:]
        elif m := re.match(r"(.*?): ([^:]*? \+ .*?) = \S+$", ln):
            add(pg, m[2].split(" + "))
        elif m := re.match(r"「(.*?)」 (.+ \| .+)$", ln):
            k = sum(o["role"] == "a" for o in out) > sum(o["role"] == "b" for o in out)
            order = pages[::-1] if k else pages
            any(add(p, m[2].split(" | "), role="b" if k else "a") for p in order)
        elif m := re.match(r"(\S+)  ← …(.+?)…$", ln):
            h = ix.resolve(m[2], None)
            if h:
                _merge(out, ix.items(h, "a", focus=m[1], tight=True))
    return out


def _text_check(ix: Index, f: dict, first: int | None) -> list[dict]:
    out: list[dict] = []
    key = re.search(r"“([^”]+)”", f["title"])
    whole = f["check"] == "text.hidden"
    for ln in f["evidence"].split("\n")[:12]:
        m = re.match(r"(?:(?:p\.(\d+)|((?:Figure|Table) \S+)): )?…(.+?)…?$", ln) or re.match(r"()()(.{12,})$", ln)
        if not m:
            continue
        h = ix.resolve(m[3], int(m[1]) - 1 if m[1] else first)
        if h:
            foc = m[2] or (key[1] if key else "")
            if not foc and f["check"] == "text.placeholder":
                t = re.search(r"TODO|TBD|FIXME|X{2,}[.X%]*|\?\?+|Lorem ipsum", m[3])
                foc = t[0] if t else ""
            _merge(out, ix.items(h, "a", focus="" if whole else foc, tight=not whole))
    return out


def _regions(ix: Index, loc: str, first: int | None) -> list[dict]:
    """没有可用引文时，按位置描述找整块：公式、文献条目、章节标题。"""
    n = len(ix.map.page_rect)
    if m := re.search(r"参考文献[^\[\d]{0,6}\[?(\d+)\]?|(?:\bref(?:erence)?s?\.?\s*)\[?(\d+)\]?", loc, re.I):
        if r := ix.reference(m[1] or m[2]):
            return r
    if first is not None and 0 <= first < n:
        for m in re.finditer(r"(?:式|公式|\beq(?:uation|n)?s?\.?)\s*[（(]?\s*([A-Z]?\.?\d+[a-z]?)\s*[)）]?", loc, re.I):
            if r := ix.equation(first, m[1]):
                return r
    for m in re.finditer(
        r"§\s*([A-Z]?\d*(?:\.\d+)*)|第\s*(\d+(?:\.\d+)*)\s*[节章]|附录\s*([A-Z](?:\.\d+)*)|\b(?:Section|Sec\.|Appendix)\s*([A-Z]?\d*(?:\.\d+)*)",
        loc,
    ):
        num = next((g for g in m.groups() if g), "")
        if num and (r := ix.heading(num, first) or ix.heading(num, None)):
            return r
    return []


def locate(ix: Index, f: dict) -> list[dict]:
    loc, ev, check = str(f.get("location") or ""), str(f.get("evidence") or ""), str(f.get("check") or "")
    f = {**f, "location": loc, "evidence": ev, "title": str(f.get("title") or ""), "check": check}
    data = f.get("data") or {}
    n = len(ix.map.page_rect)
    pg = [int(x) - 1 for x in _PAGE.findall(loc)]
    first = pg[0] if pg and 0 <= pg[0] < n else None
    said = check.startswith("logic.") or check.endswith(".agent") or data.get("source") == "agent"  # AI 提交的
    out: list[dict] = []

    if isinstance(data.get("anchors"), list):
        out = _anchors(ix, data["anchors"], first)
    if not out and not said:
        if check.startswith("citation."):
            entry = data.get("raw") or ev.split("\n")[0]
            lo = ix.paper.ref_page if ix.paper.ref_page < n else 0
            h = (
                ix.resolve(entry, first, lo_page=lo)
                or ix.resolve(entry[:90], first, lo_page=lo)
                or ix.resolve(entry[:40], first, lo_page=lo)
            )
            foc = re.search(r"“([^”]+)”", f["title"])
            return ix.items(h, "a", focus=foc[1] if foc else "") if h else _regions(ix, loc, first)
        if check.startswith("numeric."):
            out = _numeric(ix, f, first)
        elif check.startswith("text."):
            out = _text_check(ix, f, first)
    if not out:
        for i, (kind, q) in enumerate(_LABELED.findall(ev)):
            h = ix.resolve(q, first if kind == "原文" else None)
            if h:
                _merge(out, ix.items(h, "b" if kind == "对照" else "a"))
    if not out:
        for m in _QUOTED.finditer(ev):
            q = next(g for g in m.groups() if g)
            said_page = _PAGE.findall(ev[: m.start()])
            hint = int(said_page[-1]) - 1 if said_page and 0 < int(said_page[-1]) <= n else first
            h = ix.resolve(q, hint) or (ix.resolve(q, first) if hint != first else None)
            if h and (len(norm(q)) >= 8 or h.conf == "exact"):
                _merge(out, ix.items(h, "b" if out else "a"))
            if len({o["part"] for o in out}) >= 4:
                break
    if not out:
        out = _regions(ix, loc, first)

    part = 1 + max((o.get("part", 0) for o in out), default=-1)
    seen = []
    for seg in re.finditer(r"(?:p\.\s*(\d+)|第\s*(\d+)\s*页)?([^p第]*(?:p(?!\.\s*\d)[^p第]*|第(?!\s*\d+\s*页)[^p第]*)*)", loc):
        here = int(seg[1] or seg[2]) - 1 if seg[1] or seg[2] else first
        for tag, num in _GRAPHIC.findall(seg[3] or ""):
            kind = "Table" if tag.lower().startswith(("表", "tab")) else "Figure"
            g = ix.graphic(here, kind, num) if here is not None and 0 <= here < n else None
            if not g and not out:  # 页码写错或没写：该图表编号全篇唯一时按编号找
                c = {c["page"] for c in ix.paper.captions() if c["kind"] == kind and c["num"] == num}
                g = ix.graphic(c.pop(), kind, num) if len(c) == 1 else None
            if g and (g["page"], g["rects"]) not in seen and len(seen) < 4:
                seen.append((g["page"], g["rects"]))
                out.append({**g, "part": part})
                part += 1
    if not out and said and (m := _GRAPHIC.search(f["title"])):
        kind = "Table" if m[1].lower().startswith(("表", "tab")) else "Figure"
        c = {c["page"] for c in ix.paper.captions() if c["kind"] == kind and c["num"] == m[2]}
        if len(c) == 1 and (g := ix.graphic(c.pop(), kind, m[2])):
            out.append({**g, "part": 0})
    return out


locate_review = locate  # 旧名：曾有两套逻辑，现已合并
