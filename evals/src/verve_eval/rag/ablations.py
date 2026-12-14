"""Ablations: retrieval with its stages switched off, and without the contextual headers.

The rows: keyword search only, vector search only, both fused (RRF), both fused and reranked (the
pipeline), and "+ contextual header", which compares the pipeline with a variant whose passages are
embedded and matched without their headers:

- each passage's content alone is embedded through the gateway (as documents, so these vectors
  have their own recordings), once for the run;
- the keyword stage matches `to_tsvector('english', content)` at query time, with the pipeline's
  query (the question's words, at most 16, joined by `|`);
- both stages search only the passages of the versions in effect that the asker may read (read in
  the asker's own context, so row-level security decides), the vector stage by cosine in Python;
- the two lists are fused by RRF and the first 20 reranked on their content alone.

Retrieval metrics are measured on every row; answer metrics only on the full pipeline.
"""

import math
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm.errors import GatewayError
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import CallContext, EmbedKind
from verve.ai.rag.retrieval import DEFAULT_CONFIG, RetrievalConfig
from verve.core.context import RequestContext, system_context
from verve.core.db import transaction
from verve.modules.knowledge.versions import effective_version_ids

WITHOUT_HEADER: Final = "rrf_rerank_without_header"
ABLATIONS: Final[Mapping[str, RetrievalConfig]] = {
    "fts_only": RetrievalConfig(use_vector=False, use_rerank=False),
    "vector_only": RetrievalConfig(use_keyword=False, use_rerank=False),
    "rrf": RetrievalConfig(use_rerank=False),
    "rrf_rerank": DEFAULT_CONFIG,
}
QUERY_WORDS_MAX: Final = 16
WORD: Final = re.compile(r"\w+")
EMBED_BATCH: Final = 32
VISIBLE_QUERY: Final = text(
    "SELECT c.id FROM app.document_chunks c WHERE c.version_id = ANY(:versions) ORDER BY c.id"
)
CONTENT_QUERY: Final = text("SELECT c.id, c.content FROM app.document_chunks c ORDER BY c.id")
KEYWORD_QUERY: Final = text(
    "SELECT c.id, ts_rank_cd(to_tsvector('english', c.content), q, 32) AS score "
    "FROM app.document_chunks c, to_tsquery('english', :terms) q "
    "WHERE c.version_id = ANY(:versions) AND to_tsvector('english', c.content) @@ q "
    "ORDER BY score DESC, c.id LIMIT :limit"
)


def keyword_terms(question: str) -> str | None:
    """Return the question's words joined by `|`, at most 16; `None` when it has none."""
    words = list(dict.fromkeys(WORD.findall(question.casefold())))[:QUERY_WORDS_MAX]
    return " | ".join(words) if words else None


def fuse(rankings: Sequence[Sequence[uuid.UUID]], k: int) -> list[uuid.UUID]:
    """Return passages by reciprocal rank fusion: ties by the better single rank, then the id."""
    scores: dict[uuid.UUID, float] = {}
    best: dict[uuid.UUID, int] = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
            best[chunk_id] = min(best.get(chunk_id, rank), rank)
    return sorted(scores, key=lambda chunk_id: (-scores[chunk_id], best[chunk_id], chunk_id))


def cosine(first: Sequence[float], second: Sequence[float]) -> float:
    """Return the cosine similarity of two vectors; 0 when one of them is zero."""
    dot = math.fsum(a * b for a, b in zip(first, second, strict=True))
    norms = math.hypot(*first) * math.hypot(*second)
    return dot / norms if norms else 0.0


@dataclass(slots=True)
class HeaderlessIndex:
    """The corpus's passages embedded on their content alone, for the header ablation.

    Args:
        sessions: The session factory.
        gateway: The gateway that embeds and reranks.
        config: The pipeline's retrieval settings, whose sizes the variant keeps.
    """

    sessions: async_sessionmaker[AsyncSession]
    gateway: Gateway
    config: RetrievalConfig = DEFAULT_CONFIG
    _contents: dict[uuid.UUID, str] | None = None
    _vectors: dict[uuid.UUID, list[float]] | None = None

    async def build(self, call: CallContext) -> None:
        """Read every passage as the system and embed its content alone."""
        async with transaction(self.sessions, system_context("eval_ablation")) as session:
            rows = (await session.execute(CONTENT_QUERY)).all()
        self._contents = {row[0]: row[1] for row in rows}
        ids = list(self._contents)
        vectors: dict[uuid.UUID, list[float]] = {}
        for start in range(0, len(ids), EMBED_BATCH):
            batch = ids[start : start + EMBED_BATCH]
            result = await self.gateway.embed(
                [self._contents[chunk_id] for chunk_id in batch], kind=EmbedKind.DOCUMENT, call=call
            )
            vectors.update(zip(batch, result.vectors, strict=True))
        self._vectors = vectors

    async def retrieve(
        self, context: RequestContext, question: str, *, today: date, call: CallContext
    ) -> list[uuid.UUID]:
        """Return the passages the asker may read, ranked without headers, best first.

        A stage the gateway cannot serve is left out, as the pipeline leaves it out.
        """
        if self._contents is None or self._vectors is None:
            raise RuntimeError("Build the index before retrieving from it.")
        async with transaction(self.sessions, context) as session:
            versions = await effective_version_ids(session, today)
            visible = list((await session.scalars(VISIBLE_QUERY, {"versions": versions})).all())
            keyword = await self._keyword(session, question, versions)
        vector = await self._vector(question, visible, call)
        fused = fuse([ranking for ranking in (vector, keyword) if ranking], self.config.rrf_k)
        return await self._reranked(question, fused, call)

    async def _keyword(
        self, session: AsyncSession, question: str, versions: Sequence[uuid.UUID]
    ) -> list[uuid.UUID]:
        terms = keyword_terms(question)
        if terms is None:
            return []
        params = {"terms": terms, "versions": list(versions), "limit": self.config.keyword_k}
        return [row[0] for row in (await session.execute(KEYWORD_QUERY, params)).all()]

    async def _vector(
        self, question: str, visible: Sequence[uuid.UUID], call: CallContext
    ) -> list[uuid.UUID]:
        assert self._vectors is not None  # noqa: S101 - checked by retrieve
        try:
            (query,) = (
                await self.gateway.embed([question], kind=EmbedKind.QUERY, call=call)
            ).vectors
        except GatewayError:
            return []
        scored = [
            (cosine(query, self._vectors[chunk_id]), chunk_id)
            for chunk_id in visible
            if chunk_id in self._vectors
        ]
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return [chunk_id for _, chunk_id in scored[: self.config.vector_k]]

    async def _reranked(
        self, question: str, fused: Sequence[uuid.UUID], call: CallContext
    ) -> list[uuid.UUID]:
        assert self._contents is not None  # noqa: S101 - checked by retrieve
        head = list(fused[: self.config.rerank_k])
        if not head:
            return []
        try:
            scores = (
                await self.gateway.rerank(
                    question, [self._contents[chunk_id] for chunk_id in head], call=call
                )
            ).scores
        except GatewayError:
            return list(fused)
        order = sorted(range(len(head)), key=lambda index: (-scores[index], index))
        return [head[index] for index in order] + list(fused[self.config.rerank_k :])
