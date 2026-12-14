"""Counting bge tokens: the model tokenizer's counts, cuts between words, and speed.

`fixtures/bge_tokens.json` holds 40 texts with the counts the model's own tokenizer gave for them,
counted once outside the project with the tokenizer library; every count must match. The direct
tests below pin the rules one at a time, and their numbers come from the same tokenizer.
"""

import hashlib
import json
import random
import time
from pathlib import Path
from typing import Any, Final

import pytest
from hypothesis import given
from hypothesis import strategies as st

from testkit.timing import budget
from verve.ai.text import tokens
from verve.ai.text.tokens import (
    CHUNK_TOKEN_CAP,
    HEADER_TOKEN_CAP,
    MAX_INPUT_TOKENS,
    VOCABULARY_FILE,
    VOCABULARY_SIZE,
    count_tokens,
    truncate_tokens,
)

FIXTURE: Final = Path(__file__).resolve().parents[1] / "fixtures" / "bge_tokens.json"
CASES: Final[list[dict[str, Any]]] = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
# The SHA-256 of `bge_vocab.hashes` as written from the model's vocabulary: the fixture's counts
# were checked against this file.
VOCABULARY_SHA256: Final = "cef11c31a0b913bf3574fd49fea7bca0a9abf707ada92234d9b3d5c4de077459"
HEX_DIGITS: Final = frozenset("0123456789abcdef")

COMBINING_ACUTE: Final = chr(0x301)
E_ACUTE: Final = chr(0xE9)
CAPITAL_E_ACUTE: Final = chr(0xC9)
I_DIAERESIS: Final = chr(0xEF)
SOFT_HYPHEN: Final = chr(0xAD)
ZERO_WIDTH_SPACE: Final = chr(0x200B)
ZERO_WIDTH_JOINER: Final = chr(0x200D)
BYTE_ORDER_MARK: Final = chr(0xFEFF)
REPLACEMENT_CHARACTER: Final = chr(0xFFFD)
VERTICAL_TAB: Final = chr(0x0B)
NEXT_LINE: Final = chr(0x85)
NO_BREAK_SPACE: Final = chr(0xA0)
THIN_SPACE: Final = chr(0x2009)
IDEOGRAPHIC_SPACE: Final = chr(0x3000)
NOT_EQUAL: Final = chr(0x2260)
SMILE: Final = chr(0x1F642)
UNASSIGNED: Final = chr(0x378)
# Four CJK ideographs (a leave policy, in Chinese) and three Hangul syllables (Korean, in Korean).
IDEOGRAPHS: Final = "".join(map(chr, (0x4F11, 0x5047, 0x653F, 0x7B56)))
HANGUL: Final = "".join(map(chr, (0xD55C, 0xAD6D, 0xC5B4)))
SENTENCE: Final = "The leave policy applies to every employee."

# Pieces of the generated texts: words, accents, punctuation, each kind of whitespace, dropped
# characters, an ideograph, a Hangul syllable, an emoji, special tokens and halves of one.
FRAGMENTS: Final = st.sampled_from(
    [
        "leave",
        "Policy",
        "reimbursement",
        "abcdefghij" * 11,
        "12,50,000",
        E_ACUTE,
        "e",
        COMBINING_ACUTE,
        ",",
        "...",
        "(",
        " ",
        "\n",
        "\t",
        NO_BREAK_SPACE,
        VERTICAL_TAB,
        ZERO_WIDTH_SPACE,
        SOFT_HYPHEN,
        NOT_EQUAL,
        IDEOGRAPHS[0],
        HANGUL[0],
        SMILE,
        "[UNK]",
        "[UN",
        "K]",
    ]
)
TEXTS: Final = st.lists(FRAGMENTS, max_size=30).map("".join)

TIMED_CHARACTERS: Final = 300_000
TIMED_RUNS: Final = 3
BUDGET_SECONDS: Final = 1.0


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_counts_match_the_model_tokenizer(case: dict[str, Any]) -> None:
    assert count_tokens(case["text"]) == case["tokens"]


def test_the_fixture_holds_forty_named_cases() -> None:
    assert len(CASES) == 40
    assert len({case["name"] for case in CASES}) == len(CASES)


def test_the_vocabulary_file_is_the_one_the_counts_were_checked_with() -> None:
    data = VOCABULARY_FILE.read_bytes()
    lines = data.decode("ascii").split("\n")

    assert lines.pop() == ""
    assert len(lines) == len(set(lines)) == VOCABULARY_SIZE
    assert all(len(line) == 16 and set(line) <= HEX_DIGITS for line in lines)
    assert hashlib.sha256(data).hexdigest() == VOCABULARY_SHA256


def test_a_damaged_vocabulary_file_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    damaged = tmp_path / "bge_vocab.hashes"
    damaged.write_text("0123456789abcdef\n" * 3, encoding="ascii")
    monkeypatch.setattr(tokens, "VOCABULARY_FILE", damaged)
    forget_counted_text()
    tokens._vocabulary.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="damaged"):
            count_tokens("leave")
    finally:
        # The next count loads the real file again.
        tokens._vocabulary.cache_clear()


def test_the_chunk_cap_leaves_room_for_the_two_special_tokens() -> None:
    assert (MAX_INPUT_TOKENS, CHUNK_TOKEN_CAP, HEADER_TOKEN_CAP) == (512, 440, 80)
    assert HEADER_TOKEN_CAP < CHUNK_TOKEN_CAP <= MAX_INPUT_TOKENS - 2


@pytest.mark.parametrize(
    "text",
    ["", " ", "\t\n\r\n", NO_BREAK_SPACE + THIN_SPACE + IDEOGRAPHIC_SPACE],
    ids=["empty", "a space", "tabs and line breaks", "other spaces"],
)
def test_empty_text_and_whitespace_count_nothing(text: str) -> None:
    assert count_tokens(text) == 0


@pytest.mark.parametrize(
    "text",
    [
        ZERO_WIDTH_SPACE,
        "\x00",
        BYTE_ORDER_MARK,
        REPLACEMENT_CHARACTER,
        COMBINING_ACUTE,
        SOFT_HYPHEN + ZERO_WIDTH_JOINER,
    ],
    ids=["zero-width space", "null", "byte order mark", "replacement", "lone accent", "format"],
)
def test_dropped_characters_and_lone_accents_count_nothing(text: str) -> None:
    assert count_tokens(text) == 0


@pytest.mark.parametrize(
    "dropped",
    [SOFT_HYPHEN, ZERO_WIDTH_SPACE, VERTICAL_TAB, NEXT_LINE],
    ids=["soft hyphen", "zero-width space", "vertical tab", "next line"],
)
def test_a_dropped_character_never_splits_a_word(dropped: str) -> None:
    assert count_tokens(f"pay{dropped}roll") == count_tokens("payroll") == 1


def test_accents_and_case_change_nothing() -> None:
    accented = f"R{E_ACUTE}sum{E_ACUTE} CAF{CAPITAL_E_ACUTE} Na{I_DIAERESIS}ve"
    decomposed = f"re{COMBINING_ACUTE}sume{COMBINING_ACUTE}"

    assert count_tokens(accented) == count_tokens("resume cafe naive") == 3
    assert count_tokens(decomposed) == count_tokens(f"r{E_ACUTE}sum{E_ACUTE}") == 1


def test_punctuation_is_a_word_of_its_own() -> None:
    assert count_tokens("leave,policy") == count_tokens("leave , policy") == 3
    # The sign decomposes into "=" and a mark, so it splits like "=".
    assert count_tokens(f"a{NOT_EQUAL}b") == 3


def test_each_cjk_ideograph_is_a_word_of_its_own() -> None:
    assert count_tokens(IDEOGRAPHS) == 4


def test_a_word_that_no_entry_fits_is_one_unknown_token() -> None:
    assert count_tokens(SMILE) == 1
    assert count_tokens(f"leave{SMILE}policy") == 1


def test_unassigned_code_points_read_as_letters() -> None:
    assert count_tokens(UNASSIGNED) == 1
    assert count_tokens(f"a{UNASSIGNED}b") == 1


def test_special_tokens_written_out_count_one_token_each() -> None:
    assert count_tokens("[UNK]") == 1
    assert count_tokens("[CLS][SEP] [MASK] [PAD]") == 4
    assert count_tokens("leave[UNK]policy") == 3
    # Lower case is not a special token: two brackets and a word of two pieces.
    assert count_tokens("[unk]") == 4


def test_a_word_of_more_than_100_characters_is_one_unknown_token() -> None:
    assert count_tokens("leave" * 20) == 39
    assert count_tokens("leave" * 20 + "s") == 1
    assert count_tokens(E_ACUTE * 101) == 1


def test_the_100_characters_are_counted_once_accents_are_stripped() -> None:
    assert count_tokens(f"e{COMBINING_ACUTE}" * 100) == count_tokens("e" * 100) == 50


def test_a_text_that_fits_comes_back_whole() -> None:
    assert truncate_tokens(SENTENCE, count_tokens(SENTENCE)) == SENTENCE
    assert truncate_tokens(SENTENCE, MAX_INPUT_TOKENS) == SENTENCE
    assert truncate_tokens("", 0) == ""
    assert truncate_tokens(" \n ", 0) == " \n "


def test_the_cut_falls_after_the_last_word_that_fits() -> None:
    assert truncate_tokens(SENTENCE, 3) == "The leave policy"
    assert truncate_tokens(SENTENCE, 0) == ""


def test_a_word_that_fits_alone_is_never_cut() -> None:
    assert count_tokens("reimbursement") == 4
    assert truncate_tokens("pay reimbursement", 4) == "pay"


def test_a_word_longer_than_the_limit_is_cut_between_its_pieces() -> None:
    word = "abcdefghij" * 5
    head = truncate_tokens(word, 3)

    assert word.startswith(head)
    assert 0 < len(head) < len(word)
    assert count_tokens(head) == 3


def test_a_cut_never_splits_a_character() -> None:
    # Each Hangul syllable reads as two or three pieces.
    assert count_tokens(HANGUL) == 8
    assert truncate_tokens(HANGUL, 2) == ""
    assert truncate_tokens(HANGUL, 4) == HANGUL[:1]
    assert truncate_tokens(HANGUL, 7) == HANGUL[:2]


def test_a_cut_keeps_accents_with_their_letters() -> None:
    assert truncate_tokens(f"cafe{COMBINING_ACUTE} au lait", 1) == f"cafe{COMBINING_ACUTE}"


def test_special_tokens_are_never_cut() -> None:
    assert truncate_tokens("[UNK] leave", 1) == "[UNK]"
    assert truncate_tokens("[UNK] leave", 0) == ""


def test_a_negative_limit_is_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        truncate_tokens(SENTENCE, -1)


@given(TEXTS, st.integers(min_value=0, max_value=40))
def test_a_cut_text_is_a_start_of_the_text_within_the_limit(text: str, limit: int) -> None:
    head = truncate_tokens(text, limit)

    assert text.startswith(head)
    assert count_tokens(head) <= limit
    if count_tokens(text) <= limit:
        assert head == text


@given(TEXTS, TEXTS)
def test_counts_add_up_across_whitespace(first: str, second: str) -> None:
    assert count_tokens(f"{first} {second}") == count_tokens(first) + count_tokens(second)


def policy_text(characters: int) -> str:
    """Text like the fixture's: its cases in a seeded random order, their digits changed."""
    chooser = random.Random(2026)
    parts: list[str] = []
    size = 0
    while size < characters:
        case = chooser.choice(CASES)["text"]
        varied = "".join(str(chooser.randrange(10)) if char.isdigit() else char for char in case)
        parts.append(varied)
        size += len(varied) + 1
    return " ".join(parts)[:characters]


def forget_counted_text() -> None:
    for cached in (tokens._short_run_tokens, tokens._wordpiece, tokens._read_character):
        cached.cache_clear()


def test_300000_characters_count_in_well_under_a_second() -> None:
    text = policy_text(TIMED_CHARACTERS)
    timings = []
    for _ in range(TIMED_RUNS):
        forget_counted_text()
        started = time.perf_counter()
        count_tokens(text)
        timings.append(time.perf_counter() - started)

    assert min(timings) < budget(BUDGET_SECONDS)
