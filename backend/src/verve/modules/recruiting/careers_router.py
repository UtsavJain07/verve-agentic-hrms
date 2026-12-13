"""Routes of the public careers pages (`/careers`), which need no sign-in.

Anyone may list the open jobs, read one and apply for it. The work runs as the system for the
client, so the audit log shows the client's IP address and no user. Applications are limited
per client IP, per job's form and per email address.
"""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile

from verve.core.config import SettingsDep
from verve.core.context import ClientDep
from verve.core.db import SessionFactoryDep
from verve.core.ratelimit import RateLimiterDep
from verve.modules.recruiting import careers
from verve.modules.recruiting.careers import (
    ApplicationReceived,
    CareerApplication,
    CareerJobDetail,
    CareersPage,
)

router = APIRouter(prefix="/careers", tags=["careers"])

# The form's fields are plain text with no constraints FastAPI would enforce: the service
# checks them after the rate limits and the honeypot, so that every request counts against the
# limits and a bot that fills the honeypot gets the same answer, whatever else it sent.
JobIdField = Annotated[str, Form(description="The id of the open job applied for; required.")]
FirstNameField = Annotated[str, Form(description="1 to 100 characters; required.")]
LastNameField = Annotated[str, Form(description="1 to 100 characters; required.")]
EmailField = Annotated[
    str,
    Form(
        description="Where the hiring team writes back; required. While the careers sandbox is "
        "on, only addresses at example.com, example.net or example.org, their subdomains, or "
        "names under .example or .test are accepted (422 `sandbox-email`)."
    ),
]
LocationField = Annotated[str, Form(description="Where the candidate lives; up to 80 characters.")]
CoverNoteField = Annotated[
    str, Form(description="A note to the hiring team; up to 2,000 characters.")
]
ConsentField = Annotated[
    str,
    Form(description="`true` to agree that the application is kept and read; required."),
]
WebsiteField = Annotated[
    str, Form(description="Must be left empty; the form keeps it out of sight.")
]
ResumeField = Annotated[
    UploadFile | None,
    File(description="A PDF or DOCX of at most 5 MiB, told by its content; required."),
]


@router.get("/jobs", name="list_career_jobs")
async def list_career_jobs(
    sessions: SessionFactoryDep, client: ClientDep, settings: SettingsDep
) -> CareersPage:
    """List the open jobs, newest first, with the company's name and the sandbox flag."""
    return await careers.careers_page(sessions, client, settings)


@router.get("/jobs/{job_id}", name="get_career_job")
async def get_career_job(
    job_id: uuid.UUID, sessions: SessionFactoryDep, client: ClientDep, settings: SettingsDep
) -> CareerJobDetail:
    """Return an open job with its whole description; 404 unless it is open."""
    return await careers.career_job(sessions, client, settings, job_id)


@router.post("/apply", name="apply_for_job", status_code=HTTPStatus.ACCEPTED)
async def apply_for_job(
    sessions: SessionFactoryDep,
    client: ClientDep,
    limiter: RateLimiterDep,
    settings: SettingsDep,
    job_id: JobIdField = "",
    first_name: FirstNameField = "",
    last_name: LastNameField = "",
    email: EmailField = "",
    location: LocationField = "",
    cover_note: CoverNoteField = "",
    consent: ConsentField = "",
    website: WebsiteField = "",
    resume: ResumeField = None,
) -> ApplicationReceived:
    """Apply for an open job with a resume.

    The answer is the same whether or not the application was stored. Too many applications from
    one client IP, for one job or from one address give 429 with `Retry-After`. A field that
    does not pass is 422 (with the sandbox on, an address outside the example domains is
    `sandbox-email`); a job that is not open is 404; the file gives 413 `file-too-large` or 415
    `unsupported-file-type`.
    """
    application = CareerApplication(
        job_id=job_id,
        first_name=first_name,
        last_name=last_name,
        email=email,
        location=location,
        cover_note=cover_note,
        consent=consent,
        website=website,
        resume=resume,
    )
    return await careers.apply(sessions, client, limiter, settings, application)
