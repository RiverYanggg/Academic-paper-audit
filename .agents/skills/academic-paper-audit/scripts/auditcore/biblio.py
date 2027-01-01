"""书目检索：arXiv / Crossref / OpenAlex / DBLP / Semantic Scholar / Hugging Face / Europe PMC / Open Library。

* 只发送参考文献的标题 / DOI / arXiv 编号，不发送论文正文，不携带任何用户身份信息。
* 所有响应落盘缓存；任何一个源失败都会记录，绝不把"没查到"和"没查成"混为一谈。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sqlite3
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import requests
from rapidfuzz import fuzz

from . import dblp_local
from .refs import norm
from .venues import BY_STREAM, PREPRINT, keywords, label, same_series, stream_of

UA = "preflight-citation-checker/0.1"
# 各站公开的匿名限额：Crossref 1 次/秒且并发 1；arXiv 3 秒 1 次；OpenAlex 匿名每日约 100 次检索（设 OPENALEX_API_KEY 可提高）
RATE = {
    "api.openalex.org": 0.15,
    "api.crossref.org": 1.05,
    "api2.openreview.net": 0.6,
    "export.arxiv.org": 3.1,
    "api.semanticscholar.org": 1.2,
    "doi.org": 0.3,
    "huggingface.co": 0.25,
    "www.ebi.ac.uk": 0.3,
    "openlibrary.org": 1.05,
    "api.datacite.org": 0.7,  # 匿名每 5 分钟 500 次
}
# 每个站点同时进行的请求数，未列出的为 1。DataCite 一次检索要十几秒，排队会拖住整篇
SLOTS = {"api.datacite.org": 3}
# 请求带联系邮箱时 Crossref 放宽到每秒 3 次、并发 3
POLITE = {"api.crossref.org": (0.35, 3)}
# 可选的免费密钥：不设也能用，设了更全、更稳
KEYS = {
    "OPENALEX_API_KEY": (
        "OpenAlex",
        "匿名额度按网络共享，每天约 100 次检索，课题组共用很快用完；免费密钥每天约 1000 次",
        "https://openalex.org/settings/api",
    ),
    "S2_API_KEY": ("Semantic Scholar", "匿名用户共用一个限流池，高峰期常被拒绝", "https://www.semanticscholar.org/product/api"),
    "PREFLIGHT_MAILTO": ("Crossref 礼貌池", "填一个联系邮箱，检索从每秒 1 次放宽到 3 次；该邮箱会随请求发给 Crossref", ""),
}
_FAIL_TRIP = 4
_REQ_TIMEOUT = (8, 20)  # (connect, read) 秒；避免不可达站点单次连接卡死 30s


class SourceDown(Exception):
    pass


@dataclass
class Rec:
    title: str
    authors: list[str]  # 姓氏（norm）
    year: int | None
    doi: str = ""
    arxiv: str = ""
    source: str = ""
    url: str = ""
    retracted: dict | None = None  # 登记为已撤稿；Crossref 给出 date 和 notice，其余为空，要向 Crossref 核实
    names: list[str] = field(default_factory=list)
    venue: str = ""  # 出处原文；预印本为空
    stream: str = ""  # DBLP 位置（conf/cvpr），只有 DBLP 记录有
    note: str = ""  # arXiv 备注里写明已撤回时的原话
    whole: bool = False  # 整本书或整部论文集的记录，不是其中一篇


class Http:
    def __init__(self, cache: Path, on_event: Callable[[dict], None] | None = None, polite: bool = False):
        cache.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(cache, check_same_thread=False, timeout=60)
        self.db.execute("create table if not exists c(k text primary key, t real, s int, b text)")
        self.lock = threading.Lock()
        self.rate = RATE | ({h: w for h, (w, _) in POLITE.items()} if polite else {})
        self.slots = SLOTS | ({h: n for h, (_, n) in POLITE.items()} if polite else {})
        self.host_slot: dict[str, threading.Semaphore] = {}
        self.next_at: dict[str, float] = {}
        self.fail: dict[str, int] = {}
        self.total_fail: dict[str, int] = {}
        self.inflight: dict[str, int] = {}
        self.down_notified: set[str] = set()
        self.on_event = on_event
        self.sess = requests.Session()
        self.sess.headers["User-Agent"] = UA

    def _emit(self, kind: str, **data) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event({"kind": kind, **data})
        except Exception:
            pass

    def _trip(self, host: str, reason: str, count: int = 99) -> None:
        with self.lock:
            self.fail[host] = max(self.fail.get(host, 0), count)
            first = host not in self.down_notified
            if first:
                self.down_notified.add(host)
        if first:
            self._emit("source_down", host=host, reason=reason)

    def _pace(self, host: str) -> None:
        """同一站点相邻两次请求的开始时间至少隔开限额要求的间隔。"""
        with self.lock:
            at = max(time.time(), self.next_at.get(host, 0))
            self.next_at[host] = at + self.rate.get(host, 0.3)
        if (w := at - time.time()) > 0:
            time.sleep(w)

    def get(self, url: str, params=None, ttl=30 * 86400, headers=None, tries=3) -> tuple[int, str]:
        what = {a: b for a, b in (params or {}).items() if a not in ("mailto", "api_key")}  # 邮箱和密钥不改变结果，换了也能用旧缓存
        k = hashlib.sha256((url + json.dumps(what, sort_keys=True)).encode()).hexdigest()
        with self.lock:
            row = self.db.execute("select t,s,b from c where k=?", (k,)).fetchone()
        if row and time.time() - row[0] < ttl:
            return row[1], row[2]
        host = url.split("/")[2]
        if self.fail.get(host, 0) >= _FAIL_TRIP or self.total_fail.get(host, 0) >= 8:
            raise SourceDown(host)
        with self.lock:
            slot = self.host_slot.setdefault(host, threading.Semaphore(self.slots.get(host, 1)))
        eff_tries = 1 if self.total_fail.get(host, 0) >= 2 else (min(tries, 2) if self.fail.get(host, 0) >= 1 else tries)
        err = ""
        for a in range(eff_tries):
            if self.fail.get(host, 0) >= _FAIL_TRIP or self.total_fail.get(host, 0) >= 8:
                raise SourceDown(host)
            with slot:
                if self.fail.get(host, 0) >= _FAIL_TRIP:  # 排队期间站点已熔断，不再逐个等超时
                    raise SourceDown(host)
                self._pace(host)
                with self.lock:
                    self.inflight[host] = self.inflight.get(host, 0) + 1
                try:
                    r = self.sess.get(url, params=params, timeout=_REQ_TIMEOUT, headers=headers or {})
                except requests.RequestException as e:
                    r, err = None, type(e).__name__
                finally:
                    with self.lock:
                        cur = self.inflight.get(host, 1) - 1
                        if cur <= 0:
                            self.inflight.pop(host, None)
                        else:
                            self.inflight[host] = cur
            if r is None:
                if a + 1 < eff_tries:
                    wait_s = 1.5 * (a + 1)
                    self._emit("retry", host=host, attempt=a + 2, tries=eff_tries, wait=wait_s, reason=err)
                    time.sleep(wait_s)
                continue
            if r.status_code in (200, 404, 400):
                with self.lock:
                    self.db.execute("insert or replace into c values(?,?,?,?)", (k, time.time(), r.status_code, r.text))
                    self.db.commit()
                    self.fail[host] = 0
                return r.status_code, r.text
            err = str(r.status_code)
            ra = float(r.headers.get("Retry-After", 0) or 0) if (r.headers.get("Retry-After") or "0").replace(".", "").isdigit() else 0
            low_body = (r.text or "")[:300].lower()
            quota_exhausted = r.status_code == 429 and ("insufficient budget" in low_body or "daily" in low_body or "quota" in low_body)
            if ra > 120 or quota_exhausted:  # 日额度用尽，本次运行不再尝试
                self._trip(host, "限额已用尽" if quota_exhausted else f"限流 Retry-After={int(ra)}s")
                raise SourceDown(f"{host}: 限额已用尽")
            if a + 1 < eff_tries:
                wait_s = min(12.0, ra or (1.5 if self.fail.get(host, 0) >= 1 else 2.5) * (a + 1))
                self._emit("retry", host=host, attempt=a + 2, tries=eff_tries, wait=wait_s, reason=f"HTTP {err}")
                time.sleep(wait_s)
        with self.lock:
            n_fail = self.fail.get(host, 0) + 1
            self.fail[host] = n_fail
            t_fail = self.total_fail.get(host, 0) + 1
            self.total_fail[host] = t_fail
        if n_fail >= _FAIL_TRIP or t_fail >= 8:
            self._trip(host, err, count=max(n_fail, _FAIL_TRIP))
        raise SourceDown(f"{host}: {err}")


# “not withdrawn”“withdrawn from ICLR”（只是撤回投稿）不算论文被撤回
_GONE = re.compile(r"(?i)(?<!not )(?<!not been )\bwithdrawn\b(?! from\b)")


def _last(name: str) -> str:
    n = name.split(",")[0] if "," in name else (name.split() or [""])[-1]
    n = re.sub(r"\s+\d{4}$", "", n)
    return norm(n)


def _pub(venue: str | None) -> str:
    """预印本平台不是出处。"""
    return "" if not venue or PREPRINT.search(venue) else venue


def bibtex(c: Rec, key: str = "", arxiv: str = "") -> str:
    """由登记记录生成的 BibTeX，只写记录里有的字段。"""
    fam = norm(c.names[0]).split()[-1] if c.names and norm(c.names[0]) else "ref"
    word = next((w for w in norm(c.title).split() if len(w) > 3 and w not in STOP), "")
    ax = c.arxiv or arxiv
    kind = (
        "article"
        if c.stream.startswith("journals/") or not c.venue
        else "inproceedings"
        if c.stream or re.search(r"(?i)proceedings|conference|symposium|workshop", c.venue)
        else "article"
    )
    f = {
        "title": "{" + c.title + "}",
        "author": " and ".join(c.names),
        "journal" if kind == "article" else "booktitle": c.venue or (f"arXiv preprint arXiv:{ax}" if ax else ""),
        "year": str(c.year or ""),
        "doi": c.doi if not c.doi.startswith("10.48550/") else "",
        "eprint": ax,
        "archivePrefix": "arXiv" if ax else "",
        "url": c.url,
    }
    return (
        f"% 据 {c.source} 记录生成，提交前请核对\n@{kind}{{{key or f'{fam}{c.year or str()}{word}'},\n"
        + "".join(f"  {k} = {{{v}}},\n" for k, v in f.items() if v)
        + "}"
    )


def hf_clean_title(title: str) -> str:
    """剥离 Hugging Face Model/Dataset Card 引用常见的尾缀，便于匹配仓库 slug。"""
    t = re.sub(
        r"(?i)\s*(?:[-:|·,]\s*)?(?:model\s+card|dataset\s+card|system\s+card|on\s+hugging\s*face|hugging\s*face(?:\s+(?:model|dataset|card|hub))?)\s*$",
        "",
        title or "",
    ).strip()
    t = re.sub(r"(?i)\s+(?:model\s+card|dataset\s+card|system\s+card)\s*$", "", t).strip()
    return t.strip(' .,:;"“”')


class Biblio:
    def __init__(self, cache: Path, on_event: Callable[[dict], None] | None = None):
        self.s2key = os.environ.get("S2_API_KEY", "")
        self.oakey = os.environ.get("OPENALEX_API_KEY", "")
        self.mailto = os.environ.get("PREFLIGHT_MAILTO", "")  # 仅当用户主动设置时才附带（Crossref 礼貌池）
        self.h = Http(cache, on_event=on_event, polite=bool(self.mailto))

    def _arxiv_fallback_one(self, aid: str) -> tuple[bool, Rec | None]:
        """export.arxiv.org 限流/不可用时，改查 OpenAlex / DataCite / Semantic Scholar 的 arXiv 标识符。"""
        nf = 0
        # 1. OpenAlex
        try:
            s, txt = self.h.get(
                f"https://api.openalex.org/works/https://doi.org/10.48550/arXiv.{aid}",
                {"select": "id,doi,title,publication_year,authorships,is_retracted,ids"} | ({"api_key": self.oakey} if self.oakey else {}),
            )
            if s == 200:
                w = json.loads(txt)
                names = [a["author"].get("display_name") or a.get("raw_author_name") or "" for a in w.get("authorships", [])]
                raw = [a.get("raw_author_name") or "" for a in w.get("authorships", [])]
                if w.get("title"):
                    return True, Rec(
                        w["title"],
                        [_last(n) for n in names] + [_last(n) for n in raw if n],
                        w.get("publication_year"),
                        (w.get("doi") or "").replace("https://doi.org/", "").lower(),
                        aid,
                        "OpenAlex(arXiv)",
                        w.get("id") or f"https://arxiv.org/abs/{aid}",
                        {} if w.get("is_retracted") else None,
                        names=names,
                    )
            elif s == 404:
                nf += 1
        except (SourceDown, KeyError, ValueError, TypeError):
            pass
        # 2. DataCite
        try:
            s, txt = self.h.get(f"https://api.datacite.org/dois/10.48550/arXiv.{requests.utils.quote(aid, safe='')}")
            if s == 200:
                a = json.loads(txt).get("data", {}).get("attributes", {})
                if a.get("titles"):
                    au = [c.get("familyName") or c.get("name") or "" for c in a.get("creators", [])]
                    return True, Rec(
                        a["titles"][0]["title"],
                        [_last(x) for x in au],
                        a.get("publicationYear"),
                        f"10.48550/arxiv.{aid.lower()}",
                        aid,
                        "DataCite(arXiv)",
                        f"https://arxiv.org/abs/{aid}",
                        names=[c.get("name", "") for c in a.get("creators", [])],
                    )
            elif s == 404:
                nf += 1
        except (SourceDown, KeyError, ValueError, TypeError):
            pass
        # 3. Semantic Scholar
        try:
            s, txt = self.h.get(
                f"https://api.semanticscholar.org/graph/v1/paper/ARXIV:{aid}",
                {"fields": "title,authors,year,externalIds,url"},
                headers={"x-api-key": self.s2key} if self.s2key else None,
                tries=2,
            )
            if s == 200:
                p = json.loads(txt)
                if p.get("title"):
                    names = [a.get("name") or "" for a in p.get("authors", [])]
                    e = p.get("externalIds") or {}
                    return True, Rec(
                        p["title"],
                        [_last(n) for n in names],
                        p.get("year"),
                        (e.get("DOI") or "").lower(),
                        aid,
                        "SemanticScholar(arXiv)",
                        p.get("url") or f"https://arxiv.org/abs/{aid}",
                        names=names,
                    )
            elif s == 404:
                nf += 1
        except (SourceDown, KeyError, ValueError, TypeError):
            pass
        return (True, None) if nf >= 2 else (False, None)

    # -- 按标识符
    def arxiv_ids(self, ids: list[str]) -> dict[str, Rec | None]:
        out: dict[str, Rec | None] = {}
        ids = list(dict.fromkeys(ids))
        for i in range(0, len(ids), 40):
            ch = ids[i : i + 40]
            while ch:
                try:
                    s, txt = self.h.get("https://export.arxiv.org/api/query", {"id_list": ",".join(ch), "max_results": len(ch)})
                except SourceDown as err:
                    fb = {a: self._arxiv_fallback_one(a) for a in ch}
                    if all(ok for ok, _ in fb.values()):
                        out |= {a: rec for a, (_, rec) in fb.items()}
                        break
                    raise err
                if s == 200:
                    recs = self._atom(txt)
                    out |= {a: next((r for r in recs if r.arxiv == a), None) for a in ch}
                    break
                # 只要有一个编号格式不对，arXiv 就整批拒绝：剔掉它再查其余的，不能当成全都不存在
                m = re.search(r"incorrect id format for ([^\s<]+)", txt)
                if not m or m.group(1) not in ch:
                    fb = {a: self._arxiv_fallback_one(a) for a in ch}
                    if all(ok for ok, _ in fb.values()):
                        out |= {a: rec for a, (_, rec) in fb.items()}
                        break
                    raise SourceDown(f"export.arxiv.org: {s}")
                out[m.group(1)] = None
                ch = [a for a in ch if a != m.group(1)]
        return out

    @staticmethod
    def _atom(txt: str) -> list[Rec]:
        ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
        try:
            root = ET.fromstring(txt)
        except ET.ParseError as e:
            raise SourceDown(f"arxiv 响应无法解析 {e}") from e
        out = []
        for e in root.findall("a:entry", ns):
            t = re.sub(r"\s+", " ", e.findtext("a:title", "", ns)).strip()
            u = e.findtext("a:id", "", ns)
            if t == "Error" or not u:
                continue
            aid = re.sub(r"v\d+$", "", u.split("/abs/")[-1])
            names = [x.findtext("a:name", "", ns) for x in e.findall("a:author", ns)]
            y = e.findtext("a:published", "", ns)[:4]
            why = re.sub(r"\s+", " ", e.findtext("x:comment", "", ns)).strip()
            gone = why if _GONE.search(why) else ""
            if not gone and (
                m := re.match(
                    r"(?i)\s*(?:this (?:paper|article|submission|manuscript) (?:has been |is |was )?withdrawn\b.{0,200})",
                    e.findtext("a:summary", "", ns),
                    re.S,
                )
            ):
                gone = re.sub(r"\s+", " ", m.group(0)).strip()
            out.append(
                Rec(
                    t,
                    [_last(n) for n in names],
                    int(y) if y else None,
                    e.findtext("x:doi", "", ns) or "",
                    aid,
                    "arXiv",
                    f"https://arxiv.org/abs/{aid}",
                    names=names,
                    note=gone,
                )
            )
        return out

    def doi(self, doi: str) -> Rec | None:
        s, txt = self.h.get(
            f"https://api.crossref.org/works/{requests.utils.quote(doi, safe='')}", {"mailto": self.mailto} if self.mailto else None
        )
        if s == 200:
            return self._cr(json.loads(txt)["message"])
        # 非 Crossref 注册机构（DataCite 等）
        s, txt = self.h.get(f"https://doi.org/api/handles/{doi}")
        if s == 200 and json.loads(txt).get("responseCode") == 1:
            try:  # 数据集、软件多登记在 DataCite
                s, txt = self.h.get(f"https://api.datacite.org/dois/{requests.utils.quote(doi, safe='')}")
                a = json.loads(txt)["data"]["attributes"] if s == 200 else {}
                if a.get("titles"):
                    au = [c.get("familyName") or c.get("name") or "" for c in a.get("creators", [])]
                    return Rec(
                        a["titles"][0]["title"],
                        [_last(x) for x in au],
                        a.get("publicationYear"),
                        doi,
                        source="DataCite",
                        url=f"https://doi.org/{doi}",
                        names=[c.get("name", "") for c in a.get("creators", [])],
                    )
            except (SourceDown, KeyError, ValueError):
                pass
            return Rec("", [], None, doi, source="doi.org", url=f"https://doi.org/{doi}")
        return None

    @staticmethod
    def _cr(m) -> Rec:
        t = " ".join(m.get("title") or [])
        if m.get("subtitle") and len(t) < 200:
            t += ": " + " ".join(m["subtitle"])
        au = m.get("author") or m.get("editor") or []
        y = next(
            (
                m[k]["date-parts"][0][0]
                for k in ("published-print", "published", "published-online", "issued", "created")
                if m.get(k, {}).get("date-parts", [[None]])[0][0]
            ),
            None,
        )
        return Rec(
            re.sub(r"<[^>]+>|\s+", " ", t).strip(),
            [norm(a.get("family") or a.get("name") or "") for a in au],
            y,
            m.get("DOI", "").lower(),
            source="Crossref",
            url=m.get("URL", ""),
            names=[f"{a.get('given', '')} {a.get('family', a.get('name', ''))}".strip() for a in au],
            retracted=next(
                (
                    {"date": ((u.get("updated") or {}).get("date-time") or "")[:10], "notice": (u.get("DOI") or "").lower()}
                    for u in m.get("updated-by") or []
                    if u.get("type") == "retraction"
                ),
                None,
            ),
            venue="" if m.get("type") == "posted-content" else html.unescape(" / ".join(m.get("container-title") or [])),
            whole=m.get("type") in ("book", "edited-book", "monograph", "reference-book", "proceedings"),
        )

    # -- 按标题
    def openalex(self, title: str) -> list[Rec]:
        q = re.sub(r"[^\w\s\-]", " ", title)
        q = re.sub(r"\s+", " ", q).strip()[:240]
        s, txt = self.h.get(
            "https://api.openalex.org/works",
            {
                "filter": f"title.search:{q}",
                "per-page": 6,
                "select": "id,doi,title,publication_year,authorships,is_retracted,ids,primary_location",
            }
            | ({"api_key": self.oakey} if self.oakey else {}),
        )
        if s != 200:
            return []
        out = []
        for w in json.loads(txt).get("results", []):
            names = [a["author"].get("display_name") or a.get("raw_author_name") or "" for a in w.get("authorships", [])]
            raw = [a.get("raw_author_name") or "" for a in w.get("authorships", [])]
            out.append(
                Rec(
                    w.get("title") or "",
                    [_last(n) for n in names] + [_last(n) for n in raw if n],
                    w.get("publication_year"),
                    (w.get("doi") or "").replace("https://doi.org/", "").lower(),
                    source="OpenAlex",
                    url=w.get("id", ""),
                    retracted={} if w.get("is_retracted") else None,
                    names=names,
                    venue=_pub(((w.get("primary_location") or {}).get("source") or {}).get("display_name")),
                )
            )
        return out

    def crossref(self, text: str) -> list[Rec]:
        s, txt = self.h.get(
            "https://api.crossref.org/works",
            {
                "query.bibliographic": text[:400],
                "rows": 5,
                "select": "DOI,title,subtitle,author,editor,issued,published,URL,updated-by,container-title,type",
            }
            | ({"mailto": self.mailto} if self.mailto else {}),
        )
        return [self._cr(m) for m in json.loads(txt)["message"]["items"]] if s == 200 else []

    def dblp(self, title: str) -> list[Rec]:
        """本地 DBLP 索引（python -m auditcore.dblp_local dblp.xml.gz）。"""
        if not dblp_local.available():
            raise SourceDown("本地 DBLP 索引未安装")
        return [self._dblp(*r) for r in dblp_local.search(title)]

    @staticmethod
    def _dblp(t, au, y, k) -> Rec:
        st = stream_of(k)
        ax = re.fullmatch(r"journals/corr/abs-(\d{4})-(\d{4,5})", k)
        return Rec(
            t,
            [_last(n) for n in au],
            y,
            arxiv=f"{ax[1]}.{ax[2]}" if ax else "",
            source="DBLP",
            url=f"https://dblp.org/rec/{k}",
            names=au,
            venue=label(st) if st else "",
            stream=st,
        )

    def versions(self, title: str) -> list[Rec]:
        """同一题名在本地 DBLP 里的全部版本（预印本、会议、期刊）；没装索引时返回空。"""
        return [self._dblp(*r) for r in dblp_local.versions(title)] if dblp_local.available() else []

    def renamed(self, surnames: list[str], stream: str, year: int) -> list[Rec]:
        return [self._dblp(*r) for r in dblp_local.by_lead(surnames, stream, year)]

    def venue_covered(self, stream: str, year: int | None) -> bool:
        return dblp_local.available() and dblp_local.covered(stream, year)

    def venue_not_held(self, stream: str, year: int | None) -> bool:
        return dblp_local.available() and dblp_local.not_held(stream, year)

    def venue_names(self, c: Rec) -> list[str]:
        """一条记录的出处全称；DBLP 只给简称时去历届论文集里查。"""
        return (dblp_local.series_titles(c.stream) if c.stream else []) or ([c.venue] if not c.stream or c.stream in BY_STREAM else [])

    def venue_exists(self, name: str) -> bool | None:
        """会议/期刊目录里有没有这个出处；目录没有响应或没装索引时返回 None（不能下结论）。"""
        if not dblp_local.available():
            return None
        if dblp_local.known_venue(name):
            return True
        kw = keywords(name)
        try:
            for url, params, pick in (
                ("https://api.crossref.org/journals", {"query": " ".join(kw), "rows": 5}, lambda m: [m.get("title") or ""]),
                (
                    "https://api.crossref.org/works",
                    {"query.container-title": name[:200], "rows": 5, "select": "container-title,event"},
                    lambda m: (m.get("container-title") or []) + [(m.get("event") or {}).get("name") or ""],
                ),
            ):
                s, txt = self.h.get(url, params | ({"mailto": self.mailto} if self.mailto else {}))
                if s != 200:
                    return None
                for m in json.loads(txt)["message"]["items"]:
                    if any(same_series(name, t) for t in pick(m)):
                        return True
        except (SourceDown, KeyError, ValueError, TypeError):
            return None
        return False

    def europepmc(self, title: str) -> list[Rec]:
        """生物医学文献与预印本（含 PubMed），不需要密钥。"""
        q = re.sub(r"\s+", " ", re.sub(r'["\\]', " ", title)).strip()[:240]
        s, txt = self.h.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            {"query": f'TITLE:"{q}"', "format": "json", "resultType": "lite", "pageSize": 5},
        )
        if s != 200:
            return []
        out = []
        for p in json.loads(txt).get("resultList", {}).get("result", []):
            names = [x.strip(" .") for x in (p.get("authorString") or "").split(",") if x.strip(" .")]
            y = str(p.get("pubYear") or "")
            out.append(
                Rec(
                    html.unescape(re.sub(r"<[^>]+>", "", p.get("title") or "")).rstrip("."),
                    [norm(re.sub(r"\s+[A-Z][A-Z\-]{0,4}$", "", n)) for n in names],
                    int(y) if y.isdigit() else None,
                    (p.get("doi") or "").lower(),
                    source="EuropePMC",
                    url=f"https://europepmc.org/article/{p.get('source')}/{p.get('id')}",
                    retracted={} if "retracted publication" in (p.get("pubType") or "").lower() else None,
                    names=names,
                    venue=p.get("journalTitle") or "",
                )
            )
        return out

    def datacite(self, title: str) -> list[Rec]:
        """Zenodo、Figshare、学位论文库等登记的软件、数据集和报告，不需要密钥。"""
        q = re.sub(r"\s+", " ", re.sub(r'["\\]', " ", title)).strip()[:240]
        s, txt = self.h.get(
            "https://api.datacite.org/dois",
            {
                "query": f'titles.title:"{q}"',
                "page[size]": 5,
                "fields[dois]": "titles,creators,publicationYear,publisher,doi,url",
                "disable-facets": "true",  # 不算分面统计，快一半左右
            },
            tries=1,  # 只补正面证据，超时不值得再等一轮
        )
        if s != 200:
            return []
        out = []
        for d in json.loads(txt).get("data", []):
            a = d["attributes"]
            au = [c.get("familyName") or c.get("name") or "" for c in a.get("creators") or []]
            out.append(
                Rec(
                    ((a.get("titles") or [{}])[0]).get("title") or "",
                    [_last(x) for x in au],
                    a.get("publicationYear"),
                    (a.get("doi") or "").lower(),
                    source="DataCite",
                    url=f"https://doi.org/{a.get('doi', '')}",
                    names=[
                        " ".join(x for x in (c.get("givenName"), c.get("familyName")) if x) or c.get("name", "")
                        for c in a.get("creators") or []
                    ],
                )
            )
        return out

    def openlibrary(self, title: str, author: str = "") -> list[Rec]:
        """图书目录，不需要密钥。学术库多半不收教材和专著。"""
        q = {
            "title": re.split(r"[:(]", title)[0].strip()[:150],
            "fields": "key,title,author_name,first_publish_year,publish_year,publisher",
            "limit": 5,
        } | ({"author": author} if author else {})
        s, txt = self.h.get("https://openlibrary.org/search.json", q)
        if s != 200:
            return []
        out = []
        for d in json.loads(txt).get("docs", []):
            names = d.get("author_name") or []
            t = d.get("title") or ""
            out.append(
                Rec(
                    title if norm(re.split(r"[:(]", title)[0]) == norm(t) else t,
                    [_last(n) for n in names],
                    d.get("first_publish_year"),
                    source="OpenLibrary",
                    url="https://openlibrary.org" + d.get("key", ""),
                    names=names,
                )
            )
        return out

    def openreview(self, title: str) -> list[Rec]:
        s, txt = self.h.get("https://api2.openreview.net/notes/search", {"term": norm(title)[:200], "limit": 5, "content": "title"})
        if s != 200:
            return []
        out = []
        for n in json.loads(txt).get("notes", []):
            c = n.get("content", {})
            val = lambda k: (c.get(k) or {}).get("value") if isinstance(c.get(k), dict) else c.get(k)  # noqa: E731
            names = [x if isinstance(x, str) else str(x.get("fullname") or x.get("name") or "") for x in (val("authors") or [])]
            names = [x for x in names if x.strip()]
            ts = n.get("pdate") or n.get("cdate") or 0
            out.append(
                Rec(
                    val("title") or "",
                    [_last(x) for x in names],
                    time.gmtime(ts / 1000).tm_year if ts else None,
                    source="OpenReview",
                    url=f"https://openreview.net/forum?id={n.get('forum', '')}",
                    names=names,
                )
            )
        return out

    def arxiv_title(self, title: str, author: str = "") -> list[Rec]:
        # arXiv 检索会把停用词当成“必须命中却没有索引”，带上就返回 0 条
        w = [x for x in dict.fromkeys(norm(title).split()) if len(x) > 2 and x not in STOP and x.isascii()][:10]
        if not w:
            return []
        q = " AND ".join(f"ti:{x}" for x in w)
        if author.isascii() and len(author) > 2 and author.isalpha():  # 题名被改过时，靠一作 + 部分词找回原文
            q = f"({q}) OR (au:{author} AND ({' OR '.join('ti:' + x for x in sorted(w, key=len, reverse=True)[:6])}))"
        _, txt = self.h.get("https://export.arxiv.org/api/query", {"search_query": q, "max_results": 10})
        return self._atom(txt)

    def s2(self, title: str) -> list[Rec]:
        s, txt = self.h.get(
            "https://api.semanticscholar.org/graph/v1/paper/search/match",
            {"query": title[:250], "fields": "title,authors,year,externalIds,url,venue"},
            headers={"x-api-key": self.s2key} if self.s2key else None,
            tries=2,
        )
        if s != 200:
            return []
        out = []
        for p in json.loads(txt).get("data", []):
            names = [a.get("name") or "" for a in p.get("authors", [])]
            e = p.get("externalIds") or {}
            out.append(
                Rec(
                    p.get("title") or "",
                    [_last(n) for n in names],
                    p.get("year"),
                    (e.get("DOI") or "").lower(),
                    e.get("ArXiv", ""),
                    "SemanticScholar",
                    p.get("url", ""),
                    names=names,
                    venue=_pub(p.get("venue")),
                )
            )
        return out

    @staticmethod
    def _hf_hub_rec(item: dict, kind: str = "models") -> Rec | None:
        repo_id = str(item.get("id") or item.get("modelId") or "").strip()
        if not repo_id:
            return None
        owner = str(item.get("author") or (repo_id.split("/")[0] if "/" in repo_id else "")).strip()
        slug = repo_id.split("/")[-1]
        ts = str(item.get("createdAt") or item.get("lastModified") or "")[:4]
        year = int(ts) if ts.isdigit() else None
        aid = ""
        for tag in item.get("tags") or []:
            m = re.fullmatch(r"arxiv:(\d{4}\.\d{4,5})", str(tag).strip(), re.I)
            if m:
                aid = m.group(1)
                break
        prefix = "datasets/" if kind == "datasets" else ("spaces/" if kind == "spaces" else "")
        return Rec(
            slug,
            [_last(owner)] if owner else [],
            year,
            arxiv=aid,
            source="HuggingFace",
            url=f"https://huggingface.co/{prefix}{repo_id}",
            names=[owner] if owner else [],
        )

    @staticmethod
    def _hf_paper_rec(item: dict) -> Rec | None:
        p = item.get("paper") if isinstance(item.get("paper"), dict) else item
        pid = str(p.get("id") or "").strip()
        title = str(p.get("title") or item.get("title") or "").strip()
        if not title:
            return None
        names = []
        for a in p.get("authors") or []:
            n = str(a.get("name") or (a.get("user") or {}).get("fullname") or "").strip()
            if n:
                names.append(n)
        pub = str(p.get("publishedAt") or "")[:4]
        aid = pid if re.fullmatch(r"\d{4}\.\d{4,5}", pid) else ""
        return Rec(
            title,
            [_last(n) for n in names],
            int(pub) if pub.isdigit() else None,
            arxiv=aid,
            source="HuggingFace(Papers)",
            url=f"https://huggingface.co/papers/{pid}" if pid else "",
            names=names,
        )

    def huggingface(self, title: str, raw: str = "", url: str = "") -> list[Rec]:
        """检索 Hugging Face Hub（Models / Datasets / Papers）。"""
        out: list[Rec] = []
        seen: set[str] = set()

        def add(rec: Rec | None) -> None:
            if rec and rec.title:
                key = f"{rec.source}|{rec.url}|{norm(rec.title)}"
                if key not in seen:
                    seen.add(key)
                    out.append(rec)

        # 1. 若已知 huggingface.co / hf.co URL，先直查对应实体
        m_url = re.search(r"https?://(?:www\.)?(?:huggingface\.co|hf\.co)/([^\s?#]+)", url or raw, re.I)
        if m_url:
            parts = [p for p in m_url.group(1).strip("/").split("/") if p]
            if len(parts) >= 2 and parts[0].lower() == "papers" and re.fullmatch(r"\d{4}\.\d{4,5}", parts[1]):
                s, txt = self.h.get(f"https://huggingface.co/api/papers/{parts[1]}")
                if s == 200:
                    add(self._hf_paper_rec(json.loads(txt)))
            elif len(parts) >= 3 and parts[0].lower() in ("datasets", "spaces"):
                kind = parts[0].lower()
                s, txt = self.h.get(f"https://huggingface.co/api/{kind}/{parts[1]}/{parts[2]}")
                if s == 200:
                    add(self._hf_hub_rec(json.loads(txt), kind))
            elif len(parts) >= 2 and parts[0].lower() not in (
                "blog",
                "docs",
                "learn",
                "models",
                "datasets",
                "papers",
                "spaces",
                "collections",
                "organizations",
            ):
                for kind in ("models", "datasets"):
                    s, txt = self.h.get(f"https://huggingface.co/api/{kind}/{parts[0]}/{parts[1]}")
                    if s == 200:
                        add(self._hf_hub_rec(json.loads(txt), kind))
                        break

        # 2. 按清洗后的标题搜 Models / Datasets
        q = hf_clean_title(title)[:160]
        if q and len(norm(q)) >= 3:
            s, txt = self.h.get("https://huggingface.co/api/models", {"search": q, "limit": 5})
            if s == 200:
                for it in json.loads(txt):
                    add(self._hf_hub_rec(it, "models"))
            if "dataset" in (raw or "").lower() or not out:
                s, txt = self.h.get("https://huggingface.co/api/datasets", {"search": q, "limit": 5})
                if s == 200:
                    for it in json.loads(txt):
                        add(self._hf_hub_rec(it, "datasets"))

        # 3. 若未命中且像论文标题，补充检索 Hugging Face Papers
        if not out and len(norm(title).split()) >= 3:
            s, txt = self.h.get("https://huggingface.co/api/papers/search", {"q": title[:200], "limit": 5})
            if s == 200:
                for it in json.loads(txt):
                    add(self._hf_paper_rec(it))

        return out

    def author_works(self, author_surname: str, year: int | None = None, title_hint: str = "") -> list[Rec]:
        """按第一作者姓氏和大致年份查真实论文，帮助识别“真作者配假标题”。"""
        sn = norm(author_surname)
        if not sn or len(sn) < 2:
            return []
        sn_tok = sn.split()[-1]
        kw = " ".join(w for w in norm(title_hint).split() if len(w) > 3 and w not in STOP)[:60]
        cands: list[Rec] = []
        try:
            if dblp_local.available():
                cands += self.dblp(f"{sn} {kw}".strip())
        except (SourceDown, KeyError, ValueError, TypeError):
            pass
        try:
            q = " ".join(x for x in (sn, str(year) if year else "", kw) if x)
            s, txt = self.h.get(
                "https://api.openalex.org/works",
                {"search": q[:200], "per-page": 10, "select": "id,doi,title,publication_year,authorships,is_retracted,ids"}
                | ({"api_key": self.oakey} if self.oakey else {}),
            )
            if s == 200:
                for w in json.loads(txt).get("results", []):
                    names = [a["author"].get("display_name") or a.get("raw_author_name") or "" for a in w.get("authorships", [])]
                    raw = [a.get("raw_author_name") or "" for a in w.get("authorships", [])]
                    cands.append(
                        Rec(
                            w.get("title") or "",
                            [_last(n) for n in names] + [_last(n) for n in raw if n],
                            w.get("publication_year"),
                            (w.get("doi") or "").replace("https://doi.org/", "").lower(),
                            source="OpenAlex",
                            url=w.get("id", ""),
                            retracted={} if w.get("is_retracted") else None,
                            names=names,
                        )
                    )
        except (SourceDown, KeyError, ValueError, TypeError):
            pass
        try:
            s, txt = self.h.get(
                "https://api.crossref.org/works",
                {
                    "query.author": sn,
                    "rows": 8,
                    "select": "DOI,title,subtitle,author,editor,issued,published,URL,updated-by,container-title,type",
                }
                | ({"mailto": self.mailto} if self.mailto else {}),
            )
            if s == 200:
                cands += [self._cr(m) for m in json.loads(txt)["message"]["items"]]
        except (SourceDown, KeyError, ValueError, TypeError):
            pass
        seen, out = set(), []
        for c in cands:
            if not c.title:
                continue
            if not any(sn == a or sn_tok == a.split()[-1] for a in c.authors if a):
                continue
            if year and c.year and abs(c.year - year) > 2:
                continue
            key = norm(c.title)[:60]
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
            if len(out) >= 6:
                break
        return out


STOP = set(
    "a an the of on in to for with and or by from via as at is are be can do does how what when why not no it its their your our we you using use towards toward "
    "into over under without within between through beyond than that this these those all".split()
)


def title_diff(cited: str, true: str) -> list[str]:
    """引用题名里有、真实题名里没有的实词（容忍拼写变体、连写、省略副标题）。"""
    from rapidfuzz.distance import Levenshtein

    A, B = norm(cited).split(), norm(true).split()
    jb = "".join(B)
    out = []
    for i, w in enumerate(A):
        if len(w) < 4 or w in STOP or w in jb or w.rstrip("s") in jb:
            continue
        if any(
            len(x) > 3 and (Levenshtein.distance(w, x) <= (1 if len(w) < 7 else 2) or x[:5] == w[:5] and abs(len(x) - len(w)) <= 4)
            for x in B
        ):
            continue
        if (A[i - 1] if i else "") + w in jb or w + (A[i + 1] if i + 1 < len(A) else "") in jb:
            continue
        out.append(w)
    return out


_NEG = {"non", "not", "no", "without", "un", "never"}


def title_flip(cited: str, true: str) -> str:
    """字面几乎一样、意思却变了的改动：否定词增删，或两处关键词对调。"""
    A, B = norm(cited).split(), norm(true).split()
    na, nb = sorted(w for w in A if w in _NEG), sorted(w for w in B if w in _NEG)
    ja, jb = "".join(A), "".join(B)
    if na != nb and ja != jb and abs(len(A) - len(B)) <= 2:  # 题名完整可比时才判断，省略副标题的不算
        return f"否定词不一致（引用：{'/'.join(na) or '无'}；原题：{'/'.join(nb) or '无'}）"
    ca, cb = ([w.rstrip("s") for w in X if len(w) > 3 and w not in STOP] for X in (A, B))
    if ca != cb and len(ca) >= 4 and sorted(ca) == sorted(cb):
        sw = [w for w, v in zip(ca, cb) if w != v]
        if len(sw) == 2:
            return f"关键词位置对调：{sw[0]} ↔ {sw[1]}"
    return ""


def title_sim(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    s = fuzz.ratio(a, b)
    # 省略副标题
    short, long = sorted((a, b), key=len)
    if len(short.split()) >= 4 and long.startswith(short):
        s = max(s, 95)
    # 断词/空格差异
    s = max(s, fuzz.ratio(a.replace(" ", ""), b.replace(" ", "")))
    return s
