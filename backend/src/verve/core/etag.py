"""Optimistic concurrency over HTTP: `ETag` on reads, `If-Match` on updates.

Every versioned resource sends `ETag: "<version>"`. A PATCH must send that value back in
`If-Match`: without it the API answers 428 `precondition-required`, and when the resource has
changed since (another version) 412 `precondition-failed`, so two people editing the same record
never silently overwrite each other.
"""

from typing import Annotated, Final

from fastapi import Depends, Header, Response

from verve.core.errors import PreconditionFailed, PreconditionRequired

ETAG_HEADER: Final = "ETag"
MISSING_IF_MATCH: Final = (
    'Send If-Match with the ETag you read, such as If-Match: "3", to update this resource.'
)
STALE_VERSION: Final = "The resource changed since you read it. Read it again and retry."
# Versions are database integers; a longer number names no version.
MAX_VERSION_DIGITS: Final = 18


def etag(version: int) -> str:
    """Return the strong ETag of a resource at `version`, such as `"3"`."""
    return f'"{version}"'


def set_etag(response: Response, version: int) -> None:
    """Send the resource's `ETag` with `response`."""
    response.headers[ETAG_HEADER] = etag(version)


def parse_if_match(value: str) -> frozenset[int]:
    """Return the versions an `If-Match` value names; values that are not versions are skipped.

    Weak validators (`W/"3"`) are accepted like strong ones, since versions only increase.
    """
    versions = set()
    for part in value.split(","):
        tag = part.strip().removeprefix("W/").strip('"')
        # ASCII only: `isdigit()` also accepts digits such as "³", which `int()` refuses.
        if tag.isascii() and tag.isdigit() and len(tag) <= MAX_VERSION_DIGITS:
            versions.add(int(tag))
    return frozenset(versions)


async def get_if_match(
    if_match: Annotated[
        str | None,
        Header(
            alias="If-Match",
            description='The ETag of the version being changed, such as "3". Required.',
        ),
    ] = None,
) -> frozenset[int]:
    """FastAPI dependency: the versions named by the request's `If-Match` header.

    Raises:
        PreconditionRequired: If the header is missing, or is `*` (any version would match).
    """
    if if_match is None or not if_match.strip() or if_match.strip() == "*":
        raise PreconditionRequired(MISSING_IF_MATCH)
    return parse_if_match(if_match)


def check_version(expected: frozenset[int], current: int) -> None:
    """Raise `PreconditionFailed` unless `current` is one of the versions the client read."""
    if current not in expected:
        raise PreconditionFailed(STALE_VERSION)


IfMatchDep = Annotated[frozenset[int], Depends(get_if_match)]
