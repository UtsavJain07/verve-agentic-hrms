"""The public careers pages: the open jobs, and applying for one behind limits and the sandbox.

Nothing internal leaves these pages: no hiring manager, grade band, counts or ids other than the
job's. An application passes its checks in a fixed order: the rate limits (every request counts),
the honeypot, the fields and the file, whether the job is open, and whether the same address
already applied for it. A filled honeypot and a repeat answer exactly like a new application and
store nothing, so a bot learns nothing from the answer.

The work runs in the client's `careers` context: the system acts, and the audit log shows the
client's IP address and no user.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final, Literal

import structlog
from fastapi import UploadFile
from pydantic import BaseModel, TypeAdapter
from pydantic import ValidationError as InvalidFields
from sqlalchemy import Select, exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.core.clock import COMPANY_TZ
from verve.core.config import Settings
from verve.core.context import Client
from verve.core.db import transaction, violated_constraint
from verve.core.errors import NotFound, ProblemFieldError, ValidationFailed
from verve.core.ratelimit import UNKNOWN_IP, Limit, RateLimiter
from verve.core.storage import CheckedUpload
from verve.modules.files.limits import RESUME_MAX_BYTES
from verve.modules.files.uploads import check_upload
from verve.modules.org.models import Department, EmploymentType, Location
from verve.modules.recruiting.applications import CandidateIn, add_application
from verve.modules.recruiting.errors import AlreadyApplied
from verve.modules.recruiting.models import (
    ApplicationRow,
    ApplicationSource,
    CandidateRow,
    RequisitionRow,
    RequisitionStatus,
)
from verve.modules.recruiting.resumes import RESUME_KINDS, attach_resume
from verve.modules.recruiting.schemas import CoverNote

CAREERS_REASON: Final = "careers"
# The limits every application counts against, honeypot included.
IP_LIMIT: Final = 10
FORM_LIMIT: Final = 30
EMAIL_LIMIT: Final = 3
SHORT_WINDOW: Final = timedelta(minutes=10)
EMAIL_WINDOW: Final = timedelta(days=1)
# The reserved example domains: the careers sandbox accepts addresses there only.
RESERVED_DOMAINS: Final = ("example.com", "example.net", "example.org")
RESERVED_NAMES: Final = (".example", ".test")
SUMMARY_MAX: Final = 200
ELLIPSIS: Final = chr(0x2026)
# Constraints that a race between two applications from one address may break.
RACED_CONSTRAINTS: Final = frozenset(
    {"uq_candidates_email", "uq_applications_candidate_id_requisition_id"}
)

NO_SUCH_JOB: Final = "This job is not open, or there is no such job."
SANDBOX_DETAIL: Final = (
    "The careers form is a sandbox: use a made-up address at example.com, example.net or "
    "example.org."
)
FIELD_DETAILS: Final = {
    "job_id": "Choose a job from the careers page.",
    "first_name": "Enter a first name of 1 to 100 characters.",
    "last_name": "Enter a last name of 1 to 100 characters.",
    "email": "Enter an email address, such as asha.rao@example.com.",
    "location": "Enter a location of at most 80 characters.",
    "cover_note": "Keep the note to 2,000 characters.",
    "consent": "Agree that your application is kept and read.",
    "resume": "Attach a resume: a PDF or DOCX of at most 5 MiB.",
}
INVALID_FIELDS: Final = "Some fields need another look."

# A description's paragraphs, and what turns a Markdown paragraph into plain text.
PARAGRAPH_BREAK: Final = re.compile(r"\n[ \t]*\n")
# A quote's, a list item's or a numbered item's mark at the start of a line.
BLOCK_MARKER: Final = re.compile(
    r"^[ \t]{0,3}(?:>[ \t]?|[-*+][ \t]+|\d{1,9}[.)][ \t]+)", re.MULTILINE
)
LINK: Final = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
HTML_TAG: Final = re.compile(r"<[^>]*>")
EMPHASIS: Final = re.compile(r"\*+|`+|~~|(?<!\w)_+|_+(?!\w)")
HEADING: Final = re.compile(r"^[ \t]{0,3}#{1,6}(?:[ \t]|$)")

CONSENT: Final = TypeAdapter(bool)
COVER_NOTE: Final = TypeAdapter(CoverNote)

log = structlog.get_logger(__name__)


class SandboxEmail(ValidationFailed):
    """The careers sandbox accepts only addresses at the reserved example domains (422)."""

    slug = "sandbox-email"
    title = "Sandbox email"


class CareerJob(BaseModel):
    """An open job, as the careers page lists it.

    Attributes:
        id: The job's id.
        title: Its title.
        department: The department's name.
        location: The office's name.
        employment_type: Full time, part time, contract or internship.
        posted_on: The day it opened, in company time.
        summary: The first paragraph of its description as plain text, at most 200 characters.
    """

    id: uuid.UUID
    title: str
    department: str
    location: str
    employment_type: EmploymentType
    posted_on: date
    summary: str


class CareerJobDetail(CareerJob):
    """An open job, as its own page shows it.

    Attributes:
        description_md: Its whole description, in Markdown.
        company: The company's name.
        sandbox: Whether applications are kept in a sandbox, as on the list of jobs.
    """

    description_md: str
    company: str
    sandbox: bool


class CareersPage(BaseModel):
    """The careers page: who is hiring, whether it is a sandbox, and the open jobs.

    Attributes:
        company: The company's name.
        sandbox: Whether applications are kept in a sandbox: the pages say so, and only addresses
            at the reserved example domains are accepted.
        jobs: The open jobs, newest first.
    """

    company: str
    sandbox: bool
    jobs: list[CareerJob]


class ApplicationReceived(BaseModel):
    """The answer to an application from the careers page.

    Attributes:
        received: Always `true`: the answer never says whether the application was stored.
    """

    received: Literal[True] = True


@dataclass(frozen=True, slots=True)
class CareerApplication:
    """What the careers form sent, exactly as sent.

    The fields are checked only after the rate limits and the honeypot, so they stay plain text
    until then.

    Attributes:
        job_id: The id of the job applied for.
        first_name: The candidate's first name.
        last_name: Their last name.
        email: Their email address.
        location: Where they live, if given.
        cover_note: A note to the hiring team, if given.
        consent: Their agreement that the application is kept and read, as sent.
        website: The honeypot: people never see it, so anything in it was filled by a bot.
        resume: The resume file, if one was sent.
    """

    job_id: str
    first_name: str
    last_name: str
    email: str
    location: str
    cover_note: str
    consent: str
    website: str
    resume: UploadFile | None


@dataclass(frozen=True, slots=True)
class _Checked:
    """An application whose fields passed: the job, the candidate and the note."""

    job_id: uuid.UUID
    candidate: CandidateIn
    cover_note: str | None
    resume: UploadFile


async def careers_page(
    sessions: async_sessionmaker[AsyncSession], client: Client, settings: Settings
) -> CareersPage:
    """Return the company, the sandbox flag and the open jobs, newest first."""
    async with transaction(sessions, client.context(CAREERS_REASON)) as session:
        rows = (await session.execute(_open_jobs())).all()
    return CareersPage(
        company=settings.company_name,
        sandbox=settings.careers_sandbox,
        jobs=[_career_job(*row) for row in rows],
    )


async def career_job(
    sessions: async_sessionmaker[AsyncSession],
    client: Client,
    settings: Settings,
    job_id: uuid.UUID,
) -> CareerJobDetail:
    """Return an open job with its description; 404 unless it is open."""
    async with transaction(sessions, client.context(CAREERS_REASON)) as session:
        row = (await session.execute(_open_jobs().where(RequisitionRow.id == job_id))).one_or_none()
    if row is None:
        raise NotFound(NO_SUCH_JOB)
    job, department, office = row
    return CareerJobDetail(
        **_career_job(job, department, office).model_dump(),
        description_md=job.description_md,
        company=settings.company_name,
        sandbox=settings.careers_sandbox,
    )


async def apply(
    sessions: async_sessionmaker[AsyncSession],
    client: Client,
    limiter: RateLimiter,
    settings: Settings,
    application: CareerApplication,
) -> ApplicationReceived:
    """Take an application from the careers form, after the limits, the honeypot and the checks.

    Raises:
        RateLimited: Too many applications from the client, for the job or from the address.
        ValidationFailed: A field does not pass; `SandboxEmail` for an address outside the
            example domains while the sandbox is on.
        FileTooLarge: The resume is over 5 MiB.
        UnsupportedFileType: The resume is not a PDF or DOCX, told by its content.
        EmptyFile: The resume is empty.
        NotFound: The job is not open.
    """
    await limiter.check(*_limits(client, application))
    if application.website.strip():
        # A bot filled the field people never see; nothing it sent is kept or logged.
        log.info("careers_honeypot")
        return ApplicationReceived()
    checked = _checked(application, settings)
    upload = await check_upload(checked.resume, allowed=RESUME_KINDS, max_bytes=RESUME_MAX_BYTES)
    async with transaction(sessions, client.context(CAREERS_REASON)) as session:
        if await session.scalar(_open_jobs().where(RequisitionRow.id == checked.job_id)) is None:
            raise NotFound(NO_SUCH_JOB)
        if not await _already_applied(session, checked):
            await _store(session, checked, upload, company_name=settings.company_name)
    return ApplicationReceived()


def summary_of(description_md: str) -> str:
    """Return a description's first paragraph as plain text, cut at 200 characters.

    Headings are skipped, links keep their text, and emphasis, code marks and HTML tags go.
    """
    for paragraph in PARAGRAPH_BREAK.split(description_md.strip()):
        lines = [line for line in paragraph.splitlines() if not HEADING.match(line)]
        text = " ".join(_plain("\n".join(lines)).split())
        if text:
            return _shortened(text)
    return ""


def is_reserved(email: str) -> bool:
    """Return whether an address is at a reserved example domain, which reaches nobody."""
    domain = email.rpartition("@")[2].lower()
    return any(domain == name or domain.endswith(f".{name}") for name in RESERVED_DOMAINS) or (
        domain.endswith(RESERVED_NAMES)
    )


def _open_jobs() -> Select[RequisitionRow, str, str]:
    """The open jobs with their department's and office's names, newest first."""
    return (
        select(RequisitionRow, Department.name, Location.name)
        .join(Department, Department.id == RequisitionRow.department_id)
        .join(Location, Location.id == RequisitionRow.location_id)
        .where(RequisitionRow.status == RequisitionStatus.OPEN)
        .order_by(RequisitionRow.opened_at.desc(), RequisitionRow.id.desc())
    )


def _career_job(job: RequisitionRow, department: str, office: str) -> CareerJob:
    # An open job was opened: the database holds it to that.
    opened = job.opened_at
    return CareerJob(
        id=job.id,
        title=job.title,
        department=department,
        location=office,
        employment_type=job.employment_type,
        posted_on=opened.astimezone(COMPANY_TZ).date() if opened else job.created_at.date(),
        summary=summary_of(job.description_md),
    )


def _limits(client: Client, application: CareerApplication) -> list[Limit]:
    """The limits an application counts against; a field left empty has none of its own."""
    limits = [Limit("careers:ip", client.ip or UNKNOWN_IP, IP_LIMIT, SHORT_WINDOW)]
    if job := application.job_id.strip().lower():
        limits.append(Limit("careers:form", job, FORM_LIMIT, SHORT_WINDOW))
    if email := application.email.strip().lower():
        limits.append(Limit("careers:email", email, EMAIL_LIMIT, EMAIL_WINDOW))
    return limits


def _checked(application: CareerApplication, settings: Settings) -> _Checked:
    """Check the fields, all at once, then the address against the sandbox.

    Raises:
        ValidationFailed: With every field that does not pass.
        SandboxEmail: For an address outside the example domains while the sandbox is on.
    """
    wrong: list[str] = []
    job_id = _job_id(application.job_id)
    candidate = _candidate(application, wrong)
    cover_note = _cover_note(application.cover_note, wrong)
    if job_id is None:
        wrong.insert(0, "job_id")
    if not _consented(application.consent):
        wrong.append("consent")
    if application.resume is None:
        wrong.append("resume")
    if wrong or job_id is None or candidate is None or application.resume is None:
        raise ValidationFailed(INVALID_FIELDS, errors=_field_errors(wrong))
    if settings.careers_sandbox and not is_reserved(candidate.email):
        raise SandboxEmail.for_field("/body/email", SANDBOX_DETAIL)
    return _Checked(job_id, candidate, cover_note, application.resume)


def _job_id(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        return None


def _candidate(application: CareerApplication, wrong: list[str]) -> CandidateIn | None:
    """The candidate's details, or `None` with the fields at fault added to `wrong`."""
    try:
        return CandidateIn(
            first_name=application.first_name,
            last_name=application.last_name,
            email=application.email,
            location=application.location.strip() or None,
        )
    except InvalidFields as exc:
        wrong.extend(dict.fromkeys(str(error["loc"][0]) for error in exc.errors()))
        return None


def _cover_note(value: str, wrong: list[str]) -> str | None:
    if not value.strip():
        return None
    try:
        return COVER_NOTE.validate_python(value)
    except InvalidFields:
        wrong.append("cover_note")
        return None


def _consented(value: str) -> bool:
    try:
        return CONSENT.validate_python(value.strip())
    except InvalidFields:
        return False


def _field_errors(fields: Sequence[str]) -> list[ProblemFieldError]:
    return [
        ProblemFieldError(pointer=f"/body/{name}", detail=FIELD_DETAILS[name])
        for name in dict.fromkeys(fields)
    ]


async def _already_applied(session: AsyncSession, checked: _Checked) -> bool:
    """Whether the address applied for the job already; a repeat is answered and not stored."""
    repeat = exists().where(
        ApplicationRow.requisition_id == checked.job_id,
        ApplicationRow.candidate_id == CandidateRow.id,
        CandidateRow.email == checked.candidate.email,
    )
    if await session.scalar(select(repeat)):
        log.info("careers_repeat_application", job_id=str(checked.job_id))
        return True
    return False


async def _store(
    session: AsyncSession, checked: _Checked, upload: CheckedUpload, *, company_name: str
) -> None:
    """Add the application and its resume, as one step that a racing repeat undoes."""
    for attempt in range(2):
        try:
            async with session.begin_nested():
                application = await add_application(
                    session,
                    checked.job_id,
                    checked.candidate,
                    source=ApplicationSource.CAREERS,
                    cover_note=checked.cover_note,
                    referred_by=None,
                    created_by=None,
                    company_name=company_name,
                )
                await attach_resume(session, application.id, upload, uploaded_by=None)
        except AlreadyApplied:
            log.info("careers_repeat_application", job_id=str(checked.job_id))
            return
        except IntegrityError as exc:
            # Another application from the address committed first: try once more, against it.
            if violated_constraint(exc) not in RACED_CONSTRAINTS or attempt > 0:
                raise
            if await _already_applied(session, checked):
                return
        else:
            return


def _plain(paragraph: str) -> str:
    text = BLOCK_MARKER.sub("", paragraph)
    text = LINK.sub(r"\1", text)
    text = HTML_TAG.sub("", text)
    return EMPHASIS.sub("", text)


def _shortened(text: str) -> str:
    """Cut text to 200 characters at a word, marking the cut with an ellipsis."""
    if len(text) <= SUMMARY_MAX:
        return text
    cut = text[: SUMMARY_MAX - len(ELLIPSIS)]
    words = cut.rsplit(" ", 1)[0] if " " in cut else cut
    return words.rstrip(" ,;:.") + ELLIPSIS
