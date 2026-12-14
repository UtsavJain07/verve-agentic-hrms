"""Request and response bodies of the knowledge library: documents, versions and passages.

A document's audience is three lists: roles, departments and offices. Each empty list means
"everyone" for that dimension, and a reader must match every list that is not empty. Partial
updates (`DocumentUpdate`) change only the fields the request sends and refuse `null`, except
the owner, whom `null` removes. New documents and versions come as multipart forms with their
file, so their fields are the routes' form fields rather than a body model here.
"""

import uuid
from datetime import date
from typing import Annotated, Final, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from verve.core.schemas import Instant, UserRef
from verve.core.security import Role
from verve.modules.knowledge.limits import (
    CHANGE_NOTE_MAX_LENGTH,
    DOC_KEY_MAX_LENGTH,
    DOC_KEY_MIN_LENGTH,
    MAX_AUDIENCE_PLACES,
    TITLE_MAX_LENGTH,
    TITLE_MIN_LENGTH,
)
from verve.modules.knowledge.models import DocumentCategory, IngestStatus, VersionStatus
from verve.modules.knowledge.parse import BlockKind

# Lower-case words of letters and digits joined by single hyphens, such as `leave-policy`.
DOC_KEY_PATTERN: Final = r"^[a-z0-9]+(-[a-z0-9]+)*$"

Title = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=TITLE_MIN_LENGTH, max_length=TITLE_MAX_LENGTH
    ),
]
DocKey = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=DOC_KEY_MIN_LENGTH,
        max_length=DOC_KEY_MAX_LENGTH,
        pattern=DOC_KEY_PATTERN,
    ),
]
ChangeNote = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=CHANGE_NOTE_MAX_LENGTH)
]
AudienceRoles = Annotated[
    list[Role], Field(max_length=len(Role), description="The roles it is for; empty for all.")
]
AudienceDepartmentIds = Annotated[
    list[uuid.UUID],
    Field(
        max_length=MAX_AUDIENCE_PLACES,
        description="The departments it is for; empty for every department.",
    ),
]
AudienceLocationIds = Annotated[
    list[uuid.UUID],
    Field(
        max_length=MAX_AUDIENCE_PLACES,
        description="The offices it is for; empty for every office.",
    ),
]


class AudienceRef(BaseModel):
    """A department or office an audience names.

    Attributes:
        id: Its id.
        name: Its name.
    """

    id: uuid.UUID
    name: str


class Audience(BaseModel):
    """Who a document is for: a reader must match every list that is not empty.

    Attributes:
        roles: The roles it is for; empty for every role.
        departments: The departments it is for; empty for every department.
        locations: The offices it is for; empty for every office.
    """

    roles: list[Role]
    departments: list[AudienceRef]
    locations: list[AudienceRef]


class DocumentOwner(BaseModel):
    """The employee shown as a policy's owner, whom readers ask about it.

    Attributes:
        id: The employee's id.
        name: Their name.
    """

    id: uuid.UUID
    name: str


class IngestCounts(BaseModel):
    """What ingestion counted and how long each stage took; `null` until the stage ran.

    Attributes:
        blocks: Blocks of the canonical text (headings, paragraphs, list items, tables).
        chunks: Passages cut from it.
        embedded: Passages with a vector.
        tokens: Tokens of every passage, headers included.
        ms_parse: Milliseconds spent reading the file.
        ms_chunk: Milliseconds spent cutting and writing the passages.
        ms_embed: Milliseconds spent embedding them.
    """

    blocks: int | None = None
    chunks: int | None = None
    embedded: int | None = None
    tokens: int | None = None
    ms_parse: int | None = None
    ms_chunk: int | None = None
    ms_embed: int | None = None


class VersionSummary(BaseModel):
    """A version as a document's chip shows it.

    Attributes:
        id: The version's id.
        number: 1 for the first upload, then one more each time.
        title: The policy's title as of this version.
        status: `draft`, `published`, `superseded` or `archived`.
        effective_from: The day it takes effect once published.
        in_force: Whether it is the version in effect today: the published one with the latest
            effective date on or before today.
        scheduled: Whether it is published with an effective date after today; it is readable,
            and searched from that date.
        ingest_status: How far ingestion has gone: `queued`, `parsing`, `chunking`,
            `embedding`, then `indexed` or `failed`.
        chunk_count: How many passages it has.
        embedded_count: How many of them have a vector; keyword search finds the others.
        created_at: When it was uploaded.
        published_at: When it was published.
    """

    id: uuid.UUID
    number: int
    title: str
    status: VersionStatus
    effective_from: date
    in_force: bool
    scheduled: bool
    ingest_status: IngestStatus
    chunk_count: int
    embedded_count: int
    created_at: Instant
    published_at: Instant | None


class DocumentCard(BaseModel):
    """A policy as the library lists it.

    Attributes:
        id: The document's id.
        doc_key: Its stable key, such as `leave-policy`.
        title: The title of the version in effect (of the first draft until one is published).
        category: What it is about.
        audience: Who it is for.
        owner: The employee shown as its owner.
        listed: Whether a version is published, so readers in its audience see it.
        archived_at: When it was archived.
        current: The version in effect today, if any.
        scheduled: The published version that takes effect next, after today, if any.
        draft: The version waiting to be published; only for those who manage the library.
        updated_at: When the document itself last changed.
        version: Its ETag's value; send it in `If-Match` to change or archive it.
    """

    id: uuid.UUID
    doc_key: str
    title: str
    category: DocumentCategory
    audience: Audience
    owner: DocumentOwner | None
    listed: bool
    archived_at: Instant | None
    current: VersionSummary | None
    scheduled: VersionSummary | None
    draft: VersionSummary | None
    updated_at: Instant
    version: int


class Document(DocumentCard):
    """A policy with its versions.

    Attributes:
        created_by: Who uploaded its first version.
        created_at: When.
        versions: Its versions, newest first: all of them for those who manage the library,
            the published ones for everyone else.
    """

    created_by: UserRef
    created_at: Instant
    versions: list[VersionSummary]


class DocumentUpdate(BaseModel):
    """Changes to a document; only the fields sent change.

    An audience field replaces that list; the passages of every version follow in the same
    transaction, so search never shows a passage to someone the document is no longer for.

    Attributes:
        title: Its title, 3 to 160 characters; a version published later brings its own.
        category: What it is about.
        audience_roles: The roles it is for; empty for every role.
        audience_department_ids: The departments it is for; empty for every department.
        audience_location_ids: The offices it is for; empty for every office.
        owner_id: The employee shown as its owner; `null` removes the owner.
    """

    title: Title | None = None
    category: DocumentCategory | None = None
    audience_roles: AudienceRoles | None = None
    audience_department_ids: AudienceDepartmentIds | None = None
    audience_location_ids: AudienceLocationIds | None = None
    owner_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        for field in sorted(self.model_fields_set - {"owner_id"}):
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null; leave it out to keep the current value")
        return self


class DocumentVersion(BaseModel):
    """A version in full: its file, its status and how its ingestion went.

    Attributes:
        id: The version's id.
        document_id: The document it is a version of.
        number: 1 for the first upload, then one more each time.
        title: The policy's title as of this version.
        status: `draft`, `published`, `superseded` or `archived`.
        effective_from: The day it takes effect once published.
        in_force: Whether it is the version in effect today.
        scheduled: Whether it is published with an effective date after today.
        filename: The file's name; its extension matches its type.
        content_type: The file's type, told from its content: `application/pdf`,
            `application/vnd.openxmlformats-officedocument.wordprocessingml.document` (DOCX),
            `text/markdown` or `text/plain`.
        size_bytes: The file's size.
        pages: How many pages a PDF has; `null` for other kinds and until it is read.
        ingest_status: How far ingestion has gone.
        ingest_error: Why ingestion failed, such as a scan without text.
        ingest_counts: What each stage counted, and how long it took.
        ingest_started_at: When ingestion started.
        ingest_finished_at: When it was indexed, or failed.
        chunk_count: How many passages it has.
        embedded_count: How many of them have a vector.
        embedding_model: The vectors' model, once every passage has one.
        change_note: What changed since the previous version.
        uploaded_by: Who uploaded it.
        created_at: When.
        published_by: Who published it.
        published_at: When.
        updated_at: When it last changed.
        version: Its ETag's value; send it in `If-Match` to publish it.
    """

    id: uuid.UUID
    document_id: uuid.UUID
    number: int
    title: str
    status: VersionStatus
    effective_from: date
    in_force: bool
    scheduled: bool
    filename: str
    content_type: str
    size_bytes: int
    pages: int | None
    ingest_status: IngestStatus
    ingest_error: str | None
    ingest_counts: IngestCounts
    ingest_started_at: Instant | None
    ingest_finished_at: Instant | None
    chunk_count: int
    embedded_count: int
    embedding_model: str | None
    change_note: str | None
    uploaded_by: UserRef
    created_at: Instant
    published_by: UserRef | None
    published_at: Instant | None
    updated_at: Instant
    version: int


class ContentBlock(BaseModel):
    """A block of a version's canonical text: `text[start:end]`.

    Attributes:
        kind: `heading`, `paragraph`, `list_item` or `table` (its rows, one per line, the
            cells joined by ` | `).
        level: A heading's level, from 1 (the outermost); 0 for other blocks.
        start: The offset of its first character.
        end: The offset after its last character.
        page: The page it starts on, for PDF files.
    """

    kind: BlockKind
    level: int
    start: int
    end: int
    page: int | None


class VersionContent(BaseModel):
    """A version's canonical text and its blocks, as the viewer shows them.

    Passages and citations point into this text by character offsets.

    Attributes:
        text: The canonical text: the blocks joined by blank lines.
        blocks: Its blocks, in order.
    """

    text: str
    blocks: list[ContentBlock]


class ChunkView(BaseModel):
    """A passage as the viewer's overlay shows it; never its vector.

    Its body is `text[char_start:char_end]` of the version's canonical text, after
    `lead_chars` characters that repeat a table's header row.

    Attributes:
        id: The passage's id.
        ordinal: Its place in the version, from 0.
        section_path: The headings above it, outermost first.
        page: The page it starts on, for PDF files.
        char_start: Where its body starts in the canonical text.
        char_end: Where its body ends (exclusive).
        lead_chars: How many characters of a repeated table header start its content.
        header: Its contextual header: title, version, effective date and sections.
        token_count: Tokens of header and body together, at most 440.
        embedded: Whether it has a vector; keyword search finds it either way.
    """

    id: uuid.UUID
    ordinal: int
    section_path: list[str]
    page: int | None
    char_start: int
    char_end: int
    lead_chars: int
    header: str
    token_count: int
    embedded: bool
