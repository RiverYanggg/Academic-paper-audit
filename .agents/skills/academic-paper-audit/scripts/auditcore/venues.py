"""会议与期刊名归一：把“CVPR”“Proc. IEEE Conf. on Computer Vision and Pattern Recognition”认成同一个出处。

出处写法千变万化，认不出时一律返回空集，由调用方弃权；这里绝不猜。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .refs import norm


@dataclass(frozen=True)
class Venue:
    id: str
    name: str  # 报告里显示的名字
    stream: str  # DBLP 里的位置，如 conf/cvpr
    acronym: str = ""  # 区分大小写的缩写（正则）
    full: str = ""  # 全称（正则，匹配 norm() 之后的文本）


_T = [
    # 机器学习与人工智能
    (
        "nips",
        "NeurIPS",
        "conf/nips",
        r"NeurIPS|NIPS|NEURIPS",
        r"(?:advances in|conference on|annual conference on) neural information processing systems?|^neural information processing systems",
    ),
    (
        "icml",
        "ICML",
        "conf/icml",
        r"ICML",
        r"(?<!asian )(?<!european )(?<!joint )(?:international )conference on machine learning(?! and| for| applications| technolog| models)",
    ),
    ("iclr", "ICLR", "conf/iclr", r"ICLR", r"conference on learning representations?"),
    (
        "aaai",
        "AAAI",
        "conf/aaai",
        r"AAAI(?!(?i:[ -]?(?:press|/acm|spring|fall|summer|symposi|workshop)))",
        r"aaai conference on artificial intelligence(?! and interactive)|national conference on artificial intelligence",
    ),
    ("ijcai", "IJCAI", "conf/ijcai", r"IJCAI(?:-ECAI)?", r"international joint conferences? on artificial intelligence"),
    ("uai", "UAI", "conf/uai", r"UAI", r"(?:conference on )?uncertainty in artificial intelligence"),
    ("aistats", "AISTATS", "conf/aistats", r"AISTATS", r"conference on artificial intelligence and statistics"),
    ("colt", "COLT", "conf/colt", r"COLT", r"(?<!european )conference on (?:computational )?learning theory"),
    ("corl", "CoRL", "conf/corl", r"CoRL|CORL", r"conference on robot learning"),
    ("colm", "COLM", "conf/colm", r"COLM", r"conference on language modeling"),
    ("acml", "ACML", "conf/acml", r"ACML", r"asian conference on machine learning"),
    ("ecai", "ECAI", "conf/ecai", r"ECAI", r"european conference on artificial intelligence(?! in medicine)"),
    # 视觉与多媒体
    ("cvpr", "CVPR", "conf/cvpr", r"CVPR", r"(?<!methods in )computer vision and pattern recognition"),
    (
        "iccv",
        "ICCV",
        "conf/iccv",
        r"ICCV",
        r"international conference on computer vision(?! and| theory| systems| image| computer| workshops?\b.{0,3}and)",
    ),
    ("eccv", "ECCV", "conf/eccv", r"ECCV", r"european conference on computer vision"),
    ("wacv", "WACV", "conf/wacv", r"WACV", r"(?:winter conference on )?applications of computer vision"),
    ("accv", "ACCV", "conf/accv", r"ACCV", r"asian conference on computer vision"),
    ("bmvc", "BMVC", "conf/bmvc", r"BMVC", r"british machine vision conference"),
    ("miccai", "MICCAI", "conf/miccai", r"MICCAI", r"medical image computing and computer assisted intervention"),
    ("mm", "ACM MM", "conf/mm", r"ACM ?MM|ACM Multimedia", r"acm international conference on multimedia(?! retrieval| and| in asia)"),
    ("icip", "ICIP", "conf/icip", r"ICIP", r"international conference on image processing(?! theory| computer| and| applications)"),
    ("icassp", "ICASSP", "conf/icassp", r"ICASSP", r"conference on acoustics speech and signal processing"),
    (
        "interspeech",
        "Interspeech",
        "conf/interspeech",
        r"Interspeech|INTERSPEECH",
        r"conference of the international speech communication association",
    ),
    # 自然语言处理
    ("emnlp", "EMNLP", "conf/emnlp", r"EMNLP(?:-IJCNLP)?", r"empirical methods in natural language processing"),
    ("naacl", "NAACL", "conf/naacl", r"NAACL(?:-HLT)?", r"north american chapter of the association for computational linguistics"),
    ("eacl", "EACL", "conf/eacl", r"EACL", r"european chapter of the association for computational linguistics"),
    (
        "acl",
        "ACL",
        "conf/acl",
        r"(?<![-/])ACL(?:-IJCNLP)?(?! Anthology)",
        r"annual meeting of the association (?:for|of) computational linguistics",
    ),
    (
        "coling",
        "COLING",
        "conf/coling",
        r"COLING",
        r"(?<!italian )(?<!nordic )(?<!chinese national )conference on computational linguistics(?! and)",
    ),
    # 数据挖掘、检索与网络
    (
        "kdd",
        "KDD",
        "conf/kdd",
        r"(?:SIG)?KDD",
        r"(?:sigkdd|acm) (?:international )?conference on knowledge discovery (?:and|in) data(?: mining|bases)?|sigkdd (?:international )?conference on knowledge discovery",
    ),
    (
        "www",
        "WWW",
        "conf/www",
        r"WWW|TheWebConf",
        r"(?:the|acm|international) web conference|world wide web conference|conference on world wide web",
    ),
    ("sigir", "SIGIR", "conf/sigir", r"SIGIR", r"research and development in information retrieval(?! in the asia)"),
    ("cikm", "CIKM", "conf/cikm", r"CIKM", r"conference on information (?:and|&) knowledge management"),
    ("wsdm", "WSDM", "conf/wsdm", r"WSDM", r"conference on web search and data mining"),
    ("recsys", "RecSys", "conf/recsys", r"RecSys|RECSYS", r"conference on recommender systems"),
    ("icdm", "ICDM", "conf/icdm", r"ICDM", r"(?<!siam )international conference on data mining(?! workshops)"),
    ("icde", "ICDE", "conf/icde", r"ICDE", r"international conference on data engineering"),
    # 机器人、系统、安全、交互
    ("icra", "ICRA", "conf/icra", r"ICRA", r"international conference on robotics and automation"),
    ("iros", "IROS", "conf/iros", r"IROS", r"conference on intelligent robots and systems"),
    ("rss", "RSS", "conf/rss", r"", r"robotics science and systems"),
    ("chi", "CHI", "conf/chi", r"(?<!Sig)CHI", r"conference on human factors in computing systems"),
    ("uss", "USENIX Security", "conf/uss", r"USENIX Security", r"usenix security symposium"),
    ("ndss", "NDSS", "conf/ndss", r"NDSS", r"network and distributed system security symposium"),
    ("ccs", "ACM CCS", "conf/ccs", r"ACM CCS", r"(?<!asia )conference on computer and communications security"),
    ("osdi", "OSDI", "conf/osdi", r"OSDI", r"operating systems design and implementation"),
    ("nsdi", "NSDI", "conf/nsdi", r"NSDI", r"networked systems design and implementation"),
    ("sosp", "SOSP", "conf/sosp", r"SOSP", r"symposium on operating systems principles"),
    ("asplos", "ASPLOS", "conf/asplos", r"ASPLOS", r"architectural support for programming languages and operating systems"),
    ("isca", "ISCA", "conf/isca", r"ISCA(?!\b.{0,3}Archive)", r"international symposium on computer architecture(?! and)"),
    # 期刊
    (
        "jmlr",
        "JMLR",
        "journals/jmlr",
        r"JMLR(?!:? ?(?:W ?&|Workshop|\.org))",
        r"journal of machine learning research(?! workshop| w cp)|j mach learn res",
    ),
    ("tmlr", "TMLR", "journals/tmlr", r"TMLR", r"transactions on machine learning research"),
    ("pami", "IEEE TPAMI", "journals/pami", r"T?PAMI", r"pattern analysis and machine intelligence|pattern anal mach intell"),
    ("ijcv", "IJCV", "journals/ijcv", r"IJCV", r"international journal of computer vision|int j comput vis"),
    ("tacl", "TACL", "journals/tacl", r"TACL", r"transactions of the association for computational linguistics"),
]
VENUES = {t[0]: Venue(*t) for t in _T}
BY_STREAM = {v.stream: v for v in VENUES.values()}
STREAMS = tuple(BY_STREAM)
_ACR = [(v.id, re.compile(rf"(?<![A-Za-z])(?:{v.acronym})(?![A-Za-z])")) for v in VENUES.values() if v.acronym]
_FULL = [(v.id, re.compile(rf"\b(?:{v.full})")) for v in VENUES.values() if v.full]
# 研讨会、挑战赛、摘要等不等于主会；论文集里常常没有，不能说“这一年没有这篇”
SIDE = re.compile(
    r"(?i)workshops?\b|\bw\.?s\b\.?|symposium series|tutorial|challenge|competition|demo(nstration)?s?\b|poster|extended abstract|doctoral|late[- ]breaking|companion|working notes?|hosted (?:at|by)|co-?located|satellite|blog ?post|tiny papers?|submitted|under review|to appear|in press|accepted|forthcoming"
)
PREPRINT = re.compile(r"(?i)\barxiv\b|\bcorr\b|abs/\d{4}|bio-?rxiv|med-?rxiv|chem-?rxiv|\bpreprints?\b|ssrn|openreview|hal-\d|techrxiv")


def canon(text: str) -> set[str]:
    """文本里明确写出的已知出处；一个都认不出就返回空集。"""
    if not text:
        return set()
    n = norm(text)
    # 全称比缩写可靠：“…Chapter of the ACL”“AAAI Press”之类只在没有全称时才看缩写
    return {i for i, p in _FULL if p.search(n)} or {i for i, p in _ACR if p.search(text)}


def label(stream: str) -> str:
    """DBLP 位置 → 可读的名字。"""
    v = BY_STREAM.get(stream)
    return v.name if v else stream.split("/")[-1].upper() if "/" in stream else stream


def stream_of(key: str) -> str:
    """conf/cvpr/HeZRS16 → conf/cvpr；预印本与学位论文不是出处，返回空。"""
    p = key.split("/")
    return "/".join(p[:2]) if len(p) >= 3 and p[0] in ("conf", "journals") and p[1] != "corr" else ""


_GENERIC = set(
    "a an the of on in for and to at with by from proceedings proc conference conf international intl int national annual symposium symp workshop workshops meeting congress journal journals j "
    "transactions trans letters lett magazine review reviews advances ieee acm usenix aaai springer elsevier lecture notes series volume vol part track main research advanced "
    "first second third fourth fifth sixth seventh eighth ninth tenth st nd rd th european asian american world joint".split()
)
_FULLWORD = re.compile(r"(?i)\b(conference|symposium|workshop|journal|transactions|meeting|congress|forum|colloquium)\b")


def keywords(text: str) -> list[str]:
    """出处名里有区分度的词。"""
    return [w for w in dict.fromkeys(norm(text).split()) if len(w) > 1 and w not in _GENERIC and not re.fullmatch(r"\d+(st|nd|rd|th)?", w)]


def spelled_out(text: str) -> bool:
    """写的是完整名称（不是缩写），才有资格拿去会议/期刊目录里查有没有。"""
    k = keywords(text)
    return (
        bool(_FULLWORD.search(text)) and len(k) >= 2 and not re.search(r"[A-Za-z]{2,}\.(?=\s|$)", text) and sum(len(w) >= 5 for w in k) >= 2
    )


def related(a: str, b: str) -> bool:
    """两个出处写法是否可能指同一处（允许缩写成词头）。只用来避免误报，宁可认作相关。"""
    A, B = keywords(a), keywords(b)
    if not A or not B:
        return True
    hit = sum(any(x == y or len(x) >= 3 and y.startswith(x) or len(y) >= 3 and x.startswith(y) for y in B) for x in A)
    return hit >= 0.5 * min(len(A), len(B))


_KIND = r"(?:conference|symposium|workshop|meeting|congress|forum|colloquium|journal|transactions|letters)s?"


def same_series(name: str, title: str) -> bool:
    """目录里的 title 是不是 name 这个系列：看“会议/期刊 on 后面的主题”是否原样出现，只有零散词重合不算。"""
    t, found = norm(title), False
    for part in {name, re.split(r"[,(]", name)[0]}:  # 后面可能跟着地点；也有名称本身带逗号的
        m = re.search(rf"\b{_KIND} (?:on|in|for|of) (?:the )?(.+)$", norm(part))
        if m:
            found = True
            if re.search(rf"\b{_KIND} (?:on|in|for|of) (?:the )?{re.escape(re.sub(r' ?((19|20)[0-9]{2}|[0-9]+)$', '', m[1]))}\b", t):
                return True
    return not found and set(keywords(name)) <= set(t.split())
