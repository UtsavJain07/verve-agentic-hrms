"""Routes of the knowledge library (`/knowledge`): documents, their versions and passages.

Everyone signed in reads the documents meant for them: row-level security decides, so a document
or version the caller may not read is 404. Uploading, editing, publishing, discarding and
archiving need `knowledge.manage` (HR and admins). Creates accept an `Idempotency-Key`; edits and
transitions need `If-Match`, except discarding a draft, which nobody else can have changed in a
way that matters.
"""

import uuid
from dataclasses import asdict
from datetime import date
from http import HTTPStatus
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from verve.core.context import CurrentPrincipal
from verve.core.db import SessionDep, session_clock
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal, Role
from verve.core.storage import FileKind
from verve.modules.files.storage import StorageDep
from verve.modules.files.uploads import check_upload
from verve.modules.knowledge import documents, versions
from verve.modules.knowledge.limits import DOCUMENT_MAX_BYTES
from verve.modules.knowledge.models import DocumentCategory
from verve.modules.knowledge.parse import READABLE
from verve.modules.knowledge.schemas import (
    ChangeNote,
    ChunkView,
    DocKey,
    Document,
    DocumentCard,
    DocumentUpdate,
    DocumentVersion,
    Title,
    VersionContent,
)
from verve.modules.knowledge.views import version_view

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

Manager = Annotated[Principal, require(Permission.KNOWLEDGE_MANAGE)]
PolicyFile = Annotated[
    UploadFile,
    File(
        description="A PDF, DOCX, Markdown or plain text file of at most 5 MiB; its type is told "
        "from its content (Markdown by its `.md` name)."
    ),
]
EffectiveFrom = Annotated[
    date | None,
    Form(description="The day the version takes effect once published; today when left out."),
]
Include = Literal["drafts", "archived"]
MAX_QUERY_LENGTH: Final = 100
# A download is described as the bytes of any kind a policy may be.
DOWNLOAD_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    HTTPStatus.OK: {
        "description": "The version's original file, as an attachment.",
        "content": {
            kind.value: {"schema": {"type": "string", "format": "binary"}}
            for kind in (FileKind.PDF, FileKind.DOCX, FileKind.MARKDOWN, FileKind.TEXT)
        },
    }
}
DEFAULT_STEM: Final = "policy"


class _CreatedDocument(BaseModel):
    """What a new document's `Idempotency-Key` stands for: its fields and file."""

    title: str
    category: DocumentCategory
    doc_key: str | None
    audience_roles: list[Role]
    audience_department_ids: list[uuid.UUID]
    audience_location_ids: list[uuid.UUID]
    effective_from: date | None
    change_note: str | None
    owner_id: uuid.UUID | None
    file_sha256: str


class _UploadedVersion(BaseModel):
    """What a new version's `Idempotency-Key` stands for: its fields and file."""

    document_id: uuid.UUID
    effective_from: date | None
    change_note: str | None
    title: str | None
    file_sha256: str


@router.get("/documents", name="list_documents")
async def list_documents(
    principal: CurrentPrincipal,
    session: SessionDep,
    category: Annotated[DocumentCategory | None, Query(description="Only this category.")] = None,
    q: Annotated[
        str | None, Query(max_length=MAX_QUERY_LENGTH, description="Words of the title.")
    ] = None,
    include: Annotated[
        list[Include] | None,
        Query(
            description="Also documents that only have a draft (`drafts`), or archived ones "
            "(`archived`); for those who manage the library, ignored for everyone else."
        ),
    ] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[DocumentCard]:
    """List the policies shared with you, by title."""
    return await documents.list_documents(
        session,
        principal,
        category=category,
        q=q,
        include=include or [],
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/documents",
    name="create_document",
    status_code=HTTPStatus.CREATED,
    response_model=Document,
)
async def create_document(
    file: PolicyFile,
    title: Annotated[Title, Form(description="The policy's title, 3 to 160 characters.")],
    category: Annotated[DocumentCategory, Form()],
    principal: Manager,
    idempotency: IdempotencyDep,
    session: SessionDep,
    storage: StorageDep,
    response: Response,
    doc_key: Annotated[
        DocKey | None,
        Form(description="Its stable key, such as `leave-policy`; the title slugged by default."),
    ] = None,
    audience_roles: Annotated[
        list[Role] | None, Form(description="The roles it is for; none for every role.")
    ] = None,
    audience_department_ids: Annotated[
        list[uuid.UUID] | None,
        Form(description="The departments it is for (at most 20); none for every department."),
    ] = None,
    audience_location_ids: Annotated[
        list[uuid.UUID] | None,
        Form(description="The offices it is for (at most 20); none for every office."),
    ] = None,
    effective_from: EffectiveFrom = None,
    change_note: Annotated[ChangeNote | None, Form()] = None,
    owner_id: Annotated[
        uuid.UUID | None, Form(description="The employee shown as the policy's owner.")
    ] = None,
) -> Document | JSONResponse:
    """Upload a new policy: the document and its first version, a draft read in the background.

    The file's type is told from its content: PDF, DOCX, Markdown or plain text of at most 5 MiB
    (413 `file-too-large`, 415 `unsupported-file-type`, 422 `empty-file`). A key another document
    has is 409 `document-exists`; a department or office that does not exist is 422
    `audience-invalid`.
    """
    upload = await check_upload(
        file, allowed=READABLE, max_bytes=DOCUMENT_MAX_BYTES, default_stem=DEFAULT_STEM
    )
    new = documents.NewDocument(
        title=title,
        category=category,
        doc_key=doc_key,
        audience_roles=audience_roles or [],
        audience_department_ids=audience_department_ids or [],
        audience_location_ids=audience_location_ids or [],
        effective_from=effective_from,
        change_note=change_note,
        owner_id=owner_id,
    )
    replayed = await idempotency.replay(
        session, _CreatedDocument(**asdict(new), file_sha256=upload.sha256.hex())
    )
    if replayed is not None:
        return replayed
    document = await documents.create_document(session, principal, new, upload, storage=storage)
    result = await documents.get_document(session, document.id)
    await idempotency.save(session, HTTPStatus.CREATED, result)
    set_etag(response, result.version)
    return result


@router.get("/documents/{document_id}", name="get_document")
async def get_document(
    document_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, response: Response
) -> Document:
    """Return a policy with its versions (managers see every version), and its `ETag`."""
    del principal  # Row-level security decides what the session sees.
    result = await documents.get_document(session, document_id)
    set_etag(response, result.version)
    return result


@router.patch("/documents/{document_id}", name="update_document")
async def update_document(
    document_id: uuid.UUID,
    body: DocumentUpdate,
    principal: Manager,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Document:
    """Change a policy's title, category, audience or owner.

    An audience change reaches every passage of every version in the same transaction.
    """
    del principal  # The permission is checked; the audit log names the caller.
    await documents.update_document(session, document_id, body, if_match=if_match)
    result = await documents.get_document(session, document_id)
    set_etag(response, result.version)
    return result


@router.post("/documents/{document_id}/archive", name="archive_document")
async def archive_document(
    document_id: uuid.UUID,
    principal: Manager,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Document:
    """Archive a policy: its versions are archived and nobody else reads it any more.

    A waiting draft must be discarded first (409 `draft-exists`).
    """
    del principal  # The permission is checked; the audit log names the caller.
    await documents.archive_document(session, document_id, if_match=if_match)
    result = await documents.get_document(session, document_id)
    set_etag(response, result.version)
    return result


@router.post(
    "/documents/{document_id}/versions",
    name="upload_document_version",
    status_code=HTTPStatus.CREATED,
    response_model=DocumentVersion,
)
async def upload_document_version(
    document_id: uuid.UUID,
    file: PolicyFile,
    principal: Manager,
    idempotency: IdempotencyDep,
    session: SessionDep,
    storage: StorageDep,
    response: Response,
    effective_from: EffectiveFrom = None,
    change_note: Annotated[ChangeNote | None, Form()] = None,
    title: Annotated[
        Title | None, Form(description="The policy's title as of this version, if it changes.")
    ] = None,
) -> DocumentVersion | JSONResponse:
    """Upload a new version of a policy, a draft read in the background.

    One draft at a time (409 `draft-exists`); the same file as the latest version is 409
    `version-unchanged`. The file is checked as on create.
    """
    upload = await check_upload(
        file, allowed=READABLE, max_bytes=DOCUMENT_MAX_BYTES, default_stem=DEFAULT_STEM
    )
    replayed = await idempotency.replay(
        session,
        _UploadedVersion(
            document_id=document_id,
            effective_from=effective_from,
            change_note=change_note,
            title=title,
            file_sha256=upload.sha256.hex(),
        ),
    )
    if replayed is not None:
        return replayed
    row = await versions.upload_version(
        session,
        principal,
        document_id,
        upload,
        storage=storage,
        effective_from=effective_from,
        change_note=change_note,
        title=title,
    )
    result = await version_view(session, row, today=session_clock(session).today())
    await idempotency.save(session, HTTPStatus.CREATED, result)
    set_etag(response, result.version)
    return result


@router.get("/versions/{version_id}", name="get_document_version")
async def get_document_version(
    version_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, response: Response
) -> DocumentVersion:
    """Return a version: its status, how its ingestion went, and its `ETag`."""
    del principal  # Row-level security decides what the session sees.
    row = await versions.get_version(session, version_id)
    result = await version_view(session, row, today=session_clock(session).today())
    set_etag(response, result.version)
    return result


@router.get("/versions/{version_id}/content", name="get_version_content")
async def get_version_content(
    version_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> VersionContent:
    """Return a version's canonical text and blocks, which passages and citations point into."""
    del principal  # Row-level security decides what the session sees.
    return await versions.version_content(session, version_id)


@router.get("/versions/{version_id}/chunks", name="list_version_chunks")
async def list_version_chunks(
    version_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> list[ChunkView]:
    """List a version's passages in order: their spans, headers and token counts."""
    del principal  # Row-level security decides what the session sees.
    return await versions.version_chunks(session, version_id)


@router.get(
    "/versions/{version_id}/file",
    name="download_version_file",
    response_class=Response,
    responses=DOWNLOAD_RESPONSES,
)
async def download_version_file(
    version_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, storage: StorageDep
) -> Response:
    """Download a version's original file: always as an attachment, never shown inline."""
    del principal  # Row-level security decides what the session sees.
    return await versions.version_file(session, version_id, storage=storage)


@router.post("/versions/{version_id}/publish", name="publish_document_version")
async def publish_document_version(
    version_id: uuid.UUID,
    principal: Manager,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> DocumentVersion:
    """Publish an indexed draft: in effect from its date, or scheduled for it.

    Only drafts (409 `version-state`) whose passages are indexed (409 `not-indexed`). A later
    version takes effect today at the earliest, after the version in effect (422
    `effective-date-invalid`); in effect today, it supersedes the previous one at once.
    """
    row = await versions.publish_version(session, principal, version_id, if_match=if_match)
    result = await version_view(session, row, today=session_clock(session).today())
    set_etag(response, result.version)
    return result


@router.delete(
    "/versions/{version_id}",
    name="discard_document_version",
    status_code=HTTPStatus.NO_CONTENT,
)
async def discard_document_version(
    version_id: uuid.UUID, principal: Manager, session: SessionDep
) -> None:
    """Discard a draft (409 `version-state` otherwise), and a policy that only had that draft."""
    del principal  # The permission is checked; the audit log names the caller.
    await versions.discard_version(session, version_id)
