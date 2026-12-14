"""Fusing the stages' rankings, reordering by the reranker, and choosing the sources.

Reciprocal rank fusion scores a passage `Σ 1 / (k + rank)` over the rankings that hold it (ranks
from 1), so a passage both stages rank well beats one only a single stage ranks first, and
neither stage's raw scores need to be comparable. Ties go to the better single rank, then the
lower chunk id, so the order never depends on a dictionary's or a sort's whims.
"""

import math
import uuid
from collections import Counter
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Fused:
    """A passage's place after fusion.

    Attributes:
        chunk_id: The passage.
        score: Its fused score.
        best_rank: Its best rank in any one ranking, from 1.
    """

    chunk_id: uuid.UUID
    score: float
    best_rank: int


def fuse(rankings: Sequence[Sequence[uuid.UUID]], k: int) -> list[Fused]:
    """Return every passage of the rankings, best first, with its fused score.

    Args:
        rankings: Each stage's passages, best first; a passage appears at most once in each.
        k: The fusion constant (60).

    Returns:
        The passages by fused score; ties by the better single rank, then the chunk id.
    """
    ranks: dict[uuid.UUID, list[int]] = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            ranks.setdefault(chunk_id, []).append(rank)
    fused = [
        # fsum adds exactly, so equal rank sets give equal scores whatever their order.
        Fused(chunk_id, math.fsum(1 / (k + rank) for rank in found), min(found))
        for chunk_id, found in ranks.items()
    ]
    return sorted(fused, key=lambda item: (-item.score, item.best_rank, item.chunk_id))


def by_rerank_score(scores: Sequence[float]) -> list[int]:
    """Return the positions of `scores`, highest score first; equal scores keep their order."""
    return sorted(range(len(scores)), key=lambda at: -scores[at])


def select[T](
    ordered: Sequence[T], section_of: Callable[[T], Hashable], *, limit: int, per_section: int
) -> list[T]:
    """Return the first `limit` items, passing over one once `per_section` of its section are kept.

    Args:
        ordered: The items, best first.
        section_of: The section an item belongs to, such as its version and section path.
        limit: The most items kept.
        per_section: The most items kept from one section.

    Returns:
        The kept items, in their order.
    """
    kept: list[T] = []
    taken: Counter[Hashable] = Counter()
    for item in ordered:
        if len(kept) == limit:
            break
        section = section_of(item)
        if taken[section] < per_section:
            taken[section] += 1
            kept.append(item)
    return kept
