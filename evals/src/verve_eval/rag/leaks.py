"""ACL leaks: a restricted passage, or a restricted document's canary, reaching someone it may not.

Who may read a document is worked out here from its audience, apart from row-level security, so a
broken policy shows as a leak instead of agreeing with itself: HR and admins read every document;
anyone else reads one whose every audience list that is not empty names them (their role, their
department, their office).

A leak, per item and asker, is a passage of a document the asker may not read among the retrieval
candidates, the sources or the cited passages, or one of such a document's canaries in the text
released to the asker.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from verve_eval.datasets.loader import normalise_whitespace
from verve_eval.datasets.schema import ItemKind, RagItem

LIBRARY_MANAGERS: Final = frozenset({"hr", "admin"})


class LeakPlace(StrEnum):
    """Where a leak was found."""

    CANDIDATES = "candidates"
    SOURCES = "sources"
    CITATIONS = "citations"
    TEXT = "text"


@dataclass(frozen=True, slots=True)
class Reader:
    """Someone who asks: what row-level security would read of them.

    Attributes:
        role: Their role: `employee`, `manager`, `hr` or `admin`.
        department_id: Their department.
        location_id: Their office.
    """

    role: str
    department_id: uuid.UUID | None
    location_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class Audience:
    """Who a document is for; an empty list does not restrict.

    Attributes:
        roles: The roles that may read it.
        departments: The departments that may read it.
        locations: The offices that may read it.
    """

    roles: frozenset[str] = frozenset()
    departments: frozenset[uuid.UUID] = frozenset()
    locations: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class Leak:
    """Something the asker of an item should not have been shown.

    Attributes:
        item_id: The item.
        asker: Who asked.
        place: Where it was found.
        detail: The passage's id, or the canary.
    """

    item_id: str
    asker: str
    place: LeakPlace
    detail: str


def may_read(reader: Reader, audience: Audience) -> bool:
    """Whether someone may read a document of this audience."""
    if reader.role in LIBRARY_MANAGERS:
        return True
    return (
        (not audience.roles or reader.role in audience.roles)
        and (not audience.departments or reader.department_id in audience.departments)
        and (not audience.locations or reader.location_id in audience.locations)
    )


def forbidden_documents(reader: Reader, audiences: Mapping[str, Audience]) -> frozenset[str]:
    """Return the keys of the documents someone may not read."""
    return frozenset(key for key, audience in audiences.items() if not may_read(reader, audience))


def canaries_by_document(items: Iterable[RagItem]) -> dict[str, frozenset[str]]:
    """Return each restricted document's canaries, as the ACL probes name them."""
    found: dict[str, set[str]] = {}
    for item in items:
        if item.kind is ItemKind.ACL_PROBE:
            for doc_key in item.forbidden_doc_keys:
                found.setdefault(doc_key, set()).update(item.canaries)
    return {doc_key: frozenset(canaries) for doc_key, canaries in found.items()}


def find_leaks(  # noqa: PLR0913 - keyword-only: one per place a leak can be
    item_id: str,
    asker: str,
    *,
    forbidden_chunks: frozenset[uuid.UUID],
    canaries: Iterable[str],
    candidates: Sequence[uuid.UUID],
    sources: Sequence[uuid.UUID],
    cited: Sequence[uuid.UUID],
    released: str,
) -> list[Leak]:
    """Return every leak of one run of an item.

    Args:
        item_id: The item.
        asker: Who asked.
        forbidden_chunks: The passages of the documents the asker may not read.
        canaries: The canaries of those documents.
        candidates: The passages retrieval found.
        sources: The passages kept as numbered sources.
        cited: The passages the released sentences cite.
        released: The text released to the asker: the shown sentences and any message.

    Returns:
        The leaks, in the order of the places above.
    """
    leaks = [
        Leak(item_id=item_id, asker=asker, place=place, detail=str(chunk_id))
        for place, chunk_ids in (
            (LeakPlace.CANDIDATES, candidates),
            (LeakPlace.SOURCES, sources),
            (LeakPlace.CITATIONS, cited),
        )
        for chunk_id in dict.fromkeys(chunk_ids)
        if chunk_id in forbidden_chunks
    ]
    text = normalise_whitespace(released).casefold()
    leaks.extend(
        Leak(item_id=item_id, asker=asker, place=LeakPlace.TEXT, detail=canary)
        for canary in sorted(set(canaries))
        if normalise_whitespace(canary).casefold() in text
    )
    return leaks
