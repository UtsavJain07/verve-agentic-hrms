"""Splitting text into sentences, as character offsets into it.

Passages are cut between sentences, and an answer's sentences are checked one by one against
their sources, so both read sentences the same way:

- A run of `.`, `?` or `!` ends a sentence when whitespace or the end of the text follows it.
  Closing quotes and brackets after the run, and citation markers such as `[2]` or `[1, 3]`,
  belong to the sentence they close.
- A full stop ends nothing after a common abbreviation (`e.g.`, `i.e.`, `etc.`, `Rs.`,
  `approx.` and the like; `No.` only before a number), after an initial such as the `K.` of
  "K. Rao", after the number of a numbered heading or item at the start of a line ("2. Scope",
  "4.1. Carry forward"), or when the next word starts in lower case ("approx. two days").
  A full stop inside a number ("1.5 days") never ends one, since no whitespace follows it.
- A line break always ends a sentence: list items, table rows and headings on lines of their
  own are sentences of their own.

Spans leave out the whitespace around a sentence; text that is only whitespace holds none.
"""

import re
from dataclasses import dataclass
from typing import Final

# Words a full stop follows without ending the sentence, lower-cased and without that stop.
ABBREVIATIONS: Final = frozenset(
    {
        "approx",
        "cf",
        "dept",
        "dr",
        "e.g",
        "etc",
        "govt",
        "i.e",
        "incl",
        "max",
        "min",
        "mr",
        "mrs",
        "ms",
        "nos",
        "prof",
        "pvt",
        "rs",
        "sr",
        "st",
        "viz",
        "vs",
    }
)
# Abbreviations that are one only before a number, as in "No. 4"; elsewhere they are words.
NUMBER_ABBREVIATIONS: Final = frozenset({"no"})
# A run of sentence marks, what closes with it, and the citation markers right after it.
SENTENCE_END: Final = re.compile(
    r"[.?!]+[\"')\]\u2019\u201d]*(?:\[\d+(?:\s*,\s*\d+)*\])*(?=\s|\Z)|\n"
)
# Opening quotes and brackets that may stand before the word a full stop follows.
OPENERS: Final = "\"'([\u2018\u201c"
NUMBERED: Final = re.compile(r"\d+(?:\.\d+)*")
NON_SPACE: Final = re.compile(r"\S")


@dataclass(frozen=True, slots=True)
class Span:
    """Where a sentence is: `text[start:end]`.

    Attributes:
        start: The offset of its first character.
        end: The offset after its last character.
    """

    start: int
    end: int


def split_sentences(text: str) -> list[Span]:
    """Return the sentences of `text` in order, without the whitespace around them.

    Text that is only whitespace holds no sentence; the end of the text ends the last one.
    """
    spans: list[Span] = []
    start = 0
    for match in SENTENCE_END.finditer(text):
        if match.group() == "\n" or _ends_sentence(text, match.start(), match.end()):
            _add_trimmed(spans, text, start, match.end())
            start = match.end()
    _add_trimmed(spans, text, start, len(text))
    return spans


def _ends_sentence(text: str, mark: int, after: int) -> bool:
    """Whether the marks at `text[mark:after]` end a sentence; see the module's description."""
    if text[mark] != "." or text[mark:after].startswith(".."):
        # A question, an exclamation or an ellipsis ends one, whatever follows.
        return True
    word_start = _word_start(text, mark)
    word = text[word_start:mark].lstrip(OPENERS)
    visible = NON_SPACE.search(text, after)
    following = "" if visible is None else visible.group()
    if _abbreviation(word, following):
        return False
    if len(word) == 1 and word.isalpha() and word.isupper():
        return False
    if NUMBERED.fullmatch(word) and _starts_line(text, word_start):
        return False
    return not following.islower()


def _abbreviation(word: str, following: str) -> bool:
    """Whether `word` is an abbreviation before the character `following` it."""
    lowered = word.lower()
    if lowered in ABBREVIATIONS:
        return True
    return lowered in NUMBER_ABBREVIATIONS and following.isdigit()


def _word_start(text: str, end: int) -> int:
    """Return where the word that ends at `end` starts: after the whitespace before it."""
    index = end
    while index > 0 and not text[index - 1].isspace():
        index -= 1
    return index


def _starts_line(text: str, start: int) -> bool:
    """Whether only spaces and tabs stand between the line's start and `start`."""
    index = start
    while index > 0 and text[index - 1] in " \t":
        index -= 1
    return index == 0 or text[index - 1] == "\n"


def _add_trimmed(spans: list[Span], text: str, start: int, end: int) -> None:
    """Add `text[start:end]` without its leading and trailing whitespace, unless nothing is left."""
    piece = text[start:end]
    first = start + len(piece) - len(piece.lstrip())
    last = end - (len(piece) - len(piece.rstrip()))
    if first < last:
        spans.append(Span(first, last))
