"""Routes of an application's resume (`/recruiting/applications/{application_id}/resume`).

Whoever sees an application reads its resume and downloads the file: row-level security decides,
so a panelist reaches the resumes of the applications they interview for. Uploading or replacing
one needs `recruiting.manage` (HR and admins); a replacement needs `If-Match` with the resume's
version. The text is read in the background after each upload.
"""

import uuid
from http import HTTPStatus
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, File, Header, Response, UploadFile

from verve.core.context import CurrentPrincipal
from verve.core.db import SessionDep
from verve.core.etag import parse_if_match, set_etag
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.core.storage import FileKind
from verve.modules.files.storage import StorageDep
from verve.modules.recruiting import resumes
from verve.modules.recruiting.resumes import Resume

router = APIRouter(prefix="/recruiting/applications", tags=["recruiting"])

Manager = Annotated[Principal, require(Permission.RECRUITING_MANAGE)]
ResumeFile = Annotated[
    UploadFile,
    File(description="A PDF or DOCX of at most 5 MiB; its type is told from its content."),
]
# A download is described as the bytes of either kind a resume may be.
DOWNLOAD_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    HTTPStatus.OK: {
        "description": "The resume file, as an attachment.",
        "content": {
            kind.value: {"schema": {"type": "string", "format": "binary"}}
            for kind in (FileKind.PDF, FileKind.DOCX)
        },
    }
}


async def get_replace_if_match(
    if_match: Annotated[
        str | None,
        Header(
            alias="If-Match",
            description='The ETag of the resume being replaced, such as "2". Required once the '
            "application has a resume.",
        ),
    ] = None,
) -> frozenset[int] | None:
    """FastAPI dependency: the versions `If-Match` names, or `None` when it names none."""
    # The first upload has nothing to match, so the header is optional here; the service asks
    # for it once a resume exists. `*` would match any version, so it counts as no header.
    if if_match is None or not if_match.strip() or if_match.strip() == "*":
        return None
    return parse_if_match(if_match)


ReplaceIfMatch = Annotated[frozenset[int] | None, Depends(get_replace_if_match)]


@router.get("/{application_id}/resume", name="get_resume")
async def get_resume(
    application_id: uuid.UUID,
    _principal: CurrentPrincipal,
    session: SessionDep,
    response: Response,
) -> Resume:
    """Return an application's resume and the text read out of it; 404 when it has none."""
    resume = await resumes.get_resume(session, application_id)
    set_etag(response, resume.version)
    return resume


@router.put("/{application_id}/resume", name="upload_resume", status_code=HTTPStatus.ACCEPTED)
async def upload_resume(
    application_id: uuid.UUID,
    resume: ResumeFile,
    principal: Manager,
    session: SessionDep,
    if_match: ReplaceIfMatch,
    storage: StorageDep,
    response: Response,
) -> Resume:
    """Upload an application's resume, or replace it; its text is then read in the background.

    The first upload needs no `If-Match`; a replacement needs the resume's ETag (428 without it,
    412 when stale). The file's type is told from its content: a PDF or DOCX of at most 5 MiB
    (413 `file-too-large`, 415 `unsupported-file-type`, 422 `empty-file`).
    """
    stored = await resumes.put_resume(
        session, principal, application_id, resume, if_match=if_match, storage=storage
    )
    set_etag(response, stored.version)
    return stored


@router.get(
    "/{application_id}/resume/file",
    name="download_resume",
    response_class=Response,
    responses=DOWNLOAD_RESPONSES,
)
async def download_resume(
    application_id: uuid.UUID,
    _principal: CurrentPrincipal,
    session: SessionDep,
    storage: StorageDep,
) -> Response:
    """Download an application's resume file: always as an attachment, never shown inline."""
    return await resumes.download_resume(session, application_id, storage=storage)
