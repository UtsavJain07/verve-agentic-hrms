"""Admin routes: the mock email outbox (`admin.emails`) and background jobs (`admin.jobs`)."""

from typing import Annotated

from fastapi import APIRouter

from verve.core.db import SessionDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.admin import service
from verve.modules.admin.schemas import Email, Job, JobStatus

router = APIRouter(prefix="/admin", tags=["admin"])

EmailReader = Annotated[Principal, require(Permission.ADMIN_EMAILS)]
JobAdmin = Annotated[Principal, require(Permission.ADMIN_JOBS)]


@router.get("/emails", name="list_admin_emails")
async def list_admin_emails(
    _admin: EmailReader,
    session: SessionDep,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[Email]:
    """List the (mock) emails the system "sent", newest first; nothing ever leaves."""
    items, next_cursor = await service.email_page(session, cursor=cursor, limit=limit)
    return Page[Email](items=items, next_cursor=next_cursor)


@router.get("/jobs", name="list_admin_jobs")
async def list_admin_jobs(
    _admin: JobAdmin,
    session: SessionDep,
    status: JobStatus | None = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[Job]:
    """List background jobs, newest first; `status=failed` shows the dead letters."""
    items, next_cursor = await service.job_page(session, status=status, cursor=cursor, limit=limit)
    return Page[Job](items=items, next_cursor=next_cursor)


@router.post("/jobs/{job_id}/retry", name="retry_admin_job")
async def retry_admin_job(job_id: int, _admin: JobAdmin, session: SessionDep) -> Job:
    """Queue a failed job to run again now (audited)."""
    return await service.retry_job(session, job_id)
