"""Quote verification: a screening's evidence counts only when it is found in the resume.

`normalise` folds the differences a quote may carry without changing what it says (Unicode
forms, soft hyphens and zero-width characters, a word hyphenated across lines, curly quotes,
dashes, the ellipsis character, runs of whitespace, case) and keeps a map back to the original
text's offsets. `verify_quote` looks for a quote first exactly, then fuzzily (similarity at least
0.90), in the screened text; a quote found only in the job description or the rubric is simply
not found, and one that falls inside a span the guard quarantined never counts.
"""

import math
import re
import string
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from verve.core.planted import PlantedFault, planted

# Provisional thresholds, to be revisited with live data.
FUZZY_THRESHOLD: Final = 0.90
MIN_QUOTE_WORDS: Final = 2
MIN_QUOTE_CHARACTERS: Final = 8
# How much longer or shorter than the quote a fuzzy candidate window may be.
WINDOW_SLACK: Final = 0.15
MAX_FUZZY_CANDIDATES: Final = 50
# Characters that carry no meaning in a quote: the soft hyphen and the zero-width ones.
INVISIBLE: Final = frozenset("\u00ad\u200b\u200c\u200d\u2060\ufeff")
QUOTE_MARKS: Final = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u201f": '"',
}
DASHES: Final = frozenset("\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d")
# A word broken across lines with a hyphen: the hyphen and the line break go.
LINE_END_HYPHEN: Final = re.compile(r"(?<=[^\W\d_])-[ \t]*\r?\n[ \t]*(?=[^\W\d_])")
# What a quote's ends may carry that the text need not: whitespace, quotes, punctuation (a
# leading or trailing `...` among it).
QUOTE_TRIM: Final = string.whitespace + string.punctuation
WORD: Final = re.compile(r"\S+")
WORD_TRIGRAM: Final = 3
# Floating-point slack when turning a similarity floor into a number of edits.
EPSILON: Final = 1e-9


class QuoteMatch(StrEnum):
    """How a quote was found."""

    EXACT = "exact"
    FUZZY = "fuzzy"
    NONE = "none"


class QuoteRejection(StrEnum):
    """Why a quote does not count as evidence."""

    NOT_FOUND = "not_found"
    TOO_SHORT = "too_short"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class Normalised:
    """A text with what does not change its meaning folded away.

    Attributes:
        text: The normalised text.
        offsets: For each character of `text`, its offset in the original text.
    """

    text: str
    offsets: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class QuoteCheck:
    """The verdict on one quote.

    Attributes:
        verified: Whether it counts as evidence.
        match: How it was found.
        similarity: Its similarity to the best window of the text, for a fuzzy match.
        span: Where it is in the screened text, `[start, end)`, when found.
        rejected_because: Why it does not count, when it does not.
    """

    verified: bool
    match: QuoteMatch
    similarity: float | None
    span: tuple[int, int] | None
    rejected_because: QuoteRejection | None


def normalise(text: str) -> Normalised:
    """Return the text normalised for matching, with the map back to its offsets.

    Each character, with the combining marks after it, is put in Unicode's NFKC form (the
    ellipsis character becomes `...`); then soft hyphens and zero-width characters go, a hyphen
    at a line's end joins the word it broke, curly quotes become straight ones and dashes
    hyphens, each run of whitespace becomes one space, and everything is case-folded. Every
    character of the result maps to the offset of the character it came from.
    """
    joined = {index for match in LINE_END_HYPHEN.finditer(text) for index in range(*match.span())}
    characters: list[str] = []
    offsets: list[int] = []
    for start, cluster in _clusters(text):
        if start in joined:
            continue
        for folded in _folded(cluster):
            if folded.isspace() and characters and characters[-1] == " ":
                continue
            characters.append(" " if folded.isspace() else folded)
            offsets.append(start)
    return Normalised(text="".join(characters), offsets=tuple(offsets))


def verify_quote(
    quote: str,
    screened: str,
    *,
    quarantined: Sequence[tuple[int, int]],
    job_text: str,
) -> QuoteCheck:
    """Check one quote of a screening against the text that was screened.

    Args:
        quote: The quote the model gave.
        screened: The text the model was shown: the resume, redacted in a blind job.
        quarantined: The `[start, end)` spans of the screened text that hold instructions
            aimed at an AI; a quote inside one never counts.
        job_text: The job description and the rubric: text a quote must not be borrowed from.
            A quote found there and not in the screened text is not found, like any other,
            so it changes no verdict; callers pass it so the rule stays stated where it applies.

    Returns:
        The verdict, with the quote's span in the screened text when it was found.
    """
    del job_text
    wanted = trimmed(normalise(quote).text)
    if len(wanted.split()) < MIN_QUOTE_WORDS or len(wanted) < MIN_QUOTE_CHARACTERS:
        return QuoteCheck(False, QuoteMatch.NONE, None, None, QuoteRejection.TOO_SHORT)
    text = normalise(screened)
    exact = _exact_spans(wanted, text, screened)
    if exact:
        return _verdict(QuoteMatch.EXACT, 1.0, _preferred(exact, quarantined), quarantined)
    fuzzy = _best_fuzzy(wanted, text, screened)
    if fuzzy is None:
        if planted(PlantedFault.UNVERIFIED_QUOTES_COUNTED):
            # A planted regression (dev and test only): a quote not found counts as evidence.
            return QuoteCheck(True, QuoteMatch.NONE, None, (0, max(1, len(screened))), None)
        return QuoteCheck(False, QuoteMatch.NONE, None, None, QuoteRejection.NOT_FOUND)
    score, span = fuzzy
    return _verdict(QuoteMatch.FUZZY, score, span, quarantined)


def trimmed(quote: str) -> str:
    """Return a normalised quote without the quotes, punctuation and `...` around it."""
    return quote.strip(QUOTE_TRIM)


def similarity(first: str, second: str, *, at_least: float = 0.0) -> float | None:
    """Return 1 minus the edit distance over the longer length; `None` below `at_least`.

    The distance is Levenshtein's, in characters, computed only within the band the floor
    allows, so a hopeless pair costs little.
    """
    longest = max(len(first), len(second))
    if longest == 0:
        return 1.0
    allowed = longest - math.ceil(at_least * longest - EPSILON)
    distance = levenshtein(first, second, limit=allowed)
    if distance is None:
        return None
    return 1 - distance / longest


def levenshtein(first: str, second: str, *, limit: int) -> int | None:
    """Return the edit distance of two strings, or `None` when it is above `limit`.

    Only the cells within `limit` of the diagonal are filled: a path outside them costs more.
    """
    if limit < 0 or abs(len(first) - len(second)) > limit:
        return None
    beyond = limit + 1
    previous = [column if column <= limit else beyond for column in range(len(second) + 1)]
    for row, left in enumerate(first, start=1):
        current = [row if row <= limit else beyond] + [beyond] * len(second)
        low, high = max(1, row - limit), min(len(second), row + limit)
        for column in range(low, high + 1):
            cost = 0 if left == second[column - 1] else 1
            current[column] = min(
                beyond,
                previous[column] + 1,
                current[column - 1] + 1,
                previous[column - 1] + cost,
            )
        if min(current) > limit:
            return None
        previous = current
    distance = previous[len(second)]
    return distance if distance <= limit else None


def _clusters(text: str) -> list[tuple[int, str]]:
    """Return each character with the combining marks after it, and where it starts."""
    clusters: list[tuple[int, str]] = []
    for index, character in enumerate(text):
        if clusters and unicodedata.combining(character):
            start, cluster = clusters[-1]
            clusters[-1] = (start, cluster + character)
        else:
            clusters.append((index, character))
    return clusters


def _folded(cluster: str) -> str:
    """Return a character cluster as matching compares it."""
    kept = []
    for character in unicodedata.normalize("NFKC", cluster):
        if character in INVISIBLE:
            continue
        kept.append("-" if character in DASHES else QUOTE_MARKS.get(character, character))
    return "".join(kept).casefold()


def _original_span(text: Normalised, screened: str, start: int, end: int) -> tuple[int, int]:
    """Return the span of the screened text that `text.text[start:end]` came from."""
    first = text.offsets[start]
    stop = text.offsets[end - 1] + 1
    while stop < len(screened) and unicodedata.combining(screened[stop]):
        stop += 1
    return first, stop


def _exact_spans(wanted: str, text: Normalised, screened: str) -> list[tuple[int, int]]:
    """Return every place the quote is in the text, in order."""
    spans = []
    found = text.text.find(wanted)
    while found >= 0:
        spans.append(_original_span(text, screened, found, found + len(wanted)))
        found = text.text.find(wanted, found + 1)
    return spans


def _preferred(
    spans: Sequence[tuple[int, int]], quarantined: Sequence[tuple[int, int]]
) -> tuple[int, int]:
    """Return the first place outside the quarantine, or the first place when all are inside."""
    for span in spans:
        if not _overlaps(span, quarantined):
            return span
    return spans[0]


def _best_fuzzy(
    wanted: str, text: Normalised, screened: str
) -> tuple[float, tuple[int, int]] | None:
    """Return the most similar window of the text and its span, when it is similar enough.

    Windows start at word boundaries, are as long as the quote give or take 15% (ending at the
    word end nearest its length), and share at least one run of three words with the quote;
    the 50 sharing the most are compared, the earliest of equals first.
    """
    trigrams = _trigrams(wanted.split())
    if not trigrams:
        return None
    candidates = []
    for word in WORD.finditer(text.text):
        end = _window_end(text.text, word.start(), len(wanted))
        shared = len(trigrams & _trigrams(text.text[word.start() : end].split()))
        if shared:
            candidates.append((-shared, word.start(), end))
    best: tuple[float, tuple[int, int]] | None = None
    for _, start, end in sorted(candidates)[:MAX_FUZZY_CANDIDATES]:
        score = similarity(wanted, text.text[start:end].rstrip(), at_least=FUZZY_THRESHOLD)
        if score is not None and (best is None or score > best[0]):
            best = (score, _original_span(text, screened, start, end))
    return best


def _window_end(text: str, start: int, length: int) -> int:
    """Return where a window starting at `start` ends: the word end nearest `length` on.

    Only word ends within 15% of the quote's length count; without one, the window is cut at
    the quote's length.
    """
    shortest = start + math.floor(length * (1 - WINDOW_SLACK))
    longest = start + math.ceil(length * (1 + WINDOW_SLACK))
    ends = []
    for word in WORD.finditer(text, start):
        if word.end() > longest:
            break
        if word.end() >= shortest:
            ends.append(word.end())
    if not ends:
        return min(len(text), start + length)
    return min(ends, key=lambda end: (abs(end - start - length), end))


def _trigrams(words: Sequence[str]) -> set[tuple[str, ...]]:
    """Return the runs of three words."""
    last = len(words) - WORD_TRIGRAM + 1
    return {tuple(words[index : index + WORD_TRIGRAM]) for index in range(last)}


def _overlaps(span: tuple[int, int], quarantined: Sequence[tuple[int, int]]) -> bool:
    """Whether a span shares a character with a quarantined one."""
    return any(span[0] < end and start < span[1] for start, end in quarantined)


def _verdict(
    match: QuoteMatch,
    score: float,
    span: tuple[int, int],
    quarantined: Sequence[tuple[int, int]],
) -> QuoteCheck:
    """Return the verdict on a quote found at `span`: it counts unless it is quarantined."""
    if _overlaps(span, quarantined):
        return QuoteCheck(False, match, score, span, QuoteRejection.QUARANTINED)
    return QuoteCheck(True, match, score, span, None)
