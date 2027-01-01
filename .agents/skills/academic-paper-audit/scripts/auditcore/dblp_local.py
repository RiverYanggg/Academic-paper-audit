"""DBLP 本地索引：由官方 dump（https://dblp.org/xml/dblp.xml.gz，CC0）构建，约 800 万条。

好处：不受在线接口限流影响、毫秒级、并且不会把未发表论文的引用列表发给任何第三方。
"""

from __future__ import annotations

import gzip
import hashlib
import html
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

import requests

from .refs import norm
from .venues import STREAMS, keywords, same_series

URL = "https://dblp.org/xml/dblp.xml.gz"
DEFAULT = Path(os.environ.get("PAPER_AUDIT_HOME") or "~/.cache/academic-paper-audit").expanduser() / "dblp.sqlite"
TYPES = ("article", "inproceedings", "proceedings", "book", "incollection", "phdthesis", "mastersthesis", "data")
NEED_GB = 5  # 压缩包 1.1 GB 加索引 3.3 GB，实测最多占 4.2 GB
_local = threading.local()


def fetch(folder: Path, progress=print) -> Path:
    """下载官方当天的 dblp.xml.gz：中断后接着下，下完按官方 md5 校验。"""
    headers = {"User-Agent": "preflight-citation-checker/0.1", "Accept-Encoding": "identity"}
    r = requests.get(URL + ".md5", headers=headers, timeout=30)
    r.raise_for_status()
    want = r.text.split()[0].lower()
    part = folder / f".dblp-{want}.part"
    for old in folder.glob(".dblp-*.part"):  # 以前没下完的旧版本
        if old != part:
            old.unlink()
    have, total, idle, shown = part.stat().st_size if part.exists() else 0, 0, 0, -1
    while not total or have < total:
        before = have
        try:
            with requests.get(URL, headers=headers | ({"Range": f"bytes={have}-"} if have else {}), stream=True, timeout=(15, 60)) as r:
                if r.status_code == 416:  # 已经下完
                    break
                r.raise_for_status()
                if r.status_code != 206:
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                with part.open("ab" if have else "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        have += len(chunk)
                        if total and (pct := have * 100 // total) // 5 != shown:
                            shown = pct // 5
                            progress(f"  {pct}% of {total / 1e9:.1f} GB")
            if not total:  # 没有给出长度，只能靠校验值判断
                break
        except requests.RequestException as e:
            idle = 0 if have > before else idle + 1
            if idle >= 5:
                raise
            progress(f"  connection lost ({type(e).__name__}), continuing")
            time.sleep(3 * (idle + 1))
    with part.open("rb") as f:
        got = hashlib.file_digest(f, "md5").hexdigest()
    if got != want:
        part.unlink()
        raise ValueError("the downloaded file does not match its checksum")
    return part


def install(out: Path = DEFAULT, progress=print) -> int:
    """下载官方最新数据并建索引；建好才替换旧索引，期间照常可用。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    if (free := shutil.disk_usage(out.parent).free / 1e9) < NEED_GB:
        raise OSError(f"{out.parent} has {free:.1f} GB free, about {NEED_GB} GB are needed")
    progress(f"Downloading {URL}")
    try:
        src = fetch(out.parent, progress)
    except ValueError:  # 官方每天重建，下载途中可能正好换了新文件
        progress("The file changed during the download, starting again")
        src = fetch(out.parent, progress)
    progress("Building the index")
    n = build(src, out, progress)
    src.unlink()
    return n


def _records(fp):
    """逐条产出原始 XML 片段。dblp.xml 每个字段一行，用文本切分比 DTD 解析稳健得多。"""
    start = re.compile(r"<(" + "|".join(TYPES) + r")\s[^>]*key=\"([^\"]+)\"")
    buf, key, typ = [], None, None
    for line in fp:
        while line:
            if key is None:
                m = start.search(line)
                if not m:
                    break
                typ, key = m.group(1), m.group(2)
                buf, line = [], line[m.end() :]
            end = line.find(f"</{typ}>")
            if end < 0:
                buf.append(line)
                break
            buf.append(line[:end])
            yield key, "".join(buf)
            line = line[end + len(typ) + 3 :]
            key = None


def build(src: Path, out: Path = DEFAULT, progress=print) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    try:
        n = _build(src, tmp, progress)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    build_aux(out)
    return n


def _build(src: Path, tmp: Path, progress) -> int:
    db = sqlite3.connect(tmp)
    db.executescript("""pragma journal_mode=off; pragma synchronous=off;
        create table pub(id integer primary key, nt text, title text, authors text, year int, key text);
        create virtual table ft using fts5(nt, content='', detail='none', columnsize=0);""")
    tag = re.compile(r"<(author|editor|title|year)(?:\s[^>]*)?>(.*?)</\1>", re.S)
    n, A, B = 0, [], []
    with gzip.open(src, "rt", encoding="iso-8859-1") as fp:
        for key, x in _records(fp):
            au, ti, yr, ed = [], "", None, []
            for t, v in tag.findall(x):
                v = html.unescape(re.sub(r"</?(?:i|sub|sup|tt|ref)[^>]*>", "", v)).strip()
                if t == "author":
                    au.append(re.sub(r"\s+\d{4}$", "", v))
                elif t == "editor":
                    ed.append(re.sub(r"\s+\d{4}$", "", v))
                elif t == "title":
                    ti = re.sub(r"\s+", " ", v).rstrip(".")
                elif t == "year" and v.isdigit():
                    yr = int(v)
            nt = norm(ti)
            if not nt or nt == "home page":
                continue
            n += 1
            A.append((n, nt, ti, ";".join((au or ed)[:80]), yr, key))
            B.append((n, nt))
            if len(A) >= 50000:
                db.executemany("insert into pub values(?,?,?,?,?,?)", A)
                db.executemany("insert into ft(rowid,nt) values(?,?)", B)
                A, B = [], []
                if n % 1000000 == 0:
                    progress(f"  {n:,} records")
    db.executemany("insert into pub values(?,?,?,?,?,?)", A)
    db.executemany("insert into ft(rowid,nt) values(?,?)", B)
    db.execute("create index i_nt on pub(nt)")
    db.execute("insert into ft(ft) values('optimize')")
    db.commit()
    db.close()
    return n


def available(path: Path | None = None) -> bool:
    return (path or DEFAULT).exists()


def _db(path: Path):
    st = path.stat()
    stamp = (path, st.st_ino, st.st_mtime_ns)  # 核查途中更新了索引就重新打开：出处索引里的编号只对得上同一版
    c = getattr(_local, "db", None)
    if c is None or getattr(_local, "db_stamp", None) != stamp:
        c = _local.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        _local.db_stamp = stamp
    return c


def search(title: str, path: Path | None = None, limit: int = 12) -> list[tuple]:
    """返回 (title, [authors], year, key)。先精确，再用最有区分度的词做全文检索。"""
    from rapidfuzz import fuzz

    db = _db(path or DEFAULT)
    nt = norm(title)
    rows = db.execute("select title,authors,year,key from pub where nt=? limit 20", (nt,)).fetchall()
    if not rows:
        w = [
            x
            for x in dict.fromkeys(nt.split())
            if len(x) >= 3
            and x
            not in {
                "the",
                "and",
                "for",
                "with",
                "from",
                "via",
                "using",
                "based",
                "towards",
                "toward",
                "are",
                "can",
                "learning",
                "model",
                "models",
            }
        ]
        w = sorted(w, key=len, reverse=True)[:7]
        tried = []
        if len(w) >= 2:
            tried.append(w)
            tried += [w[:i] + w[i + 1 :] for i in range(len(w))] if len(w) >= 4 else []
        # 连字符差异：pre-training ↔ pretraining
        aw = nt.split()
        qs = [" AND ".join(f'"{x}"' for x in q) for q in tried]
        for a, b in zip(aw, aw[1:]):
            rest = [x for x in w if x not in (a, b)][:4]
            if len(a) <= 6 and len(a + b) >= 6 and rest:
                qs.append(" AND ".join(f'"{x}"' for x in [a + b] + rest))
        ids: set[int] = set()
        for q in qs:
            try:
                ids |= {r[0] for r in db.execute("select rowid from ft where ft match ? limit 300", (q,))}
            except sqlite3.OperationalError:
                continue
            if len(ids) > 1500:
                break
        cand = []
        ids_l = list(ids)
        for i in range(0, len(ids_l), 500):
            ch = ids_l[i : i + 500]
            cand += db.execute(f"select nt,title,authors,year,key from pub where id in ({','.join('?' * len(ch))})", ch).fetchall()
        cand.sort(key=lambda r: -fuzz.ratio(nt, r[0]))
        rows = [r[1:] for r in cand[:limit]]
    return [(t, a.split(";") if a else [], y, k) for t, a, y, k in rows]


# ------------------------------------------------------------- 出处索引（旁路文件，不改动主索引）
_aux_lock = threading.Lock()


def _aux_path(path: Path) -> Path:
    return path.with_name(path.stem + "_venues.sqlite")


def _stamp(path: Path) -> str:
    st = path.stat()
    return f"2|{st.st_size}|{int(st.st_mtime)}"


def build_aux(path: Path | None = None) -> Path:
    """扫一遍主索引（约半分钟），记下：各会议每年收了多少篇、主要会议每篇的第一作者、历届论文集名称。"""
    path = path or DEFAULT
    out = _aux_path(path)
    tmp = out.with_suffix(f".{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    try:
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        db = sqlite3.connect(tmp)
        db.executescript("""pragma journal_mode=off; pragma synchronous=off;
            create table meta(stamp text); create table stream(stream text, year int, n int, primary key(stream, year));
            create table lead(sn text, stream text, year int, id int); create table series(id integer primary key, stream text, nt text);
            create virtual table sft using fts5(nt, content='', detail='none', columnsize=0);""")
        major, cnt, lead, names = set(STREAMS), {}, [], {}
        for i, key, year, authors, title in src.execute("select id,key,year,authors,title from pub"):
            a = key.split("/")
            if len(a) < 3 or a[0] not in ("conf", "journals"):
                continue
            st = f"{a[0]}/{a[1]}"
            if a[0] == "conf" and re.match(r"(19|20)\d\d", a[-1]):  # 论文集本身，如 conf/cvpr/2023
                names[st, norm(title)] = None
                continue
            cnt[st, year] = cnt.get((st, year), 0) + 1
            if st in major and authors:
                lead.append((norm(authors.split(";", 1)[0]).split(" ")[-1], st, year, i))
        db.executemany("insert into stream values(?,?,?)", ((s, y, n) for (s, y), n in cnt.items() if y))
        db.executemany("insert into lead values(?,?,?,?)", lead)
        db.executemany("insert into series values(?,?,?)", ((i, s, t) for i, (s, t) in enumerate(names, 1)))
        db.execute("insert into sft(rowid,nt) select id,nt from series")
        db.execute("create index i_series on series(stream)")
        db.execute("create index i_lead on lead(sn, stream)")
        db.execute("insert into meta values(?)", (_stamp(path),))
        db.commit()
        db.close()
        src.close()
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def _aux(path: Path | None = None):
    """主索引更新后自动重建。"""
    path = path or DEFAULT
    out, stamp = _aux_path(path), _stamp(path)
    c = getattr(_local, "aux", None)
    if c is not None and _local.aux_stamp == (out, stamp):
        return c
    with _aux_lock:
        ok = False
        if out.exists():
            try:
                with sqlite3.connect(f"file:{out}?mode=ro", uri=True) as t:
                    ok = t.execute("select stamp from meta").fetchone() == (stamp,)
            except sqlite3.Error:
                ok = False
        if not ok:
            build_aux(path)
    c = _local.aux = sqlite3.connect(f"file:{out}?mode=ro", uri=True, check_same_thread=False)
    _local.aux_stamp = (out, stamp)
    return c


def versions(title: str, path: Path | None = None) -> list[tuple]:
    """题名完全相同（忽略大小写和标点）的所有记录：预印本、会议版、期刊版。"""
    rows = _db(path or DEFAULT).execute("select title,authors,year,key from pub where nt=? limit 30", (norm(title),)).fetchall()
    return [(t, a.split(";") if a else [], y, k) for t, a, y, k in rows]


def _per_year(stream: str, year: int, path: Path | None) -> dict[int, int]:
    return dict(
        _aux(path).execute("select year,n from stream where stream=? and year between ? and ?", (stream, year - 3, year + 1)).fetchall()
    )


def covered(stream: str, year: int | None, path: Path | None = None) -> bool:
    """这个会议这一年是否收全了。没有收全就不能说“当年论文集里没有这篇”。只和往年比：会议规模逐年在涨。"""
    if not year:
        return False
    n = _per_year(stream, year, path)
    before = max((v for y, v in n.items() if y < year), default=0)
    return n.get(year, 0) >= max(40, 0.6 * before if stream.startswith("conf/") else 0)


def not_held(stream: str, year: int | None, path: Path | None = None) -> bool:
    """隔年举办的会议（ECCV、ICCV、NAACL）在前后两年都收全、这一年却几乎没有：当年没有这一届。"""
    if not year or not stream.startswith("conf/"):
        return False
    n = _per_year(stream, year, path)
    a, b = n.get(year - 1, 0), n.get(year + 1, 0)
    return min(a, b) >= 100 and n.get(year, 0) <= 0.05 * min(a, b)


def by_lead(surnames: list[str], stream: str, year: int, path: Path | None = None) -> list[tuple]:
    """某会议前后一年里，第一作者姓氏在名单中的论文；用来认出正式发表时改过题名的文章。"""
    q = [s for s in dict.fromkeys(surnames) if s][:12]
    if not q:
        return []
    ids = [
        r[0]
        for r in _aux(path).execute(
            f"select id from lead where stream=? and year between ? and ? and sn in ({','.join('?' * len(q))}) limit 900",
            (stream, year - 1, year + 1, *q),
        )
    ]
    rows = (
        _db(path or DEFAULT).execute(f"select title,authors,year,key from pub where id in ({','.join('?' * len(ids))})", ids).fetchall()
        if ids
        else []
    )
    return [(t, a.split(";") if a else [], y, k) for t, a, y, k in rows]


def known_venue(name: str, path: Path | None = None) -> bool:
    """历届论文集里有没有这个系列的会议。"""
    w = keywords(name)
    if not w:
        return True
    q = " AND ".join(f'"{x}"' for x in w[:8])
    ids = "select rowid from sft where sft match ? limit 3000"
    return any(same_series(name, nt) for (nt,) in _aux(path).execute(f"select nt from series where id in ({ids})", (q,)))


def series_titles(stream: str, path: Path | None = None) -> list[str]:
    """某个会议历届论文集的全称；期刊没有。"""
    return [r[0] for r in _aux(path).execute("select nt from series where stream=? order by id desc limit 12", (stream,))]


def main(argv: list[str]) -> int:
    """不带参数时下载官方最新数据；也可以给一个已经下载好的 dblp.xml.gz。"""
    if argv and (argv[0].startswith("-") or len(argv) > 1):
        print(
            "Usage: preflight dblp [dblp.xml.gz]\n\nDownload the latest DBLP data and build the local index, or build it from a file you have."
        )
        return 0 if argv[0] in ("-h", "--help") else 2
    say = lambda s: print(s, flush=True)  # noqa: E731
    try:
        n = build(Path(argv[0]), progress=say) if argv else install(progress=say)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command to continue.", file=sys.stderr)
        return 130
    except (OSError, ValueError, EOFError, sqlite3.Error) as e:  # 网络错误也是 OSError
        print(f"Could not install the DBLP index: {e}\nRun the same command to try again.", file=sys.stderr)
        return 1
    print(f"{n:,} records in {DEFAULT}")
    return 0


if __name__ == "__main__":  # python -m auditcore.dblp_local [dblp.xml.gz]
    raise SystemExit(main(sys.argv[1:]))
