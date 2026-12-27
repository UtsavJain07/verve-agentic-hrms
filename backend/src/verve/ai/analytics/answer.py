"""Answering a question: generate, validate, execute, check the chart, log the question.

`answer_question` screens the question (a blocked one is refused), drafts SQL, validates and runs
it; after a rejection or an SQL error it drafts once more with the reason as feedback, and never
retries a timeout or a denied statement. The answer carries the SQL, the explanation, the checked
chart and the rows, and every question is logged with its outcome.

At most two model calls a question. A statement that changed the session's scope is discarded
and marked `tampered`, so the caller (the API or Vera's tool, which may write the audit log)
records `analytics.scope_tampered`. A question that reads `payroll_monthly` is flagged
`sensitive`.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.charts import (
    ChartSpec,
    ResultCell,
    ResultColumn,
    check_chart,
    spec_from_draft,
)
from verve.ai.analytics.execute import ExecutionError, ExecutionFailure, ResultSet, run_validated
from verve.ai.analytics.generate import (
    SQL_PROMPT,
    SQL_PROMPT_VERSION,
    SqlOutcome,
    feedback_for,
    generate_sql,
)
from verve.ai.analytics.models import (
    AnalyticsQueryChannel,
    AnalyticsQueryFlag,
    AnalyticsQueryRow,
    AnalyticsQueryStatus,
)
from verve.ai.analytics.validate import SqlRejection, ValidatedSql, validate_sql
from verve.ai.guardrails.input import InputAction, screen_input
from verve.ai.llm import Gateway
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.errors import (
    BudgetExceeded,
    ProviderUnavailable,
    QuotaExhausted,
    StructuredOutputError,
)
from verve.ai.llm.types import BudgetClass
from verve.ai.text.dates import period_block
from verve.ai.tracing import span
from verve.core.clock import Clock
from verve.core.config import RecordSource
from verve.core.context import Channel, RequestContext
from verve.core.db import session_clock, session_ids, transaction
from verve.core.security import Principal

MAX_QUESTION: Final = 500
MAX_ATTEMPTS: Final = 2
SENSITIVE_VIEWS: Final = frozenset({"payroll_monthly"})
FAKE_PROVIDER_PREFIX: Final = "fake/"
REFUSED: Final = "This question can't be answered here. Ask about the company's people data."
PAUSED: Final = "AI is paused; the dashboards still work."
UNREADABLE: Final = "The answer could not be read. Try asking in other words."
TIMED_OUT: Final = "The question took longer than 3 seconds to answer. Try a shorter period."
TAMPERED: Final = "The statement changed its own access settings, so its result was discarded."
FAILED: Final = "The question could not be answered. Try asking in other words."
CHANNELS: Final = {
    AnalyticsQueryChannel.UI: Channel.UI,
    AnalyticsQueryChannel.AGENT: Channel.AGENT,
    AnalyticsQueryChannel.MCP: Channel.MCP,
    AnalyticsQueryChannel.EVAL: Channel.UI,
}
FINAL_STATUS: Final = {
    ExecutionFailure.TIMED_OUT: (AnalyticsQueryStatus.TIMED_OUT, TIMED_OUT),
    ExecutionFailure.DENIED: (AnalyticsQueryStatus.REJECTED, None),
    ExecutionFailure.SCOPE_TAMPERED: (AnalyticsQueryStatus.REJECTED, TAMPERED),
    ExecutionFailure.SQL_ERROR: (AnalyticsQueryStatus.FAILED, None),
    ExecutionFailure.FAILED: (AnalyticsQueryStatus.FAILED, FAILED),
}


@dataclass(frozen=True, slots=True)
class AnalyticsDeps:
    """What answering a question needs.

    Attributes:
        sessions: The application's session factory, for the questions log.
        analytics_sessions: The unpooled session factory the statements run on.
        gateway: The model gateway.
        clock: The clock, for today and the log's times.
        catalogue: The catalogue.
    """

    sessions: async_sessionmaker[AsyncSession]
    analytics_sessions: async_sessionmaker[AsyncSession]
    gateway: Gateway
    clock: Clock
    catalogue: Catalogue


@dataclass(frozen=True, slots=True)
class AnalyticsOutcome:
    """A question's answer, or why there is none.

    Attributes:
        id: The question's entry in the log, when it was logged.
        question: The question.
        status: How it ended.
        sql: The statement that ran, or the last one tried.
        explanation: What the statement does, in plain words.
        chart: The checked chart.
        columns: The result's columns.
        rows: The result's rows.
        row_count: How many rows.
        attempts: How many statements were drafted, one or two.
        flags: What is worth knowing about the answer.
        views: The views the statement read.
        problem: Why there is no answer, in words the asker can read, when there is none.
        tampered: Whether a statement changed the session's scope (the caller audits it).
        denied: Whether the database refused a statement a privilege (a security signal).
        reasons: Why each refused or failed statement was, by the rule's short code.
    """

    id: uuid.UUID | None
    question: str
    status: AnalyticsQueryStatus
    sql: str | None
    explanation: str | None
    chart: ChartSpec | None
    columns: tuple[ResultColumn, ...]
    rows: tuple[tuple[ResultCell, ...], ...]
    row_count: int
    attempts: int
    flags: frozenset[AnalyticsQueryFlag]
    views: tuple[str, ...]
    problem: str | None
    tampered: bool = False
    denied: bool = False
    reasons: tuple[str, ...] = ()


@dataclass
class _Attempts:
    """What a question's attempts left behind, for its answer and its log entry."""

    question: str
    flags: set[AnalyticsQueryFlag] = field(default_factory=set)
    count: int = 0
    first_sql: str | None = None
    sql: str | None = None
    explanation: str | None = None
    rejections: list[dict[str, Any]] = field(default_factory=list)
    drafted: SqlOutcome | None = None

    def reject(self, reason: str, detail: str) -> None:
        self.rejections.append({"attempt": self.count, "reason": reason, "detail": detail})


async def answer_question(  # noqa: PLR0913 - keyword-only, one per caller's detail
    deps: AnalyticsDeps,
    principal: Principal,
    question: str,
    *,
    channel: AnalyticsQueryChannel,
    run_id: uuid.UUID | None = None,
    run_budget: RunBudget | None = None,
) -> AnalyticsOutcome:
    """Answer one question for `principal`.

    Args:
        deps: What answering needs.
        principal: Who asks; their role and scope decide what the statement may read.
        question: The question, at most 500 characters.
        channel: Where it came from.
        run_id: The Vera run asking, when one is.
        run_budget: That run's budget, which the model calls count against.

    Returns:
        The answer, or why there is none.
    """
    traced_run = {} if run_id is None else {"verve.run_id": str(run_id)}
    with span("analytics.answer", **{"verve.channel": channel.value}, **traced_run) as traced:
        outcome = await _answer_question(
            deps, principal, question, channel=channel, run_id=run_id, run_budget=run_budget
        )
        traced.set(**{"verve.status": outcome.status.value, "verve.attempt": outcome.attempts})
    return outcome


async def _answer_question(  # noqa: PLR0913 - keyword-only, one per caller's detail
    deps: AnalyticsDeps,
    principal: Principal,
    question: str,
    *,
    channel: AnalyticsQueryChannel,
    run_id: uuid.UUID | None,
    run_budget: RunBudget | None,
) -> AnalyticsOutcome:
    text = " ".join(question.split())[:MAX_QUESTION]
    context = RequestContext(principal=principal, channel=CHANNELS[channel], run_id=run_id)
    attempts = _Attempts(question=text)
    verdict = screen_input(text)
    if verdict.action is InputAction.BLOCK:
        return await _finish(
            deps, context, channel, attempts, AnalyticsQueryStatus.REFUSED, problem=REFUSED
        )
    if verdict.action is InputAction.FLAG:
        attempts.flags.add(AnalyticsQueryFlag.QUESTION_FLAGGED)
    today = deps.clock.today()
    catalogue_text = deps.catalogue.render_for_prompt(principal.role)
    calendar = period_block(today)
    budget_class = (
        BudgetClass.EVAL if channel is AnalyticsQueryChannel.EVAL else BudgetClass.INTERACTIVE
    )
    feedback: str | None = None
    while attempts.count < MAX_ATTEMPTS:
        # An attempt counts from its call, so a call the model was paused for counts too.
        attempts.count += 1
        try:
            drafted = await generate_sql(
                deps.gateway,
                text,
                catalogue_text=catalogue_text,
                calendar=calendar,
                feedback=feedback,
                run_id=run_id,
                run_budget=run_budget,
                budget_class=budget_class,
                user_id=principal.user_id,
            )
        except (QuotaExhausted, BudgetExceeded, ProviderUnavailable):
            return await _finish(
                deps, context, channel, attempts, AnalyticsQueryStatus.DEGRADED, problem=PAUSED
            )
        except StructuredOutputError:
            attempts.reject("unreadable", UNREADABLE)
            return await _finish(
                deps, context, channel, attempts, AnalyticsQueryStatus.FAILED, problem=UNREADABLE
            )
        attempts.drafted = drafted
        attempts.explanation = drafted.draft.explanation
        sql = drafted.draft.sql.strip()
        if attempts.count == 1:
            attempts.first_sql = sql or None
        attempts.sql = sql or None
        checked = validate_sql(sql, deps.catalogue, role=principal.role)
        if isinstance(checked, SqlRejection):
            attempts.reject(checked.reason, checked.detail)
            feedback = feedback_for(sql, checked.detail)
            continue
        attempts.sql = checked.sql
        try:
            result = await run_validated(deps.analytics_sessions, context, checked, today=today)
        except ExecutionError as error:
            attempts.reject(error.kind.value, error.detail)
            if error.kind is ExecutionFailure.SQL_ERROR and attempts.count < MAX_ATTEMPTS:
                feedback = feedback_for(checked.sql, error.detail)
                continue
            status, problem = FINAL_STATUS[error.kind]
            return await _finish(
                deps,
                context,
                channel,
                attempts,
                status,
                problem=problem or _sql_problem(error),
                views=checked.views,
                tampered=error.kind is ExecutionFailure.SCOPE_TAMPERED,
                denied=error.kind is ExecutionFailure.DENIED,
            )
        return await _answered(
            deps, context, channel=channel, attempts=attempts, checked=checked, result=result
        )
    return await _finish(
        deps,
        context,
        channel,
        attempts,
        AnalyticsQueryStatus.REJECTED,
        problem=_rejected_problem(attempts),
    )


async def _answered(  # noqa: PLR0913 - the parts of one answer
    deps: AnalyticsDeps,
    context: RequestContext,
    *,
    channel: AnalyticsQueryChannel,
    attempts: _Attempts,
    checked: ValidatedSql,
    result: ResultSet,
) -> AnalyticsOutcome:
    assert attempts.drafted is not None  # noqa: S101 - an answer follows a draft
    draft = attempts.drafted.draft
    unit = None if not draft.chart.y else deps.catalogue.unit_of(checked.views, draft.chart.y[0])
    proposed = spec_from_draft(draft.chart, unit=None if unit is None else unit.value)
    chart = check_chart(proposed, result.columns, result.rows)
    if checked.clamped:
        attempts.flags.add(AnalyticsQueryFlag.LIMIT_CLAMPED)
    if chart.fallback_reason is not None:
        attempts.flags.add(AnalyticsQueryFlag.CHART_FALLBACK)
    if SENSITIVE_VIEWS & set(checked.views):
        attempts.flags.add(AnalyticsQueryFlag.SENSITIVE)
    return await _finish(
        deps,
        context,
        channel,
        attempts,
        AnalyticsQueryStatus.ANSWERED,
        problem=None,
        views=checked.views,
        chart=chart,
        result=result,
    )


async def _finish(  # noqa: PLR0913 - keyword-only, one per part of the outcome
    deps: AnalyticsDeps,
    context: RequestContext,
    channel: AnalyticsQueryChannel,
    attempts: _Attempts,
    status: AnalyticsQueryStatus,
    *,
    problem: str | None,
    views: tuple[str, ...] = (),
    chart: ChartSpec | None = None,
    result: ResultSet | None = None,
    tampered: bool = False,
    denied: bool = False,
) -> AnalyticsOutcome:
    """Log the question and return its outcome."""
    if SENSITIVE_VIEWS & set(views):
        attempts.flags.add(AnalyticsQueryFlag.SENSITIVE)
    logged = await _log(
        deps, context, channel=channel, attempts=attempts, status=status, chart=chart, result=result
    )
    return AnalyticsOutcome(
        id=logged,
        question=attempts.question,
        status=status,
        sql=attempts.sql,
        explanation=attempts.explanation,
        chart=chart,
        columns=() if result is None else result.columns,
        rows=() if result is None else result.rows,
        row_count=0 if result is None else result.row_count,
        attempts=attempts.count,
        flags=frozenset(attempts.flags),
        views=views,
        problem=problem,
        tampered=tampered,
        denied=denied,
        reasons=tuple(str(entry["reason"]) for entry in attempts.rejections),
    )


async def _log(  # noqa: PLR0913 - the parts of one log entry
    deps: AnalyticsDeps,
    context: RequestContext,
    *,
    channel: AnalyticsQueryChannel,
    attempts: _Attempts,
    status: AnalyticsQueryStatus,
    chart: ChartSpec | None,
    result: ResultSet | None,
) -> uuid.UUID:
    """Write the question's entry in `ai.analytics_queries` and return its id."""
    principal = context.principal
    assert principal is not None  # noqa: S101 - a question always has an asker
    drafted = attempts.drafted
    async with transaction(deps.sessions, context) as session:
        row = AnalyticsQueryRow(
            id=session_ids(session).new(),
            created_at=session_clock(session).now(),
            user_id=principal.user_id,
            channel=channel,
            run_id=context.run_id,
            question=attempts.question,
            status=status,
            attempts=attempts.count,
            sql=attempts.sql,
            first_sql=attempts.first_sql if attempts.count == MAX_ATTEMPTS else None,
            rejections=attempts.rejections,
            chart=None if chart is None else chart.model_dump(mode="json"),
            row_count=None if result is None else result.row_count,
            elapsed_ms=None if result is None else result.elapsed_ms,
            flags=sorted(flag.value for flag in attempts.flags),
            model=None if drafted is None else drafted.model,
            prompt_id=None if drafted is None else SQL_PROMPT,
            prompt_version=None if drafted is None else SQL_PROMPT_VERSION,
            request_sha256=None if drafted is None else drafted.request_sha256,
            source=None if drafted is None else _source(drafted),
        )
        session.add(row)
        await session.flush()
        return row.id


def _source(drafted: SqlOutcome) -> RecordSource:
    if drafted.source is not None:
        return drafted.source
    return (
        RecordSource.FAKE if drafted.model.startswith(FAKE_PROVIDER_PREFIX) else RecordSource.LIVE
    )


def _rejected_problem(attempts: _Attempts) -> str:
    """Return why the last statement was refused, or the model's own words when it wrote none."""
    if attempts.sql is None and attempts.explanation:
        return attempts.explanation
    if attempts.rejections:
        detail: str = attempts.rejections[-1]["detail"]
        return detail
    return FAILED


def _sql_problem(error: ExecutionError) -> str:
    if error.kind is ExecutionFailure.DENIED:
        return "The statement asked for data you may not read."
    return f"The statement failed twice; the database said: {error.detail}"
