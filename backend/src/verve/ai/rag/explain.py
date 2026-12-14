"""The search playground's view of a retrieval: every stage's list, the selection and the check."""

import uuid
from collections.abc import Callable, Iterable

from verve.ai.rag.abstain import Abstention
from verve.ai.rag.retrieval import Candidate, Retrieval
from verve.ai.rag.schemas import (
    SNIPPET_MAX,
    AbstentionCheck,
    RetrievalMode,
    SearchExplain,
    StageHit,
)
from verve.ai.rag.words import clip


def explain(question: str, retrieval: Retrieval, abstention: Abstention) -> SearchExplain:
    """Return what each stage found for a question, what an answer would cite, and the check."""
    capped = set(retrieval.capped)
    candidates = retrieval.candidates

    def hits(found: Iterable[Candidate], score: Callable[[Candidate], float]) -> list[StageHit]:
        return [
            _hit(candidate, rank, score(candidate), capped=candidate.chunk_id in capped)
            for rank, candidate in enumerate(found, start=1)
        ]

    vector = sorted((c for c in candidates if c.vector_rank is not None), key=_vector_rank)
    keyword = sorted((c for c in candidates if c.keyword_rank is not None), key=_keyword_rank)
    fused = sorted(candidates, key=_fused_order)
    reranked = [c for c in candidates if c.rerank_score is not None]
    reranked_mode = retrieval.mode in (
        RetrievalMode.HYBRID_RERANKED,
        RetrievalMode.KEYWORD_RERANKED,
    )
    return SearchExplain(
        question=question,
        mode=retrieval.mode,
        vector=hits(vector, lambda c: 1.0 - (c.vector_distance or 0.0)),
        keyword=hits(keyword, lambda c: c.keyword_score or 0.0),
        fused=hits(fused, lambda c: c.rrf_score or 0.0),
        reranked=hits(reranked, lambda c: c.rerank_score or 0.0),
        selected=hits(retrieval.sources, lambda c: _mode_score(retrieval.mode, c)),
        abstention=AbstentionCheck(
            abstain=abstention.abstain,
            reason=abstention.reason,
            top_score=abstention.top_score,
            threshold=abstention.threshold,
            source=abstention.source,
        ),
        degraded=list(retrieval.degraded),
        embedding_model=retrieval.embedding_model,
        reranker_model=retrieval.reranker_model if reranked_mode else None,
        timings_ms=dict(retrieval.timings_ms),
    )


def _hit(candidate: Candidate, rank: int, score: float, *, capped: bool) -> StageHit:
    return StageHit(
        chunk_id=candidate.chunk_id,
        version_id=candidate.version_id,
        document_id=candidate.document_id,
        doc_key=candidate.doc_key,
        title=candidate.title,
        version_number=candidate.version_number,
        section_path=list(candidate.section_path),
        rank=rank,
        score=score,
        capped=capped,
        snippet=clip(candidate.content, SNIPPET_MAX),
    )


def _vector_rank(candidate: Candidate) -> int:
    return candidate.vector_rank or 0


def _keyword_rank(candidate: Candidate) -> int:
    return candidate.keyword_rank or 0


def _fused_order(candidate: Candidate) -> tuple[float, int, uuid.UUID]:
    """Fusion's own order: the score, then the better single rank, then the chunk id."""
    ranks = [rank for rank in (candidate.vector_rank, candidate.keyword_rank) if rank is not None]
    return -(candidate.rrf_score or 0.0), min(ranks, default=0), candidate.chunk_id


def _mode_score(mode: RetrievalMode, candidate: Candidate) -> float:
    """The score abstention reads in a mode, for one selected passage."""
    if mode in (RetrievalMode.HYBRID_RERANKED, RetrievalMode.KEYWORD_RERANKED):
        return candidate.rerank_score or 0.0
    if mode is RetrievalMode.KEYWORD_ONLY:
        return candidate.keyword_score or 0.0
    return candidate.rrf_score or 0.0
