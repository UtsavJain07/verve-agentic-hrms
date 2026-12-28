"""The job queue: a procrastinate app over the direct database URL, with Verve's tasks.

Two kinds of task run here:

- consumers (`verve.notify`, `verve.email`, `verve.payroll_compute`, `verve.resume_extract`,
  `verve.knowledge_ingest`, `verve.screen`, `verve.fairness_audit`), one job per event and
  consumer, deferred by the outbox relay and never from inside a domain transaction;
- periodic jobs, deferred by the worker on their schedule. Crons are written in UTC for the
  company's local times (IST is UTC+5:30), and each job works on the period of the time it was
  scheduled for, so a late or repeated run is harmless.

The connection pool starts empty and stays small, and connections never prepare statements, so
the queue also works through a connection pooler. Every task is `measured`: each run is counted
in the metrics with its outcome and duration (a no-op while metrics are off).
"""

import functools
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

import procrastinate
import structlog
from procrastinate import JobContext, PsycopgConnector, RetryStrategy

from verve.core.db import libpq_url
from verve.jobs import consumers, schedules
from verve.jobs.deps import JobDeps, deps_of, scheduled_time
from verve.metrics import metrics
from verve.modules.events.service import Consumer
from verve.modules.knowledge import ingest
from verve.modules.payroll import compute
from verve.modules.recruiting import fairness, resumes, screening

EVENTS_QUEUE: Final = "events"
SCHEDULE_QUEUE: Final = "schedule"
NOTIFY_TASK: Final = "verve.notify"
EMAIL_TASK: Final = "verve.email"
PAYROLL_COMPUTE_TASK: Final = "verve.payroll_compute"
RESUME_EXTRACT_TASK: Final = "verve.resume_extract"
KNOWLEDGE_INGEST_TASK: Final = "verve.knowledge_ingest"
SCREEN_TASK: Final = "verve.screen"
FAIRNESS_AUDIT_TASK: Final = "verve.fairness_audit"
RETRY_STALLED_TASK: Final = "verve.retry_stalled"
CONSUMER_TASKS: Final = {
    Consumer.NOTIFY: NOTIFY_TASK,
    Consumer.EMAIL: EMAIL_TASK,
    Consumer.PAYROLL_COMPUTE: PAYROLL_COMPUTE_TASK,
    Consumer.RESUME_EXTRACT: RESUME_EXTRACT_TASK,
    Consumer.KNOWLEDGE_INGEST: KNOWLEDGE_INGEST_TASK,
    Consumer.SCREEN: SCREEN_TASK,
    Consumer.FAIRNESS_AUDIT: FAIRNESS_AUDIT_TASK,
}
# A consumer that keeps failing ends as a failed job, which an admin can retry.
CONSUMER_RETRY: Final = RetryStrategy(max_attempts=5, exponential_wait=2)
SCHEDULE_RETRY: Final = RetryStrategy(max_attempts=3, wait=60)
RETRY_STALLED_CRON: Final = "*/5 * * * *"
# A job is stalled when its worker has not sent a heartbeat for this long (it sends one every
# 10 seconds while it runs).
STALLED_AFTER_SECONDS: Final = 60
# A job run's outcome, as the metrics count it.
JOB_SUCCEEDED: Final = "succeeded"
JOB_FAILED: Final = "failed"

log = structlog.get_logger(__name__)

type ScheduledRun = Callable[[JobDeps, datetime], Awaitable[object]]
type TaskRun = Callable[..., Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Schedule:
    """A periodic job.

    Attributes:
        name: The task's name.
        cron: When it runs, in UTC.
        run: What it does, given the time it was scheduled for.
    """

    name: str
    cron: str
    run: ScheduledRun


SCHEDULES: Final = (
    # Daily at 00:05 IST: the month's accrual; later days of the month credit new joiners.
    Schedule("verve.accrue_leave", "35 18 * * *", schedules.accrue),
    # 1 January at 00:10 IST: the year-end expiry of the year that ended.
    Schedule("verve.close_leave_year", "40 18 31 12 *", schedules.close_leave_year),
    # Daily at 00:15 IST: punches left open yesterday.
    Schedule("verve.close_attendance", "45 18 * * *", schedules.close_attendance),
    # Daily at 00:20 IST: exits dated before today, so a leaver works their whole last day.
    Schedule("verve.apply_exits", "50 18 * * *", schedules.exits),
    # Hourly: reminders, at most one per approval per day.
    Schedule("verve.remind_approvals", "5 * * * *", schedules.remind),
    # Hourly: the assistant's proposals nobody decided within a day expire, and their runs end.
    Schedule("verve.agent_expire", "15 * * * *", schedules.expire_agent_actions),
    # Daily at 03:00 IST: old idempotency keys, events and finished jobs, orphan files,
    # assistant conversations untouched for longer than their retention, old questions asked of
    # the analytics views, MCP calls and guardrail events.
    Schedule("verve.prune", "30 21 * * *", schedules.prune),
    # Every five minutes: scheduled announcements that are due.
    Schedule("verve.publish_announcements", "*/5 * * * *", schedules.publish_announcements),
    # Daily at 09:30 IST: overdue onboarding and offboarding tasks, one reminder per checklist.
    Schedule("verve.remind_onboarding", "0 4 * * *", schedules.remind_onboarding),
    # Every ten minutes: passages still without a vector, once the embedding model answers again.
    Schedule("verve.knowledge_embed", "*/10 * * * *", schedules.embed_knowledge),
    # Daily at 00:25 IST: policy versions that took effect today supersede the ones before them.
    Schedule("verve.knowledge_supersede", "55 18 * * *", schedules.supersede_knowledge),
    # Daily at 00:30 UTC: personal access tokens past their expiry.
    Schedule("verve.expire_access_tokens", "30 0 * * *", schedules.expire_access_tokens),
    # Every five minutes: changes proposed over MCP nobody decided within 15 minutes expire, and
    # approved ones left unexecuted are executed.
    Schedule("verve.expire_mcp_actions", "*/5 * * * *", schedules.expire_mcp_actions),
)


def make_job_app(url: str, *, max_size: int, scheduled: bool = True) -> procrastinate.App:
    """Create the job queue's app with every task registered.

    Args:
        url: The app role's direct database URL.
        max_size: The most connections the queue may open.
        scheduled: Whether its workers also defer the periodic jobs on their schedule. A worker
            that should only run what is already queued (in a test, say) leaves it off.

    Returns:
        The app; open it with `open_async()` before use.
    """
    connector = PsycopgConnector(
        conninfo=libpq_url(url),
        min_size=0,
        max_size=max_size,
        kwargs={"prepare_threshold": None},
    )
    app = procrastinate.App(connector=connector)
    register_tasks(app)
    if scheduled:
        schedule_tasks(app)
    return app


def register_tasks(app: procrastinate.App) -> None:
    """Register the consumers and the periodic jobs' tasks on `app`, each one `measured`."""
    consumers_run: tuple[tuple[str, TaskRun], ...] = (
        (NOTIFY_TASK, notify_task),
        (EMAIL_TASK, email_task),
        (PAYROLL_COMPUTE_TASK, payroll_compute_task),
        (RESUME_EXTRACT_TASK, resume_extract_task),
        (KNOWLEDGE_INGEST_TASK, knowledge_ingest_task),
        (SCREEN_TASK, screen_task),
        (FAIRNESS_AUDIT_TASK, fairness_audit_task),
    )
    for name, run in consumers_run:
        app.task(name=name, queue=EVENTS_QUEUE, pass_context=True, retry=CONSUMER_RETRY)(
            measured(name)(run)
        )
    for schedule in SCHEDULES:
        app.task(name=schedule.name, queue=SCHEDULE_QUEUE, pass_context=True, retry=SCHEDULE_RETRY)(
            measured(schedule.name)(periodic_task(schedule.run))
        )
    app.task(name=RETRY_STALLED_TASK, queue=SCHEDULE_QUEUE, pass_context=True)(
        measured(RETRY_STALLED_TASK)(retry_stalled_task)
    )


def measured(task: str) -> Callable[[TaskRun], TaskRun]:
    """Return a decorator that counts each run of a task in the metrics.

    Each run records `metrics().job_run(task, outcome, seconds)`: `succeeded` when it returns,
    `failed` when it raises (the exception still propagates, so the queue's retries apply).

    Args:
        task: The task's name.

    Returns:
        The decorator.
    """

    def decorate(run: TaskRun) -> TaskRun:
        @functools.wraps(run)
        async def measured_run(*args: Any, **kwargs: Any) -> None:
            started = time.perf_counter()
            outcome = JOB_FAILED
            try:
                await run(*args, **kwargs)
                outcome = JOB_SUCCEEDED
            finally:
                metrics().job_run(task, outcome, time.perf_counter() - started)

        return measured_run

    return decorate


def schedule_tasks(app: procrastinate.App) -> None:
    """Give the periodic jobs their schedules, so the workers of `app` defer them on time."""
    for schedule in SCHEDULES:
        app.periodic(cron=schedule.cron, periodic_id=schedule.name)(app.tasks[schedule.name])
    app.periodic(cron=RETRY_STALLED_CRON, periodic_id=RETRY_STALLED_TASK)(
        app.tasks[RETRY_STALLED_TASK]
    )


async def notify_task(context: JobContext, event_id: str) -> None:
    """Consumer task: the in-app notifications of one event."""
    created = await consumers.notify(deps_of(context), uuid.UUID(event_id))
    log.info("notifications_created", event_id=event_id, count=created)


async def email_task(context: JobContext, event_id: str) -> None:
    """Consumer task: the (mock) emails of one event."""
    stored = await consumers.email(deps_of(context), uuid.UUID(event_id))
    log.info("emails_stored", event_id=event_id, count=stored)


async def payroll_compute_task(context: JobContext, event_id: str) -> None:
    """Consumer task: compute the payroll run that one `payroll.compute_requested` asks for."""
    await compute.run(deps_of(context), uuid.UUID(event_id))
    log.info("payroll_compute_done", event_id=event_id)


async def resume_extract_task(context: JobContext, event_id: str) -> None:
    """Consumer task: read the text of the resume that one `resume.uploaded` names."""
    await resumes.extract(deps_of(context), uuid.UUID(event_id))
    log.info("resume_extract_done", event_id=event_id)


async def knowledge_ingest_task(context: JobContext, event_id: str) -> None:
    """Consumer task: ingest the document version that one `document.uploaded` names."""
    await ingest.run(deps_of(context), uuid.UUID(event_id))
    log.info("knowledge_ingest_done", event_id=event_id)


async def screen_task(context: JobContext, event_id: str) -> None:
    """Consumer task: screen the applications of the batch that one `screening.requested` names."""
    await screening.run_batch(deps_of(context), uuid.UUID(event_id))
    log.info("screening_batch_done", event_id=event_id)


async def fairness_audit_task(context: JobContext, event_id: str) -> None:
    """Consumer task: run the audit that one `fairness_audit.requested` names."""
    await fairness.run_audit_job(deps_of(context), uuid.UUID(event_id))
    log.info("fairness_audit_done", event_id=event_id)


def periodic_task(run: ScheduledRun) -> Callable[[JobContext, int], Awaitable[None]]:
    """Wrap a scheduled job as a task that receives procrastinate's scheduled timestamp."""

    async def task(context: JobContext, timestamp: int) -> None:
        result = await run(deps_of(context), scheduled_time(timestamp))
        log.info("periodic_job_done", task=context.job.task_name, result=str(result))

    return task


async def retry_stalled_task(context: JobContext, timestamp: int) -> None:  # noqa: ARG001
    """Periodic task: put jobs whose worker stopped sending heartbeats back in the queue."""
    retried = await retry_stalled(context.app)
    if retried:
        log.warning("stalled_jobs_retried", count=retried)


async def retry_stalled(
    app: procrastinate.App, *, seconds_since_heartbeat: float = STALLED_AFTER_SECONDS
) -> int:
    """Retry the jobs stuck in `doing` on workers that stopped sending heartbeats.

    Each job is due again at the database's present time, not this process's: a retry stamped
    with a clock running ahead of the database's would wait in the queue until the database
    caught up (a container's clock can lag its host's by seconds).

    Args:
        app: The job queue's app.
        seconds_since_heartbeat: How long a worker may go without a heartbeat before its jobs
            count as stalled; a minute unless a test asks for less.

    Returns:
        How many jobs were put back in the queue.
    """
    stalled = list(
        await app.job_manager.get_stalled_jobs(seconds_since_heartbeat=seconds_since_heartbeat)
    )
    if not stalled:
        return 0
    database = await app.connector.execute_query_one_async("SELECT now() AS now")
    for job in stalled:
        await app.job_manager.retry_job(job, retry_at=database["now"])
    return len(stalled)
