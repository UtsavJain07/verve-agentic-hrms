"""Checks of an answer's sentence against the sources it cites, and where it is in them.

- `citations` reads a sentence's `[n]`, `[n, m]` and `[n][m]` markers.
- `numbers_found` checks that every number of the sentence appears in the cited sources, read by
  the shared normaliser (`verve.ai.guardrails.numbers`: rupee signs, Indian or Western grouping,
  lakh and crore, `%`): an answer never states an amount, a count or a date its sources do not.
- `lexical_support` is the share of the sentence's content words the cited passages hold: the
  support score when no reranker can give one.
- `cited_sentence` finds the source's sentence that shares the most words with the answer's, as
  the quote the citation shows and its place in the version's canonical text.
"""

import re
from decimal import Decimal
from typing import Final

from verve.ai.guardrails.numbers import NumberKind, NumberMention, normalise_number, numbers_in
from verve.ai.rag.retrieval import Candidate
from verve.ai.rag.schemas import QUOTE_MAX, SNIPPET_MAX, Highlight, SentenceCitation
from verve.ai.rag.words import clip, share, stems
from verve.ai.text.sentences import split_sentences

CITATION: Final = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
# A number not glued to a word or a decimal point before it: "v2" is a name, not a number.
NUMBER: Final = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{2,3})+|\d+)(?:\.(\d+))?(\s?%)?")
SPACES: Final = re.compile(r"\s+")
SPACE_BEFORE_MARK: Final = re.compile(r"\s+([.?!,;:])")


def citations(sentence: str) -> list[int]:
    """Return the source numbers a sentence cites, each once, in the order they first appear."""
    found = [int(n) for group in CITATION.findall(sentence) for n in group.split(",")]
    return list(dict.fromkeys(found))


def without_citations(sentence: str) -> str:
    """Return the sentence without its citation markers, as the support check reads it."""
    plain = SPACES.sub(" ", CITATION.sub("", sentence)).strip()
    return SPACE_BEFORE_MARK.sub(r"\1", plain)


def numbers(text: str) -> list[str]:
    """Return the numbers in a text, normalised: no grouping commas, `%` kept, `₹` dropped.

    "₹1,00,000" and "100,000" both give "100000"; "12.5 %" gives "12.5%".
    """
    found: list[str] = []
    for written in NUMBER.finditer(text):
        whole, decimals, percent = written.groups()
        value = normalise_number(written.group())
        # A grouping the normaliser does not read ("12,345,67") keeps its digits as written.
        number = (
            str(abs(value))
            if value is not None
            else whole.replace(",", "") + (f".{decimals}" if decimals else "")
        )
        found.append(number + ("%" if percent else ""))
    return found


def numbers_found(sentence: str, passages: list[str]) -> bool:
    """Return whether every number of the sentence appears in the passages.

    Numbers compare by value after normalising ("₹1,00,000" is "1 lakh" is "100000", and
    "1.23 lakh" stands for "₹1,23,456" rounded as written). A percentage must appear as a
    percentage; any other number, a date's digits included, may appear in any form. A code's
    digits ("COVID-19", "v2") are part of the code, not numbers.
    """
    found = [mention for passage in passages for mention in numbers_in(passage)]
    percents = {mention.value for mention in found if mention.kind is NumberKind.PERCENT}
    values = {mention.value for mention in found}
    # The markers' own digits are source numbers, not numbers of the sentence.
    stated = numbers_in(CITATION.sub("", sentence))
    return all(
        _appears(mention, percents if mention.kind is NumberKind.PERCENT else values)
        for mention in stated
        if mention.kind is not NumberKind.CODE_PART
    )


def _appears(mention: NumberMention, values: set[Decimal]) -> bool:
    """Whether a stated number is one of the values, exactly or rounded as written."""
    return mention.value in values or any(mention.stands_for(value) for value in values)


def lexical_support(sentence: str, passages: list[str]) -> float:
    """Return the share of the sentence's content words that the passages hold, from 0 to 1."""
    return share(stems(sentence), " ".join(passages))


def cited_sentence(sentence: str, source: Candidate, n: int) -> SentenceCitation:
    """Return the citation of a source: the sentence of it closest to the answer's, and where.

    The source's sentences are read after its repeated table header (`lead_chars`), so the
    offsets fall in the version's canonical text: `char_start + (span.start - lead_chars)`.

    Args:
        sentence: The answer's sentence, without its citation markers.
        source: The cited passage.
        n: Its number.

    Returns:
        The quote and its highlight; the passage's start and no highlight when no sentence of it
        shares a word with the answer's.
    """
    body = source.content[source.lead_chars :]
    wanted = stems(sentence)
    best, best_shared = None, 0
    for span in split_sentences(body):
        shared = len(wanted & stems(body[span.start : span.end]))
        if shared > best_shared:
            best, best_shared = span, shared
    if best is None:
        return SentenceCitation(
            n=n, quote=clip(body or source.content, SNIPPET_MAX), highlight=None
        )
    start = min(max(source.char_start + best.start, source.char_start), source.char_end)
    end = min(max(source.char_start + best.end, start), source.char_end)
    return SentenceCitation(
        n=n,
        quote=clip(body[best.start : best.end], QUOTE_MAX),
        highlight=Highlight(start=start, end=end),
    )
