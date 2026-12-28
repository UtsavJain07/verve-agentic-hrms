"""Retrieval: the passages that best answer a question, among those the asker may read.

`retrieve` searches the versions in effect on the company date:

1. by vector (the question's embedding against the passages', through the HNSW index) and by
   keyword (the question's words joined with OR, ranked by `ts_rank_cd`), concurrently, each in
   its own transaction in the asker's context;
2. fused by reciprocal rank fusion;
3. the best 20 reordered by the reranker;
4. narrowed to five sources, at most two from one section of one version.

Every query runs in the asker's own context, so row-level security decides what is found: a
passage the asker cannot read is never a candidate, and nothing about it reaches the answer. When
the embedding model refuses, the keyword stage answers alone; when the reranker refuses, the fused
order stands. Both are reported as degradations, never as errors. Each retrieval is traced as one
`rag.retrieve` span: how many sources it kept, and whether a stage degraded.
"""

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Final

import structlog
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm import (
    BudgetExceeded,
    EmbedKind,
    ModelOutputError,
    ProviderUnavailable,
    QuotaExhausted,
)
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import CallContext
from verve.ai.rag.fusion import by_rerank_score, fuse, select
from verve.ai.rag.keyword import keyword_query
from verve.ai.rag.schemas import Degradation, RetrievalMode
from verve.ai.tracing import span
from verve.core.clock import Ticker
from verve.core.context import RequestContext
from verve.core.db import transaction
from verve.core.planted import PlantedFault, planted
from verve.modules.knowledge.versions import effective_version_ids

# The gateway's refusals that a stage degrades on. Every other error (a missing recording, a
# prompt that does not match its file) is a mistake and propagates.
REFUSALS: Final = (QuotaExhausted, BudgetExceeded, ProviderUnavailable, ModelOutputError)
MAX_SCAN_TUPLES: Final = 20000
# The text search configuration of `document_chunks.tsv`, which also names the keyword threshold.
TEXT_SEARCH_CONFIG: Final = "english"

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RetrievalConfig:
    """How retrieval runs; the switches turn its stages off, for the ablations.

    Attributes:
        vector_k: Passages the vector stage finds.
        keyword_k: Passages the keyword stage finds.
        rrf_k: The constant of reciprocal rank fusion.
        rerank_k: Fused passages the reranker scores.
        final_k: Passages kept as sources.
        per_section: Sources kept from one section of one version, at most.
        ef_search: How far the vector index searches.
        use_vector: Whether the vector stage runs.
        use_keyword: Whether the keyword stage runs.
        use_rerank: Whether the reranker reorders the fused passages.
        iterative_scan: Whether the vector index keeps searching until it finds `vector_k`
            passages the asker may read (`relaxed_order`), rather than stopping after
            `ef_search` passages of which row-level security may hide most.
    """

    vector_k: int = 30
    keyword_k: int = 30
    rrf_k: int = 60
    rerank_k: int = 20
    final_k: int = 5
    per_section: int = 2
    ef_search: int = 100
    use_vector: bool = True
    use_keyword: bool = True
    use_rerank: bool = True
    iterative_scan: bool = True


DEFAULT_CONFIG: Final = RetrievalConfig()


@dataclass(frozen=True, slots=True)
class Candidate:
    """A passage retrieval found, with what each stage made of it.

    Attributes:
        chunk_id: The passage.
        version_id: Its document version.
        document_id: Its document.
        doc_key: The document's key.
        title: The version's title.
        version_number: The version's number.
        effective_from: When the version took effect.
        section_path: The headings above the passage.
        page: The page it starts on, in a PDF.
        char_start: Where its text starts in the version's text.
        char_end: Where its text ends.
        lead_chars: How many characters at its start repeat a table's header row.
        header: Its contextual header.
        content: Its text.
        vector_rank: Its rank in the vector stage, if found there.
        vector_distance: Its cosine distance to the question there.
        keyword_rank: Its rank in the keyword stage, if found there.
        keyword_score: Its keyword score there.
        rrf_score: Its fused score.
        rerank_score: The reranker's score, if reranked.
    """

    chunk_id: uuid.UUID
    version_id: uuid.UUID
    document_id: uuid.UUID
    doc_key: str
    title: str
    version_number: int
    effective_from: date
    section_path: tuple[str, ...]
    page: int | None
    char_start: int
    char_end: int
    lead_chars: int
    header: str
    content: str
    vector_rank: int | None = None
    vector_distance: float | None = None
    keyword_rank: int | None = None
    keyword_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None

    @property
    def section(self) -> tuple[uuid.UUID, tuple[str, ...]]:
        """The section it belongs to, for the cap on sources: its version and section path."""
        return self.version_id, self.section_path

    @property
    def passage(self) -> str:
        """What the reranker and the grounding check read: the header, a blank line, the text."""
        return f"{self.header}\n\n{self.content}"


@dataclass(frozen=True, slots=True)
class Retrieval:
    """What retrieval found for a question.

    Attributes:
        mode: How the passages were found.
        candidates: Every passage found, best first: the reranked ones in the reranker's order,
            then the rest in fused order.
        sources: The passages kept as sources.
        top_score: The best score of the mode, which abstention compares with its threshold.
        degraded: What did not work as usual.
        embedding_model: The model the question was embedded with.
        reranker_model: The reranker, when one scored the passages.
        timings_ms: How long each stage took.
        capped: The passages the selection passed over because two of their section were kept.
    """

    mode: RetrievalMode
    candidates: list[Candidate] = field(default_factory=list)
    sources: list[Candidate] = field(default_factory=list)
    top_score: float | None = None
    degraded: list[Degradation] = field(default_factory=list)
    embedding_model: str | None = None
    reranker_model: str | None = None
    timings_ms: dict[str, int] = field(default_factory=dict)
    capped: list[uuid.UUID] = field(default_factory=list)


# The columns every stage reads for a passage. Versions and documents are joined in the asker's
# context too, so their own policies apply.
_DETAILS: Final = (
    "c.id AS chunk_id, c.version_id, c.document_id, d.doc_key, v.title, "
    "v.number AS version_number, v.effective_from, c.section_path, c.page, c.char_start, "
    "c.char_end, c.lead_chars, c.header, c.content"
)
_JOINS: Final = (
    "JOIN app.document_chunks c ON c.id = n.id "
    "JOIN app.document_versions v ON v.id = c.version_id "
    "JOIN app.documents d ON d.id = c.document_id"
)
# Transaction-local, so they never outlive the transaction on a pooled connection; set every time
# because pgvector's defaults have changed between releases.
HNSW_SETTINGS: Final = text(
    "SELECT set_config('hnsw.ef_search', :ef_search, true), "
    "set_config('hnsw.iterative_scan', :iterative_scan, true), "
    "set_config('hnsw.max_scan_tuples', :max_scan_tuples, true)"
)
# The outer sort restores the order a relaxed scan may break. Passages embedded by another model
# are not compared: during a reindex they are found by keyword only.
VECTOR_SQL: Final = text(
    "WITH nearest AS MATERIALIZED ("  # noqa: S608 - built from this module's constants only
    "SELECT c.id, c.embedding <=> CAST(:q AS vector) AS distance "
    "FROM app.document_chunks c "
    "WHERE c.version_id = ANY(:versions) AND c.embedding_model = :model "
    "ORDER BY c.embedding <=> CAST(:q AS vector) "
    "LIMIT :k) "
    f"SELECT n.distance AS score, {_DETAILS} FROM nearest n {_JOINS} "
    "ORDER BY n.distance, n.id"
)
# ts_rank_cd's normalisation 32 maps the rank into [0, 1), so one threshold fits every corpus.
KEYWORD_SQL: Final = text(
    "WITH matched AS MATERIALIZED ("  # noqa: S608 - built from this module's constants only
    "SELECT c.id, ts_rank_cd(c.tsv, q, 32) AS score "
    f"FROM app.document_chunks c, to_tsquery('{TEXT_SEARCH_CONFIG}', :terms) q "
    "WHERE c.version_id = ANY(:versions) AND c.tsv @@ q "
    "ORDER BY score DESC, c.id "
    "LIMIT :k) "
    f"SELECT n.score, {_DETAILS} FROM matched n {_JOINS} "
    "ORDER BY n.score DESC, n.id"
)


@dataclass(slots=True)
class _Timer:
    """Milliseconds per stage, on a ticker."""

    ticker: Ticker
    timings: dict[str, int] = field(default_factory=dict)

    def since(self, name: str, started: float) -> float:
        """Record the milliseconds since `started` under `name`; return the ticker's reading."""
        now = self.ticker.monotonic()
        self.timings[name] = max(0, round((now - started) * 1000))
        return now


@dataclass(frozen=True, slots=True)
class _Search:
    """What both stages of one retrieval share."""

    sessions: async_sessionmaker[AsyncSession]
    context: RequestContext
    question: str
    versions: Sequence[uuid.UUID]
    gateway: Gateway
    call: CallContext
    config: RetrievalConfig
    timer: _Timer


async def retrieve(  # noqa: PLR0913 - keyword-only, as the callers and the ablations need them
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    question: str,
    *,
    gateway: Gateway,
    today: date,
    call: CallContext,
    config: RetrievalConfig = DEFAULT_CONFIG,
    document_id: uuid.UUID | None = None,
) -> Retrieval:
    """Return the passages that best answer a question, among those the asker may read.

    Args:
        sessions: The session factory; each stage runs in its own transaction.
        context: The asker's context, which row-level security reads.
        question: The question, rewritten when it leaned on the conversation.
        gateway: The gateway that embeds the question and reranks.
        today: The company date, which decides the versions in effect.
        call: Who the model calls are for, and why.
        config: How retrieval runs.
        document_id: Search this document only, when given.

    Returns:
        What was found.
    """
    traced_run = {} if call.run_id is None else {"verve.run_id": str(call.run_id)}
    with span("rag.retrieve", **traced_run) as traced:
        found = await _retrieve(
            sessions,
            context,
            question,
            gateway=gateway,
            today=today,
            call=call,
            config=config,
            document_id=document_id,
        )
        traced.set(**{"verve.results": len(found.sources), "verve.degraded": bool(found.degraded)})
    return found


def planted_config(config: RetrievalConfig) -> RetrievalConfig:
    """Return the configuration as a planted regression changes it (dev and test only).

    With `reranker_off` planted, the fused ranking is kept and never reranked; otherwise the
    configuration is returned unchanged.
    """
    if planted(PlantedFault.RERANKER_OFF):
        return replace(config, use_rerank=False)
    return config


async def _retrieve(  # noqa: PLR0913 - the arguments of `retrieve`, passed on
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    question: str,
    *,
    gateway: Gateway,
    today: date,
    call: CallContext,
    config: RetrievalConfig,
    document_id: uuid.UUID | None,
) -> Retrieval:
    config = planted_config(config)
    timer = _Timer(gateway.ticker)
    started = timer.ticker.monotonic()
    async with transaction(sessions, context) as session:
        versions = await effective_version_ids(session, today, document_id=document_id)
    timer.since("versions", started)
    reranker_model = gateway.reranker_model() if config.use_rerank else None
    if not versions:
        timer.since("total", started)
        return Retrieval(
            mode=RetrievalMode.NONE,
            embedding_model=gateway.embedding_model(),
            reranker_model=reranker_model,
            timings_ms=timer.timings,
        )
    search = _Search(sessions, context, question, versions, gateway, call, config, timer)
    (vectors, vector_degraded), keywords = await asyncio.gather(
        _vector_stage(search), _keyword_stage(search)
    )
    degraded = [vector_degraded] if vector_degraded is not None else []
    fused = _fused(vectors or [], keywords, config)
    ranked, rerank_model, rerank_degraded = await _reranked(question, fused, gateway, call, config)
    timer.since("rerank", started)
    if rerank_degraded is not None:
        degraded.append(rerank_degraded)
    candidates = ranked + fused[len(ranked) :] if rerank_model is not None else fused
    sources = select(
        candidates, lambda c: c.section, limit=config.final_k, per_section=config.per_section
    )
    mode = _mode(
        found=bool(candidates), had_vector=vectors is not None, reranked=rerank_model is not None
    )
    timer.since("total", started)
    return Retrieval(
        mode=mode,
        candidates=candidates,
        sources=sources,
        top_score=top_score(mode, candidates),
        degraded=degraded,
        embedding_model=gateway.embedding_model(),
        reranker_model=rerank_model if rerank_model is not None else reranker_model,
        timings_ms=timer.timings,
        capped=passed_over(candidates, sources, config.final_k),
    )


async def nearest_chunks(
    session: AsyncSession,
    vector: Sequence[float],
    versions: Sequence[uuid.UUID],
    *,
    model: str,
    config: RetrievalConfig = DEFAULT_CONFIG,
) -> list[Candidate]:
    """Return the passages nearest to a vector among the versions, in the session's context.

    Args:
        session: A session in the asker's context; its transaction gets the HNSW settings.
        vector: The question's embedding.
        versions: The versions to search.
        model: The model the vector comes from; only passages embedded by it are compared.
        config: The number of passages, how far the index searches, and whether it iterates.

    Returns:
        Up to `vector_k` passages, nearest first, with their rank and distance.
    """
    await session.execute(
        HNSW_SETTINGS,
        {
            "ef_search": str(config.ef_search),
            "iterative_scan": "relaxed_order" if config.iterative_scan else "off",
            "max_scan_tuples": str(MAX_SCAN_TUPLES),
        },
    )
    rows = await session.execute(
        VECTOR_SQL,
        {
            "q": vector_literal(vector),
            "versions": list(versions),
            "model": model,
            "k": config.vector_k,
        },
    )
    return [
        replace(_candidate(row), vector_rank=rank, vector_distance=float(row["score"]))
        for rank, row in enumerate(rows.mappings(), start=1)
    ]


async def matching_chunks(
    session: AsyncSession, terms: str, versions: Sequence[uuid.UUID], *, limit: int
) -> list[Candidate]:
    """Return the passages holding any of the terms among the versions, best ranked first.

    Args:
        session: A session in the asker's context.
        terms: The `to_tsquery` text, from `keyword_query`.
        versions: The versions to search.
        limit: The most passages.

    Returns:
        The passages, with their rank and `ts_rank_cd` score.
    """
    rows = await session.execute(
        KEYWORD_SQL, {"terms": terms, "versions": list(versions), "k": limit}
    )
    return [
        replace(_candidate(row), keyword_rank=rank, keyword_score=float(row["score"]))
        for rank, row in enumerate(rows.mappings(), start=1)
    ]


def vector_literal(vector: Sequence[float]) -> str:
    """Return a vector as pgvector's text form, such as `[0.25,-0.5]`, for a bind value."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


def top_score(mode: RetrievalMode, candidates: Sequence[Candidate]) -> float | None:
    """Return the score abstention compares with the mode's threshold.

    The best rerank score in the reranked modes, the best fused score in `hybrid_fused`, and the
    best `ts_rank_cd` in `keyword_only`; `None` when nothing was found.
    """
    if mode in (RetrievalMode.HYBRID_RERANKED, RetrievalMode.KEYWORD_RERANKED):
        scores = [c.rerank_score for c in candidates]
    elif mode is RetrievalMode.HYBRID_FUSED:
        scores = [c.rrf_score for c in candidates]
    elif mode is RetrievalMode.KEYWORD_ONLY:
        scores = [c.keyword_score for c in candidates]
    else:
        return None
    present = [score for score in scores if score is not None]
    return max(present) if present else None


def passed_over(
    candidates: Sequence[Candidate], sources: Sequence[Candidate], limit: int
) -> list[uuid.UUID]:
    """Return the passages the selection walked past because their section was full.

    The selection stops once `limit` sources are kept, so only the passages before the last kept
    one were walked; when fewer were kept, every passage was.
    """
    if not sources:
        return []
    kept = {source.chunk_id for source in sources}
    walked = candidates
    if len(sources) == limit:
        last = next(at for at, c in enumerate(candidates) if c.chunk_id == sources[-1].chunk_id)
        walked = candidates[:last]
    return [c.chunk_id for c in walked if c.chunk_id not in kept]


def _mode(*, found: bool, had_vector: bool, reranked: bool) -> RetrievalMode:
    """Name the retrieval mode from what ran."""
    if not found:
        return RetrievalMode.NONE
    if had_vector:
        return RetrievalMode.HYBRID_RERANKED if reranked else RetrievalMode.HYBRID_FUSED
    return RetrievalMode.KEYWORD_RERANKED if reranked else RetrievalMode.KEYWORD_ONLY


async def _vector_stage(search: _Search) -> tuple[list[Candidate] | None, Degradation | None]:
    """Embed the question and find the nearest passages.

    Returns:
        The passages (`None` when the stage did not run) and the degradation, if the embedding
        model refused.
    """
    if not search.config.use_vector:
        return None, None
    timer = search.timer
    started = timer.ticker.monotonic()
    try:
        embedded = await search.gateway.embed(
            [search.question], kind=EmbedKind.QUERY, call=search.call
        )
    except REFUSALS as refused:
        log.warning("rag_embeddings_unavailable", error=type(refused).__name__)
        return None, Degradation.EMBEDDINGS_UNAVAILABLE
    searched = timer.since("embed", started)
    async with transaction(search.sessions, search.context) as session:
        found = await nearest_chunks(
            session,
            embedded.vectors[0],
            search.versions,
            model=embedded.model,
            config=search.config,
        )
    timer.since("vector", searched)
    return found, None


async def _keyword_stage(search: _Search) -> list[Candidate]:
    """Find the passages holding the question's words; none for a question without words."""
    terms = keyword_query(search.question)
    if not search.config.use_keyword or terms is None:
        return []
    started = search.timer.ticker.monotonic()
    async with transaction(search.sessions, search.context) as session:
        found = await matching_chunks(
            session, terms, search.versions, limit=search.config.keyword_k
        )
    search.timer.since("keyword", started)
    return found


def _fused(
    vectors: Sequence[Candidate], keywords: Sequence[Candidate], config: RetrievalConfig
) -> list[Candidate]:
    """Fuse the two stages: one candidate per passage, with both stages' ranks and scores."""
    by_id: dict[uuid.UUID, Candidate] = {c.chunk_id: c for c in vectors}
    for found in keywords:
        known = by_id.get(found.chunk_id)
        by_id[found.chunk_id] = (
            found
            if known is None
            else replace(known, keyword_rank=found.keyword_rank, keyword_score=found.keyword_score)
        )
    rankings = [[c.chunk_id for c in stage] for stage in (vectors, keywords) if stage]
    return [
        replace(by_id[item.chunk_id], rrf_score=item.score) for item in fuse(rankings, config.rrf_k)
    ]


async def _reranked(
    question: str,
    fused: Sequence[Candidate],
    gateway: Gateway,
    call: CallContext,
    config: RetrievalConfig,
) -> tuple[list[Candidate], str | None, Degradation | None]:
    """Reorder the best fused passages by the reranker's scores.

    Returns:
        The reranked passages, the reranker (`None` when nothing was reranked), and the
        degradation when the reranker was off or refused.
    """
    top = list(fused[: config.rerank_k])
    if not top or not config.use_rerank:
        return [], None, None
    try:
        scored = await gateway.rerank(question, [c.passage for c in top], call=call)
    except REFUSALS as refused:
        log.warning("rag_reranker_unavailable", error=type(refused).__name__)
        return [], None, Degradation.RERANKER_UNAVAILABLE
    order = by_rerank_score(scored.scores)
    return [replace(top[at], rerank_score=scored.scores[at]) for at in order], scored.model, None


def _candidate(row: RowMapping) -> Candidate:
    """Return a passage as a stage read it, without the stage's rank and score."""
    return Candidate(
        chunk_id=row["chunk_id"],
        version_id=row["version_id"],
        document_id=row["document_id"],
        doc_key=row["doc_key"],
        title=row["title"],
        version_number=row["version_number"],
        effective_from=row["effective_from"],
        section_path=tuple(row["section_path"]),
        page=row["page"],
        char_start=row["char_start"],
        char_end=row["char_end"],
        lead_chars=row["lead_chars"],
        header=row["header"],
        content=row["content"],
    )
