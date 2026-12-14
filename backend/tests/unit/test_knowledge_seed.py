"""The seeded policy library: when versions take effect, its sources and the files built from them.

Word and PDF files are built from the Markdown sources in code, so the seed's files must read
back as their sources do and pass the checks every upload passes.
"""

import re
from datetime import date, timedelta
from typing import Final

import pypdfium2 as pdfium
import pytest

from verve.core.storage import FileKind
from verve.modules.files.sniff import docx_refusal, sniff
from verve.modules.knowledge.chunker import chunk_document
from verve.modules.knowledge.parse import BlockKind, ParsedDocument
from verve.modules.knowledge.parse_docx import read_docx
from verve.modules.knowledge.parse_markdown import read_markdown
from verve.modules.knowledge.parse_pdf import read_pdf
from verve.seed.documents import LINE_MAX, MARGIN
from verve.seed.knowledge import (
    COMPANY_NAME,
    POLICIES,
    POLICY_SOURCES,
    Effect,
    Piece,
    PieceKind,
    SeedPolicy,
    effective_date,
    policy_file,
    policy_pdf,
    policy_source,
    source_pieces,
)

SYNTHETIC_START: Final = "SYNTHETIC POLICY. "
ADDRESS: Final = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
BUILT: Final = [policy for policy in POLICIES if policy.kind is not FileKind.MARKDOWN]
SOURCES: Final = [(policy, version.source) for policy in POLICIES for version in policy.versions]
LIST_START: Final = re.compile(r"\s*(?:\d{1,3}[.)]|[-*])\s")


def file_of(policy: SeedPolicy) -> bytes:
    return policy_file(policy_source(policy.versions[-1].source), policy.kind, policy.title)


def read(data: bytes, kind: FileKind) -> ParsedDocument:
    return read_docx(data) if kind is FileKind.DOCX else read_pdf(data)


def passages(parsed: ParsedDocument, policy: SeedPolicy) -> list[tuple[object, ...]]:
    chunks = chunk_document(parsed, title=policy.title, number=1, effective_from=date(2026, 4, 1))
    return [(chunk.section_path, chunk.char_start, chunk.char_end) for chunk in chunks]


def pdf_pages(data: bytes) -> list[tuple[list[str], float]]:
    """Return each page's lines and the bottom of its last line, as a reader finds them."""
    document = pdfium.PdfDocument(data)
    try:
        pages: list[tuple[list[str], float]] = []
        for page in document:
            text_page = page.get_textpage()
            text = text_page.get_text_range()
            lines = text.splitlines()
            _, bottom, _, _ = text_page.get_charbox(text.rindex(lines[-1]))
            pages.append((lines, bottom))
        return pages
    finally:
        document.close()


@pytest.mark.parametrize(
    ("effect", "anchor", "expected"),
    [
        (Effect.FINANCIAL_YEAR, date(2027, 3, 31), date(2026, 4, 1)),
        (Effect.FINANCIAL_YEAR, date(2027, 4, 1), date(2027, 4, 1)),
        (Effect.PREVIOUS_FINANCIAL_YEAR, date(2027, 3, 31), date(2025, 4, 1)),
        (Effect.PREVIOUS_FINANCIAL_YEAR, date(2026, 10, 26), date(2025, 4, 1)),
        (Effect.CALENDAR_YEAR, date(2027, 1, 1), date(2027, 1, 1)),
        (Effect.CALENDAR_YEAR, date(2026, 12, 31), date(2026, 1, 1)),
        (Effect.PREVIOUS_JULY, date(2026, 10, 26), date(2025, 7, 1)),
        (Effect.NEXT_MONTH, date(2026, 10, 26), date(2026, 11, 1)),
        (Effect.NEXT_MONTH, date(2026, 12, 31), date(2027, 1, 1)),
        (Effect.NEXT_MONTH, date(2027, 1, 31), date(2027, 2, 1)),
    ],
)
def test_a_version_takes_effect_relative_to_the_anchor(
    effect: Effect, anchor: date, expected: date
) -> None:
    assert effective_date(effect, anchor) == expected


def test_versions_take_effect_in_order_and_only_a_scheduled_one_after_the_anchor() -> None:
    anchor = date(2026, 1, 1)
    while anchor < date(2029, 1, 1):
        for policy in POLICIES:
            days = [effective_date(version.effect, anchor) for version in policy.versions]
            assert days == sorted(set(days)), (policy.doc_key, anchor)
            assert all(day <= anchor for day in days[:-1])
            assert (days[-1] > anchor) is (policy.versions[-1].effect is Effect.NEXT_MONTH)
        anchor += timedelta(days=13)


def test_the_library_has_one_policy_per_key_and_seeds_every_source() -> None:
    keys = [policy.doc_key for policy in POLICIES]
    sources = {source for _, source in SOURCES}

    assert len(keys) == len(set(keys)) == 15  # the library's size
    assert {path.name for path in POLICY_SOURCES.iterdir()} == sources


@pytest.mark.parametrize(("policy", "source"), SOURCES, ids=[name for _, name in SOURCES])
def test_every_source_is_a_synthetic_policy_titled_as_seeded(
    policy: SeedPolicy, source: str
) -> None:
    text = policy_source(source)
    titles = [line.removeprefix("# ") for line in text.splitlines() if line.startswith("# ")]

    assert text.startswith(SYNTHETIC_START)
    assert titles == [policy.title]
    assert set(ADDRESS.findall(text)) <= {"example.com"}
    assert text.endswith("\n")
    assert not text.endswith("\n\n")


def test_source_pieces_read_the_markdown_the_policies_use() -> None:
    source = (
        "# Probe policy\n\nA paragraph\non two lines.\n\n## 1. Section\n\n- A bullet\n* Another\n\n"
        "3. Third\n4. Fourth\n\n| City | Amount |\n| --- | ---: |\n| Pune | 5 |\n\n### Deeper\n"
    )

    assert source_pieces(source) == [
        Piece(PieceKind.TITLE, "Probe policy", level=1),
        Piece(PieceKind.PARAGRAPH, "A paragraph on two lines."),
        Piece(PieceKind.HEADING, "1. Section", level=2),
        Piece(PieceKind.BULLET, "A bullet"),
        Piece(PieceKind.BULLET, "Another"),
        Piece(PieceKind.NUMBERED, "Third", number=3),
        Piece(PieceKind.NUMBERED, "Fourth", number=4),
        Piece(PieceKind.TABLE, rows=(("City", "Amount"), ("Pune", "5"))),
        Piece(PieceKind.HEADING, "Deeper", level=3),
    ]


@pytest.mark.parametrize("policy", BUILT, ids=[policy.doc_key for policy in BUILT])
def test_a_built_file_is_the_same_bytes_every_time_and_passes_the_upload_checks(
    policy: SeedPolicy,
) -> None:
    data = file_of(policy)

    assert file_of(policy) == data
    assert sniff(data, declared_name=f"{policy.doc_key}.{policy.kind.value}") is policy.kind
    if policy.kind is FileKind.DOCX:
        assert docx_refusal(data) is None


def test_a_markdown_file_is_its_source() -> None:
    source = policy_source("leave-policy.md")

    assert policy_file(source, FileKind.MARKDOWN, "Leave policy") == source.encode()


@pytest.mark.parametrize("policy", BUILT, ids=[policy.doc_key for policy in BUILT])
def test_a_built_file_reads_and_chunks_as_its_markdown_does(policy: SeedPolicy) -> None:
    expected = read_markdown(policy_source(policy.versions[-1].source))

    parsed = read(file_of(policy), policy.kind)

    assert parsed.text == expected.text
    assert [block.kind for block in parsed.blocks] == [block.kind for block in expected.blocks]
    # Word puts its sections at level 1 under a Title-styled title, so only the passages, which
    # depend on how levels compare, must be the same.
    assert passages(parsed, policy) == passages(expected, policy)


def test_a_built_pdf_has_its_footer_at_one_height_on_every_page() -> None:
    policy = next(policy for policy in BUILT if policy.kind is FileKind.PDF)

    pages = pdf_pages(file_of(policy))

    assert len(pages) >= 3  # long enough for a running footer to show
    for number, (lines, bottom) in enumerate(pages, start=1):
        assert lines[-1] == f"{policy.title} | {COMPANY_NAME} | Page {number} of {len(pages)}"
        assert bottom == MARGIN
        assert all(line.isascii() and len(line) <= LINE_MAX for line in lines)


def test_a_pdf_line_never_starts_with_what_reads_as_a_list_marker() -> None:
    sentence = "The allowance is paid in part - see clause 12. for the details of it"
    paragraph = " ".join([sentence] * 14)

    data = policy_pdf(f"# Probe policy\n\n{paragraph}\n", "Probe policy")

    (lines, _), *_ = pdf_pages(data)
    assert len(lines) > 10  # wrapped many times
    assert not [line for line in lines if LIST_START.match(line)]
    parsed = read_pdf(data)
    kinds = [block.kind for block in parsed.blocks]
    # One page keeps its footer: there is no other page to show it repeats.
    assert kinds == [BlockKind.HEADING, BlockKind.PARAGRAPH, BlockKind.PARAGRAPH]
    paragraph_block = parsed.blocks[1]
    assert (parsed.text or "")[paragraph_block.start : paragraph_block.end] == paragraph


def test_a_pdf_source_must_be_ascii() -> None:
    accented = "Caf" + chr(0xE9)

    with pytest.raises(UnicodeEncodeError):
        policy_pdf(f"# {accented}\n\nText.\n", accented)


@pytest.mark.parametrize("policy", BUILT, ids=lambda policy: policy.doc_key)
def test_a_built_files_title_property_is_its_policys_title(policy: SeedPolicy) -> None:
    data = file_of(policy)

    if policy.kind is FileKind.PDF:
        assert pdfium.PdfDocument(data).get_metadata_dict()["Title"] == policy.title
    else:
        assert f"<dc:title>{policy.title}</dc:title>".encode() in data
