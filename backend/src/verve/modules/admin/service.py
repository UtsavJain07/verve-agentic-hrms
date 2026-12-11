"""The admin views: the mock email outbox and the background jobs, with retry of failed jobs.

Jobs live in procrastinate's own schema, read here with plain SQL. Retrying calls
procrastinate's own retry function in the admin's transaction, so the retry and its audit
record commit together.
"""

from typing import Final

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.errors import Conflict, NotFound
from verve.core.pagination import decode_cursor, key_int, key_uuid, page_of
from verve.modules.admin.schemas import Email, Job, JobStatus
from verve.modules.audit import service as audit
from verve.modules.notifications.models import EmailMessage

_JOB_COLUMNS: Final = (
    "SELECT j.id, j.queue_name AS queue, j.task_name AS task, j.status::text AS status, "
    "j.args, j.attempts, j.scheduled_at, "
    "(SELECT max(e.at) FROM procrastinate.procrastinate_events e WHERE e.job_id = j.id) "
    "AS last_event_at "
    "FROM procrastinate.procrastinate_jobs j "
)
_JOBS: Final = text(
    _JOB_COLUMNS + "WHERE (CAST(:status AS text) IS NULL OR j.status::text = :status) "
    "AND (CAST(:after AS bigint) IS NULL OR j.id < :after) "
    "ORDER BY j.id DESC LIMIT :limit"
)
_ONE_JOB: Final = text(_JOB_COLUMNS + "WHERE j.id = :id")
_JOB: Final = text(
    "SELECT id, task_name, status::text AS status FROM procrastinate.procrastinate_jobs "
    "WHERE id = :id FOR UPDATE"
)
_RETRY: Final = text(
    "SELECT procrastinate.procrastinate_retry_job_v2(:id, :retry_at, NULL, NULL, NULL)"
)


async def email_page(
    session: AsyncSession, *, cursor: str | None, limit: int
) -> tuple[list[Email], str | None]:
    """Return the mock email outbox, newest first (admins only, by row-level security)."""
    query = select(EmailMessage)
    if cursor is not None:
        (after,) = decode_cursor(cursor, "admin-emails", (key_uuid,))
        query = query.where(EmailMessage.id < after)
    rows = (await session.scalars(query.order_by(EmailMessage.id.desc()).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, "admin-emails", lambda row: (str(row.id),))
    return [Email.model_validate(row, from_attributes=True) for row in page], next_cursor


async def job_page(
    session: AsyncSession, *, status: JobStatus | None, cursor: str | None, limit: int
) -> tuple[list[Job], str | None]:
    """Return background jobs, newest first, optionally only those in one state."""
    after = decode_cursor(cursor, "admin-jobs", (key_int,))[0] if cursor is not None else None
    rows = (
        (
            await session.execute(
                _JOBS,
                {"status": status.value if status else None, "after": after, "limit": limit + 1},
            )
        )
        .mappings()
        .all()
    )
    page, next_cursor = page_of(rows, limit, "admin-jobs", lambda row: (row["id"],))
    return [Job.model_validate(dict(row)) for row in page], next_cursor


async def retry_job(session: AsyncSession, job_id: int) -> Job:
    """Put a failed job back in the queue, to run again now.

    Raises:
        NotFound: If there is no such job.
        Conflict: If the job has not failed, or a copy of it already waits in the queue.
    """
    job = (await session.execute(_JOB, {"id": job_id})).mappings().one_or_none()
    if job is None:
        raise NotFound("There is no such job.")
    if job["status"] != JobStatus.FAILED:
        raise Conflict(f"Only failed jobs can be retried; this one is {job['status']}.")
    try:
        await session.execute(_RETRY, {"id": job_id, "retry_at": session_clock(session).now()})
    except IntegrityError as exc:
        # The job's queueing lock is held by a copy the relay deferred again since it failed.
        raise Conflict(
            "A copy of this job already waits in the queue and will do the same work."
        ) from exc
    await audit.record(
        session,
        action="job.retried",
        entity_type="job",
        entity_id=None,
        after={"job_id": job_id, "task": job["task_name"]},
    )
    retried = (await session.execute(_ONE_JOB, {"id": job_id})).mappings().one()
    return Job.model_validate(dict(retried))
