"""Document versions: uploading, publishing, discarding, and which one is in effect on a day.

A version starts as a draft that ingestion reads in the background. Once indexed, a manager
publishes it: from its effective date it is the version searched, and the version in force before
it becomes `superseded`. A version published ahead of its date is *scheduled*: readable at once,
searched from its date, when `apply_effective` (daily) supersedes the one before it; search never
waits for that job, since `effective_version_ids` works out the version in force at query time.

A document's first version may carry any effective date, as an imported policy keeps its own. A
later one takes effect today at the earliest, after the version in force, and never on the same
day as another published version. One draft at a time; a draft whose file is the latest version's
is refused. Discarding a draft removes it with its passages (the file stays for the orphan
prune), and a document that only ever had that draft goes too.

Every change keeps the copies on passages in step in the same transaction: a version's passages
are `published` exactly while it is. Who may read a version is decided by row-level security: a
version the caller may not read is 404.
"""

import uuid
from datetime import date
from typing import Any, Final, NoReturn

from fastapi import Response
from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from verve.core.db import session_clock
from verve.core.errors import NotFound, RecordFinal
from verve.core.etag import check_version
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.core.storage import CheckedUpload, Storage, StoredFile
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.files.download import file_response
from verve.modules.knowledge.errors import (
    DraftExists,
    EffectiveDateInvalid,
    NotIndexed,
    VersionState,
    VersionUnchanged,
)
from verve.modules.knowledge.headers import long_date
from verve.modules.knowledge.models import (
    DocumentChunkRow,
    DocumentRow,
    DocumentVersionRow,
    IngestStatus,
    VersionStatus,
)
from verve.modules.knowledge.schemas import ChunkView, ContentBlock, VersionContent

VERSION_AGGREGATE: Final = "document_version"
DEFAULT_STEM: Final = "policy"
NO_DOCUMENT: Final = "There is no such document, or it is not shared with you."
NO_VERSION: Final = "There is no such version, or it is not shared with you."
ARCHIVED: Final = "This document is archived; it can no longer change."
EFFECTIVE_FIELD: Final = "/body/effective_from"
# Statuses of versions that were published once: a document with one has had its first version.
ONCE_PUBLISHED: Final = (VersionStatus.PUBLISHED, VersionStatus.SUPERSEDED, VersionStatus.ARCHIVED)


async def add_version(  # noqa: PLR0913 - the caller, document and file, then the form's fields
    session: AsyncSession,
    principal: Principal,
    document: DocumentRow,
    stored: StoredFile,
    *,
    filename: str,
    title: str,
    effective_from: date,
    change_note: str | None,
) -> DocumentVersionRow:
    """Make a stored file the document's next version, a queued draft; record event and audit.

    The caller has checked the document and the form, and stored the file: this only numbers
    and writes.
    """
    highest = await session.scalar(
        select(func.max(DocumentVersionRow.number)).where(
            DocumentVersionRow.document_id == document.id
        )
    )
    row = DocumentVersionRow(
        document_id=document.id,
        number=(highest or 0) + 1,
        title=title,
        status=VersionStatus.DRAFT,
        effective_from=effective_from,
        file_id=stored.id,
        filename=filename,
        content_type=stored.kind,
        size_bytes=stored.size_bytes,
        ingest_status=IngestStatus.QUEUED,
        ingest_counts={},
        change_note=change_note,
        uploaded_by=principal.user_id,
    )
    session.add(row)
    await session.flush()
    await record_event(
        session,
        Topic.DOCUMENT_UPLOADED,
        Aggregate(VERSION_AGGREGATE, row.id),
        {"document_id": document.id, "version_id": row.id},
    )
    await audit.record(
        session,
        action="document_version.uploaded",
        entity_type=VERSION_AGGREGATE,
        entity_id=row.id,
        after=_audited(row),
    )
    return row


async def upload_version(  # noqa: PLR0913 - the caller, document and file, then the form's fields
    session: AsyncSession,
    principal: Principal,
    document_id: uuid.UUID,
    upload: CheckedUpload,
    *,
    storage: Storage,
    effective_from: date | None,
    change_note: str | None,
    title: str | None,
) -> DocumentVersionRow:
    """Upload a new version of a document: a draft, read in the background.

    Raises:
        NotFound: If the document does not exist or the caller cannot see it.
        RecordFinal: If the document is archived.
        DraftExists: If it has a draft already.
        VersionUnchanged: If the file has the same bytes as its latest version.
        EffectiveDateInvalid: If a later version would take effect before today or the version
            in force.
    """
    document = await locked_document(session, document_id)
    if await _draft_of(session, document.id) is not None:
        raise DraftExists("This document has a draft already. Publish or discard it first.")
    latest = await session.scalar(
        select(DocumentVersionRow)
        .where(DocumentVersionRow.document_id == document.id)
        .order_by(DocumentVersionRow.number.desc())
        .limit(1)
    )
    stored = await storage.save(session, upload, uploaded_by=principal.user_id)
    if latest is not None and latest.file_id == stored.id:
        raise VersionUnchanged(
            f"The file is the same as version {latest.number}. Upload the changed policy."
        )
    today = session_clock(session).today()
    day = effective_from or today
    await check_effective_date(session, document.id, day, pointer=EFFECTIVE_FIELD)
    return await add_version(
        session,
        principal,
        document,
        stored,
        filename=upload.filename,
        title=title or (latest.title if latest is not None else document.title),
        effective_from=day,
        change_note=change_note,
    )


async def publish_version(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID, *, if_match: frozenset[int]
) -> DocumentVersionRow:
    """Publish an indexed draft: in force from its date, or scheduled for it.

    Raises:
        NotFound: If the version does not exist or the caller cannot see it.
        PreconditionFailed: If `if_match` does not name its current version.
        VersionState: If it is not a draft.
        NotIndexed: If its passages are not indexed yet, or it could not be read.
        RecordFinal: If its document is archived.
        EffectiveDateInvalid: If a later version would take effect before today, on or before
            the version in force, or on the day of another published version.
    """
    row = await get_version(session, version_id)
    check_version(if_match, row.version)
    if row.status is not VersionStatus.DRAFT:
        raise VersionState(f"Only a draft can be published; this version is {row.status.value}.")
    if row.ingest_status is not IngestStatus.INDEXED:
        raise NotIndexed(_not_indexed(row.ingest_status))
    document = await locked_document(session, row.document_id)
    today = session_clock(session).today()
    await check_effective_date(session, document.id, row.effective_from, exclude=row.id)
    before = _audited(row)
    row.status = VersionStatus.PUBLISHED
    row.published_at = session_clock(session).now()
    row.published_by = principal.user_id
    document.listed = True
    await session.flush()
    await set_published(session, [row.id], published=True)
    await audit.record(
        session,
        action="document_version.published",
        entity_type=VERSION_AGGREGATE,
        entity_id=row.id,
        before=before,
        after=_audited(row),
    )
    await settle(session, document, today)
    return row


async def discard_version(session: AsyncSession, version_id: uuid.UUID) -> None:
    """Discard a draft and its passages; a document that only had that draft goes too.

    Raises:
        NotFound: If the version does not exist or the caller cannot see it.
        VersionState: If it is not a draft.
    """
    row = await get_version(session, version_id)
    if row.status is not VersionStatus.DRAFT:
        raise VersionState(f"Only a draft can be discarded; this version is {row.status.value}.")
    document = await locked_document(session, row.document_id, archived_ok=True)
    before = _audited(row)
    # Its passages go by the foreign key's cascade; its file stays for the orphan prune.
    await session.execute(
        delete(DocumentVersionRow).where(
            DocumentVersionRow.id == row.id, DocumentVersionRow.status == VersionStatus.DRAFT
        ),
        execution_options={"synchronize_session": False},
    )
    session.expunge(row)
    await audit.record(
        session,
        action="document_version.discarded",
        entity_type=VERSION_AGGREGATE,
        entity_id=version_id,
        before=before,
    )
    remaining = await session.scalar(
        select(func.count()).where(DocumentVersionRow.document_id == document.id)
    )
    if not remaining and not document.listed and document.archived_at is None:
        # People archive documents; only the system removes one, which nobody ever read.
        async with system_role(session):
            await session.execute(
                delete(DocumentRow).where(DocumentRow.id == document.id),
                execution_options={"synchronize_session": False},
            )
        session.expunge(document)


async def apply_effective(session: AsyncSession, today: date) -> int:
    """Supersede the published versions that a newer one in effect by `today` replaces.

    Each document whose version in force on `today` follows other published versions gets them
    superseded (their passages unpublished) and takes that version's title. Running it again
    changes nothing.

    Args:
        session: A session in a `system` context.
        today: The company date it runs for.

    Returns:
        How many versions were superseded.
    """
    candidates = await session.scalars(
        select(DocumentVersionRow.document_id)
        .where(
            DocumentVersionRow.status == VersionStatus.PUBLISHED,
            DocumentVersionRow.effective_from <= today,
        )
        .group_by(DocumentVersionRow.document_id)
        .having(func.count() > 1)
        .order_by(DocumentVersionRow.document_id)
    )
    superseded = 0
    for document_id in list(candidates):
        document = await locked_document(session, document_id, archived_ok=True)
        superseded += await settle(session, document, today)
    return superseded


async def effective_version_ids(
    session: AsyncSession, today: date, *, document_id: uuid.UUID | None = None
) -> list[uuid.UUID]:
    """Return, per document, the published version with the latest effective date by `today`.

    Read in the caller's own context, so row-level security limits it to the documents they
    read.

    Args:
        session: The caller's session.
        today: The company date.
        document_id: Only this document's version, when given.

    Returns:
        The versions' ids, by document.
    """
    query = (
        select(DocumentVersionRow.id)
        .where(
            DocumentVersionRow.status == VersionStatus.PUBLISHED,
            DocumentVersionRow.effective_from <= today,
        )
        .ext(distinct_on(DocumentVersionRow.document_id))
        .order_by(DocumentVersionRow.document_id, DocumentVersionRow.effective_from.desc())
    )
    if document_id is not None:
        query = query.where(DocumentVersionRow.document_id == document_id)
    return list(await session.scalars(query))


async def settle(session: AsyncSession, document: DocumentRow, today: date) -> int:
    """Supersede the document's published versions older than the one in force on `today`.

    The document takes the title of the version in force. Returns how many were superseded.
    """
    published = list(
        await session.scalars(
            select(DocumentVersionRow)
            .where(
                DocumentVersionRow.document_id == document.id,
                DocumentVersionRow.status == VersionStatus.PUBLISHED,
            )
            .order_by(DocumentVersionRow.effective_from)
        )
    )
    effective = [row for row in published if row.effective_from <= today]
    if not effective:
        return 0
    current = effective[-1]
    older = [row for row in effective if row is not current]
    for row in older:
        before = _audited(row)
        row.status = VersionStatus.SUPERSEDED
        await session.flush()
        await audit.record(
            session,
            action="document_version.superseded",
            entity_type=VERSION_AGGREGATE,
            entity_id=row.id,
            before=before,
            after=_audited(row),
        )
    await set_published(session, [row.id for row in older], published=False)
    if document.title != current.title:
        document.title = current.title
        await session.flush()
    return len(older)


async def set_published(
    session: AsyncSession, version_ids: list[uuid.UUID], *, published: bool
) -> None:
    """Set the `published` copy on the versions' passages, as the system."""
    if not version_ids:
        return
    async with system_role(session):
        await session.execute(
            update(DocumentChunkRow)
            .where(DocumentChunkRow.version_id.in_(version_ids))
            .values(published=published),
            execution_options={"synchronize_session": False},
        )


async def check_effective_date(
    session: AsyncSession,
    document_id: uuid.UUID,
    day: date,
    *,
    exclude: uuid.UUID | None = None,
    pointer: str | None = None,
) -> None:
    """Check that a later version may take effect on `day`; a first version may on any day.

    Today is the session clock's company date.

    Raises:
        EffectiveDateInvalid: If `day` is before today, on or before the effective date of the
            version in force, or the day another published version takes effect.
    """
    query = select(DocumentVersionRow.status, DocumentVersionRow.effective_from).where(
        DocumentVersionRow.document_id == document_id,
        DocumentVersionRow.status.in_(ONCE_PUBLISHED),
    )
    if exclude is not None:
        query = query.where(DocumentVersionRow.id != exclude)
    earlier = (await session.execute(query)).all()
    if not earlier:
        return
    today = session_clock(session).today()
    published = [row.effective_from for row in earlier if row.status is VersionStatus.PUBLISHED]
    in_force = max((other for other in published if other <= today), default=None)
    if day < today:
        _invalid_date("A new version takes effect today at the earliest.", pointer)
    if in_force is not None and day <= in_force:
        _invalid_date(
            "A new version must take effect after the version in force, which took effect on "
            f"{long_date(in_force)}.",
            pointer,
        )
    if day in published:
        _invalid_date(f"Another published version takes effect on {long_date(day)}.", pointer)


async def get_version(session: AsyncSession, version_id: uuid.UUID) -> DocumentVersionRow:
    """Return a version the caller may read.

    Raises:
        NotFound: If it does not exist or the caller cannot see it.
    """
    row = await session.scalar(
        select(DocumentVersionRow).where(DocumentVersionRow.id == version_id)
    )
    if row is None:
        raise NotFound(NO_VERSION)
    return row


async def version_content(session: AsyncSession, version_id: uuid.UUID) -> VersionContent:
    """Return a version's canonical text and blocks; empty until parsing has written them."""
    row = await session.scalar(
        select(DocumentVersionRow)
        .where(DocumentVersionRow.id == version_id)
        .options(undefer(DocumentVersionRow.text), undefer(DocumentVersionRow.blocks))
    )
    if row is None:
        raise NotFound(NO_VERSION)
    blocks = [ContentBlock.model_validate(block) for block in row.blocks or []]
    return VersionContent(text=row.text or "", blocks=blocks)


async def version_chunks(session: AsyncSession, version_id: uuid.UUID) -> list[ChunkView]:
    """Return a version's passages in order, without their text's vectors."""
    await get_version(session, version_id)
    rows = await session.execute(
        select(
            DocumentChunkRow.id,
            DocumentChunkRow.ordinal,
            DocumentChunkRow.section_path,
            DocumentChunkRow.page,
            DocumentChunkRow.char_start,
            DocumentChunkRow.char_end,
            DocumentChunkRow.lead_chars,
            DocumentChunkRow.header,
            DocumentChunkRow.token_count,
            DocumentChunkRow.embedding_model.is_not(None).label("embedded"),
        )
        .where(DocumentChunkRow.version_id == version_id)
        .order_by(DocumentChunkRow.ordinal)
    )
    return [ChunkView.model_validate(row, from_attributes=True) for row in rows]


async def version_file(
    session: AsyncSession, version_id: uuid.UUID, *, storage: Storage
) -> Response:
    """Return a version's original file as an attachment, with the safe download headers."""
    row = await get_version(session, version_id)
    data = await storage.read(session, row.file_id)
    return file_response(
        data, kind=row.content_type, filename=row.filename, default_stem=DEFAULT_STEM
    )


async def locked_document(
    session: AsyncSession, document_id: uuid.UUID, *, archived_ok: bool = False
) -> DocumentRow:
    """Return a document the caller may see, locked until the transaction ends.

    Raises:
        NotFound: If it does not exist or the caller cannot see it.
        RecordFinal: If it is archived, unless `archived_ok`.
    """
    document = await session.scalar(_document(document_id).with_for_update())
    if document is None:
        raise NotFound(NO_DOCUMENT)
    if document.archived_at is not None and not archived_ok:
        raise RecordFinal(ARCHIVED)
    return document


async def _draft_of(session: AsyncSession, document_id: uuid.UUID) -> DocumentVersionRow | None:
    draft: DocumentVersionRow | None = await session.scalar(
        select(DocumentVersionRow).where(
            DocumentVersionRow.document_id == document_id,
            DocumentVersionRow.status == VersionStatus.DRAFT,
        )
    )
    return draft


def _document(document_id: uuid.UUID) -> Select[DocumentRow]:
    return select(DocumentRow).where(DocumentRow.id == document_id)


def _not_indexed(status: IngestStatus) -> str:
    if status is IngestStatus.FAILED:
        return "This version could not be read, so it cannot be published. Upload a readable file."
    return "This version is still being read. Publish it once its passages are indexed."


def _invalid_date(detail: str, pointer: str | None) -> NoReturn:
    if pointer is None:
        raise EffectiveDateInvalid(detail)
    raise EffectiveDateInvalid.for_field(pointer, detail)


def _audited(row: DocumentVersionRow) -> dict[str, Any]:
    """Return what the audit log keeps of a version."""
    return {
        "document_id": row.document_id,
        "number": row.number,
        "title": row.title,
        "status": row.status,
        "effective_from": row.effective_from,
        "filename": row.filename,
        "content_type": row.content_type,
        "size_bytes": row.size_bytes,
    }
