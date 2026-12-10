"""ETags on reads and If-Match on updates."""

import pytest
from fastapi import Response

from verve.core.errors import PreconditionFailed, PreconditionRequired
from verve.core.etag import (
    MISSING_IF_MATCH,
    STALE_VERSION,
    check_version,
    etag,
    get_if_match,
    parse_if_match,
    set_etag,
)


def test_the_etag_is_the_quoted_version() -> None:
    response = Response()

    set_etag(response, 3)

    assert etag(3) == '"3"'
    assert response.headers["ETag"] == '"3"'


@pytest.mark.parametrize(
    ("value", "versions"),
    [
        ('"3"', {3}),
        ('W/"3"', {3}),
        (' "4" ', {4}),
        ('"1", "2",W/"5"', {1, 2, 5}),
        ("7", {7}),
        ('"abc"', set()),
        ('"-1"', set()),
        ('"1.5"', set()),
        ('""', set()),
    ],
)
def test_if_match_names_versions(value: str, versions: set[int]) -> None:
    assert parse_if_match(value) == versions


@pytest.mark.parametrize(
    "tag",
    [
        "\N{SUPERSCRIPT THREE}",
        "\N{ARABIC-INDIC DIGIT ONE}",
        "\N{CIRCLED DIGIT ONE}",
        "1" * 5000,
    ],
)
def test_if_match_skips_values_that_are_not_versions_without_failing(tag: str) -> None:
    # Superscript and other non-ASCII digits, and numbers too long to convert, name no version.
    assert parse_if_match(f'"{tag}"') == frozenset()


@pytest.mark.parametrize("value", [None, "", "   ", "*", " * "])
async def test_a_missing_or_wildcard_if_match_is_required(value: str | None) -> None:
    with pytest.raises(PreconditionRequired) as raised:
        await get_if_match(value)

    assert raised.value.detail == MISSING_IF_MATCH
    assert raised.value.status == 428


async def test_if_match_returns_the_versions_it_names() -> None:
    assert await get_if_match('"2", "3"') == {2, 3}


def test_the_version_read_must_be_the_current_one() -> None:
    check_version(frozenset({2, 3}), 3)

    with pytest.raises(PreconditionFailed) as raised:
        check_version(frozenset({2}), 3)

    assert raised.value.detail == STALE_VERSION
    assert raised.value.status == 412
