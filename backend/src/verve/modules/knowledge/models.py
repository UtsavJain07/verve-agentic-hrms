"""Tables of the knowledge library (migration 0021), and the values their columns take."""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Final

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import Computed, ForeignKey, SmallInteger, Text, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum
from verve.core.storage import FileKind

# The embedding model's vectors (bge-small-en-v1.5) have this many dimensions.
EMBEDDING_DIMENSIONS: Final = 384


class DocumentCategory(StrEnum):
    """What a policy is about; the library groups and filters by it."""

    LEAVE = "leave"
    ATTENDANCE = "attendance"
    REMOTE_WORK = "remote_work"
    TRAVEL_EXPENSE = "travel_expense"
    CONDUCT = "conduct"
    BENEFITS = "benefits"
    PAYROLL = "payroll"
    IT_SECURITY = "it_security"
    ON_CALL = "on_call"
    MANAGEMENT = "management"
    COMPENSATION = "compensation"
    OFFICE = "office"
    ONBOARDING = "onboarding"
    GENERAL = "general"


class VersionStatus(StrEnum):
    """Where a version stands: a draft, published, replaced by a newer one, or archived."""

    DRAFT = "draft"
    PUBLISHED = "published"
    SUPERSEDED = "superseded"
    ARCHIVED = "archived"


class IngestStatus(StrEnum):
    """How far ingestion has read a version: the stages in order, then indexed or failed."""

    QUEUED = "queued"
    PARSING = "parsing"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXED = "indexed"
    FAILED = "failed"


class DocumentRow(Entity, Base):
    """A policy in the library, whatever its versions.

    Attributes:
        doc_key: Its stable key, lower-case words joined by hyphens, such as `leave-policy`.
        title: The title of the version in effect, or of the first draft until one is published.
        category: What it is about.
        acl_roles: The roles it is for; empty for every role.
        acl_departments: The departments it is for; empty for every department.
        acl_locations: The offices it is for; empty for every office.
        listed: Whether one of its versions is published, so readers in its audience see it.
        owner_id: The employee shown as the policy's owner.
        archived_at: When it was archived; an archived document is never listed again.
        created_by: The user who uploaded its first version.
    """

    __tablename__ = "documents"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    doc_key: Mapped[str] = mapped_column(unique=True)
    title: Mapped[str]
    category: Mapped[DocumentCategory] = mapped_column(TextEnum(DocumentCategory))
    acl_roles: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    acl_departments: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    acl_locations: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    listed: Mapped[bool] = mapped_column(default=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.employees.id"))
    archived_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))


class DocumentVersionRow(Entity, Base):
    """One upload of a policy's file, and what ingestion read from it.

    Attributes:
        document_id: The document it is a version of.
        number: 1 for the first upload, then one more than the highest.
        title: The policy's title as of this version.
        status: Draft, published, superseded or archived.
        effective_from: The day it takes effect once published.
        file_id: The stored file, which another record with the same bytes may share.
        filename: The name it was uploaded with, cleaned.
        content_type: PDF, DOCX, Markdown or plain text, told from the content.
        size_bytes: The file's size.
        pages: How many pages a PDF has; `None` for other kinds and until it is read.
        text: The canonical text, once parsing succeeded; passages point into it.
        blocks: The text's blocks (`kind`, `level`, `start`, `end`, `page`), with the text.
        ingest_status: How far ingestion has gone.
        ingest_error: Why ingestion failed, in words a manager can act on.
        ingest_counts: Blocks, passages, embedded passages, tokens and each stage's time.
        ingest_started_at: When the job picked it up.
        ingest_finished_at: When it was indexed, or failed.
        chunk_count: How many passages it has.
        embedded_count: How many of them have a vector.
        embedding_model: The model of the vectors, once every passage has one.
        change_note: What changed since the previous version.
        uploaded_by: The user who uploaded it.
        published_at: When it was published.
        published_by: The user who published it.
    """

    __tablename__ = "document_versions"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.documents.id"))
    number: Mapped[int] = mapped_column(SmallInteger)
    title: Mapped[str]
    status: Mapped[VersionStatus] = mapped_column(TextEnum(VersionStatus))
    effective_from: Mapped[date]
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.files.id"))
    filename: Mapped[str]
    content_type: Mapped[FileKind] = mapped_column(TextEnum(FileKind))
    size_bytes: Mapped[int]
    pages: Mapped[int | None] = mapped_column(SmallInteger)
    # Up to 300,000 characters and their blocks: loaded only by the reads that need them.
    text: Mapped[str | None] = mapped_column(deferred=True)
    # `None` is SQL NULL, not a JSON null: the CHECK allows only an array or NULL.
    blocks: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True
    )
    ingest_status: Mapped[IngestStatus] = mapped_column(TextEnum(IngestStatus))
    ingest_error: Mapped[str | None]
    ingest_counts: Mapped[dict[str, int]] = mapped_column(JSONB, default=dict)
    ingest_started_at: Mapped[datetime | None]
    ingest_finished_at: Mapped[datetime | None]
    chunk_count: Mapped[int] = mapped_column(SmallInteger, default=0)
    embedded_count: Mapped[int] = mapped_column(SmallInteger, default=0)
    embedding_model: Mapped[str | None]
    change_note: Mapped[str | None]
    uploaded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    published_at: Mapped[datetime | None]
    published_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))


class DocumentChunkRow(Base):
    """A passage: a span of a version's text with its contextual header, as search reads it.

    Ingestion writes a version's passages as a set and nobody edits them, so the table has no
    `Entity` bookkeeping: only the vector, its model, `published` and the audience copies move.

    Attributes:
        id: UUIDv7 from the `IdFactory`.
        version_id: The version it was cut from.
        document_id: The version's document.
        ordinal: Its place in the version, from 0.
        section_path: The headings above it, outermost first; empty before the first heading.
        page: The page its first block is on, for PDF files.
        char_start: Where its body starts in the canonical text.
        char_end: Where its body ends (exclusive).
        lead_chars: How many characters at the start of `content` repeat a table's header row
            and are not part of the span.
        header: The contextual header: title, version, effective date and section path.
        content: The body: the repeated header row, if any, then the span's text.
        token_count: Tokens of the header, a blank line and the content together (at most 440).
        embedding: Its vector, once embedded.
        embedding_model: The model of the vector.
        tsv: The weighted keyword vector of header and content, computed by the database.
        acl_roles: A copy of its document's roles.
        acl_departments: A copy of its document's departments.
        acl_locations: A copy of its document's offices.
        published: A copy of "its version is published".
        created_at: When ingestion wrote it, from the `Clock`.
    """

    __tablename__ = "document_chunks"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.document_versions.id", ondelete="CASCADE")
    )
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.documents.id"))
    ordinal: Mapped[int] = mapped_column(SmallInteger)
    section_path: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    page: Mapped[int | None] = mapped_column(SmallInteger)
    char_start: Mapped[int]
    char_end: Mapped[int]
    lead_chars: Mapped[int] = mapped_column(SmallInteger, default=0)
    header: Mapped[str]
    content: Mapped[str]
    token_count: Mapped[int] = mapped_column(SmallInteger)
    # Loaded only by the reads that need them: a vector is 384 numbers.
    embedding: Mapped[Any | None] = mapped_column(VECTOR(EMBEDDING_DIMENSIONS), deferred=True)
    embedding_model: Mapped[str | None]
    # The database computes it (migration 0021); `Computed` only keeps it out of INSERT and
    # UPDATE statements, and `deferred` out of ordinary loads.
    tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed("tsv"), deferred=True)
    acl_roles: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    acl_departments: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    acl_locations: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    published: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime]
