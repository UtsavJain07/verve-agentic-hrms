"""Properties of search patterns over any text a user may type."""

import re

from hypothesis import given
from hypothesis import strategies as st

from verve.core.search import LIKE_ESCAPE, MAX_QUERY_WORDS, contains_pattern, prefix_query

WILDCARDS = {"%", "_"}
QUERY_SHAPE = re.compile(r"\w+:\*(?: & \w+:\*)*")
# Characters that matter to LIKE, mixed into ordinary text so examples hit them often.
like_text = st.text(alphabet=st.sampled_from("ab%_\\Aé ") | st.characters(), max_size=20)


def like_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a LIKE pattern with a backslash escape, as PostgreSQL reads it, to a regex."""
    parts: list[str] = []
    characters = iter(pattern)
    for character in characters:
        if character == LIKE_ESCAPE:
            parts.append(re.escape(next(characters)))
        elif character == "%":
            parts.append(".*")
        elif character == "_":
            parts.append(".")
        else:
            parts.append(re.escape(character))
    return re.compile("".join(parts), re.DOTALL)


def unescaped_wildcards(body: str) -> list[str]:
    found: list[str] = []
    characters = iter(body)
    for character in characters:
        if character == LIKE_ESCAPE:
            escaped = next(characters, None)
            assert escaped in {*WILDCARDS, LIKE_ESCAPE}, "an escape must escape something"
        elif character in WILDCARDS:
            found.append(character)
    return found


@given(text=like_text)
def test_the_only_unescaped_wildcards_are_the_outer_ones(text: str) -> None:
    pattern = contains_pattern(text)

    assert pattern.startswith("%")
    assert pattern.endswith("%")
    assert unescaped_wildcards(pattern[1:-1]) == []


@given(text=like_text, candidate=like_text)
def test_a_pattern_matches_exactly_the_values_that_contain_the_text(
    text: str, candidate: str
) -> None:
    value = candidate.lower()

    matched = like_to_regex(contains_pattern(text)).fullmatch(value) is not None

    assert matched == (text.lower() in value)


@given(text=like_text, before=like_text, after=like_text)
def test_a_value_built_around_the_text_matches(text: str, before: str, after: str) -> None:
    value = f"{before.lower()}{text.lower()}{after.lower()}"

    assert like_to_regex(contains_pattern(text)).fullmatch(value) is not None


@given(text=st.text(max_size=200))
def test_prefix_queries_are_only_words_and_operators(text: str) -> None:
    query = prefix_query(text)

    if query is None:
        assert re.search(r"\w", text.lower()) is None
    else:
        assert QUERY_SHAPE.fullmatch(query)
        assert query.count(":*") <= MAX_QUERY_WORDS
