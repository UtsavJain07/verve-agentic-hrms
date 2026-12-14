"""Documents of the policy library: creating, editing and archiving them, and reading them.

A document is a policy whatever its versions: its key, title, category, owner and audience.
Creating one uploads its first version, a draft read in the background. Its title follows the
version in force (`versions.settle`); until one is published it is the first draft's. An
audience change reaches the passages of every version in the same transaction. Archiving
archives every published and superseded version and hides the document from readers for good;
a waiting draft must be discarded first.

Everyone reads the documents meant for them: row-level security shows a reader the listed
documents of their audience, and the library's managers every document.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, violated_constraint
from verve.core.errors import NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import Page, decode_cursor, key_text, key_uuid, page_of
from verve.core.permissions import Permission, has_permission
from verve.core.rls import system_role
from verve.core.search import LIKE_ESCAPE, contains_pattern
from verve.core.security import Principal, Role
from verve.core.storage import CheckedUpload, Storage
from verve.modules.audit import service as audit
from verve.modules.knowledge.audience import Acl, checked_acl, copy_to_passages
from verve.modules.knowledge.errors import DocumentExists, DraftExists, EffectiveDateInvalid
from verve.modules.knowledge.limits import DOC_KEY_MAX_LENGTH, DOC_KEY_MIN_LENGTH
from verve.modules.knowledge.models import (
    DocumentCategory,
    DocumentRow,
    DocumentVersionRow,
    VersionStatus,
)
from verve.modules.knowledge.schemas import Document, DocumentCard, DocumentUpdate
from verve.modules.knowledge.versions import (
    NO_DOCUMENT,
    add_version,
    locked_document,
    set_published,
)
from verve.modules.knowledge.views import document_cards, document_view
from verve.modules.org.models import Employee

DOCUMENT_AGGREGATE: Final = "document"
LISTING: Final = "knowledge-documents:title"
DOC_KEY_CONSTRAINT: Final = "uq_documents_doc_key"
DEFAULT_DOC_KEY: Final = "policy"
NOT_SLUG: Final = re.compile(r"[^a-z0-9]+")
# A first version may keep an imported policy's own date, within reason.
EARLIEST_EFFECTIVE: Final = date(2000, 1, 1)
LATEST_EFFECTIVE_AHEAD: Final = timedelta(days=730)
AUDITED_FIELDS: Final = (
    "title",
    "category",
    "acl_roles",
    "acl_departments",
    "acl_locations",
    "owner_id",
)
AUDIENCE_FIELDS: Final = {
    "audience_roles": "roles",
    "audience_department_ids": "departments",
    "audience_location_ids": "locations",
}


@dataclass(frozen=True, slots=True)
class NewDocument:
    """The fields of a new document, from the upload form.

    Attributes:
        title: Its title, and its first version's.
        category: What it is about.
        doc_key: Its key; the title slugged when `None`.
        audience_roles: The roles it is for.
        audience_department_ids: The departments it is for.
        audience_location_ids: The offices it is for.
        effective_from: The day its first version takes effect; today when `None`.
        change_note: A note on the first version.
        owner_id: The employee shown as its owner.
    """

    title: str
    category: DocumentCategory
    doc_key: str | None = None
    audience_roles: Sequence[Role] = ()
    audience_department_ids: Sequence[uuid.UUID] = ()
    audience_location_ids: Sequence[uuid.UUID] = ()
    effective_from: date | None = None
    change_note: str | None = None
    owner_id: uuid.UUID | None = None


async def create_document(
    session: AsyncSession,
    principal: Principal,
    new: NewDocument,
    upload: CheckedUpload,
    *,
    storage: Storage,
) -> DocumentRow:
    """Create a document and upload its first version, a draft read in the background.

    Raises:
        AudienceInvalid: If a department or office of the audience does not exist.
        ValidationFailed: If the owner is not an employee.
        EffectiveDateInvalid: If the date is before 2000 or more than two years ahead.
        DocumentExists: If another document has the key.
    """
    acl = await checked_acl(
        session,
        roles=new.audience_roles,
        department_ids=new.audience_department_ids,
        location_ids=new.audience_location_ids,
    )
    await _check_owner(session, new.owner_id)
    today = session_clock(session).today()
    effective_from = new.effective_from or today
    if not EARLIEST_EFFECTIVE <= effective_from <= today + LATEST_EFFECTIVE_AHEAD:
        raise EffectiveDateInvalid.for_field(
            "/body/effective_from",
            "A policy takes effect from 2000 on, and at most two years ahead.",
        )
    doc_key = new.doc_key or slug(new.title)
    if await session.scalar(select(DocumentRow.id).where(DocumentRow.doc_key == doc_key)):
        raise DocumentExists(_taken(doc_key))
    document = DocumentRow(
        doc_key=doc_key,
        title=new.title,
        category=new.category,
        listed=False,
        owner_id=new.owner_id,
        created_by=principal.user_id,
    )
    acl.apply_to(document)
    session.add(document)
    try:
        await session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == DOC_KEY_CONSTRAINT:
            raise DocumentExists(_taken(doc_key)) from exc
        raise
    await audit.record(
        session,
        action="document.created",
        entity_type=DOCUMENT_AGGREGATE,
        entity_id=document.id,
        after={"doc_key": doc_key, **_audited(document)},
    )
    stored = await storage.save(session, upload, uploaded_by=principal.user_id)
    await add_version(
        session,
        principal,
        document,
        stored,
        filename=upload.filename,
        title=new.title,
        effective_from=effective_from,
        change_note=new.change_note,
    )
    return document


async def update_document(
    session: AsyncSession,
    document_id: uuid.UUID,
    changes: DocumentUpdate,
    *,
    if_match: frozenset[int],
) -> DocumentRow:
    """Change a document's title, category, audience or owner.

    Raises:
        NotFound: If the document does not exist or the caller cannot see it.
        PreconditionFailed: If `if_match` does not name its current version.
        RecordFinal: If it is archived.
        AudienceInvalid: If a department or office of the audience does not exist.
        ValidationFailed: If the owner is not an employee.
    """
    document = await locked_document(session, document_id)
    check_version(if_match, document.version)
    values = changes.model_dump(exclude_unset=True)
    before = _audited(document)
    if "owner_id" in values:
        await _check_owner(session, values["owner_id"])
        document.owner_id = values["owner_id"]
    if "title" in values:
        document.title = values["title"]
    if "category" in values:
        document.category = values["category"]
    audience_changed = await _change_audience(session, document, values)
    after = _audited(document)
    changed = {field for field in AUDITED_FIELDS if before[field] != after[field]}
    if not changed:
        return document
    await session.flush()
    if audience_changed:
        await copy_to_passages(session, document)
    await audit.record(
        session,
        action="document.updated",
        entity_type=DOCUMENT_AGGREGATE,
        entity_id=document.id,
        before={field: before[field] for field in sorted(changed)},
        after={field: after[field] for field in sorted(changed)},
    )
    return document


async def archive_document(
    session: AsyncSession, document_id: uuid.UUID, *, if_match: frozenset[int]
) -> DocumentRow:
    """Archive a document: its versions are archived and nobody but managers reads it again.

    Raises:
        NotFound: If the document does not exist or the caller cannot see it.
        PreconditionFailed: If `if_match` does not name its current version.
        RecordFinal: If it is archived already.
        DraftExists: If it has a draft waiting.
    """
    document = await locked_document(session, document_id)
    check_version(if_match, document.version)
    versions = list(
        await session.scalars(
            select(DocumentVersionRow).where(DocumentVersionRow.document_id == document.id)
        )
    )
    if any(row.status is VersionStatus.DRAFT for row in versions):
        raise DraftExists("This document has a draft waiting. Discard the draft first.")
    archived = [
        row for row in versions if row.status in {VersionStatus.PUBLISHED, VersionStatus.SUPERSEDED}
    ]
    for row in archived:
        row.status = VersionStatus.ARCHIVED
    before = {"listed": document.listed, "archived_at": None}
    document.listed = False
    document.archived_at = session_clock(session).now()
    await session.flush()
    await set_published(session, [row.id for row in archived], published=False)
    await audit.record(
        session,
        action="document.archived",
        entity_type=DOCUMENT_AGGREGATE,
        entity_id=document.id,
        before=before,
        after={
            "listed": False,
            "archived_at": document.archived_at,
            "archived_versions": [row.number for row in sorted(archived, key=_number)],
        },
    )
    return document


async def list_documents(  # noqa: PLR0913 - the caller, then one argument per filter
    session: AsyncSession,
    principal: Principal,
    *,
    category: DocumentCategory | None,
    q: str | None,
    include: Sequence[str],
    cursor: str | None,
    limit: int,
) -> Page[DocumentCard]:
    """Return one page of the documents shared with the caller, by title.

    Listed documents always; those who manage the library may add documents that only have a
    draft (`drafts`) and archived ones (`archived`).
    """
    shown: list[ColumnElement[bool]] = [DocumentRow.listed.is_(True)]
    if has_permission(principal, Permission.KNOWLEDGE_MANAGE):
        if "drafts" in include:
            shown.append(and_(DocumentRow.listed.is_(False), DocumentRow.archived_at.is_(None)))
        if "archived" in include:
            shown.append(DocumentRow.archived_at.is_not(None))
    query = select(DocumentRow).where(or_(*shown))
    if category is not None:
        query = query.where(DocumentRow.category == category)
    if q and q.strip():
        query = query.where(
            func.lower(DocumentRow.title).like(contains_pattern(q.strip()), escape=LIKE_ESCAPE)
        )
    if cursor is not None:
        title, last_id = decode_cursor(cursor, LISTING, (key_text, key_uuid))
        query = query.where(
            or_(
                DocumentRow.title > title,
                and_(DocumentRow.title == title, DocumentRow.id > last_id),
            )
        )
    rows = list(
        await session.scalars(query.order_by(DocumentRow.title, DocumentRow.id).limit(limit + 1))
    )
    items, next_cursor = page_of(rows, limit, LISTING, lambda row: (row.title, row.id))
    today = session_clock(session).today()
    return Page(items=await document_cards(session, items, today=today), next_cursor=next_cursor)


async def get_document(session: AsyncSession, document_id: uuid.UUID) -> Document:
    """Return a document with the versions the caller may see.

    Raises:
        NotFound: If it does not exist or the caller cannot see it.
    """
    document = await session.scalar(select(DocumentRow).where(DocumentRow.id == document_id))
    if document is None:
        raise NotFound(NO_DOCUMENT)
    return await document_view(session, document, today=session_clock(session).today())


def slug(title: str) -> str:
    """Return a key made of the title: lower-case words joined by hyphens, 3 to 60 characters.

    A title with too few letters or digits for a key gives `policy`.
    """
    key = NOT_SLUG.sub("-", title.lower()).strip("-")
    key = key[:DOC_KEY_MAX_LENGTH].rstrip("-")
    return key if len(key) >= DOC_KEY_MIN_LENGTH else DEFAULT_DOC_KEY


async def _change_audience(
    session: AsyncSession, document: DocumentRow, values: dict[str, Any]
) -> bool:
    """Apply the audience fields of a change; return whether the audience changed."""
    sent = {AUDIENCE_FIELDS[name]: values[name] for name in AUDIENCE_FIELDS if name in values}
    if not sent:
        return False
    current = Acl.of(document)
    acl = await checked_acl(
        session,
        roles=sent.get("roles", current.roles),
        department_ids=sent.get("departments", current.departments),
        location_ids=sent.get("locations", current.locations),
    )
    if acl == current:
        return False
    acl.apply_to(document)
    return True


async def _check_owner(session: AsyncSession, owner_id: uuid.UUID | None) -> None:
    if owner_id is None:
        return
    async with system_role(session):
        found = await session.scalar(select(Employee.id).where(Employee.id == owner_id))
    if found is None:
        raise ValidationFailed.for_field(
            "/body/owner_id", f"There is no employee with the id {owner_id}."
        )


def _taken(doc_key: str) -> str:
    return f"Another document has the key {doc_key}. Choose another key."


def _audited(document: DocumentRow) -> dict[str, Any]:
    return {
        "title": document.title,
        "category": document.category,
        "acl_roles": list(document.acl_roles),
        "acl_departments": list(document.acl_departments),
        "acl_locations": list(document.acl_locations),
        "owner_id": document.owner_id,
    }


def _number(row: DocumentVersionRow) -> int:
    return row.number
