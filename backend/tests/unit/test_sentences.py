"""Sentences of policy text and of answers: abbreviations, numbers, headings and citations."""

import time

import pytest

from testkit.timing import budget
from verve.ai.text.sentences import split_sentences

# Plain policy prose, many times over: long text must split in linear time.
LONG_SENTENCE = "Earned leave carries forward up to 30 days, e.g. for planned holidays. "
LONG_TEXT_REPEATS = 4000
LONG_TEXT_SECONDS = 1.0


def sentences(text: str) -> list[str]:
    return [text[span.start : span.end] for span in split_sentences(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Rest days count, e.g. Sundays. Holidays do not.",
            ["Rest days count, e.g. Sundays.", "Holidays do not."],
        ),
        (
            "Use another type, i.e. Earned leave. Then apply.",
            ["Use another type, i.e. Earned leave.", "Then apply."],
        ),
        (
            "Bring forms, bills, etc. They help. Then wait.",
            ["Bring forms, bills, etc. They help.", "Then wait."],
        ),
        (
            "The allowance is Rs. 1,500 a day. It is paid monthly.",
            ["The allowance is Rs. 1,500 a day.", "It is paid monthly."],
        ),
        (
            "It takes approx. Two weeks. Plan ahead.",
            ["It takes approx. Two weeks.", "Plan ahead."],
        ),
    ],
    ids=["e.g.", "i.e.", "etc.", "Rs.", "approx."],
)
def test_common_abbreviations_end_no_sentence(text: str, expected: list[str]) -> None:
    assert sentences(text) == expected


def test_no_is_an_abbreviation_only_before_a_number() -> None:
    assert sentences("See form No. 12 for details. The answer is No. Ask HR.") == [
        "See form No. 12 for details.",
        "The answer is No.",
        "Ask HR.",
    ]


def test_an_initial_ends_no_sentence() -> None:
    assert sentences("Ask K. Rao in payroll. Then submit.") == [
        "Ask K. Rao in payroll.",
        "Then submit.",
    ]


def test_a_lower_case_word_after_a_full_stop_continues_the_sentence() -> None:
    assert sentences("The office opens at 9 a.m. on weekdays. Visitors sign in.") == [
        "The office opens at 9 a.m. on weekdays.",
        "Visitors sign in.",
    ]


@pytest.mark.parametrize("heading", ["2. Scope of the policy", "4.1. Carry forward", "  3. Notes"])
def test_the_number_of_a_numbered_heading_ends_no_sentence(heading: str) -> None:
    assert sentences(heading) == [heading.strip()]


def test_a_number_at_the_end_of_a_sentence_still_ends_it() -> None:
    assert sentences("Earned leave is 18. Sick leave is 12.") == [
        "Earned leave is 18.",
        "Sick leave is 12.",
    ]


def test_closing_quotes_and_brackets_stay_with_their_sentence() -> None:
    text = 'Write "approved." Then file it. (Keep a copy.) Done.'

    assert sentences(text) == ['Write "approved."', "Then file it.", "(Keep a copy.)", "Done."]


def test_citation_markers_after_the_full_stop_stay_with_their_sentence() -> None:
    text = "Casual leave is 12 days.[1] Sick leave needs a certificate.[2][3] Ask HR.[1, 4]"

    assert sentences(text) == [
        "Casual leave is 12 days.[1]",
        "Sick leave needs a certificate.[2][3]",
        "Ask HR.[1, 4]",
    ]


def test_questions_and_exclamations_end_sentences_whatever_follows() -> None:
    assert sentences("Is it paid? yes, always! and on time.") == [
        "Is it paid?",
        "yes, always!",
        "and on time.",
    ]


def test_an_ellipsis_ends_a_sentence() -> None:
    assert sentences("It depends... Ask your manager.") == ["It depends...", "Ask your manager."]


def test_line_breaks_end_sentences_even_inside_one() -> None:
    text = "Leave type | Days\nCasual leave (CL) | 12\nSick leave e.g.\nfor illness"

    assert sentences(text) == [
        "Leave type | Days",
        "Casual leave (CL) | 12",
        "Sick leave e.g.",
        "for illness",
    ]


def test_offsets_point_into_the_text() -> None:
    text = "  First one.   Second one?\n\nThird."

    spans = split_sentences(text)

    assert [(span.start, span.end) for span in spans] == [(2, 12), (15, 26), (28, 34)]


def test_long_text_splits_in_linear_time() -> None:
    text = LONG_SENTENCE * LONG_TEXT_REPEATS

    started = time.perf_counter()
    spans = split_sentences(text)
    elapsed = time.perf_counter() - started

    assert len(spans) == LONG_TEXT_REPEATS
    assert elapsed < budget(LONG_TEXT_SECONDS)
