"""Search text becomes bind values that match literally: `LIKE` patterns and prefix queries."""

import pytest

from verve.core.search import LIKE_ESCAPE, MAX_QUERY_WORDS, contains_pattern, prefix_query


@pytest.mark.parametrize(
    ("text", "pattern"),
    [
        ("Priya", "%priya%"),
        ("50%", "%50\\%%"),
        ("first_name", "%first\\_name%"),
        ("C:\\Temp", "%c:\\\\temp%"),
        ("\\%_", "%\\\\\\%\\_%"),
        ("", "%%"),
    ],
)
def test_contains_patterns_escape_wildcards_and_lower_case_the_text(
    text: str, pattern: str
) -> None:
    assert contains_pattern(text) == pattern


def test_the_escape_character_is_a_backslash() -> None:
    assert LIKE_ESCAPE == "\\"


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("pyth data", "pyth:* & data:*"),
        ("  Priya   NAIR ", "priya:* & nair:*"),
        ("C++ & (Rust)!", "c:* & rust:*"),
        ("o'brien | !admin", "o:* & brien:* & admin:*"),
        ("EMP-1042", "emp:* & 1042:*"),
        ("Zoë", "zoë:*"),
    ],
)
def test_prefix_queries_keep_only_words(text: str, query: str) -> None:
    assert prefix_query(text) == query


@pytest.mark.parametrize("text", ["", "   ", "&|!():*<->'\\\""])
def test_text_without_words_gives_no_query(text: str) -> None:
    assert prefix_query(text) is None


def test_only_the_first_words_count() -> None:
    words = [f"w{number}" for number in range(MAX_QUERY_WORDS + 3)]

    query = prefix_query(" ".join(words))

    assert query == " & ".join(f"{word}:*" for word in words[:MAX_QUERY_WORDS])
