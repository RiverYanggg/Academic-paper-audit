"""PDF 全文的可追溯文字层：每个归一化字符都能回到页码、行编号和页面坐标。

- 论文自带的行号（投稿模板）只标记为忽略，不参与匹配，也不占内部行编号；
- 换行、断词、连字、空格不影响匹配；跨栏、跨页的句子在 buf 里是连续的；
- 坐标统一换算到显示方向（含旋转页），取值为占页宽/页高的比例。
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict

import pymupdf

_DASH = dict.fromkeys(map(ord, "‐‑‒–—―−﹣－"), "-") | {0xAD: None}
_QUOTE = {ord(a): b for a, b in zip("“”„‟«»‘’‚‛′`´", "\"\"\"\"\"\"'''''''")}
_INT = re.compile(r"\d{1,5}")


def norm(s: str) -> str:
    """匹配用：只留字母、数字、汉字，去掉大小写、连字、重音和一切符号空白。"""
    return "".join(c for c in unicodedata.normalize("NFKD", s).lower() if c.isalnum())


def raw(s: str) -> str:
    """保留符号，只统一写法并去掉空白。用于“??”“86.4”这类短片段。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s).translate(_DASH).translate(_QUOTE))


def _line_numbers(words: list[tuple]) -> tuple[set[int], list[tuple[float, float]]]:
    """一页里的行号：正文外侧、纵向对齐、自上而下等步长递增的整数。返回 (词序号, 所在竖条)。"""
    ints = [i for i, w in enumerate(words) if _INT.fullmatch(w[4])]
    body = [w for w in words if not _INT.fullmatch(w[4])]
    drop: set[int] = set()
    bands = []
    if len(ints) < 5 or len(body) < 30:
        return drop, bands
    for edge in (0, 2):  # 左对齐或右对齐
        cols = defaultdict(list)
        for i in ints:
            cols[round(words[i][edge] / 6)].append(i)
        for k in list(cols):
            c = sorted(set(cols[k] + cols.get(k + 1, [])), key=lambda i: words[i][1])
            v = [int(words[i][4]) for i in c]
            step, hits = Counter(b - a for a, b in zip(v, v[1:])).most_common(1)[0] if len(v) > 1 else (0, 0)
            if step not in (1, 2, 5, 10) or len(c) < (8 if step == 1 else 5) or hits < 0.8 * (len(v) - 1):
                continue
            x0, x1 = min(words[i][0] for i in c), max(words[i][2] for i in c)
            if min(sum(w[0] < x1 for w in body), sum(w[2] > x0 for w in body)) <= 0.03 * len(body):
                drop |= set(c)
                bands.append((x0, x1))
    return drop, bands


class Line:
    __slots__ = ("id", "page", "a", "b", "text", "bbox", "block")

    def __init__(self, page, a, b, text, bbox, block):
        self.id, self.page, self.a, self.b, self.text, self.bbox, self.block = "", page, a, b, text, bbox, block


class TextMap:
    def __init__(self, doc: pymupdf.Document):
        self.chars: list[tuple] = []  # (page, line, x0, y0, x1, y1, c)
        self.skip: set[int] = set()  # 行号字符
        self.lines: list[Line] = []
        self.page_rect, self.matrix = [], []
        self.page_words: list[list[tuple]] = []  # (x0, y0, x1, y1, text, a, b)，a/b 为字符区间
        for pno, page in enumerate(doc):
            self.page_rect.append(page.rect)
            self.matrix.append(page.rotation_matrix)
            words = []
            for bno, blk in enumerate(page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_WORDS)["blocks"]):
                for ln in blk.get("lines", ()):
                    a = len(self.chars)
                    li = len(self.lines)
                    for sp in ln["spans"]:
                        for ch in sp["chars"]:
                            self.chars.append((pno, li, *ch["bbox"], ch["c"]))
                    b = len(self.chars)
                    if a == b:
                        continue
                    self.lines.append(Line(pno, a, b, "".join(self.chars[i][6] for i in range(a, b)).strip(), tuple(ln["bbox"]), bno))
                    i = a
                    while i < b:
                        if self.chars[i][6].isspace():
                            i += 1
                            continue
                        j = i
                        while j < b and not self.chars[j][6].isspace():
                            j += 1
                        q = self.chars[i:j]
                        words.append(
                            (
                                min(c[2] for c in q),
                                min(c[3] for c in q),
                                max(c[4] for c in q),
                                max(c[5] for c in q),
                                "".join(c[6] for c in q),
                                i,
                                j,
                            )
                        )
                        i = j
            self.page_words.append(words)
        self._mark_line_numbers()
        self._index()

    # ---- 建索引 ----
    def _mark_line_numbers(self):
        found = [_line_numbers(w) for w in self.page_words]
        n = sum(bool(d) for d, _ in found)
        self.line_number_pages = 0
        if not n or n < 0.5 * len(found):  # 只在个别页出现的多半是算法步骤或坐标刻度
            return
        self.line_number_pages = n
        bands = sorted({(round(a), round(b)) for _, bs in found for a, b in bs})
        for words, (drop, _) in zip(self.page_words, found):
            # 图多字少的页行号不成串：落在已知行号竖条里的整数同样处理
            for i, w in enumerate(words):
                if i in drop or _INT.fullmatch(w[4]) and any(a - 4 <= w[0] and w[2] <= b + 4 for a, b in bands):
                    self.skip.update(range(w[5], w[6]))

    def _index(self):
        buf, own, rbuf, rown = [], [], [], []
        self.page_start = []
        count = Counter()
        seen_page = -1
        self.by_id: dict[str, Line] = {}
        for ln in self.lines:
            while seen_page < ln.page:
                seen_page += 1
                self.page_start.append(len(buf))
            live = [i for i in range(ln.a, ln.b) if i not in self.skip]
            if any(not self.chars[i][6].isspace() for i in live):
                count[ln.page] += 1
                ln.id = f"p{ln.page + 1}-L{count[ln.page]:03d}"
                ln.text = re.sub(r"\s+", " ", "".join(self.chars[i][6] for i in live)).strip()
                self.by_id[ln.id] = ln
            for i in live:
                for c in norm(self.chars[i][6]):
                    buf.append(c)
                    own.append(i)
                for c in raw(self.chars[i][6]):
                    rbuf.append(c)
                    rown.append(i)
        while len(self.page_start) <= len(self.page_rect):
            self.page_start.append(len(buf))
        self.buf, self.own, self.rbuf, self.rown = "".join(buf), own, "".join(rbuf), rown

    # ---- 查询 ----
    def search(self, q: str, limit: int = 500) -> tuple[list[tuple[int, int]], bool]:
        """界面里的查找：不分大小写，可跨行、跨栏、跨断词。返回 (字符区间, 是否截断)。"""
        if not hasattr(self, "_find"):
            t, o = [], []
            for n, (c, i) in enumerate(zip(self.rbuf, self.rown)):
                j = self.rown[n + 1] if n + 1 < len(self.rown) else i
                if c == "-" and self.chars[j][1] != self.chars[i][1] and self.chars[j][6].islower() and n and self.rbuf[n - 1].isalpha():
                    continue  # 行尾断词
                for d in c.lower():
                    t.append(d)
                    o.append(i)
            self._find = "".join(t), o
        t, o = self._find
        want, r = " " in q.strip(), raw(q).lower()
        out, k = [], t.find(r) if r else -1
        while k >= 0:
            if len(out) >= limit:
                return out, True
            a, b = o[k], o[k + len(r) - 1] + 1
            # 忽略空白后才连在一起的（“a cat” 与 “acat”）不算命中
            if want or self.chars[a][1] != self.chars[b - 1][1] or not any(self.chars[i][6].isspace() for i in range(a, b)):
                out.append((a, b))
            k = t.find(r, k + 1)
        return out, False

    def page_of(self, k: int) -> int:
        return self.chars[self.own[k]][0]

    def inside_word(self, i: int, step: int) -> bool:
        """字符 i 向 step 方向是否仍在同一个词/数里（用于拒绝“0.5”命中“0.55”）。"""
        j = i + step
        if not 0 <= j < len(self.chars) or self.chars[j][1] != self.chars[i][1] or j in self.skip:
            return False
        c, d = self.chars[i][6], self.chars[j][6]
        if c.isdigit() and d in ".,":  # 小数点或千分位
            k = j + step
            return 0 <= k < len(self.chars) and self.chars[k][1] == self.chars[i][1] and self.chars[k][6].isdigit()
        if c.isdigit():
            return d.isdigit()
        return c.isascii() and c.isalpha() and d.isascii() and d.isalpha()

    def text(self, spans: list[tuple[int, int]]) -> str:
        """字符区间的可读文字：行尾断词合并，其余换行变空格。"""
        out: list[str] = []
        last = None
        for a, b in spans:
            for i in range(a, b):
                if i in self.skip:
                    continue
                c = self.chars[i]
                if last is not None and c[1] != last:
                    if len(out) > 1 and out[-1] in "-‐\xad" and out[-2].isalpha() and c[6].islower():
                        out.pop()
                    elif out and not out[-1].isspace() and ord(out[-1]) < 0x2E80:
                        out.append(" ")
                last = c[1]
                out.append(c[6])
        return re.sub(r"\s+", " ", "".join(out)).strip()

    def rel(self, page: int, box) -> list[float]:
        r = self.page_rect[page]
        q = pymupdf.Rect(box) * self.matrix[page]
        return [
            round(min(1, max(0, v)), 4)
            for v in ((q.x0 - r.x0) / r.width, (q.y0 - r.y0) / r.height, (q.x1 - r.x0) / r.width, (q.y1 - r.y0) / r.height)
        ]

    def rects(self, spans: list[tuple[int, int]]) -> list[tuple[int, list[list[float]]]]:
        """[(page, rects)]，每个视觉行一条；同一行内相邻的合并，隔得远的（表格单元格）分开。"""
        lines: dict[tuple, list] = {}
        for a, b in spans:
            for i in range(a, b):
                p, li, x0, y0, x1, y1, c = self.chars[i]
                if i in self.skip or c.isspace() or x1 <= x0 or y1 <= y0:
                    continue
                q = lines.setdefault((p, li, a), [x0, y0, x1, y1])
                q[0], q[1], q[2], q[3] = min(q[0], x0), min(q[1], y0), max(q[2], x1), max(q[3], y1)
        pages: dict[int, list] = {}
        for (p, _, _), q in lines.items():
            out = pages.setdefault(p, [])
            m = out[-1] if out else None
            h = q[3] - q[1]
            if m and min(m[3], q[3]) - max(m[1], q[1]) > 0.5 * min(h, m[3] - m[1]) and -h < q[0] - m[2] < 1.2 * h:
                m[0], m[1], m[2], m[3] = min(m[0], q[0]), min(m[1], q[1]), max(m[2], q[2]), max(m[3], q[3])
            else:
                out.append(q)
        res = []
        for p in sorted(pages):
            rs = [r for r in (self.rel(p, q) for q in pages[p]) if r[2] > r[0] and r[3] > r[1]]
            if rs:
                res.append((p, rs[:60]))
        return res

    def numbered(self) -> str:
        """给模型看的带行编号全文。"""
        out, page = [], -1
        for ln in self.lines:
            if not ln.id:
                continue
            if ln.page != page:
                page = ln.page
                out.append(f"\n===== 第 {page + 1} 页 / PDF page {page + 1} =====")
            out.append(f"[{ln.id}] {ln.text}")
        return "\n".join(out).strip() + "\n"

    def buf_range(self, a: int, b: int) -> tuple[int, int]:
        """字符区间 → buf 区间（own 递增）。"""
        return bisect_left(self.own, a), bisect_left(self.own, b)

    def page_buf(self, page: int) -> tuple[int, int]:
        page = min(max(page, 0), len(self.page_rect) - 1)
        return self.page_start[page], self.page_start[page + 1]

    def line_at(self, k: int) -> Line:
        return self.lines[self.chars[k][1]]
