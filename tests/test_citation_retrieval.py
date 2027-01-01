import pymupdf
import pytest
from auditcore.biblio import Rec
from auditcore.checks.citations import Severity, _verify_finding
from auditcore.context import Paper
from auditcore.refs import extract_refs, join_accents, parse_ref


def test_journal_locator_and_embedded_arxiv(tmp_path):
    path = tmp_path / "references.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 80), "References")
        for n in range(4):
            y = 110 + 50 * n
            page.insert_text((72, y), "Anna Smith and Bob Jones. 2022." if n else "Anna Smith and Bob Jones.")
            title = f"A detailed study of widgets {min(n, 2)}"
            page.insert_text((84, y + 13), title + ".")
            page.insert_text((84, y + 26), "Journal of Widgets, 17(3):e123456." if n != 1 else "arXiv:2101.12345.")
            page.insert_link({"kind": pymupdf.LINK_URI, "from": page.search_for(title)[-1], "uri": "https://arxiv.org/abs/2112.98765v2"})
        doc.save(path)
    refs, _ = extract_refs(Paper(path))
    assert len(refs) == 4 and refs[0].year is None
    # Visible ID wins, and duplicate anchors on the same page are ambiguous.
    assert [r.arxiv for r in refs] == ["2112.98765", "2101.12345", "", ""]


@pytest.mark.parametrize(
    "venue,low",
    [
        ("In CVPR, 2022.", False),
        ("Cambridge University Press, 2022.", True),
    ],
)
def test_colon_in_title_is_not_a_publisher(venue, low):
    ref = parse_ref(1, "Anna Smith and Bob Jones. Widgets: A new approach to widget testing. " + venue)
    rec = Rec(ref.title, ["wilson", "doe"], 2022, names=["J Wilson", "A Doe"])
    finding = _verify_finding(dict(ref=ref, verdict="authors", cands=[rec], best=rec))
    assert (finding.severity == Severity.LOW) == low


def test_proceedings_without_authors_do_not_stop_search():
    from unittest.mock import Mock

    from auditcore.checks.citations import _verify

    venue = "Proceedings of the Annual Symposium on Scientific Computing"
    ref = parse_ref(1, f"Alice Brown and Bob Kim. Stable methods for large sparse systems. In {venue}, 2023.")
    bib = Mock()
    bib.dblp.return_value = []
    bib.crossref.return_value = [Rec(venue, [], 2023)]
    bib.arxiv_title.return_value = [Rec(ref.title, ["brown", "kim"], 2023, names=["Alice Brown", "Bob Kim"])]
    result = _verify(ref, bib, {}, set())
    assert result["verdict"] == "ok"
    assert result["best"].title == ref.title
    assert "arXiv" in result["tried"]


def test_proceedings_with_publisher_are_not_a_book():
    ref = parse_ref(1, "Alice Brown. A study of numerical approximations. In Proceedings of the Annual Symposium. MIT Press, 2003.")
    assert _verify_finding(dict(ref=ref, verdict="missing")).severity >= Severity.MEDIUM


@pytest.mark.parametrize(
    "raw,want",
    [
        ("¨Omer Erdinc¸ Ya˘gmurlu", "Omer Erdinc Yagmurlu"),
        ("Sa´nchez-Buso´ L", "Sanchez-Buso L"),
        ("Bal´ azs Kovacs", "Balazs Kovacs"),
        ("Erdinc¸ and H´enaff", "Erdinc and Henaff"),
    ],
)
def test_detached_accents(raw, want):
    assert join_accents(raw) == want


@pytest.mark.parametrize(
    "raw,title,authors",
    [
        (
            "WavLM-Base-Plus for speaker verification. Available at https://huggingface.co/a/b. Accessed: 2025-05.",
            "WavLM-Base-Plus for speaker verification",
            [],
        ),
        (
            "Ann Lee and Bo Kim. A Deep Widget Autoencoder, January 2021. URL http://arxiv.org/abs/2101.00001. arXiv:2101.00001 [cs].",
            "A Deep Widget Autoencoder",
            ["lee", "kim"],
        ),
        (
            "B. Lee. Widgets, the Elements of Perception. Nature, 290(5802):91–97, 1981. doi: 10.1038/290091a0 3",
            "Widgets, the Elements of Perception",
            ["lee"],
        ),
    ],
)
def test_links_and_dates_are_not_the_title(raw, title, authors):
    r = parse_ref(1, raw)
    assert (r.title, r.authors) == (title, authors)


PAPER = "Ann Lee, Bo Chen, and Cy Wu. Sparse widget alignment for retrieving long videos. In Widget Symposium, 2023."


def _fake_bib(oakey, openalex, crossref):
    """只有 OpenAlex 和 Crossref 有记录的数据库；calls 记下问过谁。"""
    from types import SimpleNamespace

    from auditcore.biblio import SourceDown

    calls = []

    def source(name, records):
        def ask(*_):
            calls.append(name)
            if records is None:
                raise SourceDown(name)
            return records

        return ask

    empty = {n: source(n, []) for n in ("dblp", "arxiv_title", "openreview", "s2", "datacite", "europepmc", "openlibrary", "huggingface")}
    return SimpleNamespace(
        oakey=oakey,
        calls=calls,
        versions=lambda t: [],
        openalex=source("openalex", openalex),
        crossref=source("crossref", crossref),
        **empty,
    )


def _rec(names, source):
    return Rec(
        "Sparse widget alignment for retrieving long videos", [n.split()[-1].lower() for n in names], 2023, source=source, names=names
    )


def test_openalex_key_spares_the_crossref_queue_only_for_a_full_match():
    from auditcore.checks.citations import _examine

    ref = parse_ref(1, PAPER)
    full = ["Ann Lee", "Bo Chen", "Cy Wu"]
    # 全部吻合：不再排 Crossref
    bib = _fake_bib("key", [_rec(full, "OpenAlex")], [_rec(full, "Crossref")])
    assert _examine(ref, bib, {}, set())["verdict"] == "ok" and "crossref" not in bib.calls
    # OpenAlex 登记错了作者、没有收录、额度用完：都回到完整流程，由 Crossref 确认
    for openalex in ([_rec(["Ann Lee", "Bo Chen", "Di Fox"], "OpenAlex")], [], None):
        bib = _fake_bib("key", openalex, [_rec(full, "Crossref")])
        o = _examine(ref, bib, {}, set())
        assert o["verdict"] == "ok" and o["best"].source == "Crossref"
    # 没有密钥：顺序不变，匿名额度留给别处查不到的条目
    bib = _fake_bib("", [_rec(full, "OpenAlex")], [_rec(full, "Crossref")])
    assert _examine(ref, bib, {}, set())["verdict"] == "ok" and "openalex" not in bib.calls


@pytest.mark.parametrize("key", ["", "key"])
def test_order_of_sources_does_not_change_what_is_reported(key):
    from auditcore.checks.citations import _examine

    ref = parse_ref(1, PAPER)
    wrong = ["Di Fox", "Ed Hill", "Flo Ray"]
    assert _examine(ref, _fake_bib(key, [_rec(wrong, "OpenAlex")], [_rec(wrong, "Crossref")]), {}, set())["verdict"] == "authors"
    assert _examine(ref, _fake_bib(key, [], []), {}, set())["verdict"] == "missing"


@pytest.mark.parametrize(
    "venue,asked",
    [
        ("In Proceedings of ICML, 2023.", False),
        ("arXiv preprint arXiv:2301.00001, 2023.", False),
        ("Journal of Obscure Widgets, 3(2):1-9, 2023.", True),
        ("PhD thesis, MIT, 2023.", True),
        ("IEEE Dataport dataset, 2023.", True),
        ("Zenodo, 2023. https://www.zenodo.org/record/1", True),
    ],
)
def test_datacite_is_asked_only_about_what_others_lack(venue, asked):
    from auditcore.checks.citations import _in_datacite

    assert _in_datacite(parse_ref(1, "Ann Lee and Bo Chen. Sparse widget alignment for long videos. " + venue)) == asked
