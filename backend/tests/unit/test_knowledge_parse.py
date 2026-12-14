"""Reading policies into canonical text and blocks: Markdown, plain text, Word and PDF.

The readers are tested in this process; `parse_document` runs them in the limited child and
checks its answer before trusting it.
"""

import json
from typing import Final

import pytest

from testkit.files import body_docx, doctype_docx, locked_pdf, macro_docx, plain_zip, scanned_pdf
from verve.core.storage import FileKind
from verve.modules.knowledge.parse import (
    LOCKED_REASON,
    NO_TEXT_REASON,
    BlockKind,
    ParsedDocument,
    ParseStatus,
    answer_of,
    parse_document,
)
from verve.modules.knowledge.parse_docx import DOCTYPE_REASON, read_docx
from verve.modules.knowledge.parse_markdown import read_markdown, read_text
from verve.modules.knowledge.parse_pdf import DAMAGED_REASON, read_pdf
from verve.seed.documents import pdf_document
from verve.seed.knowledge import policy_docx, policy_pdf

REPLACEMENT: Final = chr(0xFFFD)
HEADING, PARAGRAPH, ITEM, TABLE = (
    BlockKind.HEADING,
    BlockKind.PARAGRAPH,
    BlockKind.LIST_ITEM,
    BlockKind.TABLE,
)
SOURCE: Final = """SYNTHETIC POLICY. A fictional company; for demonstration only.

# Probe policy

This policy is a probe. It has every kind of block
that a policy uses.

## 1. Requests

- Ask your manager first.
- Then write to the desk, who answers within a day.

1. Open Verve.
2. Send the request.

## 2. Allowances

| Item | Amount |
| --- | ---: |
| Hotel | Rs. 5,000 |
| Meals | Rs. 900 |
"""
BLOCKS: Final = [
    (PARAGRAPH, 0, "SYNTHETIC POLICY. A fictional company; for demonstration only."),
    (HEADING, 1, "Probe policy"),
    (PARAGRAPH, 0, "This policy is a probe. It has every kind of block that a policy uses."),
    (HEADING, 2, "1. Requests"),
    (ITEM, 0, "Ask your manager first."),
    (ITEM, 0, "Then write to the desk, who answers within a day."),
    (ITEM, 0, "1. Open Verve."),
    (ITEM, 0, "2. Send the request."),
    (HEADING, 2, "2. Allowances"),
    (TABLE, 0, "Item | Amount\nHotel | Rs. 5,000\nMeals | Rs. 900"),
]
PLAIN: Final = """LEAVE POLICY

Scope And Purpose

This policy applies to every employee
in every office.

2 Earned leave
Earned leave is credited every month.

- Ask your manager first.
- Then record it in Verve.
"""


def blocks_of(parsed: ParsedDocument) -> list[tuple[BlockKind, int, str]]:
    """Each block's kind, level and text."""
    assert parsed.text is not None
    return [(b.kind, b.level, parsed.text[b.start : b.end]) for b in parsed.blocks]


def answer(**fields: object) -> bytes:
    """A child's answer: one parsed paragraph, with `fields` replaced."""
    base = {
        "status": "parsed",
        "text": "Hello.\n\nWorld.",
        "blocks": [["paragraph", 0, 0, 6, None], ["paragraph", 0, 8, 14, None]],
        "pages": None,
        "truncated": False,
        "error": None,
    }
    return json.dumps(base | fields).encode()


def test_markdown_gives_headings_paragraphs_list_items_and_tables() -> None:
    parsed = read_markdown(SOURCE)

    assert parsed.status is ParseStatus.PARSED
    assert blocks_of(parsed) == BLOCKS
    # One blank line between blocks, and nothing else.
    assert parsed.text == "\n\n".join(text for _, _, text in BLOCKS)


def test_markdown_keeps_the_text_of_links_and_drops_emphasis_code_marks_and_bullets() -> None:
    parsed = read_markdown(
        "- Ask your **manager** first.\n"
        "- Then write to [the desk](mailto:desk@example.com),\n"
        "  who answers within a day.\n"
        "* Open `Verve` and ![a picture](picture.png) look.\n"
    )

    assert blocks_of(parsed) == [
        (ITEM, 0, "Ask your manager first."),
        (ITEM, 0, "Then write to the desk, who answers within a day."),
        (ITEM, 0, "Open Verve and a picture look."),
    ]


def test_markdown_reads_setext_headings_code_quotes_and_breaks() -> None:
    parsed = read_markdown(
        "Scope\n=====\n\n> Quoted advice\n> on two lines.\n\n---\n\n"
        "```\nline one\n  line two\n```\n\nCarry forward\n-------------\n\nText.\n"
    )

    assert blocks_of(parsed) == [
        (HEADING, 1, "Scope"),
        (PARAGRAPH, 0, "Quoted advice on two lines."),
        (PARAGRAPH, 0, "line one\n  line two"),
        (HEADING, 2, "Carry forward"),
        (PARAGRAPH, 0, "Text."),
    ]


def test_plain_text_finds_headings_by_case_and_number_and_list_items_by_marker() -> None:
    assert blocks_of(read_text(PLAIN)) == [
        (HEADING, 1, "LEAVE POLICY"),
        (HEADING, 2, "Scope And Purpose"),
        (PARAGRAPH, 0, "This policy applies to every employee in every office."),
        (HEADING, 1, "2 Earned leave"),
        (PARAGRAPH, 0, "Earned leave is credited every month."),
        (ITEM, 0, "Ask your manager first."),
        (ITEM, 0, "Then record it in Verve."),
    ]


def test_a_word_document_reads_as_its_markdown_source_does() -> None:
    parsed = read_docx(policy_docx(SOURCE, "Probe policy"))

    # Word's title style is a level-1 heading, and its list numbers come from the numbering.
    assert blocks_of(parsed) == [
        (kind, 1 if kind is HEADING else level, text) for kind, level, text in BLOCKS
    ]


def test_a_word_document_reads_outline_levels_text_boxes_and_nested_tables() -> None:
    parsed = read_docx(
        body_docx(
            '<w:p><w:pPr><w:outlineLvl w:val="1"/></w:pPr><w:r><w:t>Scope</w:t></w:r></w:p>'
            "<w:p><w:r><w:t>One</w:t><w:tab/><w:t>two</w:t><w:br/><w:t>three</w:t></w:r>"
            "<w:r><w:t>box:</w:t></w:r><w:p><w:r><w:t>inside</w:t></w:r></w:p></w:p>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell</w:t></w:r></w:p></w:tc><w:tc>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>b</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            "</w:tc></w:tr></w:tbl>"
        )
    )

    assert blocks_of(parsed) == [
        (HEADING, 2, "Scope"),
        (PARAGRAPH, 0, "One two\nthreebox: inside"),
        (TABLE, 0, "Cell | a | b"),
    ]


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (doctype_docx(), DOCTYPE_REASON),
        (plain_zip(), None),
        (macro_docx(), None),
        (b"not a zip", None),
    ],
    ids=["doctype", "not-a-document", "macros", "not-a-zip"],
)
def test_a_word_document_that_is_not_safe_to_read_is_unreadable(
    data: bytes, reason: str | None
) -> None:
    parsed = read_docx(data)

    assert parsed.status is ParseStatus.UNREADABLE
    assert parsed.error
    if reason is not None:
        assert parsed.error == reason


def test_a_pdf_reads_as_its_markdown_source_does() -> None:
    parsed = read_pdf(policy_pdf(SOURCE, "Probe policy"))

    # PDF text has no cells: a table's rows are lines of a paragraph. On a single page, the
    # footer cannot be told from the text.
    assert blocks_of(parsed) == [
        *BLOCKS[:-1],
        (PARAGRAPH, 0, "Item | Amount Hotel | Rs. 5,000 Meals | Rs. 900"),
        (PARAGRAPH, 0, "Probe policy | Azulejo Labs | Page 1 of 1"),
    ]
    assert parsed.pages == 1
    assert {block.page for block in parsed.blocks} == {1}


def test_a_running_footer_is_dropped_but_headings_that_open_pages_are_kept() -> None:
    sections = "\n\n".join(
        f"## {number}. Section\n\n" + "Words of the section, one after another. " * 40
        for number in range(1, 9)
    )

    parsed = read_pdf(policy_pdf(f"# Long\n\n{sections}\n", "Long"))

    assert parsed.pages is not None
    assert parsed.pages > 3
    assert parsed.text is not None
    assert "Page" not in parsed.text
    assert [text for kind, _, text in blocks_of(parsed) if kind is HEADING] == [
        "Long",
        *(f"{number}. Section" for number in range(1, 9)),
    ]


def test_a_pdf_joins_hyphenated_words_and_paragraphs_across_a_page_break() -> None:
    parsed = read_pdf(
        pdf_document(
            [
                [
                    "2 Scope",
                    "",
                    "Earned leave is cred-",
                    "ited every month, and",
                    "the balance grows by",
                    "one and a half days",
                ],
                ["each month, as the", "table shows.", "", "A new paragraph", "on two lines."],
            ]
        )
    )

    assert blocks_of(parsed) == [
        (HEADING, 1, "2 Scope"),
        (
            PARAGRAPH,
            0,
            "Earned leave is credited every month, and the balance grows by one and a half "
            "days each month, as the table shows.",
        ),
        (PARAGRAPH, 0, "A new paragraph on two lines."),
    ]


@pytest.mark.parametrize(
    ("data", "status", "reason"),
    [
        (locked_pdf(), ParseStatus.ENCRYPTED, LOCKED_REASON),
        (b"%PDF-1.7\nnot really\n%%EOF\n", ParseStatus.UNREADABLE, DAMAGED_REASON),
        (scanned_pdf(), ParseStatus.EMPTY, NO_TEXT_REASON),
    ],
    ids=["locked", "damaged", "scan"],
)
def test_a_pdf_without_text_to_read_says_why(data: bytes, status: ParseStatus, reason: str) -> None:
    parsed = read_pdf(data)

    assert (parsed.status, parsed.error, parsed.text) == (status, reason, None)


def test_more_than_sixty_pages_are_cut_short() -> None:
    pages = [[f"Page {chr(65 + n % 26)}{n} has its own words."] * 3 for n in range(61)]

    parsed = read_pdf(pdf_document(pages))

    assert (parsed.pages, parsed.truncated) == (61, True)
    assert max(block.page or 0 for block in parsed.blocks) == 60


async def test_the_child_reads_each_kind_as_this_process_does() -> None:
    for kind, data, here in (
        (FileKind.MARKDOWN, SOURCE.encode(), read_markdown(SOURCE)),
        (FileKind.TEXT, PLAIN.encode(), read_text(PLAIN)),
        (FileKind.DOCX, policy_docx(SOURCE, "Probe"), read_docx(policy_docx(SOURCE, "Probe"))),
        (FileKind.PDF, policy_pdf(SOURCE, "Probe"), read_pdf(policy_pdf(SOURCE, "Probe"))),
    ):
        assert await parse_document(data, kind) == here, kind


async def test_the_child_drops_a_byte_order_mark_and_reads_bad_bytes_as_replacements() -> None:
    parsed = await parse_document(b"\xef\xbb\xbf# Title\n\nCaf\xe9 menu.\n", FileKind.MARKDOWN)

    assert blocks_of(parsed) == [(HEADING, 1, "Title"), (PARAGRAPH, 0, f"Caf{REPLACEMENT} menu.")]


async def test_an_image_is_not_read_and_a_slow_read_times_out() -> None:
    image = await parse_document(b"\x89PNG\r\n\x1a\n", FileKind.PNG)
    slow = await parse_document(policy_pdf(SOURCE, "Probe"), FileKind.PDF, wall_seconds=0.001)

    assert image.status is ParseStatus.UNREADABLE
    assert slow.status is ParseStatus.TIMED_OUT


@pytest.mark.parametrize(
    "output",
    [
        b"not json",
        answer(status="timed_out"),
        answer(blocks=[["paragraph", 0, 0, 6, None]]),
        answer(blocks=[["paragraph", 0, 0, 6, None], ["paragraph", 0, 7, 14, None]]),
        answer(blocks=[["heading", 0, 0, 6, None], ["paragraph", 0, 8, 14, None]]),
        answer(blocks=[["paragraph", 2, 0, 6, None], ["paragraph", 0, 8, 14, None]]),
        answer(blocks=[["paragraph", 0, 0, 6, 1], ["paragraph", 0, 8, 14, None]]),
        answer(text="Hello.\n\nWorl\x00"),
        answer(pages=True),
        answer(blocks=[["paragraph", 0, 0, 6], ["paragraph", 0, 8, 14, None]]),
    ],
    ids=[
        "not-json",
        "timed-out",
        "short",
        "gap",
        "heading-level",
        "level-on-paragraph",
        "page-without-pages",
        "nul",
        "bool-pages",
        "four-fields",
    ],
)
def test_an_answer_that_does_not_hold_together_is_refused(output: bytes) -> None:
    assert answer_of(output) is None


def test_a_valid_answer_is_trusted_and_an_empty_text_is_empty() -> None:
    trusted = answer_of(answer())
    empty = answer_of(answer(text="", blocks=[]))
    failed = answer_of(answer(status="unreadable", text=None, blocks=[], error="x" * 400))

    assert trusted is not None
    assert [block.end for block in trusted.blocks] == [6, 14]
    assert empty == ParsedDocument(ParseStatus.EMPTY, error=NO_TEXT_REASON)
    assert failed is not None
    assert failed.error == "x" * 300
