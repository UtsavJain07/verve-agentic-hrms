"""Documents and versions as the API shows them: which version is in force, names of people.

A version is in force on a day when it is the published version of its document with the latest
effective date on or before that day; a published version with a later date is scheduled. Both
are worked out from the versions the caller can see, which for a reader are exactly the published
ones. Names of users, owners, departments and offices are read as the system: the caller already
sees the records that name them.
"""

import uuid
from collections.abc import Mapping, Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.rls import system_role
from verve.core.schemas import UserRef
from verve.modules.identity.users import display_names
from verve.modules.knowledge.audience import audiences
from verve.modules.knowledge.models import DocumentRow, DocumentVersionRow, VersionStatus
from verve.modules.knowledge.schemas import (
    Audience,
    Document,
    DocumentCard,
    DocumentOwner,
    DocumentVersion,
    IngestCounts,
    VersionSummary,
)
from verve.modules.org.cards import full_name
from verve.modules.org.models import Employee


def in_force_id(versions: Sequence[DocumentVersionRow], today: date) -> uuid.UUID | None:
    """Return the id of the version in force on `today` among a document's versions."""
    effective = [
        row
        for row in versions
        if row.status is VersionStatus.PUBLISHED and row.effective_from <= today
    ]
    return max(effective, key=lambda row: row.effective_from).id if effective else None


def is_scheduled(row: DocumentVersionRow, today: date) -> bool:
    """Whether a version is published with an effective date after `today`."""
    return row.status is VersionStatus.PUBLISHED and row.effective_from > today


async def versions_of(
    session: AsyncSession, document_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[DocumentVersionRow]]:
    """Return the versions the session sees of each document, newest first."""
    found: dict[uuid.UUID, list[DocumentVersionRow]] = {key: [] for key in document_ids}
    if not document_ids:
        return found
    rows = await session.scalars(
        select(DocumentVersionRow)
        .where(DocumentVersionRow.document_id.in_(document_ids))
        .order_by(DocumentVersionRow.document_id, DocumentVersionRow.number.desc())
    )
    for row in rows:
        found[row.document_id].append(row)
    return found


async def document_cards(
    session: AsyncSession, documents: Sequence[DocumentRow], *, today: date
) -> list[DocumentCard]:
    """Return the library's cards of the documents, in their order."""
    versions = await versions_of(session, [row.id for row in documents])
    shown = await audiences(session, documents)
    owners = await _owners(session, {row.owner_id for row in documents if row.owner_id})
    return [_card(row, versions[row.id], today, shown, owners) for row in documents]


async def document_view(session: AsyncSession, document: DocumentRow, *, today: date) -> Document:
    """Return a document with the versions the session sees."""
    versions = (await versions_of(session, [document.id]))[document.id]
    shown = await audiences(session, [document])
    owners = await _owners(session, {document.owner_id} if document.owner_id else set())
    users = await _users(session, {document.created_by})
    current = in_force_id(versions, today)
    card = _card(document, versions, today, shown, owners)
    return Document(
        **dict(card),
        created_by=users[document.created_by],
        created_at=document.created_at,
        versions=[_summary(row, current, today) for row in versions],
    )


async def version_view(
    session: AsyncSession, row: DocumentVersionRow, *, today: date
) -> DocumentVersion:
    """Return a version in full, with who uploaded and published it."""
    siblings = (await versions_of(session, [row.document_id]))[row.document_id]
    users = await _users(
        session, {row.uploaded_by, *([row.published_by] if row.published_by else [])}
    )
    return DocumentVersion(
        id=row.id,
        document_id=row.document_id,
        number=row.number,
        title=row.title,
        status=row.status,
        effective_from=row.effective_from,
        in_force=in_force_id(siblings, today) == row.id,
        scheduled=is_scheduled(row, today),
        filename=row.filename,
        content_type=row.content_type.value,
        size_bytes=row.size_bytes,
        pages=row.pages,
        ingest_status=row.ingest_status,
        ingest_error=row.ingest_error,
        ingest_counts=IngestCounts.model_validate(row.ingest_counts),
        ingest_started_at=row.ingest_started_at,
        ingest_finished_at=row.ingest_finished_at,
        chunk_count=row.chunk_count,
        embedded_count=row.embedded_count,
        embedding_model=row.embedding_model,
        change_note=row.change_note,
        uploaded_by=users[row.uploaded_by],
        created_at=row.created_at,
        published_by=users.get(row.published_by) if row.published_by else None,
        published_at=row.published_at,
        updated_at=row.updated_at,
        version=row.version,
    )


def _card(
    row: DocumentRow,
    versions: Sequence[DocumentVersionRow],
    today: date,
    shown: Mapping[uuid.UUID, Audience],
    owners: Mapping[uuid.UUID, DocumentOwner],
) -> DocumentCard:
    current = in_force_id(versions, today)
    scheduled = sorted(
        (version for version in versions if is_scheduled(version, today)),
        key=lambda version: version.effective_from,
    )
    draft = next((version for version in versions if version.status is VersionStatus.DRAFT), None)
    in_force = next((version for version in versions if version.id == current), None)
    return DocumentCard(
        id=row.id,
        doc_key=row.doc_key,
        title=row.title,
        category=row.category,
        audience=shown[row.id],
        owner=owners.get(row.owner_id) if row.owner_id else None,
        listed=row.listed,
        archived_at=row.archived_at,
        current=_summary(in_force, current, today) if in_force else None,
        scheduled=_summary(scheduled[0], current, today) if scheduled else None,
        draft=_summary(draft, current, today) if draft else None,
        updated_at=row.updated_at,
        version=row.version,
    )


def _summary(row: DocumentVersionRow, current: uuid.UUID | None, today: date) -> VersionSummary:
    return VersionSummary(
        id=row.id,
        number=row.number,
        title=row.title,
        status=row.status,
        effective_from=row.effective_from,
        in_force=row.id == current,
        scheduled=is_scheduled(row, today),
        ingest_status=row.ingest_status,
        chunk_count=row.chunk_count,
        embedded_count=row.embedded_count,
        created_at=row.created_at,
        published_at=row.published_at,
    )


async def _owners(
    session: AsyncSession, employee_ids: set[uuid.UUID]
) -> dict[uuid.UUID, DocumentOwner]:
    if not employee_ids:
        return {}
    async with system_role(session):
        rows = await session.execute(
            select(Employee.id, Employee.first_name, Employee.last_name).where(
                Employee.id.in_(employee_ids)
            )
        )
    return {
        row.id: DocumentOwner(id=row.id, name=full_name(row.first_name, row.last_name))
        for row in rows
    }


async def _users(session: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, UserRef]:
    async with system_role(session):
        names = await display_names(session, user_ids)
    return {user_id: UserRef(id=user_id, name=name) for user_id, name in names.items()}
