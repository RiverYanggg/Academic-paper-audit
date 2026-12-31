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
