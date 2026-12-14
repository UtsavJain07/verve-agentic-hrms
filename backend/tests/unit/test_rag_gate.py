"""The sentence gate: what is released, what is withheld and why, and where citations point."""

from typing import Final

import pytest

from testkit.ai import ManualTicker, fake_gateway
from testkit.rag import PINNED_THRESHOLDS, at_limit, down, passage
from verve.ai.llm import BudgetClass, CallContext, Purpose
from verve.ai.llm.faults import Fault, FaultOperation
from verve.ai.llm.gateway import Gateway
from verve.ai.rag.gate import SentenceGate, complete_sentences
from verve.ai.rag.schemas import Highlight, WithheldReason
from verve.ai.rag.verify import (
    citations,
    cited_sentence,
    lexical_support,
    numbers,
    numbers_found,
    without_citations,
)

EARNED: Final = (
    "An employee may carry forward up to 10 days of unused earned leave into the next year. "
    "Earned leave beyond 10 days lapses on 31 March."
)
SICK: Final = "Sick leave cannot be carried forward. An employee gets 12 days of sick leave a year."
SOURCES: Final = [
    passage("earned", EARNED, section_path=("Earned leave",), char_start=100),
    passage("sick", SICK, section_path=("Sick leave",), char_start=400),
]
GROUND: Final = CallContext(purpose=Purpose.GROUND, budget_class=BudgetClass.INTERACTIVE)
RELEASED: Final = "You can carry forward up to 10 days of unused earned leave [1]."


def gate(gateway: Gateway | None = None) -> SentenceGate:
    thresholds = PINNED_THRESHOLDS
    return SentenceGate(
        SOURCES,
        gateway=gateway or fake_gateway(),
        call=GROUND,
        support_threshold=dict(thresholds.grounding),
        lexical_threshold=thresholds.support(None),
    )


async def through(answer: str, gateway: Gateway | None = None) -> SentenceGate:
    checked = gate(gateway)
    for piece in answer.split(" "):
        await checked.feed(piece + " ")
    await checked.finish()
    return checked


async def test_a_cited_supported_sentence_is_released_with_its_quote_and_highlight() -> None:
    checked = await through(RELEASED)

    (sentence,) = checked.checked
    assert sentence.released
    assert (sentence.index, sentence.text, sentence.cited) == (0, RELEASED, [1])
    assert (sentence.numbers_ok, sentence.method) == (True, "rerank")
    assert sentence.support == pytest.approx(1.0)
    (citation,) = sentence.citations
    quote = EARNED.split(". ")[0] + "."
    assert (citation.n, citation.quote) == (1, quote)
    assert citation.highlight == Highlight(start=100, end=100 + len(quote))


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ("Earned leave lapses after a year.", WithheldReason.NO_CITATION),
        ("Earned leave lapses on 31 March [3].", WithheldReason.UNKNOWN_CITATION),
        ("Earned leave lapses on 31 March [1, 3].", WithheldReason.UNKNOWN_CITATION),
        (
            "You can carry forward up to 15 days of unused earned leave [1].",
            WithheldReason.NUMBER_NOT_FOUND,
        ),
        ("Sick leave lapses on 31 March [2].", WithheldReason.NUMBER_NOT_FOUND),
        ("Interns receive a laptop allowance every quarter [1].", WithheldReason.LOW_SUPPORT),
    ],
)
async def test_a_sentence_that_fails_a_check_is_withheld_with_the_reason(
    answer: str, reason: WithheldReason
) -> None:
    checked = await through(answer)

    (sentence,) = checked.checked
    assert (sentence.released, sentence.reason, sentence.citations) == (False, reason, [])
    assert checked.released == []


async def test_every_sentence_is_checked_on_its_own_and_counted_in_order() -> None:
    answer = f"{RELEASED} Interns get a laptop [1]. Sick leave cannot be carried forward [2]."

    checked = await through(answer)

    assert [(s.index, s.released) for s in checked.checked] == [(0, True), (1, False), (2, True)]
    assert checked.checked[2].grounding() == {
        "index": 2,
        "text": "Sick leave cannot be carried forward [2].",
        "cited": [2],
        "support": pytest.approx(1.0),
        "method": "rerank",
        "numbers_ok": True,
        "released": True,
        "reason": None,
    }


async def test_not_covered_is_never_released_nor_counted() -> None:
    checked = await through("NOT_COVERED")

    assert (checked.not_covered, checked.checked) == (True, [])


async def test_markers_after_the_full_stop_belong_to_the_sentence_before() -> None:
    answer = (
        "You can carry forward up to 10 days of unused earned leave. [1] "
        "Sick leave cannot be carried forward. [2]"
    )

    checked = await through(answer)

    assert [s.text for s in checked.released] == [
        "You can carry forward up to 10 days of unused earned leave. [1]",
        "Sick leave cannot be carried forward. [2]",
    ]


async def test_a_sentence_waits_for_markers_that_are_still_arriving() -> None:
    checked = gate()

    assert await checked.feed("Sick leave cannot be carried forward. ") == []
    assert await checked.feed("[") == []
    assert await checked.feed("2") == []
    assert await checked.feed("] ") == []
    # Text after the markers starts the next sentence, so the one before is complete.
    (released,) = await checked.feed("Earned")
    assert released.text == "Sick leave cannot be carried forward. [2]"

    assert await checked.feed(" leave lapses on 31 March [1]. ") == []
    (last,) = await checked.finish()
    assert last.text == "Earned leave lapses on 31 March [1]."


async def test_the_answer_checks_the_same_however_it_is_split() -> None:
    answer = f"{RELEASED} Sick leave cannot be carried forward [2]. Interns get a laptop [1]."
    whole = gate()
    await whole.feed(answer)
    await whole.finish()
    by_character = gate()
    for character in answer:
        await by_character.feed(character)
    await by_character.finish()

    assert by_character.checked == whole.checked


@pytest.mark.parametrize(
    "fault",
    [at_limit(FaultOperation.RERANK), down(FaultOperation.RERANK)],
    ids=["at its limit", "out of reach"],
)
async def test_without_the_reranker_support_is_the_share_of_words_the_sources_hold(
    fault: Fault,
) -> None:
    # The ticker passes the retries' waits in virtual time.
    gateway = Gateway.fake(faults=[fault], ticker=ManualTicker())

    checked = await through(f"{RELEASED} Interns get a laptop [1].", gateway)

    assert checked.lexical
    assert [(s.method, s.released) for s in checked.checked] == [
        ("lexical", True),
        ("lexical", False),
    ]
    assert checked.checked[0].support == pytest.approx(1.0)


def test_citations_are_read_in_every_form_and_counted_once() -> None:
    assert citations("Text [1].") == [1]
    assert citations("Text [2, 1] and [1][3].") == [2, 1, 3]
    assert citations("Text [a] and [].") == []
    assert without_citations("Up to 10 days [1, 2] apply [3] .") == "Up to 10 days apply."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("₹1,00,000 a year", ["100000"]),
        ("100,000 or 1,000.50", ["100000", "1000.50"]),
        ("12.5 % and 40%", ["12.5%", "40%"]),
        ("on 31 March 2026", ["31", "2026"]),
        ("version v2 of COVID-19", ["19"]),
        ("no numbers", []),
    ],
)
def test_numbers_are_normalised_before_they_are_compared(text: str, expected: list[str]) -> None:
    assert numbers(text) == expected


def test_a_number_must_appear_in_the_cited_sources() -> None:
    sources = ["The cap is ₹1,00,000 and 40% of basic pay; 10 days carry over."]

    assert numbers_found("Up to 100000 [1].", sources)
    assert numbers_found("Up to ₹1,00,000 and 40% [1].", sources)
    assert numbers_found("Ten days, that is 10 [1].", sources)
    assert not numbers_found("Up to 50% [1].", sources)
    assert not numbers_found("Up to 10% [1].", sources)
    assert not numbers_found("Up to 15 days [1].", sources)


def test_lexical_support_reads_every_cited_passage_together() -> None:
    assert lexical_support("earned leave and sick leave", [EARNED, SICK]) == 1.0
    assert lexical_support("earned leave and sick leave", [SICK]) == pytest.approx(2 / 3)
    assert lexical_support("the and of", [EARNED]) == 0.0


def test_a_highlight_skips_a_repeated_table_header() -> None:
    header_row = "| Grade | Days |\n"
    body = "Grades A to C get 12 days. Grade D gets 15 days."
    table = passage("table", header_row + body, char_start=500, lead_chars=len(header_row))

    citation = cited_sentence("Grade D gets 15 days", table, 2)

    assert citation.quote == "Grade D gets 15 days."
    start = 500 + body.index("Grade D")
    assert citation.highlight == Highlight(start=start, end=start + len("Grade D gets 15 days."))


def test_no_shared_word_means_no_highlight() -> None:
    citation = cited_sentence("Interns get laptops", SOURCES[1], 2)

    assert (citation.n, citation.highlight) == (2, None)
    assert citation.quote == SICK


def test_complete_sentences_keep_the_last_one_open_until_the_answer_ends() -> None:
    text = "One [1]. Two [2]. Thr"

    assert complete_sentences(text, 0, final=False) == [("One [1].", 8), ("Two [2].", 17)]
    assert complete_sentences(text, 17, final=True) == [("Thr", 21)]
