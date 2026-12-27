"""Ask your data's service: answering for the routes, the history, and the questions' retention.

`ask` answers a question from the page and turns an answer without rows into its problem: a
refused question, an SQL statement rejected or failed twice, a timeout, or the model being
paused. Every question is logged by `answer_question`; here the security events are audited, in
their own transaction so a failed answer keeps them: `analytics.query_rejected` (a rejection
after the correction, with the reasons) and `analytics.scope_tampered`. A question the input
screen flagged or refused is a guardrail event too.
"""

import time
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Final

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.analytics.answer import AnalyticsDeps, AnalyticsOutcome, answer_question
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.dashboards import DashboardRun, dashboards_for, run_dashboard
from verve.ai.analytics.execute import ResultSet
from verve.ai.analytics.models import (
    AnalyticsQueryChannel,
    AnalyticsQueryFlag,
    AnalyticsQueryRow,
    AnalyticsQueryStatus,
)
from verve.ai.guardrails.events import record_guardrail_event
from verve.ai.guardrails.schemas import GuardrailChannel, GuardrailEventCreate, GuardrailSource
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.ai.llm.budgets import RunBudget
from verve.core.clock import Clock
from verve.core.context import Channel, RequestContext
from verve.core.db import rows_changed, transaction
from verve.core.errors import ServiceUnavailable
from verve.core.pagination import decode_cursor, key_uuid, page_of
from verve.core.security import Principal
from verve.modules.analytics.errors import QuestionRefused, SqlFailed, SqlRejected, SqlTimeout
from verve.modules.analytics.schemas import (
    AnalyticsAnswer,
    AnalyticsCatalogue,
    AnalyticsCatalogueView,
    AnalyticsDashboards,
    AnalyticsQuestionSummary,
    AnalyticsResult,
    DashboardTile,
)
from verve.modules.audit import service as audit

log = structlog.get_logger(__name__)

QUESTIONS_LISTING: Final = "analytics_questions:newest"
SCREEN_REFUSED: Final = "question refused by the input screen"
SCREEN_FLAGGED: Final = "question flagged by the input screen"
PROBLEMS: Final = {
    AnalyticsQueryStatus.REFUSED: QuestionRefused,
    AnalyticsQueryStatus.REJECTED: SqlRejected,
    AnalyticsQueryStatus.FAILED: SqlFailed,
    AnalyticsQueryStatus.TIMED_OUT: SqlTimeout,
    AnalyticsQueryStatus.DEGRADED: ServiceUnavailable,
}


def catalogue_for(catalogue: Catalogue, principal: Principal) -> AnalyticsCatalogue:
    """Return the views the principal's role may ask about, with their example questions."""
    return AnalyticsCatalogue(
        views=[
            AnalyticsCatalogueView(
                name=view.name,
                description=" ".join(view.description.split()),
                grain=view.grain,
                columns=list(view.columns),
                example_questions=[example.question for example in view.examples],
            )
            for view in catalogue.views_for(principal.role)
        ]
    )


async def dashboards(
    analytics_sessions: async_sessionmaker[AsyncSession],
    catalogue: Catalogue,
    clock: Clock,
    context: RequestContext,
) -> AnalyticsDashboards:
    """Run every dashboard the viewer's role sees, with no model call."""
    principal = context.principal
    assert principal is not None  # noqa: S101 - the route admits signed-in analysts only
    today = clock.today()
    runs = [
        await run_dashboard(analytics_sessions, catalogue, context, dashboard, today=today)
        for dashboard in dashboards_for(principal.role)
    ]
    return AnalyticsDashboards(as_of=today, tiles=[_tile(run) for run in runs])


async def ask(deps: AnalyticsDeps, context: RequestContext, question: str) -> AnalyticsAnswer:
    """Answer a question from the page.

    Raises:
        QuestionRefused: If the question was refused before any SQL was drafted.
        SqlRejected: If the SQL broke the validator's rules twice, or the database refused it.
        SqlFailed: If the SQL failed twice when it ran.
        SqlTimeout: If the SQL ran longer than 3 seconds.
        ServiceUnavailable: If the model is paused (quota, budget or provider).
    """
    outcome = await answer(deps, context, question, channel=AnalyticsQueryChannel.UI)
    assert outcome.id is not None  # noqa: S101 - `answer` returns only an answered question
    return AnalyticsAnswer(
        id=outcome.id,
        question=outcome.question,
        status=outcome.status,
        sql=outcome.sql,
        explanation=outcome.explanation,
        chart=outcome.chart,
        columns=list(outcome.columns),
        rows=[list(row) for row in outcome.rows],
        row_count=outcome.row_count,
        attempts=outcome.attempts,
        flags=sorted(outcome.flags),
    )


async def answer(  # noqa: PLR0913 - keyword-only, one per caller's detail
    deps: AnalyticsDeps,
    context: RequestContext,
    question: str,
    *,
    channel: AnalyticsQueryChannel,
    run_id: uuid.UUID | None = None,
    run_budget: RunBudget | None = None,
) -> AnalyticsOutcome:
    """Answer a question for the asker of `context`, from the page or one of Vera's runs.

    The question is logged, its security events audited; an answer without rows raises its
    problem.

    Args:
        deps: What answering needs.
        context: The asker.
        question: The question.
        channel: Where it came from.
        run_id: The Vera run asking, when one is.
        run_budget: That run's budget, which the model calls count against.

    Returns:
        The answered question.

    Raises:
        QuestionRefused: If the question was refused before any SQL was drafted.
        SqlRejected: If the SQL broke the validator's rules twice, or the database refused it.
        SqlFailed: If the SQL failed twice when it ran.
        SqlTimeout: If the SQL ran longer than 3 seconds.
        ServiceUnavailable: If the model is paused (quota, budget or provider).
    """
    principal = context.principal
    assert principal is not None  # noqa: S101 - the callers admit signed-in analysts only
    started = time.perf_counter()
    outcome = await answer_question(
        deps, principal, question, channel=channel, run_id=run_id, run_budget=run_budget
    )
    log.info(
        "analytics.answer",
        channel=channel.value,
        status=outcome.status.value,
        attempts=outcome.attempts,
        rows=outcome.row_count,
        ms=round((time.perf_counter() - started) * 1000),
    )
    await audit_outcome(deps.sessions, context, outcome)
    await record_screening(deps.sessions, context, outcome, run_id=run_id)
    if outcome.status is not AnalyticsQueryStatus.ANSWERED or outcome.id is None:
        raise PROBLEMS.get(outcome.status, SqlFailed)(outcome.problem)
    return outcome


async def audit_outcome(
    sessions: async_sessionmaker[AsyncSession], context: RequestContext, outcome: AnalyticsOutcome
) -> None:
    """Audit a question's security events, in a transaction of their own."""
    rejected = outcome.status is AnalyticsQueryStatus.REJECTED and not outcome.tampered
    if not outcome.tampered and not rejected:
        return
    async with transaction(sessions, context) as session:
        if outcome.tampered:
            await audit.record(
                session,
                action="analytics.scope_tampered",
                entity_type="analytics_query",
                entity_id=outcome.id,
                after={"sql": outcome.sql, "views": list(outcome.views)},
            )
        if rejected:
            await audit.record(
                session,
                action="analytics.query_rejected",
                entity_type="analytics_query",
                entity_id=outcome.id,
                after={
                    "attempts": outcome.attempts,
                    "reasons": list(outcome.reasons),
                    "sql": outcome.sql,
                },
            )


async def record_screening(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    outcome: AnalyticsOutcome,
    *,
    run_id: uuid.UUID | None,
) -> None:
    """Record a guardrail event for a question the input screen refused or flagged.

    Only the screen refuses a question (`refused`); a flagged one is still answered. An MCP
    client's question names its call (the run of its tools) and its token. The event is written
    as the person who asked, in a transaction of its own as the module's audit events are.
    """
    refused = outcome.status is AnalyticsQueryStatus.REFUSED
    if not refused and AnalyticsQueryFlag.QUESTION_FLAGGED not in outcome.flags:
        return
    over_mcp = context.channel is Channel.MCP
    event = GuardrailEventCreate(
        channel=GuardrailChannel.ANALYTICS,
        check=GuardCheck.INPUT,
        action=GuardAction.BLOCK if refused else GuardAction.FLAG,
        source=GuardrailSource.HEURISTICS,
        detail=SCREEN_REFUSED if refused else SCREEN_FLAGGED,
        user_id=None if context.principal is None else context.principal.user_id,
        run_id=None if over_mcp else run_id,
        mcp_call_id=run_id if over_mcp else None,
        token_id=context.token_id,
        request_id=context.request_id,
    )
    async with transaction(sessions, context) as session:
        await record_guardrail_event(session, event)


async def questions(
    session: AsyncSession, principal: Principal, *, cursor: str | None, limit: int
) -> tuple[list[AnalyticsQuestionSummary], str | None]:
    """Return a page of the principal's own questions, newest first."""
    query = select(AnalyticsQueryRow).where(AnalyticsQueryRow.user_id == principal.user_id)
    if cursor is not None:
        (after,) = decode_cursor(cursor, QUESTIONS_LISTING, (key_uuid,))
        query = query.where(AnalyticsQueryRow.id < after)
    rows: Sequence[AnalyticsQueryRow] = (
        await session.scalars(query.order_by(AnalyticsQueryRow.id.desc()).limit(limit + 1))
    ).all()
    page, next_cursor = page_of(rows, limit, QUESTIONS_LISTING, lambda row: (str(row.id),))
    return [_summary(row) for row in page], next_cursor


async def prune_queries(session: AsyncSession, before: datetime) -> int:
    """Delete the logged questions asked before `before`; return how many were deleted."""
    deleted = await session.execute(
        delete(AnalyticsQueryRow).where(AnalyticsQueryRow.created_at < before),
        execution_options={"synchronize_session": False},
    )
    return rows_changed(deleted)


def result_of(result: ResultSet) -> AnalyticsResult:
    """Return a result set as the API shows it."""
    return AnalyticsResult(
        columns=list(result.columns),
        rows=[list(row) for row in result.rows],
        row_count=result.row_count,
    )


def _tile(run: DashboardRun) -> DashboardTile:
    return DashboardTile(
        name=run.dashboard.name,
        title=run.dashboard.title,
        sql=run.sql,
        chart=run.chart,
        result=None if run.result is None else result_of(run.result),
        problem=run.problem,
    )


def _summary(row: AnalyticsQueryRow) -> AnalyticsQuestionSummary:
    chart_type = None if row.chart is None else row.chart.get("type")
    return AnalyticsQuestionSummary(
        id=row.id,
        question=row.question,
        status=row.status,
        chart_type=chart_type,
        row_count=row.row_count,
        asked_at=row.created_at,
    )
