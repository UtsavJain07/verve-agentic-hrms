"""Counting text in the bge embedding model's tokens, without a tokenizer library.

The embedding model reads at most `MAX_INPUT_TOKENS` tokens, so chunks, headers and questions are
measured in its tokens. `count_tokens` gives the count of the model's own tokenizer (BERT's
WordPiece with lower-casing, as the model's configuration sets it), leaving out the two special
tokens the model adds around every text:

1. The five special tokens written out, such as `[UNK]`, count one token each.
2. Control, format and private-use characters are dropped; whitespace separates words; each CJK
   ideograph is a word of its own.
3. Accents are stripped (canonical decomposition, then the nonspacing marks dropped), and each
   character is lower-cased.
4. Each punctuation character (Unicode's P categories, and every ASCII symbol) is a word of its
   own.
5. A word is cut into the longest vocabulary entries that fit, left to right, the pieces after the
   first written with `##`. A word of more than 100 characters, or one with a part no entry fits,
   is one unknown token.

The model's tokenizer reads characters with Unicode 8.0's tables and this counter with Python's,
which are newer: the few hundred punctuation marks, nonspacing marks and format characters added
to Unicode since then (none of them found in everyday text) are plain letters to the tokenizer
and may count differently here.

The vocabulary ships as `bge_vocab.hashes`: one 64-bit BLAKE2b digest of each entry per line, so
the file holds no word and a lookup is a digest in a set.
"""

import hashlib
import re
import string
import unicodedata
from collections.abc import Iterator
from functools import cache, lru_cache
from pathlib import Path
from typing import Final, NamedTuple

# The most tokens the embedding model reads: it cuts a longer text.
MAX_INPUT_TOKENS: Final = 512
# The most tokens of a chunk, its contextual header and its body together.
CHUNK_TOKEN_CAP: Final = 440
# The most tokens of a contextual header.
HEADER_TOKEN_CAP: Final = 80

VOCABULARY_FILE: Final = Path(__file__).resolve().parent / "bge_vocab.hashes"
VOCABULARY_SIZE: Final = 30_522
VOCABULARY_PERSON: Final = b"bge-vocab-v1"
DIGEST_BYTES: Final = 8
CONTINUATION: Final = "##"
MAX_WORD_CHARACTERS: Final = 100
# The longest entries: 18 characters at the start of a word, 10 after `##`. No longer candidate
# can be an entry, so the search for the longest match starts there.
LONGEST_START: Final = 18
LONGEST_CONTINUATION: Final = 10
# The special tokens, which the tokenizer finds in the text before anything else.
SPECIAL_TOKENS: Final = re.compile(r"\[(?:PAD|UNK|CLS|SEP|MASK)\]")
# The whitespace the tokenizer splits at: tab, line feed, carriage return, and the space, line
# and paragraph separators. The other characters Python calls whitespace (vertical tab, form
# feed, the information separators, next line) are control characters, which it drops without
# splitting a word.
WHITESPACE: Final = (
    *(0x09, 0x0A, 0x0D, 0x20, 0xA0, 0x1680),
    *range(0x2000, 0x200B),
    *(0x2028, 0x2029, 0x202F, 0x205F, 0x3000),
)
# Runs of text between whitespace. None of the characters is special inside brackets.
RUNS: Final = re.compile("[^" + "".join(map(chr, WHITESPACE)) + "]+")
# CJK ideographs, which BERT sets apart as words of their own. The sixth range starts where the
# model's tokenizer starts it, at 0x2B920 (BERT's own list says 0x2B820).
CJK_RANGES: Final = (
    (0x4E00, 0x9FFF),
    (0x3400, 0x4DBF),
    (0x20000, 0x2A6DF),
    (0x2A700, 0x2B73F),
    (0x2B740, 0x2B81F),
    (0x2B920, 0x2CEAF),
    (0xF900, 0xFAFF),
    (0x2F800, 0x2FA1F),
)
REPLACEMENT_CHARACTER: Final = 0xFFFD
# Control, format, private-use and surrogate characters are dropped. Unassigned code points
# are not: the tokenizer reads them as letters.
DROPPED: Final = frozenset({"Cc", "Cf", "Co", "Cs"})
ASCII_PUNCTUATION: Final = frozenset(string.punctuation)
# Short runs and words come back again and again, so their counts are kept; a long run is
# counted each time, so a long text never fills the memory.
CACHED_RUN_CHARACTERS: Final = 40
RUN_CACHE_SIZE: Final = 16_384
WORD_CACHE_SIZE: Final = 16_384
CHARACTER_CACHE_SIZE: Final = 4_096


class _Word(NamedTuple):
    """A word as the tokenizer reads it.

    Attributes:
        start: Where its first character is, in the run read.
        end: Where it ends, after any accent or dropped character that follows it.
        text: The word normalized: accents stripped, lower case.
    """

    start: int
    end: int
    text: str


def count_tokens(text: str) -> int:
    """Return how many tokens the bge model's tokenizer makes of `text`, special tokens aside."""
    total = 0
    for _, segment, special in _segments(text):
        if special:
            total += 1
            continue
        total += sum(map(_count_run, RUNS.findall(segment)))
    return total


def truncate_tokens(text: str, limit: int) -> str:
    """Return the longest start of `text` that counts at most `limit` tokens, cut between words.

    A text that fits comes back whole. Otherwise the result ends with the last word that fits. A
    word that alone counts more than `limit` tokens can never fit whole, so it is cut between its
    pieces instead, where one of its characters ends; the result is empty when not even that much
    of the first word fits.

    Args:
        text: The text to shorten.
        limit: The most tokens the result may count.

    Returns:
        `text`, or a start of it whose `count_tokens` is at most `limit`.

    Raises:
        ValueError: If `limit` is negative.
    """
    if limit < 0:
        raise ValueError(f"A token limit cannot be negative; got {limit}.")
    used = 0
    cut = 0
    for start, end, pieces in _pieces_in(text):
        room = limit - used
        if len(pieces) <= room:
            used += len(pieces)
            cut = end
            continue
        if len(pieces) > limit and room > 0:
            inside = _cut_inside(text[start:end], pieces, room)
            if inside:
                cut = start + inside
        return text[:cut]
    return text


def _segments(text: str) -> Iterator[tuple[int, str, bool]]:
    """Yield the text around the special tokens and the special tokens, with where each starts."""
    position = 0
    if "[" in text:
        for match in SPECIAL_TOKENS.finditer(text):
            yield position, text[position : match.start()], False
            yield match.start(), match.group(), True
            position = match.end()
    yield position, text[position:], False


def _pieces_in(text: str) -> Iterator[tuple[int, int, tuple[int, ...]]]:
    """Yield each word of `text`: its start, its end, and where its pieces end in its text."""
    for offset, segment, special in _segments(text):
        if special:
            yield offset, offset + len(segment), (len(segment),)
            continue
        for run in RUNS.finditer(segment):
            begins = offset + run.start()
            for word in _words(run.group()):
                yield begins + word.start, begins + word.end, _word_pieces(word.text)


def _count_run(run: str) -> int:
    return _short_run_tokens(run) if len(run) <= CACHED_RUN_CHARACTERS else _run_tokens(run)


@lru_cache(maxsize=RUN_CACHE_SIZE)
def _short_run_tokens(run: str) -> int:
    return _run_tokens(run)


def _run_tokens(run: str) -> int:
    return sum(len(_word_pieces(word.text)) for word in _words(run))


def _words(run: str) -> Iterator[_Word]:
    """Yield the words the tokenizer reads in a run of text without whitespace.

    A character that reads as nothing (an accent of its own, or a dropped character) belongs to
    the word before it, so a word keeps its accents and a dropped character never splits a word.
    """
    start = end = 0
    parts: list[str] = []
    growing = False
    for index, character in enumerate(run):
        text, alone = _read_character(character)
        if text and (alone or not growing):
            if parts:
                yield _Word(start, end, "".join(parts))
            start, end, parts, growing = index, index + 1, [text], not alone
        elif parts:
            end = index + 1
            if text:
                parts.append(text)
    if parts:
        yield _Word(start, end, "".join(parts))


@lru_cache(maxsize=CHARACTER_CACHE_SIZE)
def _read_character(character: str) -> tuple[str, bool]:
    """Return how the tokenizer reads one character that is not whitespace.

    Returns:
        Its text once normalized (empty for a dropped character or an accent of its own), and
        whether that is a word of its own: a CJK ideograph or a punctuation character.
    """
    code = ord(character)
    if code == REPLACEMENT_CHARACTER or unicodedata.category(character) in DROPPED:
        return "", False
    decomposed = unicodedata.normalize("NFD", character)
    if any(low <= code <= high for low, high in CJK_RANGES):
        return decomposed, True
    # Lower-cased one character at a time, as the tokenizer does, so a capital sigma at the end
    # of a word becomes the ordinary small sigma, not the final form.
    text = "".join(part.lower() for part in decomposed if unicodedata.category(part) != "Mn")
    return text, len(text) == 1 and _is_punctuation(text)


def _is_punctuation(character: str) -> bool:
    return character in ASCII_PUNCTUATION or unicodedata.category(character).startswith("P")


def _word_pieces(word: str) -> tuple[int, ...]:
    """Return where each vocabulary piece of a normalized word ends; one piece when unknown."""
    if len(word) > MAX_WORD_CHARACTERS:
        return (len(word),)
    return _wordpiece(word)


@lru_cache(maxsize=WORD_CACHE_SIZE)
def _wordpiece(word: str) -> tuple[int, ...]:
    """Cut a word of at most 100 characters into the longest entries that fit, left to right."""
    vocabulary = _vocabulary()
    ends: list[int] = []
    start = 0
    while start < len(word):
        prefix = CONTINUATION if start else ""
        longest = LONGEST_CONTINUATION if start else LONGEST_START
        end = min(len(word), start + longest)
        while end > start and _digest(prefix + word[start:end]) not in vocabulary:
            end -= 1
        if end == start:
            # No entry starts here, so the whole word is one unknown token.
            return (len(word),)
        ends.append(end)
        start = end
    return tuple(ends)


def _digest(piece: str) -> int:
    hashed = hashlib.blake2b(piece.encode(), digest_size=DIGEST_BYTES, person=VOCABULARY_PERSON)
    return int.from_bytes(hashed.digest(), "big")


@cache
def _vocabulary() -> frozenset[int]:
    """Load the vocabulary's digests, once per process."""
    lines = VOCABULARY_FILE.read_text(encoding="ascii").split()
    digests = frozenset(int(line, 16) for line in lines)
    if len(lines) != VOCABULARY_SIZE or len(digests) != VOCABULARY_SIZE:
        raise RuntimeError(
            f"{VOCABULARY_FILE.name} holds {len(digests)} distinct digests on {len(lines)} lines, "
            f"not {VOCABULARY_SIZE}: the installation is damaged."
        )
    return digests


def _cut_inside(span: str, pieces: tuple[int, ...], room: int) -> int:
    """Return how much of a word's span holds its first pieces, at most `room` of them.

    The cut falls after a character of the span whose text ends exactly where a piece ends, so
    the start of the word reads as those pieces; 0 when no such place fits.
    """
    ends: dict[int, int] = {}
    length = 0
    for offset, character in enumerate(span, start=1):
        length += len(_read_character(character)[0])
        ends[length] = offset
    for count in range(min(room, len(pieces)), 0, -1):
        cut = ends.get(pieces[count - 1])
        if cut is not None:
            return cut
    return 0
