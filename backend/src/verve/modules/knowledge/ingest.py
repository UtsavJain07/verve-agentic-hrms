"""Ingestion: turning a policy document's new version into passages that search can find.

`run` is the consumer of `document.uploaded`. Each step is its own `system` transaction, which
moves the version's `ingest_status` and `ingest_counts` with a plain UPDATE (the version's ETag
stays: reading a file is not an edit), and `knowledge.progress` goes out after each commit:

1. Read the event and the version; a version already `indexed` or `failed` is left alone (a
   repeated delivery). Otherwise start over: its passages, text and blocks go, it is `parsing`,
   and its file is read. The start time is the run's token: every later step changes the version
   only while it still holds it, so a discarded version, or a newer run, stops this one.
2. Parse, in a child process and with no transaction open. A file problem fails the version with
   its reason, records `document.ingested` (`failed`) and audits `document_version.failed`.
3. Store the canonical text, blocks and pages; `chunking`.
4. Cut the passages in memory and insert them unpublished with the document's audience (the
   document is locked meanwhile, so an audience change waits or is seen); `embedding`.
5. Embed them in batches of 32 through the gateway (`document` texts, purpose `ingest`, class
   `background`), storing each batch's vectors. A quota, budget or provider refusal stops
   embedding: the rest wait for `embed_pending`, and keyword search finds them meanwhile. A
   missing recording raises, so a stack replaying the wrong recordings fails loudly.
6. `indexed`, with the counts and stage times, and the embedding model once every passage has a
   vector; `document.ingested` (`indexed`) and an audit of `document_version.indexed`.

Only database, broker or child-start failures raise, for the queue to try again; a retry starts
over at step 1. `embed_pending` (every 10 minutes) embeds passages still without a vector, oldest
indexed versions first; `request_reindex` clears the vectors of another embedding model, which
`embed_pending` then makes again.
"""

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final

import structlog
from sqlalchemy import case, delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.llm.errors import BudgetExceeded, ProviderUnavailable, QuotaExhausted
from verve.ai.llm.types import BudgetClass, CallContext, EmbedKind, Purpose
from verve.core.context import system_context
from verve.core.db import rows_changed, session_clock, session_ids, transaction
from verve.core.rls import system_role
from verve.core.storage import FileKind
from verve.jobs.deps import JobDeps
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, load_event, record_event
from verve.modules.files.storage import PostgresStorage
from verve.modules.knowledge.chunker import PlannedChunk, chunk_document
from verve.modules.knowledge.limits import EMBED_BATCH_SIZE, EMBED_PENDING_MAX
from verve.modules.knowledge.messages import FAILED
from verve.modules.knowledge.models import (
    DocumentChunkRow,
    DocumentRow,
    DocumentVersionRow,
    IngestStatus,
    VersionStatus,
)
from verve.modules.knowledge.parse import (
    NO_TEXT_REASON,
    TOO_LONG_REASON,
    ParsedDocument,
    ParseStatus,
    parse_document,
)
from verve.modules.knowledge.progress import progress_recipients, publish_progress
from verve.modules.knowledge.versions import VERSION_AGGREGATE

JOB_REASON: Final = "knowledge_ingest"
EMBED_REASON: Final = "knowledge_embed"
INDEXED: Final = "indexed"
# The gateway refusals that leave passages waiting for `embed_pending` rather than fail a job.
REFUSALS: Final = (QuotaExhausted, BudgetExceeded, ProviderUnavailable)
INGEST_CALL: Final = CallContext(purpose=Purpose.INGEST, budget_class=BudgetClass.BACKGROUND)
CHUNKING_FAILED: Final = "The passages could not be cut; the worker's log has the details."

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _Job:
    """A version this run ingests.

    Attributes:
        version_id: The version.
        document_id: Its document.
        token: When this run started it; steps change the version only while it holds this.
        kind: The file's kind.
        data: The file's bytes.
        title: The version's title, for headers and messages.
        number: The version's number.
        effective_from: The day it takes effect, for headers.
        uploaded_by: Who uploaded it.
        recipients: Who hears of its progress.
    """

    version_id: uuid.UUID
    document_id: uuid.UUID
    token: datetime
    kind: FileKind
    data: bytes
    title: str
    number: int
    effective_from: date
    uploaded_by: uuid.UUID
    recipients: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class _Pending:
    """A passage waiting for its vector."""

    id: uuid.UUID
    version_id: uuid.UUID
    text: str


async def run(deps: JobDeps, event_id: uuid.UUID) -> None:
    """Ingest the version that an upload event names: parse, chunk, embed and index it.

    Args:
        deps: The worker's shared objects; the gateway embeds the passages.
        event_id: The `document.uploaded` event.

    Raises:
        Exception: A database outage, a broker outage or a child that cannot start, for the
            queue to retry the job; and `CassetteMiss` when replay has no recording.
    """
    job = await _start(deps, event_id)
    if job is None:
        return
    await publish_progress(deps.broker, job.version_id, job.recipients)
    counts: dict[str, int] = {}
    started = time.perf_counter()
    parsed = await parse_document(job.data, job.kind)
    counts["ms_parse"] = _elapsed_ms(started)
    reason = _failure(parsed)
    if reason is not None:
        await _fail(deps, job, reason, counts)
        return
    counts["blocks"] = len(parsed.blocks)
    if not await _store_text(deps, job, parsed, counts):
        return
    await publish_progress(deps.broker, job.version_id, job.recipients)
    started = time.perf_counter()
    planned = _plan(job, parsed)
    if not planned:
        await _fail(deps, job, CHUNKING_FAILED if planned is None else NO_TEXT_REASON, counts)
        return
    stored = await _store_chunks(deps, job, planned, counts, started)
    if stored is None:
        return
    await publish_progress(deps.broker, job.version_id, job.recipients)
    started = time.perf_counter()
    embedded, model = await _embed_all(deps, job, stored)
    counts["ms_embed"] = _elapsed_ms(started)
    if await _finish(deps, job, counts, embedded=embedded, model=model):
        await publish_progress(deps.broker, job.version_id, job.recipients)


async def embed_pending(deps: JobDeps, when: datetime) -> int:
    """Embed passages that have no vector yet, oldest indexed versions first.

    At most 256 passages a run, in batches of 32; the first refusal stops the run. A version
    whose passages all have vectors gets its embedding model.

    Args:
        deps: The worker's shared objects.
        when: The time the job was scheduled for.

    Returns:
        How many passages were embedded.
    """
    del when  # Any run embeds whatever waits: there is no period to work on.
    async with transaction(deps.sessions, system_context(EMBED_REASON)) as session:
        pending = await _pending(session)
    embedded = 0
    for start in range(0, len(pending), EMBED_BATCH_SIZE):
        batch = pending[start : start + EMBED_BATCH_SIZE]
        try:
            result = await deps.gateway.embed(
                [item.text for item in batch], kind=EmbedKind.DOCUMENT, call=INGEST_CALL
            )
        except REFUSALS as exc:
            log.info("knowledge_embed_refused", error=type(exc).__name__, embedded=embedded)
            break
        async with transaction(deps.sessions, system_context(EMBED_REASON)) as session:
            embedded += await _store_vectors(session, batch, result.vectors, result.model)
            await _recount(session, {item.version_id for item in batch}, result.model)
    if embedded:
        log.info("knowledge_embedded", passages=embedded)
    return embedded


async def request_reindex(session: AsyncSession, *, model: str) -> int:
    """Clear the vectors of every embedding model but `model`; `embed_pending` makes them again.

    Args:
        session: A session in a `system` context, or a caller's whose permission was checked.
        model: The embedding model in use, as `Gateway.embedding_model()` names it.

    Returns:
        How many passages lost their vector.
    """
    async with system_role(session):
        cleared = list(
            await session.scalars(
                update(DocumentChunkRow)
                .where(
                    DocumentChunkRow.embedding_model.is_not(None),
                    DocumentChunkRow.embedding_model != model,
                )
                .values(embedding=None, embedding_model=None)
                .returning(DocumentChunkRow.version_id),
                execution_options={"synchronize_session": False},
            )
        )
        versions = set(cleared)
        await _recount(session, versions, model)
    await audit.record(
        session,
        action="knowledge.reindex_requested",
        entity_type="knowledge",
        entity_id=None,
        after={"model": model, "passages": len(cleared), "versions": len(versions)},
    )
    return len(cleared)


# Steps of `run`


async def _start(deps: JobDeps, event_id: uuid.UUID) -> _Job | None:
    """Step 1: claim the event's version for this run, start it over and read its file."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        event = await load_event(session, event_id)
        if event is None:
            log.info("event_gone", consumer=JOB_REASON, event_id=str(event_id))
            return None
        row = await session.scalar(
            select(DocumentVersionRow)
            .where(DocumentVersionRow.id == uuid.UUID(str(event.payload.get("version_id"))))
            .with_for_update()
        )
        if (
            row is None
            or row.status is not VersionStatus.DRAFT
            or row.ingest_status in {IngestStatus.INDEXED, IngestStatus.FAILED}
        ):
            log.info("knowledge_ingest_skipped", event_id=str(event_id))
            return None
        token = session_clock(session).now()
        # A repeated delivery may have left passages and text behind: start over.
        await session.execute(
            delete(DocumentChunkRow).where(DocumentChunkRow.version_id == row.id),
            execution_options={"synchronize_session": False},
        )
        await session.execute(
            update(DocumentVersionRow)
            .where(DocumentVersionRow.id == row.id)
            .values(
                ingest_status=IngestStatus.PARSING,
                ingest_started_at=token,
                ingest_finished_at=None,
                ingest_error=None,
                ingest_counts={},
                text=None,
                blocks=None,
                pages=None,
                chunk_count=0,
                embedded_count=0,
                embedding_model=None,
                updated_at=token,
            ),
            execution_options={"synchronize_session": False},
        )
        return _Job(
            version_id=row.id,
            document_id=row.document_id,
            token=token,
            kind=row.content_type,
            data=await PostgresStorage().read(session, row.file_id),
            title=row.title,
            number=row.number,
            effective_from=row.effective_from,
            uploaded_by=row.uploaded_by,
            recipients=await progress_recipients(session, row.uploaded_by),
        )


async def _store_text(
    deps: JobDeps, job: _Job, parsed: ParsedDocument, counts: dict[str, int]
) -> bool:
    """Step 3: store the canonical text, blocks and pages; `chunking`. Return whether stored."""
    blocks = [
        {
            "kind": block.kind.value,
            "level": block.level,
            "start": block.start,
            "end": block.end,
            "page": block.page,
        }
        for block in parsed.blocks
    ]
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        return await _advance(
            session,
            job,
            IngestStatus.PARSING,
            IngestStatus.CHUNKING,
            text=parsed.text,
            blocks=blocks,
            pages=parsed.pages,
            ingest_counts=dict(counts),
        )


def _plan(job: _Job, parsed: ParsedDocument) -> list[PlannedChunk] | None:
    """Cut the passages in memory; `None` when the chunker failed, which it never should."""
    try:
        return chunk_document(
            parsed, title=job.title, number=job.number, effective_from=job.effective_from
        )
    except Exception:
        # A version must end failed, never stuck in `chunking`; logged with its traceback.
        log.exception("knowledge_chunking_failed", version_id=str(job.version_id))
        return None


async def _store_chunks(
    deps: JobDeps,
    job: _Job,
    planned: Sequence[PlannedChunk],
    counts: dict[str, int],
    started: float,
) -> list[_Pending] | None:
    """Step 4: insert the passages with the document's audience; `embedding`."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        if not await _holds(session, job, IngestStatus.CHUNKING):
            return None
        # Locked until commit: an audience change waits for these passages, or is seen.
        document = await session.scalar(
            select(DocumentRow).where(DocumentRow.id == job.document_id).with_for_update()
        )
        if document is None:
            return None
        ids = session_ids(session)
        now = session_clock(session).now()
        rows = [_chunk_row(chunk, ids.new(), job, document, now) for chunk in planned]
        await session.execute(insert(DocumentChunkRow), rows)
        counts["chunks"] = len(rows)
        counts["tokens"] = sum(chunk.token_count for chunk in planned)
        counts["ms_chunk"] = _elapsed_ms(started)
        await _advance(
            session,
            job,
            IngestStatus.CHUNKING,
            IngestStatus.EMBEDDING,
            chunk_count=len(rows),
            ingest_counts=dict(counts),
        )
    return [
        _Pending(row["id"], job.version_id, chunk.embedding_text)
        for row, chunk in zip(rows, planned, strict=True)
    ]


async def _embed_all(
    deps: JobDeps, job: _Job, pending: Sequence[_Pending]
) -> tuple[int, str | None]:
    """Step 5: embed the passages in batches; return how many have vectors, and their model."""
    embedded = 0
    model: str | None = None
    call = CallContext(
        purpose=Purpose.INGEST, budget_class=BudgetClass.BACKGROUND, user_id=job.uploaded_by
    )
    for start in range(0, len(pending), EMBED_BATCH_SIZE):
        batch = pending[start : start + EMBED_BATCH_SIZE]
        try:
            result = await deps.gateway.embed(
                [item.text for item in batch], kind=EmbedKind.DOCUMENT, call=call
            )
        except REFUSALS as exc:
            log.info(
                "knowledge_embed_refused",
                version_id=str(job.version_id),
                error=type(exc).__name__,
                waiting=len(pending) - embedded,
            )
            break
        async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
            if not await _holds(session, job, IngestStatus.EMBEDDING):
                break
            embedded += await _store_vectors(session, batch, result.vectors, result.model)
            model = result.model
            await _advance(
                session,
                job,
                IngestStatus.EMBEDDING,
                IngestStatus.EMBEDDING,
                embedded_count=embedded,
            )
    return embedded, model


async def _finish(
    deps: JobDeps, job: _Job, counts: dict[str, int], *, embedded: int, model: str | None
) -> bool:
    """Step 6: `indexed`, with counts and times; the event and the audit. Return whether."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        chunks = counts.get("chunks", 0)
        counts["embedded"] = embedded
        done = await _advance(
            session,
            job,
            IngestStatus.EMBEDDING,
            IngestStatus.INDEXED,
            ingest_finished_at=session_clock(session).now(),
            ingest_counts=dict(counts),
            embedded_count=embedded,
            embedding_model=model if embedded == chunks else None,
        )
        if not done:
            return False
        await record_event(
            session,
            Topic.DOCUMENT_INGESTED,
            Aggregate(VERSION_AGGREGATE, job.version_id),
            _ingested(job, INDEXED, chunks=chunks, embedded=embedded),
        )
        await audit.record(
            session,
            action="document_version.indexed",
            entity_type=VERSION_AGGREGATE,
            entity_id=job.version_id,
            after={"chunk_count": chunks, "embedded_count": embedded},
        )
    log.info(
        "knowledge_ingested",
        version_id=str(job.version_id),
        chunks=chunks,
        embedded=embedded,
        tokens=counts.get("tokens"),
        ms_parse=counts.get("ms_parse"),
        ms_chunk=counts.get("ms_chunk"),
        ms_embed=counts.get("ms_embed"),
    )
    return True


async def _fail(deps: JobDeps, job: _Job, reason: str, counts: dict[str, int]) -> None:
    """Step 2's failure: `failed` with the reason; the event and the audit."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        current = await session.scalar(
            select(DocumentVersionRow.ingest_status).where(
                DocumentVersionRow.id == job.version_id,
                DocumentVersionRow.ingest_started_at == job.token,
            )
        )
        if current not in {IngestStatus.PARSING, IngestStatus.CHUNKING}:
            return
        # The text goes with the failure: a failed version holds no passages and no text.
        await session.execute(
            delete(DocumentChunkRow).where(DocumentChunkRow.version_id == job.version_id),
            execution_options={"synchronize_session": False},
        )
        await _advance(
            session,
            job,
            current,
            IngestStatus.FAILED,
            ingest_error=reason,
            ingest_finished_at=session_clock(session).now(),
            ingest_counts=dict(counts),
            text=None,
            blocks=None,
        )
        await record_event(
            session,
            Topic.DOCUMENT_INGESTED,
            Aggregate(VERSION_AGGREGATE, job.version_id),
            _ingested(job, FAILED, reason=reason),
        )
        await audit.record(
            session,
            action="document_version.failed",
            entity_type=VERSION_AGGREGATE,
            entity_id=job.version_id,
            after={"ingest_error": reason},
        )
    log.info("knowledge_ingest_failed", version_id=str(job.version_id), reason=reason)
    await publish_progress(deps.broker, job.version_id, job.recipients)


# Shared steps


async def _advance(
    session: AsyncSession,
    job: _Job,
    expected: IngestStatus,
    status: IngestStatus,
    **values: Any,
) -> bool:
    """Move the version from `expected` to `status` if this run still holds it; return whether.

    A plain UPDATE, so the version's ETag stays.
    """
    result = await session.execute(
        update(DocumentVersionRow)
        .where(
            DocumentVersionRow.id == job.version_id,
            DocumentVersionRow.ingest_started_at == job.token,
            DocumentVersionRow.ingest_status == expected,
            DocumentVersionRow.status == VersionStatus.DRAFT,
        )
        .values(ingest_status=status, updated_at=session_clock(session).now(), **values),
        execution_options={"synchronize_session": False},
    )
    return rows_changed(result) > 0


async def _holds(session: AsyncSession, job: _Job, status: IngestStatus) -> bool:
    """Whether this run still holds the version at `status`, locking it until commit."""
    found = await session.scalar(
        select(DocumentVersionRow.id)
        .where(
            DocumentVersionRow.id == job.version_id,
            DocumentVersionRow.ingest_started_at == job.token,
            DocumentVersionRow.ingest_status == status,
            DocumentVersionRow.status == VersionStatus.DRAFT,
        )
        .with_for_update()
    )
    return found is not None


async def _store_vectors(
    session: AsyncSession, batch: Sequence[_Pending], vectors: Sequence[Sequence[float]], model: str
) -> int:
    """Store a batch's vectors on passages that still have none; return how many were stored."""
    stored = 0
    async with system_role(session):
        for item, vector in zip(batch, vectors, strict=True):
            result = await session.execute(
                update(DocumentChunkRow)
                .where(DocumentChunkRow.id == item.id, DocumentChunkRow.embedding_model.is_(None))
                .values(embedding=list(vector), embedding_model=model),
                execution_options={"synchronize_session": False},
            )
            stored += rows_changed(result)
    return stored


async def _recount(session: AsyncSession, version_ids: set[uuid.UUID], model: str) -> None:
    """Count the versions' passages with a vector again; the model once every one has one."""
    if not version_ids:
        return
    embedded = (
        select(func.count())
        .where(
            DocumentChunkRow.version_id == DocumentVersionRow.id,
            DocumentChunkRow.embedding_model.is_not(None),
        )
        .scalar_subquery()
    )
    async with system_role(session):
        await session.execute(
            update(DocumentVersionRow)
            .where(
                DocumentVersionRow.id.in_(version_ids),
                DocumentVersionRow.ingest_status == IngestStatus.INDEXED,
            )
            .values(
                embedded_count=embedded,
                embedding_model=case((embedded == DocumentVersionRow.chunk_count, model)),
            ),
            execution_options={"synchronize_session": False},
        )


async def _pending(session: AsyncSession) -> list[_Pending]:
    """Return up to 256 passages of indexed versions without a vector, oldest versions first."""
    rows = await session.execute(
        select(
            DocumentChunkRow.id,
            DocumentChunkRow.version_id,
            DocumentChunkRow.header,
            DocumentChunkRow.content,
        )
        .join(DocumentVersionRow, DocumentVersionRow.id == DocumentChunkRow.version_id)
        .where(
            DocumentChunkRow.embedding_model.is_(None),
            DocumentVersionRow.ingest_status == IngestStatus.INDEXED,
        )
        .order_by(
            DocumentVersionRow.ingest_finished_at,
            DocumentChunkRow.version_id,
            DocumentChunkRow.ordinal,
        )
        .limit(EMBED_PENDING_MAX)
    )
    return [_Pending(row.id, row.version_id, f"{row.header}\n\n{row.content}") for row in rows]


def _chunk_row(
    chunk: PlannedChunk, chunk_id: uuid.UUID, job: _Job, document: DocumentRow, now: datetime
) -> dict[str, Any]:
    return {
        "id": chunk_id,
        "version_id": job.version_id,
        "document_id": job.document_id,
        "ordinal": chunk.ordinal,
        "section_path": list(chunk.section_path),
        "page": chunk.page,
        "char_start": chunk.char_start,
        "char_end": chunk.char_end,
        "lead_chars": chunk.lead_chars,
        "header": chunk.header,
        "content": chunk.content,
        "token_count": chunk.token_count,
        "embedding": None,
        "embedding_model": None,
        "acl_roles": list(document.acl_roles),
        "acl_departments": list(document.acl_departments),
        "acl_locations": list(document.acl_locations),
        "published": False,
        "created_at": now,
    }


def _failure(parsed: ParsedDocument) -> str | None:
    """Return why a parse fails the version, or `None` when its text can be used."""
    if parsed.status is not ParseStatus.PARSED:
        return parsed.error or NO_TEXT_REASON
    if parsed.truncated:
        return TOO_LONG_REASON
    return None


def _ingested(
    job: _Job, outcome: str, *, chunks: int = 0, embedded: int = 0, reason: str | None = None
) -> dict[str, Any]:
    """Return the `document.ingested` payload: what the uploader's message needs."""
    return {
        "document_id": job.document_id,
        "version_id": job.version_id,
        "title": job.title,
        "version_number": job.number,
        "outcome": outcome,
        "chunks": chunks,
        "embedded": embedded,
        "reason": reason,
        "uploaded_by": job.uploaded_by,
    }


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
