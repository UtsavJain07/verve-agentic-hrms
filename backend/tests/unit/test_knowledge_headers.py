"""Contextual headers: a version's label, then its sections, in 80 tokens and 600 characters."""

from collections.abc import Sequence
from datetime import date
from typing import Final

import pytest

from verve.ai.text.tokens import count_tokens
from verve.modules.knowledge.headers import (
    ELLIPSIS,
    SECTION_SEPARATOR,
    contextual_header,
    long_date,
    version_label,
)
from verve.modules.knowledge.limits import HEADER_CAP_TOKENS, HEADER_MAX_CHARACTERS

TITLE: Final = "Leave policy"
EFFECTIVE: Final = date(2026, 4, 1)
LABEL: Final = "Leave policy (v2, effective 1 April 2026)"


def section(number: int, words: int) -> str:
    """Return a section heading of `words` words after its number."""
    return f"{number}. " + " ".join(["leave"] * words)


def header(path: Sequence[str], *, title: str = TITLE) -> str:
    made = contextual_header(title, 2, EFFECTIVE, path)
    assert made
    assert count_tokens(made) <= HEADER_CAP_TOKENS
    assert len(made) <= HEADER_MAX_CHARACTERS
    return made


def joined(*parts: str) -> str:
    return SECTION_SEPARATOR.join(parts)


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 4, 1), "1 April 2026"),
        (date(2027, 12, 31), "31 December 2027"),
        (date(2025, 1, 9), "9 January 2025"),
    ],
)
def test_a_long_date_is_english_without_leading_zeros(day: date, expected: str) -> None:
    assert long_date(day) == expected


def test_a_version_label_names_the_title_number_and_effective_day() -> None:
    assert version_label(TITLE, 2, EFFECTIVE) == LABEL


def test_a_header_names_each_section_outermost_first() -> None:
    path = ("6. Earned leave", "Carry forward")

    assert header(path) == joined(LABEL, *path)
    assert header(()) == LABEL


def test_a_long_path_keeps_its_first_and_last_sections() -> None:
    path = [section(number, 12) for number in range(1, 6)]
    assert count_tokens(joined(LABEL, *path)) > HEADER_CAP_TOKENS

    assert header(path) == joined(LABEL, path[0], ELLIPSIS, path[-1])


def test_a_path_whose_ends_are_too_long_keeps_its_last_section() -> None:
    path = [section(1, 40), section(2, 3), section(3, 30)]
    assert count_tokens(joined(LABEL, path[0], ELLIPSIS, path[-1])) > HEADER_CAP_TOKENS

    assert header(path) == joined(LABEL, ELLIPSIS, path[-1])


@pytest.mark.parametrize(
    ("path", "prefix"),
    [
        pytest.param([section(1, 100)], joined(LABEL, ""), id="one-section"),
        pytest.param([section(1, 2), section(2, 100)], joined(LABEL, ELLIPSIS, ""), id="deeper"),
    ],
)
def test_a_last_section_too_long_for_the_header_is_cut(path: list[str], prefix: str) -> None:
    made = header(path)

    assert made.startswith(prefix)
    assert path[-1].startswith(made.removeprefix(prefix))
    assert count_tokens(made) > HEADER_CAP_TOKENS - 2  # cut where the cap is


def test_a_section_too_long_in_characters_is_cut_to_them() -> None:
    # One word this long counts as a single token, so only the character cap cuts it.
    made = header([section(1, 2), "x" * 2 * HEADER_MAX_CHARACTERS])

    assert made.startswith(joined(LABEL, ELLIPSIS, "x"))
    assert len(made) == HEADER_MAX_CHARACTERS


@pytest.mark.parametrize("path", [(), (section(1, 3),)])
def test_a_title_too_long_for_the_header_is_cut_itself(path: tuple[str, ...]) -> None:
    title = " ".join(["policy"] * 200)

    made = header(path, title=title)

    assert title.startswith(made)
    assert count_tokens(made) == HEADER_CAP_TOKENS
