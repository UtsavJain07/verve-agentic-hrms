"""Resumes: an application's document, and the text the extraction job reads out of it.

An application has at most one resume. Uploading another replaces it: the row stays, its version
counts the uploads, and its text is read again. The bytes live in the file store, shared by
resumes of the same bytes; the resume keeps the name this application shows. Who may see a
resume is who may see its application, which row-level security decides; the file is read as
the system only after that.

The text is read by the consumer of `resume.uploaded` (`extract`), outside any transaction: one
short transaction reads the resume and its bytes, a separate process reads the text within its
limits, and a second transaction stores the outcome if the resume still waits for it. A newer
upload has its own event, so an older job then leaves it alone. Storing the outcome does not
change the resume's version, which counts uploads, so a client's `If-Match` stays valid.
"""

import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

import structlog
from fastapi import Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import ForeignKey, SmallInteger, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.context import system_context
from verve.core.db import session_clock, transaction
from verve.core.errors import NotFound, PreconditionFailed, PreconditionRequired
from verve.core.etag import STALE_VERSION, check_version
from verve.core.models import Base, Entity, TextEnum
from verve.core.rls import system_role
from verve.core.schemas import Instant, UserRef
from verve.core.security import Principal
from verve.core.storage import CheckedUpload, FileKind, Storage
from verve.jobs.deps import JobDeps
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, load_event, record_event
from verve.modules.files.download import file_response
from verve.modules.files.extract import Extraction, extract_text
from verve.modules.files.limits import RESUME_MAX_BYTES
from verve.modules.files.storage import PostgresStorage
from verve.modules.files.uploads import check_upload
from verve.modules.identity.users import display_names
from verve.modules.recruiting.models import ApplicationRow

JOB_REASON: Final = "resume_extract"
RESUME_KINDS: Final = frozenset({FileKind.PDF, FileKind.DOCX})
RESUME_AGGREGATE: Final = "resume"
NO_RESUME: Final = "This application has no resume, or you cannot see it."
NO_APPLICATION: Final = "There is no such application, or you cannot see it."
REPLACE_NEEDS_IF_MATCH: Final = (
    'This application has a resume already. Send If-Match with its ETag, such as If-Match: "1", '
    "to replace it."
)

log = structlog.get_logger(__name__)


class ParseStatus(StrEnum):
    """Where reading a resume's text stands: waiting for the job, read, or why there is no text."""

    PENDING = "pending"
    PARSED = "parsed"
    EMPTY = "empty"
    ENCRYPTED = "encrypted"
    UNREADABLE = "unreadable"
    TIMED_OUT = "timed_out"


class ResumeRow(Entity, Base):
    """An application's resume: its file, and the text read out of it.

    Attributes:
        application_id: The application it belongs to; one resume each.
        file_id: The stored file, which a resume of the same bytes may share.
        filename: The name this application shows, cleaned at upload.
        content_type: PDF or DOCX, told from the content.
        size_bytes: The file's size.
        parse_status: Where reading the text stands.
        parse_error: A short reason when the text could not be read, for the logs and support.
        text: The text read out of the file, once `parsed`.
        text_truncated: Whether the text stops early, after 20 pages or 50,000 characters.
        pages: How many pages a PDF has; `None` for DOCX and until it is read.
        parsed_at: When the job finished with the current upload.
        uploaded_by: The user who uploaded it; `None` when it came from the careers form.
    """

    __tablename__ = "resumes"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.applications.id"), unique=True
    )
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.files.id"))
    filename: Mapped[str]
    content_type: Mapped[FileKind] = mapped_column(TextEnum(FileKind))
    size_bytes: Mapped[int]
    parse_status: Mapped[ParseStatus] = mapped_column(TextEnum(ParseStatus))
    parse_error: Mapped[str | None]
    text: Mapped[str | None]
    text_truncated: Mapped[bool] = mapped_column(default=False)
    pages: Mapped[int | None] = mapped_column(SmallInteger)
    parsed_at: Mapped[datetime | None]
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))


class Resume(BaseModel):
    """An application's resume, and the text read out of it.

    Attributes:
        id: The resume's id.
        application_id: The application it belongs to.
        filename: The file's name; its extension matches its type.
        content_type: The file's type, told from its content: `application/pdf`, or
            `application/vnd.openxmlformats-officedocument.wordprocessingml.document` for DOCX.
        size_bytes: The file's size.
        parse_status: `pending` until its text is read, then `parsed`; or why there is no text:
            `empty` (no text in the file, such as a scan), `encrypted`, `unreadable` or
            `timed_out`.
        text: The text read out of the file, once `parsed`.
        text_truncated: Whether the text stops early: only the first 20 pages and the first
            50,000 characters are read.
        pages: How many pages the PDF has; `null` for DOCX and until it is read.
        parsed_at: When reading the current file finished.
        uploaded_by: Who uploaded it; `null` when the candidate did, on the careers page.
        version: Counts the uploads; send it in `If-Match` to replace the file.
    """

    id: uuid.UUID
    application_id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    parse_status: ParseStatus
    text: str | None
    text_truncated: bool
    pages: int | None
    parsed_at: Instant | None
    uploaded_by: UserRef | None
    version: int


async def get_resume(session: AsyncSession, application_id: uuid.UUID) -> Resume:
    """Return the application's resume; 404 when it has none or the caller cannot see it."""
    row = await _resume_of(session, application_id)
    if row is None:
        raise NotFound(NO_RESUME)
    return await _resume(session, row)


async def put_resume(  # noqa: PLR0913 - the route's caller, application, file and headers
    session: AsyncSession,
    principal: Principal,
    application_id: uuid.UUID,
    file: UploadFile,
    *,
    if_match: frozenset[int] | None,
    storage: Storage,
) -> Resume:
    """Check an uploaded file and make it the application's resume, replacing any earlier one.

    The checks run cheapest first: the application (404), then `If-Match` once a resume exists
    (428 without it, 412 when stale or when there is no resume to match), then the file (413,
    415, 422).

    Args:
        session: The caller's session; row-level security decides which applications they see.
        principal: The caller, recorded as the uploader.
        application_id: The application.
        file: The uploaded file.
        if_match: The versions `If-Match` names, or `None` without the header.
        storage: The file store.

    Returns:
        The resume, `pending` until its text is read.
    """
    visible = select(ApplicationRow.id).where(ApplicationRow.id == application_id)
    if await session.scalar(visible) is None:
        raise NotFound(NO_APPLICATION)
    current = await _resume_of(session, application_id)
    if if_match is not None:
        if current is None:
            raise PreconditionFailed(STALE_VERSION)
        check_version(if_match, current.version)
    elif current is not None:
        raise PreconditionRequired(REPLACE_NEEDS_IF_MATCH)
    upload = await check_upload(file, allowed=RESUME_KINDS, max_bytes=RESUME_MAX_BYTES)
    row = await _attach(
        session, application_id, upload, uploaded_by=principal.user_id, storage=storage
    )
    return await _resume(session, row)


async def download_resume(
    session: AsyncSession, application_id: uuid.UUID, *, storage: Storage
) -> Response:
    """Return the application's resume file as an attachment, with the safe download headers."""
    row = await _resume_of(session, application_id)
    if row is None:
        raise NotFound(NO_RESUME)
    data = await storage.read(session, row.file_id)
    return file_response(data, kind=row.content_type, filename=row.filename)


async def attach_resume(
    session: AsyncSession,
    application_id: uuid.UUID,
    upload: CheckedUpload,
    *,
    uploaded_by: uuid.UUID | None,
) -> ResumeRow:
    """Store an application's resume, replacing any earlier one, and queue its text extraction.

    The caller has checked that the application exists and that the caller may change it, and
    checks the upload with `check_upload` (PDF or DOCX, at most 5 MiB).

    Args:
        session: The caller's session; the resume is part of its transaction.
        application_id: The application.
        upload: The checked file.
        uploaded_by: The user who uploaded it; `None` for the careers form.

    Returns:
        The resume, `pending`, with its new version.
    """
    return await _attach(
        session, application_id, upload, uploaded_by=uploaded_by, storage=PostgresStorage()
    )


async def extract(deps: JobDeps, event_id: uuid.UUID) -> None:
    """Consumer of `resume.uploaded`: read the resume's text in a separate, limited process.

    A file that cannot be read is an outcome, stored like any other. Only a database outage or
    a failure to start the reading process raises, for the queue to try again.

    Args:
        deps: The worker's sessions, broker, clock and rules.
        event_id: The `resume.uploaded` event.
    """
    job = await _waiting_resume(deps, event_id)
    if job is None:
        return
    started = time.perf_counter()
    extraction = await extract_text(job.data, job.kind)
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    stored = await _store_outcome(deps, job, extraction)
    # Never the text: only what it came to.
    log.info(
        "resume_extracted" if stored else "resume_extract_superseded",
        resume_id=str(job.resume_id),
        status=extraction.status.value,
        pages=extraction.pages,
        characters=len(extraction.text or ""),
        truncated=extraction.truncated,
        ms=elapsed_ms,
    )


@dataclass(frozen=True, slots=True)
class _Waiting:
    """A resume whose text the job reads.

    Attributes:
        resume_id: The resume.
        version: The upload the event is about.
        kind: PDF or DOCX.
        data: The file's bytes.
    """

    resume_id: uuid.UUID
    version: int
    kind: FileKind
    data: bytes


async def _waiting_resume(deps: JobDeps, event_id: uuid.UUID) -> _Waiting | None:
    """Read the event's resume and its bytes, if that upload still waits for its text."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        event = await load_event(session, event_id)
        if event is None:
            log.info("event_gone", consumer="resume_extract", event_id=str(event_id))
            return None
        version = event.payload.get("version")
        row = await session.get(ResumeRow, event.aggregate_id)
        if row is None or row.version != version or row.parse_status is not ParseStatus.PENDING:
            log.info(
                "resume_extract_superseded",
                event_id=str(event_id),
                resume_id=str(event.aggregate_id),
            )
            return None
        data = await PostgresStorage().read(session, row.file_id)
        return _Waiting(resume_id=row.id, version=row.version, kind=row.content_type, data=data)


async def _store_outcome(deps: JobDeps, job: _Waiting, extraction: Extraction) -> bool:
    """Store the outcome if the resume still waits for this upload's text; return whether."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        current = (
            await session.execute(
                select(ResumeRow.version, ResumeRow.parse_status)
                .where(ResumeRow.id == job.resume_id)
                .with_for_update()
            )
        ).one_or_none()
        if (
            current is None
            or current.version != job.version
            or current.parse_status is not ParseStatus.PENDING
        ):
            return False
        now = session_clock(session).now()
        # A plain UPDATE: the version counts uploads, and reading the text is not one.
        await session.execute(
            update(ResumeRow)
            .where(ResumeRow.id == job.resume_id)
            .values(
                parse_status=ParseStatus(extraction.status.value),
                parse_error=extraction.error,
                text=extraction.text,
                text_truncated=extraction.truncated,
                pages=extraction.pages,
                parsed_at=now,
                updated_at=now,
            ),
            execution_options={"synchronize_session": False},
        )
        return True


async def _attach(
    session: AsyncSession,
    application_id: uuid.UUID,
    upload: CheckedUpload,
    *,
    uploaded_by: uuid.UUID | None,
    storage: Storage,
) -> ResumeRow:
    """Store the file and insert or replace the resume; record the event and the audit row."""
    stored = await storage.save(session, upload, uploaded_by=uploaded_by)
    current = await _resume_of(session, application_id)
    before = None if current is None else _audited(current)
    row = current or ResumeRow(application_id=application_id)
    row.file_id = stored.id
    row.filename = upload.filename
    row.content_type = stored.kind
    row.size_bytes = stored.size_bytes
    row.parse_status = ParseStatus.PENDING
    row.parse_error = None
    row.text = None
    row.text_truncated = False
    row.pages = None
    row.parsed_at = None
    row.uploaded_by = uploaded_by
    session.add(row)
    # Inserting gives the id and version 1; replacing raises the version, or fails with 412
    # when another upload replaced it first.
    await session.flush()
    await record_event(
        session,
        Topic.RESUME_UPLOADED,
        Aggregate(RESUME_AGGREGATE, row.id),
        {"resume_id": row.id, "version": row.version},
    )
    if before is None:
        await audit.record(
            session,
            action="resume.uploaded",
            entity_type="resume",
            entity_id=row.id,
            after=_audited(row),
        )
    else:
        await audit.record(
            session,
            action="resume.replaced",
            entity_type="resume",
            entity_id=row.id,
            before=before,
            after=_audited(row),
        )
    return row


async def _resume_of(session: AsyncSession, application_id: uuid.UUID) -> ResumeRow | None:
    """Return the application's resume, if it has one the session may see."""
    resume: ResumeRow | None = await session.scalar(
        select(ResumeRow).where(ResumeRow.application_id == application_id)
    )
    return resume


async def _resume(session: AsyncSession, row: ResumeRow) -> Resume:
    """Return a resume as the API shows it, naming who uploaded it."""
    return Resume(
        id=row.id,
        application_id=row.application_id,
        filename=row.filename,
        content_type=row.content_type.value,
        size_bytes=row.size_bytes,
        parse_status=row.parse_status,
        text=row.text,
        text_truncated=row.text_truncated,
        pages=row.pages,
        parsed_at=row.parsed_at,
        uploaded_by=await _uploader(session, row.uploaded_by),
        version=row.version,
    )


async def _uploader(session: AsyncSession, user_id: uuid.UUID | None) -> UserRef | None:
    """Return who uploaded a resume, with their name; `None` for the careers form.

    Users are private to themselves and to admins, so the name is read as the system: the
    caller already sees the resume that names them, and a name is all that is read.
    """
    if user_id is None:
        return None
    async with system_role(session):
        names = await display_names(session, {user_id})
    name = names.get(user_id)
    return None if name is None else UserRef(id=user_id, name=name)


def _audited(row: ResumeRow) -> dict[str, Any]:
    """Return what the audit log keeps of a resume's file."""
    return {
        "filename": row.filename,
        "content_type": row.content_type,
        "size_bytes": row.size_bytes,
        "version": row.version,
    }
