"""文献库都没有收录时，核对一个网页是不是这篇文献自己的页面。

网址由调用方用 AI 搜索得到，AI 说“找到了”不算数：网页由这里打开，题名和作者都对得上才算查到；
只在正文或别人的参考文献表里出现的不算。结果只会降低提醒的级别，不会删掉提醒。
"""

from __future__ import annotations

import html
import ipaddress
import re
import socket
import time
from urllib.parse import urljoin, urlsplit

import requests
from rapidfuzz import fuzz

from .biblio import UA
from .refs import Ref, join_accents, norm

_FAKE_IP = ipaddress.ip_network("198.18.0.0/15")  # 代理软件的 fake-ip，不是内网
_BOT = re.compile(rb"(?i)not a bot|just a moment\.\.\.|are you a robot|cf-challenge|captcha")
_REFS = re.compile(r"(?im)^\s*(?:references|literature cited|bibliography|literatur)\s*:?\s*$")
_TITLE_META = re.compile(r"(?i)[\"'](?:citation_title|dc\.title|og:title|twitter:title)[\"']")


def _public(host: str | None) -> bool:
    """网址来自网上的内容，不能借它访问本机和内网。"""
    try:
        ips = {ipaddress.ip_address(x[4][0].split("%")[0]) for x in socket.getaddrinfo(host or "", None)}
    except (OSError, ValueError):
        return False
    return bool(ips) and all(i.is_global or i in _FAKE_IP for i in ips)


def fetch(url: str) -> tuple[str, bytes] | None:
    """返回 (类型, 内容)；打不开返回 None。每次跳转都重新检查地址。"""
    try:
        for _ in range(6):
            u = urlsplit(url)
            if u.scheme not in ("http", "https") or not _public(u.hostname):
                return None
            with requests.get(url, timeout=20, stream=True, allow_redirects=False, headers={"User-Agent": UA}) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers["Location"])
                    continue
                if r.status_code != 200:
                    return None
                body, t0 = b"", time.time()
                for c in r.iter_content(65536):
                    body += c
                    if len(body) > 15_000_000 or time.time() - t0 > 40:
                        break
                if len(body) < 60_000 and _BOT.search(body):  # 网站要求人机验证：不绕过，交给人点开
                    return None
                return r.headers.get("Content-Type", "").lower(), body
    except (requests.RequestException, ValueError):
        pass
    return None


def _pdf_head(body: bytes) -> str:
    import pymupdf

    with pymupdf.open(stream=body, filetype="pdf") as d:
        t = "\n".join(d[i].get_text() for i in range(min(2, len(d))))
    return _REFS.split(re.sub(r"-\n(?=[a-z])", "", t))[0]


def match(r: Ref, kind: str, body: bytes) -> str:
    """found 是这篇文献自己的页面；listed 只是提到了它；空串表示不相干。"""
    title = norm(r.title)
    if len(title) < 12 or len(title.split()) < 2:
        return ""
    names = [a.split()[-1] for a in r.authors if a.split() and len(a.split()[-1]) > 1]
    if body[:5] == b"%PDF-" or "pdf" in kind:
        try:
            text = norm(join_accents(_pdf_head(body)))
        except Exception:  # 损坏或加密的 PDF
            return ""
        heads, whole = [text], text
    else:

        def plain(s: str) -> str:
            return norm(html.unescape(re.sub(r"<[^>]+>", " ", s)))

        page = body.decode("utf-8", "replace")
        whole = plain(page)  # 作者名有时只在页面脚本的数据里
        page = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page)
        metas = [m for m in re.findall(r"(?is)<meta\b[^>]*>", page) if _TITLE_META.search(m)]
        heads = [plain(c) for m in metas for c in re.findall(r"(?is)content\s*=\s*\"([^\"]*)\"", m)]
        heads += [plain(x) for x in re.findall(r"(?is)<(?:title|h[1-3])\b[^>]*>(.*?)</(?:title|h[1-3])>", page)]
        text = plain(page)

    def has(s: str) -> bool:
        return title in s or len(s) >= len(title) and fuzz.partial_ratio(title, s) >= 95

    words = set(whole.split()) | set(text.split())
    who = sum(n in words for n in names) / len(names) if names else 0
    if who >= 0.5 and any(has(h) for h in heads):
        return "found"
    return "listed" if has(text) else ""


def describe(w: dict) -> str:
    by, url = w.get("by", ""), w.get("url", "")
    return {
        "found": f"上网查到了这篇文献自己的页面，题名和作者都对得上（{by} 搜索，程序已打开核对）：{url}",
        "listed": f"上网只找到提到它的网页，不能证明文献存在（{by} 搜索）：{url}",
        "unread": f"上网找到一个可能的页面，但网站不让程序打开，请人工点开确认（{by} 搜索）：{url}",
        "none": f"上网也没有找到这篇文献自己的页面（{by} 搜索）。没有找到仍不能证明文献不存在。",
        "unavailable": "没有上网查：本机没有可用的 AI 搜索（没有登录或额度用完）。",
        "skipped": "没有上网查：超出一次的条数或时间上限。",
    }[w["status"]]


def apply(f: dict, w: dict) -> dict:
    """把结果写进一条“检索不到”的发现（字典形式）。查到了只降级，仍由人点开确认。"""
    f = f | {"evidence": f["evidence"] + "\n" + describe(w), "data": f["data"] | {"web": w}}
    if w["status"] != "found":
        return f
    bad_id = "编号" in f["title"].partition("：")[0]  # 文献是真的，但编号仍然是错的
    return f | {
        "title": "文献库没有收录，上网查到了原文页面" + ("，但编号对不上" if bad_id else "") + "：" + f["title"].partition("：")[2],
        "severity": "MEDIUM" if bad_id else "LOW",
        "severity_zh": "需核对" if bad_id else "轻微",
        "action": "点开链接确认是同一篇" + ("，并更正编号。" if bad_id else "，建议在文献条目里附上链接。"),
        "data": f["data"] | {"verdict": "web_found"},
    }
