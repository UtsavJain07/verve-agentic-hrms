"""Splitting text into sentences: spans of character offsets, without the whitespace around them."""

import dataclasses

import pytest
from hypothesis import given
from hypothesis import strategies as st

from verve.ai.text.sentences import Span, split_sentences

NO_BREAK_SPACE = chr(0xA0)
# Characters the generated texts are made of: letters, marks that end sentences, a comma and
# whitespace of several kinds.
CHARACTERS = st.sampled_from(["a", "b", ".", "?", "!", ",", " ", "\n", "\t", NO_BREAK_SPACE])


def sentences(text: str) -> list[str]:
    return [text[span.start : span.end] for span in split_sentences(text)]


def test_full_stops_question_marks_and_exclamation_marks_end_sentences() -> None:
    text = "Leave is approved. Is it paid? Yes, it is!"

    assert sentences(text) == ["Leave is approved.", "Is it paid?", "Yes, it is!"]


def test_a_run_of_marks_stays_with_its_sentence() -> None:
    assert sentences("Really?! Yes!! Fine.") == ["Really?!", "Yes!!", "Fine."]


def test_list_items_on_their_own_lines_are_sentences_of_their_own() -> None:
    text = "- Apply early\n- Attach the certificate"

    assert sentences(text) == ["- Apply early", "- Attach the certificate"]


def test_a_full_stop_inside_a_number_ends_nothing() -> None:
    text = "Employees earn 1.5 days a month. Carry forward is allowed"

    assert sentences(text) == ["Employees earn 1.5 days a month.", "Carry forward is allowed"]


def test_spans_leave_out_the_whitespace_around_a_sentence() -> None:
    assert split_sentences("  Leave is approved.\n\n") == [Span(2, 20)]


@pytest.mark.parametrize("text", ["", " ", "\n\n\t "], ids=["empty", "a space", "blank lines"])
def test_text_without_words_holds_no_sentence(text: str) -> None:
    assert split_sentences(text) == []


def test_a_span_cannot_be_changed() -> None:
    span = Span(0, 4)

    with pytest.raises(dataclasses.FrozenInstanceError):
        span.start = 1  # type: ignore[misc]


@given(st.lists(CHARACTERS, max_size=60).map("".join))
def test_sentences_are_ordered_trimmed_and_hold_every_visible_character(text: str) -> None:
    spans = split_sentences(text)
    covered: set[int] = set()
    previous_end = 0
    for span in spans:
        piece = text[span.start : span.end]
        assert previous_end <= span.start < span.end <= len(text)
        assert piece == piece.strip()
        covered.update(range(span.start, span.end))
        previous_end = span.end

    assert {index for index, char in enumerate(text) if not char.isspace()} <= covered
