"""Cutting a version's text into passages: sections, sizes, overlap, lists, tables and caps."""

from collections.abc import Sequence
from datetime import date
from itertools import pairwise
from typing import Final

import pytest

from verve.ai.text.sentences import split_sentences
from verve.ai.text.tokens import count_tokens
from verve.modules.knowledge.chunker import (
    HEADER_SEPARATOR,
    LEAD_MAX_TOKENS,
    ROW_SEPARATOR,
    PlannedChunk,
    chunk_document,
)
from verve.modules.knowledge.headers import contextual_header
from verve.modules.knowledge.limits import (
    CHUNK_CAP_TOKENS,
    CHUNK_TARGET_MAX_TOKENS,
    CHUNK_TARGET_MIN_TOKENS,
    CONTENT_MAX_CHARACTERS,
    HEADER_CAP_TOKENS,
    OVERLAP_MAX_TOKENS,
    TRAILING_MIN_TOKENS,
)
from verve.modules.knowledge.parse import Block, BlockKind, ParsedDocument, ParseStatus
from verve.modules.knowledge.parse_markdown import read_markdown

TITLE: Final = "Probe policy"
NUMBER: Final = 2
EFFECTIVE: Final = date(2026, 4, 1)
SYNTHETIC: Final = "SYNTHETIC POLICY. A fictional company; for demonstration only."
SOURCE: Final = f"""{SYNTHETIC}

# Probe policy

This policy is a probe.

## 1. Requests

Ask your manager first.

- Write to the desk.
- Wait a day.

## 2. Allowances

Allowances are paid each month.

### Hotels

A hotel is paid up to the amount below.

### Meals

Meals are paid at cost.
"""
TABLE_HEADER: Final = "| City | Hotel | Meals |\n| --- | ---: | ---: |"


def chunks_of(markdown: str, *, title: str = TITLE) -> tuple[ParsedDocument, list[PlannedChunk]]:
    """Return a Markdown policy's parse and its passages."""
    parsed = read_markdown(markdown)
    assert parsed.text is not None
    chunks = chunk_document(parsed, title=title, number=NUMBER, effective_from=EFFECTIVE)
    assert_well_formed(parsed.text, chunks)
    return parsed, chunks


def assert_well_formed(text: str, chunks: Sequence[PlannedChunk]) -> None:
    """Check what every passage keeps to: its span, counts, header and caps."""
    for ordinal, chunk in enumerate(chunks):
        assert chunk.ordinal == ordinal
        assert chunk.content[chunk.lead_chars :] == text[chunk.char_start : chunk.char_end]
        assert chunk.embedding_text == f"{chunk.header}{HEADER_SEPARATOR}{chunk.content}"
        assert chunk.token_count == count_tokens(chunk.embedding_text) <= CHUNK_CAP_TOKENS
        assert len(chunk.content) <= CONTENT_MAX_CHARACTERS
        assert count_tokens(chunk.header) <= HEADER_CAP_TOKENS


def policy(*sections: str) -> str:
    """Return a policy's Markdown: its title heading, then the sections, a blank line apart."""
    return "\n\n".join([f"# {TITLE}", *sections]) + "\n"


def sentence(number: int) -> str:
    """Return a sentence of about 20 tokens that names its number."""
    days = number % 5 + 1
    return (
        f"Rule {number} says that a request sent on a working day is answered by the desk "
        f"within {days} working days."
    )


def paragraph_over(tokens: int) -> str:
    """Return a paragraph of numbered sentences with just over `tokens` tokens."""
    sentences: list[str] = []
    while count_tokens(" ".join(sentences)) <= tokens:
        sentences.append(sentence(len(sentences) + 1))
    return " ".join(sentences)


def blocks_of(parsed: ParsedDocument, kind: BlockKind) -> list[Block]:
    return [block for block in parsed.blocks if block.kind is kind]


def body_tokens(chunk: PlannedChunk) -> int:
    return count_tokens(chunk.content[chunk.lead_chars :])


def test_each_section_is_a_passage_whose_header_names_it() -> None:
    _, chunks = chunks_of(SOURCE)

    paths = [chunk.section_path for chunk in chunks]
    assert paths == [(), ("1. Requests",), ("2. Allowances",), ("2. Allowances", "Meals")]
    assert [chunk.header for chunk in chunks] == [
        contextual_header(TITLE, NUMBER, EFFECTIVE, path) for path in paths
    ]
    assert [chunk.content for chunk in chunks] == [
        # The title heading is left out of the path, not out of the text between two blocks.
        f"{SYNTHETIC}\n\nProbe policy\n\nThis policy is a probe.",
        "Ask your manager first.\n\nWrite to the desk.\n\nWait a day.",
        "Allowances are paid each month.\n\nHotels\n\nA hotel is paid up to the amount below.",
        "Meals are paid at cost.",
    ]
    assert {chunk.page for chunk in chunks} == {None}
    assert {chunk.lead_chars for chunk in chunks} == {0}


def test_the_title_heading_is_left_out_however_it_is_spaced_and_cased() -> None:
    _, chunks = chunks_of(SOURCE, title="  PROBE   policy ")

    assert [chunk.section_path for chunk in chunks][:2] == [(), ("1. Requests",)]


def test_a_heading_other_than_the_title_is_a_section_like_any_other() -> None:
    _, chunks = chunks_of(SOURCE, title="Another policy")

    # "1. Requests" is deeper than "Probe policy", so it stays in that passage's text.
    assert [chunk.section_path for chunk in chunks] == [
        (),
        ("Probe policy",),
        ("Probe policy", "2. Allowances"),
        ("Probe policy", "2. Allowances", "Meals"),
    ]
    assert chunks[1].content.startswith("This policy is a probe.\n\n1. Requests\n\n")


def test_a_long_section_is_cut_between_sentences_and_neighbours_share_one() -> None:
    parsed, chunks = chunks_of(policy("## 1. Rules", paragraph_over(3 * CHUNK_TARGET_MAX_TOKENS)))
    text = parsed.text or ""

    assert len(chunks) >= 3  # three times a passage's size
    for before, after in pairwise(chunks):
        shared = text[after.char_start : before.char_end]
        assert after.char_start < before.char_end
        assert len(split_sentences(shared)) == 1
        assert shared.startswith("Rule ")
        assert shared.endswith(" working days.")
        assert count_tokens(shared) <= OVERLAP_MAX_TOKENS
    for chunk in chunks[:-1]:
        assert CHUNK_TARGET_MIN_TOKENS <= body_tokens(chunk) <= CHUNK_TARGET_MAX_TOKENS
    assert chunks[0].char_start == text.index("Rule 1 ")
    assert chunks[-1].char_end == len(text)
    assert {chunk.section_path for chunk in chunks} == {("1. Rules",)}


def test_a_short_passage_is_filled_with_the_start_of_a_long_sentence() -> None:
    long_sentence = (
        "The desk keeps a record of "
        + ", ".join(f"case {number}" for number in range(1, 60))
        + " and answers each in turn."
    )
    parsed, chunks = chunks_of(policy("## 1. Rules", paragraph_over(330), long_sentence))
    text = parsed.text or ""
    start = text.index(long_sentence)

    assert len(chunks) == 2  # the rest of the sentence is a passage
    first, second = chunks
    assert start < first.char_end < start + len(long_sentence)
    assert body_tokens(first) <= CHUNK_TARGET_MAX_TOKENS
    # Cut between words, and the next passage goes on from the cut, sharing nothing.
    assert text[first.char_end] == " "
    assert second.char_start == first.char_end + 1
    assert second.char_end == len(text)


def test_a_short_last_passage_joins_the_one_before_it() -> None:
    body = paragraph_over(CHUNK_TARGET_MAX_TOKENS)
    _, chunks = chunks_of(policy("## 1. Rules", body))

    assert [chunk.content for chunk in chunks] == [body]
    assert body_tokens(chunks[0]) > CHUNK_TARGET_MAX_TOKENS


def test_a_last_passage_stays_apart_when_it_is_long_enough() -> None:
    body = paragraph_over(CHUNK_TARGET_MAX_TOKENS + 2 * TRAILING_MIN_TOKENS)
    _, chunks = chunks_of(policy("## 1. Rules", body))

    assert len(chunks) == 2  # a full passage and the rest
    assert body_tokens(chunks[-1]) >= TRAILING_MIN_TOKENS


def test_a_list_joins_the_open_passage_when_it_fits() -> None:
    items = "\n".join(f"- Step {number} is done by the desk." for number in range(1, 4))
    _, chunks = chunks_of(policy("## 1. Steps", "Follow these steps.", items))

    assert [chunk.content for chunk in chunks] == [
        "Follow these steps.\n\nStep 1 is done by the desk.\n\nStep 2 is done by the desk.\n\n"
        "Step 3 is done by the desk."
    ]


def test_a_list_starts_a_new_passage_whole_when_the_open_one_has_no_room() -> None:
    items = "\n".join(
        f"- Item {number} is a step that the desk follows for each request it gets."
        for number in range(1, 11)
    )
    parsed, chunks = chunks_of(policy("## 1. Steps", paragraph_over(300), items))
    listed = blocks_of(parsed, BlockKind.LIST_ITEM)

    assert len(chunks) == 2  # the paragraph, then the list
    assert (chunks[1].char_start, chunks[1].char_end) == (listed[0].start, listed[-1].end)


def test_a_list_longer_than_a_passage_is_split_between_items() -> None:
    items = "\n".join(
        f"- Item {number} is a step that the desk follows for each request it gets."
        for number in range(1, 41)
    )
    parsed, chunks = chunks_of(policy("## 1. Steps", items))
    listed = blocks_of(parsed, BlockKind.LIST_ITEM)

    assert len(chunks) >= 2  # 600 tokens of items
    assert {chunk.char_start for chunk in chunks} <= {item.start for item in listed}
    assert {chunk.char_end for chunk in chunks} <= {item.end for item in listed}
    for before, after in pairwise(chunks):
        assert after.char_start > before.char_end


def test_a_table_that_fits_joins_the_open_passage() -> None:
    table = f"{TABLE_HEADER}\n| Pune | Rs. 5,000 | Rs. 900 |"
    _, chunks = chunks_of(policy("## 1. Allowances", "The amounts are these.", table))

    assert [chunk.content for chunk in chunks] == [
        "The amounts are these.\n\nCity | Hotel | Meals\nPune | Rs. 5,000 | Rs. 900"
    ]


def test_a_long_table_is_split_between_rows_each_part_with_its_header_row() -> None:
    rows = "\n".join(f"| City {number} | Rs. {number},000 | Rs. 900 |" for number in range(1, 61))
    parsed, chunks = chunks_of(policy("## 1. Allowances", f"{TABLE_HEADER}\n{rows}"))
    text = parsed.text or ""
    lead = "City | Hotel | Meals" + ROW_SEPARATOR

    assert len(chunks) >= 2  # 720 tokens of rows
    assert chunks[0].lead_chars == 0
    assert chunks[0].content.startswith(lead)
    for chunk in chunks[1:]:
        assert chunk.lead_chars == len(lead)
        assert chunk.content.startswith(lead + "City ")
    for chunk in chunks:
        assert text[chunk.char_start - 1] == ROW_SEPARATOR
        assert chunk.char_end == len(text) or text[chunk.char_end] == ROW_SEPARATOR
    assert "".join(chunk.content[chunk.lead_chars :] + ROW_SEPARATOR for chunk in chunks) == (
        text[chunks[0].char_start :] + ROW_SEPARATOR
    )


def test_a_table_header_row_too_long_to_repeat_is_not_repeated() -> None:
    header = "| " + "Allowance " * (LEAD_MAX_TOKENS + 20) + "| Amount |\n| --- | --- |"
    rows = "\n".join(f"| City {number} | Rs. {number},000 |" for number in range(1, 61))
    _, chunks = chunks_of(policy("## 1. Allowances", f"{header}\n{rows}"))

    assert len(chunks) >= 2  # 600 tokens of rows
    assert {chunk.lead_chars for chunk in chunks} == {0}


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("a clause without an end " * 400, id="words"),
        pytest.param("x" * 9_000, id="one-word"),
    ],
)
def test_text_longer_than_a_passage_is_cut_within_the_caps(body: str) -> None:
    parsed, chunks = chunks_of(policy("## 1. Notes", body))
    text = parsed.text or ""

    assert len(chunks) >= 2  # over the token or the character cap
    assert chunks[0].char_start == text.index(body.strip()[:10])
    assert chunks[-1].char_end == len(text)
    for before, after in pairwise(chunks):
        assert text[before.char_end : after.char_start].strip() == ""


def test_a_policy_of_headings_alone_is_one_passage_of_them() -> None:
    parsed, chunks = chunks_of(policy("## 1. Scope", "## 2. Terms"))

    assert [(chunk.section_path, chunk.content) for chunk in chunks] == [((), parsed.text)]


def test_a_passage_starts_on_its_first_block_page() -> None:
    text = "1. One\n\nThe first page.\n\n2. Two\n\nThe second page."
    spans = [(0, 6), (8, 23), (25, 31), (33, 49)]
    kinds = [BlockKind.HEADING, BlockKind.PARAGRAPH, BlockKind.HEADING, BlockKind.PARAGRAPH]
    blocks = tuple(
        Block(kind, 1 if kind is BlockKind.HEADING else 0, start, end, page)
        for kind, (start, end), page in zip(kinds, spans, [1, 1, 2, 2], strict=True)
    )
    parsed = ParsedDocument(ParseStatus.PARSED, text=text, blocks=blocks, pages=2)

    chunks = chunk_document(parsed, title=TITLE, number=NUMBER, effective_from=EFFECTIVE)

    assert [(chunk.page, chunk.section_path, chunk.content) for chunk in chunks] == [
        (1, ("1. One",), "The first page."),
        (2, ("2. Two",), "The second page."),
    ]


def test_a_version_without_text_has_no_passages() -> None:
    empty = ParsedDocument(ParseStatus.EMPTY, error="No text.")

    assert chunk_document(empty, title=TITLE, number=NUMBER, effective_from=EFFECTIVE) == []


def test_the_same_text_gives_the_same_passages() -> None:
    first = chunks_of(policy("## 1. Rules", paragraph_over(900)))[1]

    assert chunks_of(policy("## 1. Rules", paragraph_over(900)))[1] == first
