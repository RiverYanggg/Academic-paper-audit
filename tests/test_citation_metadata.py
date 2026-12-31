"""文献存在之后的核对：出处、年份、作者名单，以及由此带来的误报防线。全部离线，用一个小型 DBLP 索引。"""

import gzip
from types import SimpleNamespace

import pytest
from auditcore import dblp_local
from auditcore.biblio import Biblio, Rec, bibtex
from auditcore.checks import citations as C
from auditcore.models import Severity
from auditcore.refs import parse_ref
from auditcore.venues import canon, related, same_series, spelled_out


def rec(key, title, authors, year, kind="inproceedings"):
    return (
        f'<{kind} key="{key}">\n'
        + "".join(f"<author>{a}</author>\n" for a in authors)
        + f"<title>{title}.</title>\n<year>{year}</year>\n</{kind}>\n"
    )


@pytest.fixture(scope="module")
def bib(tmp_path_factory):
    d = tmp_path_factory.mktemp("dblp")
    x = [
        rec(f"conf/{c}/F{y}{i}", f"Filler {c} item {y} number {i}", [f"Filler Person{i}"], y)
        for c, y in (("cvpr", 2022), ("cvpr", 2023), ("eccv", 2020), ("eccv", 2022), ("nips", 2022), ("nips", 2023))
        for i in range(110)
    ]
    x += [
        rec("conf/cvpr/2023", "IEEE/CVF Conference on Computer Vision and Pattern Recognition, CVPR 2023", [], 2023, "proceedings"),
        rec(
            "conf/widget/2021",
            "Proceedings of the 5th International Conference on Widget Engineering, Paris, France",
            [],
            2021,
            "proceedings",
        ),
        rec(
            "journals/corr/abs-2301-00001", "Sparse Widget Alignment for Video Retrieval", ["Ann Lee", "Bo Chen", "Cy Wu"], 2023, "article"
        ),
        rec("journals/corr/abs-2301-00002", "Fast Gadget Tracking with Tiny Memory", ["Dan Fox", "Eve Hill"], 2023, "article"),
        rec("conf/cvpr/FoxH23", "GadgetTrack: Tracking Gadgets with Tiny Memory", ["Dan Fox", "Eve Hill"], 2023),
        rec("conf/nips/KimP23", "Gradient Surgery for Widget Networks", ["Gil Kim", "Hana Park", "Ian Kim"], 2023),
        rec("journals/corr/abs-2305-00003", "Gradient Surgery for Widget Networks", ["Gil Kim", "Hana Park", "Ian Kim"], 2023, "article"),
    ]
    with gzip.open(d / "dblp.xml.gz", "wt", encoding="iso-8859-1") as f:
        f.write("<dblp>\n" + "".join(x) + "</dblp>\n")
    dblp_local.build(d / "dblp.xml.gz", d / "dblp.sqlite", progress=lambda *_: None)
    mp = pytest.MonkeyPatch()
    for name in ("search", "versions", "covered", "not_held", "by_lead", "known_venue", "series_titles"):
        f = getattr(dblp_local, name)
        mp.setattr(dblp_local, name, lambda *a, _f=f, **k: _f(*a, path=d / "dblp.sqlite", **k))
    mp.setattr(dblp_local, "available", lambda path=None: True)
    b = Biblio(d / "cache.sqlite")

    def offline(url, *a, **k):
        if "api.crossref.org" in url:
            return 200, '{"message": {"items": []}}'
        raise C.SourceDown(url.split("/")[2])

    b.h.get = offline
    yield b
    mp.undo()


def issues(bib, raw):
    o = C._examine(parse_ref(1, raw), bib, {}, set())
    return o, [x[0] for x in o["meta"]]


W = "Ann Lee, Bo Chen, and Cy Wu. Sparse Widget Alignment for Video Retrieval. "
G = "Gil Kim, Hana Park, and Ian Kim. Gradient Surgery for Widget Networks. "


@pytest.mark.parametrize(
    "raw,want",
    [
        (W + "In CVPR, 2023.", ["unpublished"]),  # 当年收全了却没有这篇
        (W + "In European Conference on Computer Vision, 2021.", ["venue"]),  # 隔年举办，2021 年没有这一届
        (W + "In International Conference on Imaginary Widget Studies, 2023.", ["novenue"]),
        (W + "arXiv preprint arXiv:2301.00001, 2033.", ["future"]),
        (G + "In CVPR, 2023.", ["venue"]),
        (G + "In Advances in Neural Information Processing Systems, 2020.", ["year"]),
        (G + "In Advances in Neural Information Processing Systems, 2024.", ["year1"]),
        ("Gil Kim and Hana Park. Gradient Surgery for Widget Networks. In NeurIPS, 2023.", ["short"]),  # 漏掉的作者与留下的同姓
        ("Hana Park, Gil Kim, and Ian Kim. Gradient Surgery for Widget Networks. In NeurIPS, 2023.", ["first"]),
        ("Gil Kim, Hana Park, and Ian Kim. Gradient Surgery towards Widget Networks. In NeurIPS, 2023.", ["title"]),
    ],
)
def test_wrong_metadata_is_reported(bib, raw, want):
    o, got = issues(bib, raw)
    assert o["verdict"] == "ok" and got == want


@pytest.mark.parametrize(
    "raw",
    [
        G + "In NeurIPS, 2023.",
        W + "arXiv preprint arXiv:2301.00001, 2023.",
        W + "In CVPR, 2019.",  # 这一年没有收录，不能下结论
        W + "In CVPR Workshops, 2023.",
        W + "In Working Notes of the Widget Task, hosted at CVPR, 2023.",
        W + "In Proceedings of the 5th International Conference on Widget Engineering, 2021.",
        W + "Submitted to CVPR, 2023.",
        "Dan Fox and Eve Hill. Fast Gadget Tracking with Tiny Memory. In CVPR, 2023.",  # 正式发表时改了题名
        "Gil Kim et al. Gradient Surgery for Widget Networks. In NeurIPS, 2023.",
    ],
)
def test_no_accusation_without_evidence(bib, raw):
    o, got = issues(bib, raw)
    assert o["verdict"] == "ok" and got == []


def test_registry_misspelling_is_not_blamed_on_the_author(bib):
    """Crossref 把 Hana Park 登记成 Hana Parke，DBLP 是对的：不能说引用写错了。"""
    r = parse_ref(1, G + "In NeurIPS, 2023.")
    bad = Rec(
        "Gradient Surgery for Widget Networks", ["kim", "parke", "kim"], 2023, source="Crossref", names=["Gil Kim", "Hana Parke", "Ian Kim"]
    )
    o = {"ref": r, "verdict": "typo", "miss": ["park→parke"], "best": bad, "cands": [bad]}
    assert C._metadata(r, o, bib) == [] and o["verdict"] == "ok"


def test_finding_carries_correct_bibtex(bib):
    o, _ = issues(bib, G + "In CVPR, 2023.")
    (f,) = C.finding_from_verified(o)
    assert f.severity == Severity.MEDIUM and "NeurIPS 2023" in f.evidence
    assert "booktitle = {NeurIPS}" in f.data["bibtex"] and "Gil Kim and Hana Park and Ian Kim" in f.data["bibtex"]
    missing = {"ref": o["ref"], "verdict": "missing", "tried": ["DBLP"]}
    assert all("bibtex" not in f.data for f in C.finding_from_verified(missing))  # 查无此文没有“正确答案”


def test_tidy_suggestions_are_grouped(bib):
    raws = [G + "arXiv preprint arXiv:2305.00003, 2023.", G + "In NeurIPS, 2024.", W + "arXiv preprint arXiv:2301.00001, 2023."]
    refs = [parse_ref(i + 1, t) for i, t in enumerate(raws)]
    for r in refs:
        r.arxiv = ""
    out = [C._examine(r, bib, {}, set()) for r in refs]
    found = C._tidy(out)
    assert {f.key: f.severity for f in found} == dict.fromkeys(("published", "year1", "duplicate"), Severity.LOW)
    assert "[1]" in found[0].evidence and "[3]" not in found[0].evidence


def test_withdrawn_arxiv_paper():
    xml = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry><id>http://arxiv.org/abs/2401.0000{n}v2</id><title>A Study of Widgets {n}</title>
    <published>2024-01-01</published><author><name>Ann Lee</name></author><summary>Text.</summary><arxiv:comment>{c}</arxiv:comment></entry></feed>"""
    gone, kept, venue = (
        Biblio._atom(xml.format(n=n, c=c))[0]
        for n, c in enumerate(("This paper has been withdrawn due to an error in Theorem 1", "12 pages", "Withdrawn from ICLR 2024"), 1)
    )
    assert gone.note and not kept.note and not venue.note
    r = parse_ref(1, "Ann Lee. A Study of Widgets 1. arXiv:2401.00001, 2024.")
    f = C.finding_from_verified({"ref": r, "verdict": "ok", "id_rec": gone, "best": gone, "cands": [gone]})
    assert [x.check for x in f] == ["citation.retracted"] and "Theorem 1" in f[0].evidence


@pytest.mark.parametrize(
    "text,ids",
    [
        ("In Proceedings of the 2019 Conference of the North American Chapter of the Association for Computational Linguistics", {"naacl"}),
        ("In Findings of the Association for Computational Linguistics: EMNLP 2021", {"emnlp"}),
        ("IEEE Trans. Pattern Anal. Mach. Intell., 2019", {"pami"}),
        ("In International conference on machine learning, pages 1-9. PMLR", {"icml"}),
        ("In Asian Conference on Machine Learning, PMLR", {"acml"}),
        ("In Proceedings of the Nineteenth International Conference on Artificial Intelligence and Law, pages 22–31. ACM", set()),
        ("In National Conference on Artificial Intelligence", {"aaai"}),
        ("In International Semantic Web Conference", set()),
        ("In Proceedings of the ACM Web Conference 2023", {"www"}),
        ("In The Web Conference", {"www"}),
        ("In SIAM International Conference on Data Mining", set()),
        ("In IEEE International Conference on Data Mining", {"icdm"}),
        ("In ACM Asia Conference on Computer and Communications Security", set()),
        ("In 28th International Conference on Computational Linguistics", {"coling"}),
        ("In AAAI spring symposium: logical formalizations", set()),
        ("AAAI Press, 2020", set()),
        ("JMLR Workshop and Conference Proceedings", set()),
        ("International Conference on Machine Learning and Applications", set()),
    ],
)
def test_venue_names(text, ids):
    assert canon(text) == ids


def test_venue_catalogue_matching():
    assert same_series(
        "Symposium on User Interface Software and Technology",
        "The 36th Annual ACM Symposium on User Interface Software and Technology, UIST 2023",
    )
    assert not same_series("Symposium on Probabilistic Reasoning", "Workshop on Probabilistic Models and Automated Reasoning")
    assert related("Phys. Rev. Lett.", "Physical Review Letters") and not spelled_out("Proc. Natl. Acad. Sci.")


def test_parsing_of_harvard_style_and_glued_names():
    r = parse_ref(
        1,
        "Adam, L., Johansson, Ö.andSharma, K. (2025), WildlifeReID-10k: Wildlife dataset with many animals, in ‘Proceedings of the Computer Vision Conference’, pp. 2099–2109.",
    )
    assert r.title == "WildlifeReID-10k: Wildlife dataset with many animals" and r.authors == ["adam", "johansson", "sharma"]


@pytest.mark.parametrize(
    "raw,title,authors",
    [
        (
            "J. R. Duffy, Motor Speech Disorders: Substrates, Differential Diagnosis, and Management, 4th ed. St. Louis: Elsevier, 2019.",
            "Motor Speech Disorders: Substrates, Differential Diagnosis, and Management, 4th ed",
            ["duffy"],
        ),
        (
            "B. Letham, D. Madigan, et al., Interpretable classifiers using rules, The Annals of Applied Statistics 9 (2015) 1350–1371.",
            "Interpretable classifiers using rules",
            ["letham", "madigan"],
        ),
        (
            "Y. Wu, H. Ren, Transformer-based 3d u-net for vessel segmentation, Medical & Biological Engineering & Computing 61 (2023) 2649–2663.",
            "Transformer-based 3d u-net for vessel segmentation",
            ["wu", "ren"],
        ),
        (
            "A. Go, R. Bhayani, L. Huang, Twitter sentiment classification using distant supervision, CS224N project report, Stanford 1 (2009) 2009.",
            "Twitter sentiment classification using distant supervision",
            ["go", "bhayani", "huang"],
        ),
        (
            "L. van der Maaten, G. Hinton, Visualizing data using t-SNE, Journal of Machine Learning Research 9 (2008) 2579–2605.",
            "Visualizing data using t-SNE",
            ["maaten", "hinton"],
        ),
        (
            "F. Pedregosa et al., ”Scikit-learn: Machine learning in Python,” JMLR, vol. 12, pp. 2825–2830, 2011.",
            "Scikit-learn: Machine learning in Python",
            ["pedregosa"],
        ),
        (
            "Smith, J., Lee, K. Title about many things in the world. Journal of Things 12, 3 (2012).",
            "Title about many things in the world",
            ["smith", "lee"],
        ),
    ],
)
def test_initials_first_and_odd_quotes(raw, title, authors):
    r = parse_ref(1, raw)
    assert (r.title, r.authors) == (title, authors)


def test_aggregator_listing_one_person_twice(bib):
    r = parse_ref(1, "Warburg, M. R. (2008), ‘Growth-rate in free-roaming widgets: a long-term study’, Current Widgets 27(2), 61–69.")
    c = Rec(
        "Growth-rate in free-roaming widgets: a long-term study",
        ["warburg", "warburg"],
        2008,
        source="OpenAlex",
        names=["M.R. Warburg", "Michael R. Warburg"],
        venue="Current Widgets",
    )
    assert C._author_issue(r, c, [c]) is None
    assert C._distinct(["Ann Kim", "Alan Kim", "Bo Lee"]) == ["Ann Kim", "Alan Kim", "Bo Lee"]  # 真有两位同姓作者


def test_omitted_subtitle_beats_another_work_with_the_same_short_title():
    r = parse_ref(1, "Roman Vershynin. High-dimensional probability, 2019.")
    book = Rec(
        "High-Dimensional Probability: An Introduction with Applications", ["vershynin"], 2018, source="Crossref", names=["Roman Vershynin"]
    )
    other = Rec("High Dimensional Probability", ["gine", "li"], 2006, source="arXiv", names=["Evarist Giné", "Wenbo Li"])
    none = lambda *a: []  # noqa: E731
    b = SimpleNamespace(
        dblp=none,
        crossref=lambda *a: [book],
        arxiv_title=lambda *a: [other],
        openreview=none,
        openalex=none,
        s2=none,
        datacite=none,
        europepmc=none,
        openlibrary=none,
    )
    o = C._verify(r, b, {}, set())
    assert o["verdict"] == "ok" and o["best"] is book


def test_fewer_false_alarms_on_unusual_but_correct_entries():
    from auditcore.refs import norm

    assert norm(r"Id{}^{\mbox {3}}: Widgets") == norm(r"$\text{ID}^3$: Widgets")
    assert (
        parse_ref(1, "The European Parliament and the Council of the European Union. General data protection regulation, 2016.").kind
        == "web"
    )
    assert (
        parse_ref(1, "Ann Lee, Bo Chen, et al. Widget3 technical report, 2025. URL https: //arxiv.org/abs/2505.09388.").title
        == "Widget3 technical report"
    )
    r = parse_ref(1, "Qwen Team. Qwen2.5-VL Technical Report. arXiv preprint arXiv:2502.13923, 2025a.")
    c = Rec("Qwen2.5-VL Technical Report", ["bai", "chen"], 2025, arxiv="2502.13923", source="arXiv", names=["Shuai Bai", "Keqin Chen"])
    none = lambda *a: []  # noqa: E731
    b = SimpleNamespace(
        dblp=none, crossref=none, arxiv_title=none, openreview=none, openalex=none, s2=none, datacite=none, europepmc=none, openlibrary=none
    )
    assert C._verify(r, b, {"2502.13923": c}, set())["verdict"] == "ok"
    fake = parse_ref(1, "Ann Smith. Qwen2.5-VL Technical Report. arXiv preprint arXiv:2502.13923, 2025.")
    assert C._verify(fake, b, {"2502.13923": c}, set())["verdict"] == "authors"  # 写成别的个人仍然要报


def test_published_author_list_is_consulted_before_blaming():
    """只查到预印本时，正式版多出来的作者不能算“查无此人”。"""
    r = parse_ref(1, "Ann Lee, Bo Chen, Cy Wu, Dee Fox, and Ed Hill. Widgets encode clinical knowledge. Nature, 2023.")
    pre = Rec(
        "Widgets encode clinical knowledge",
        ["lee", "chen", "wu", "roy", "kay"],
        2022,
        source="DBLP",
        names=["Ann Lee", "Bo Chen", "Cy Wu", "Al Roy", "Di Kay"],
    )
    pub = Rec(
        "Widgets encode clinical knowledge",
        ["lee", "chen", "wu", "fox", "hill"],
        2023,
        source="Crossref",
        names=["Ann Lee", "Bo Chen", "Cy Wu", "Dee Fox", "Ed Hill"],
    )
    none = lambda *a: []  # noqa: E731
    b = SimpleNamespace(
        dblp=lambda *a: [pre],
        crossref=lambda *a: [pub],
        arxiv_title=none,
        openreview=none,
        openalex=none,
        s2=none,
        datacite=none,
        europepmc=none,
        openlibrary=none,
    )
    assert C._verify(r, b, {}, set())["verdict"] == "ok"


def test_publishing_body_as_author_is_not_an_accusation():
    r = parse_ref(1, "Linguistic Data Consortium, “The Example Database of Widget Speech,” LDC2021S04, 2021. doi: 10.35111/hkh2-vh40")
    c = Rec(
        "The Example Database of Widget Speech",
        ["lee", "chen"],
        2021,
        "10.35111/hkh2-vh40",
        source="DataCite",
        names=["Ann Lee", "Bo Chen"],
    )
    (f,) = C.finding_from_verified({"ref": r, "verdict": "authors", "miss": ["consortium"], "best": c, "cands": [c]})
    assert f.severity == Severity.LOW


def test_bibtex_uses_the_original_key():
    c = Rec("A Study of Widgets", ["lee"], 2024, "10.1/x", source="Crossref", names=["Ann Lee"], venue="Journal of Widgets")
    assert "@article{lee24," in bibtex(c, "lee24") and "@article{lee2024study," in bibtex(c)


def test_doi_of_the_whole_book_is_not_another_paper():
    r = parse_ref(1, "Ann Lee. Widgets with Gadget Dynamics. In Handbook of Widgets. CRC Press, 2011. doi: 10.1201/b00001.")
    real = Rec("Widgets with Gadget Dynamics", ["lee"], 2011, source="arXiv", names=["Ann Lee"])
    o = {"ref": r, "verdict": "ok", "id_issue": "DOI 指向另一篇论文", "id_kind": "doi:10.1201/b00001", "best": real, "cands": [real]}
    level = {}
    for whole in (True, False):
        rec = Rec("Handbook of Widgets", ["kim"], 2011, "10.1201/b00001", source="Crossref", names=["Gil Kim"], whole=whole)
        level[whole] = C._verify_finding(o | {"id_rec": rec}).severity
    assert level == {True: Severity.MEDIUM, False: Severity.BLOCKER}


def test_a_review_with_the_title_of_a_book_is_not_the_book():
    r = parse_ref(1, "Ann B. Lee. Widget Recognition and Machine Learning. Springer-Verlag, Berlin, 2006.")
    review = Rec(r.title, ["lee", "fox"], 2007, source="DBLP", venue="Journal of Widgets", names=["Ann B. Lee", "Dan Fox"])
    assert r.kind == "book" and C._author_issue(r, review, [review]) is None
    book = Rec(r.title, ["lee", "fox"], 2006, source="Crossref", names=["Ann B. Lee", "Dan Fox"], whole=True)
    assert C._author_issue(r, book, [book])[0] == "short"
