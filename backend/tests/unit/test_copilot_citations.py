"""The quote a copilot citation shows: a passage's sentence closest to the question."""

from typing import Final

from verve.ai.copilot.nodes.synthesize import QUOTE_MAX, citation, closest_sentence
from verve.ai.copilot.state import SourceKind, SourceRef
from verve.ai.guardrails.datamark import DataKind, mark_untrusted

QUESTION: Final = "Who is out next week and does that break our on-call policy?"
ROTATION: Final = (
    "Every team that runs a production service keeps an on-call rotation. "
    "Nobody is on call for more than one week in four. "
    "A rotation needs at least five people: if so many people are out in any week that fewer "
    "than five are left, that breaks this policy."
)


def passage(text: str) -> SourceRef:
    return SourceRef(
        n=2,
        kind=SourceKind.PASSAGE,
        title="On-call policy",
        text=mark_untrusted(text, DataKind.PASSAGE),
    )


def test_a_passage_quotes_its_sentence_closest_to_the_question() -> None:
    quote = citation(passage(ROTATION), QUESTION)["quote"]

    assert quote.startswith("A rotation needs at least five people")
    assert "<data" not in quote


def test_the_first_of_equally_close_sentences_wins() -> None:
    text = "Leave is booked in Verve. Leave needs approval."

    assert closest_sentence("When is leave approved?", text) == "Leave is booked in Verve."


def test_a_passage_sharing_no_word_with_the_question_shows_its_start() -> None:
    quote = citation(passage(ROTATION), "What is the dress code?")["quote"]

    assert quote == ROTATION[:QUOTE_MAX]


def test_a_long_sentence_is_cut_at_a_word() -> None:
    text = "The rotation " + "covers every service of the team " * 20 + "around the clock."

    quote = closest_sentence("Which services does the rotation cover?", text)

    assert len(quote) <= QUOTE_MAX
    assert quote.endswith("…")
    assert quote.startswith("The rotation covers")


def test_a_tool_fact_shows_its_start() -> None:
    fact = SourceRef(
        n=1,
        kind=SourceKind.TOOL,
        title="Who is out",
        text="6 people are out from 2 Nov to 6 Nov.\nThe rotation breaks next week.",
        tool="who_is_out",
    )

    quote = citation(fact, QUESTION)["quote"]

    assert quote == "6 people are out from 2 Nov to 6 Nov. The rotation breaks next week."
