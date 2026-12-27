"""The periodic jobs, each a function of the time it was scheduled for.

Every job runs in one transaction as the system and is safe to run late, twice, or on two
workers at once: the ledger's unique indexes make accrual and expiry write each entry once,
rows being closed or exited are claimed with `SKIP LOCKED`, and reminders are marked per day.
Local dates are taken in the company time zone, where every office is.
"""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final

from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.copilot.actions import expire_actions
from verve.ai.copilot.threads import prune_threads
from verve.ai.guardrails.events import prune_events
from verve.ai.llm.ledger import LlmCallRow
from verve.core.clock import COMPANY_TZ
from verve.core.context import system_context
from verve.core.db import rows_changed, transaction
from verve.core.idempotency import IDEMPOTENCY_TTL, IdempotencyRecord
from verve.jobs.deps import JobDeps
from verve.mcp import confirm as mcp_confirm
from verve.mcp.activity import prune_calls
from verve.modules.analytics.service import prune_queries
from verve.modules.approvals.service import remind_approvals
from verve.modules.comms.service import publish_due
from verve.modules.events.service import PUBLISHED_EVENTS_KEPT, prune_published
from verve.modules.files.storage import PostgresStorage
from verve.modules.identity.access_tokens import expire_tokens
from verve.modules.knowledge import ingest
from verve.modules.knowledge.versions import apply_effective
from verve.modules.leave.periodic import accrue_month, close_year
from verve.modules.onboarding.reminders import remind_overdue
from verve.modules.org.service import apply_exits
from verve.modules.time.service import auto_close

# Finished jobs are kept a week for the admin view, like published events.
SUCCEEDED_JOBS_KEPT: Final = timedelta(days=7)
# A file is uploaded and attached to its record in one transaction, so a file nothing points to
# a day later never will be.
ORPHAN_FILES_KEPT: Final = timedelta(days=1)
# The model-call log feeds the AI usage view and cost questions; three months is plenty.
LLM_CALLS_KEPT: Final = timedelta(days=90)
# Questions asked of the analytics views are their security trail, kept as long as the calls.
ANALYTICS_QUERIES_KEPT: Final = timedelta(days=90)
# The MCP activity log is for its owner's recent view; a month is enough.
MCP_CALLS_KEPT: Final = timedelta(days=30)
# Guardrail events feed the quality review, kept as long as the model calls they concern.
GUARDRAIL_EVENTS_KEPT: Final = timedelta(days=90)
_DELETE_OLD_JOBS: Final = text(
    "DELETE FROM procrastinate.procrastinate_jobs job "
    "WHERE job.status = 'succeeded' "
    "AND EXISTS (SELECT 1 FROM procrastinate.procrastinate_events e WHERE e.job_id = job.id) "
    "AND NOT EXISTS (SELECT 1 FROM procrastinate.procrastinate_events e "
    "WHERE e.job_id = job.id AND e.at >= :cutoff)"
)


@dataclass(frozen=True, slots=True)
class Pruned:
    """What the nightly pruning removed.

    Attributes:
        idempotency_keys: Keys older than a day.
        events: Events published more than a week ago.
        jobs: Jobs that succeeded more than a week ago.
        files: Uploaded files older than a day that no record points to.
        llm_calls: Model calls logged more than 90 days ago.
        threads: Assistant conversations untouched for longer than their retention, with their
            runs, events, actions and checkpoints.
        analytics_queries: Questions asked of the analytics views more than 90 days ago.
        mcp_calls: MCP calls logged more than 30 days ago.
        guardrail_events: Guardrail events recorded more than 90 days ago.
    """

    idempotency_keys: int
    events: int
    jobs: int
    files: int
    llm_calls: int
    threads: int
    analytics_queries: int
    mcp_calls: int
    guardrail_events: int


def local_date(when: datetime) -> date:
    """Return the company-time date of an instant."""
    return when.astimezone(COMPANY_TZ).date()


async def accrue(deps: JobDeps, when: datetime) -> int:
    """Accrue leave for the month of `when` (it runs daily, so joiners are credited promptly)."""
    async with _system(deps, "accrue_leave") as session:
        return await accrue_month(session, local_date(when))


async def close_leave_year(deps: JobDeps, when: datetime) -> int:
    """Expire what is above the carry-forward cap for the year that ended before `when`."""
    async with _system(deps, "close_leave_year") as session:
        return await close_year(session, local_date(when).year - 1)


async def close_attendance(deps: JobDeps, when: datetime) -> int:
    """Close the punches still open from the days before `when` as needing a correction."""
    async with _system(deps, "close_attendance") as session:
        return await auto_close(session, local_date(when) - timedelta(days=1))


async def remind(deps: JobDeps, when: datetime) -> int:
    """Remind approvers of decisions due within a day or overdue."""
    async with _system(deps, "remind_approvals") as session:
        return await remind_approvals(session, when)


async def exits(deps: JobDeps, when: datetime) -> int:
    """Make the exits dated before the day of `when` take effect: the last day is worked."""
    async with _system(deps, "apply_exits") as session:
        return await apply_exits(session, local_date(when))


async def remind_onboarding(deps: JobDeps, when: datetime) -> int:
    """Remind the owners of overdue checklist tasks, once per checklist on the day of `when`."""
    async with _system(deps, "remind_onboarding") as session:
        return await remind_overdue(session, when)


async def publish_announcements(deps: JobDeps, when: datetime) -> int:
    """Publish the scheduled announcements due by `when`."""
    async with _system(deps, "publish_announcements") as session:
        return await publish_due(session, when)


async def expire_agent_actions(deps: JobDeps, when: datetime) -> int:
    """Expire the assistant's proposals nobody decided in time, and end the runs waiting on them."""
    async with _system(deps, "agent_expire") as session:
        return await expire_actions(session, when)


async def expire_access_tokens(deps: JobDeps, when: datetime) -> int:
    """Mark the personal access tokens past their expiry as expired."""
    async with _system(deps, "expire_access_tokens") as session:
        return await expire_tokens(session, when)


async def expire_mcp_actions(deps: JobDeps, when: datetime) -> int:
    """Expire the MCP changes nobody decided in time, then run approved ones a crash left behind.

    The expiry closes their approvals in one system transaction; each approved change still not
    carried out then runs in its own transaction, as its person. Returns both counts together.
    """
    async with _system(deps, "expire_mcp_actions") as session:
        expired = await mcp_confirm.expire_actions(session, when)
    executed = await mcp_confirm.execute_stale_actions(
        deps.sessions, when, gateway=deps.gateway, rules=deps.payroll_rules
    )
    return expired + executed


async def embed_knowledge(deps: JobDeps, when: datetime) -> int:
    """Embed the passages still without a vector; the job opens its own transactions."""
    return await ingest.embed_pending(deps, when)


async def supersede_knowledge(deps: JobDeps, when: datetime) -> int:
    """Supersede the policy versions that a version in effect by the day of `when` replaces."""
    async with _system(deps, "knowledge_supersede") as session:
        return await apply_effective(session, local_date(when))


async def prune(deps: JobDeps, when: datetime) -> Pruned:
    """Delete old keys, events, jobs, files, model calls, conversations, questions and MCP logs."""
    async with _system(deps, "prune") as session:
        keys = await session.execute(
            delete(IdempotencyRecord).where(IdempotencyRecord.created_at < when - IDEMPOTENCY_TTL),
            execution_options={"synchronize_session": False},
        )
        events = await prune_published(session, when - PUBLISHED_EVENTS_KEPT)
        jobs = await session.execute(_DELETE_OLD_JOBS, {"cutoff": when - SUCCEEDED_JOBS_KEPT})
        files = await PostgresStorage().prune_orphans(session, before=when - ORPHAN_FILES_KEPT)
        calls = await session.execute(
            delete(LlmCallRow).where(LlmCallRow.created_at < when - LLM_CALLS_KEPT),
            execution_options={"synchronize_session": False},
        )
        threads = await prune_threads(session, when - deps.thread_retention)
        questions = await prune_queries(session, when - ANALYTICS_QUERIES_KEPT)
        mcp_calls = await prune_calls(session, when - MCP_CALLS_KEPT)
        guardrail_events = await prune_events(session, when - GUARDRAIL_EVENTS_KEPT)
        return Pruned(
            idempotency_keys=rows_changed(keys),
            events=events,
            jobs=rows_changed(jobs),
            files=files,
            llm_calls=rows_changed(calls),
            threads=threads,
            analytics_queries=questions,
            mcp_calls=mcp_calls,
            guardrail_events=guardrail_events,
        )


def _system(deps: JobDeps, reason: str) -> AbstractAsyncContextManager[AsyncSession]:
    """Open a transaction as the system, for one job."""
    return transaction(deps.sessions, system_context(reason))
