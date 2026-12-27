"""The analytics tools: a question answered from the analytics views, and a prebuilt dashboard.

`ask_data` answers a question as Ask your data does, inside the run's budget (its SQL call is the
run's too), and returns the SQL, the explanation, the chart and the first rows; `get_dashboard`
returns a prebuilt dashboard's data without a model call. Both read through the asker's scope,
on the unpooled analytics sessions. A result reads as one line a row, such as "Engineering: 1
leaver", at most 20 of them; one that read `payroll_monthly` is sensitive.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Final

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.analytics.answer import SENSITIVE_VIEWS, AnalyticsDeps
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.charts import ChartSpec, ColumnKind, ResultCell, ResultColumn
from verve.ai.analytics.dashboards import (
    DashboardName,
    dashboard_named,
    dashboards_for,
    run_dashboard,
)
from verve.ai.analytics.models import AnalyticsQueryChannel
from verve.ai.text.dates import quarter_label
from verve.ai.tools.base import (
    Effect,
    Scope,
    Specialist,
    ToolArgs,
    ToolContext,
    ToolError,
    ToolErrorKind,
    ToolOutput,
)
from verve.ai.tools.registry import tool
from verve.ai.tools.render import human_date, month_label, number, rupees
from verve.core.permissions import Permission
from verve.modules.analytics import service

MAX_TOOL_ROWS: Final = 50
MAX_TEXT_ROWS: Final = 20
RUPEE_UNIT: Final = "inr"
UNAVAILABLE: Final = "The analytics data is not available right now."
NOT_YOURS: Final = "That dashboard is not available to you."
LABEL_SEPARATOR: Final = ", "
YES: Final = "yes"
NO: Final = "no"
EMPTY: Final = "none"


class AskDataArgs(ToolArgs):
    """The arguments of `ask_data`."""

    question: str = Field(
        min_length=1,
        max_length=500,
        description="The question about the company's people data, as a person would ask it.",
    )


class GetDashboardArgs(ToolArgs):
    """The arguments of `get_dashboard`."""

    name: DashboardName = Field(description="The prebuilt dashboard.")


class AnalyticsToolResult(ToolOutput):
    """An analytics answer, as the model reads it.

    Attributes:
        question: The question, or the dashboard's title.
        sql: The statement that ran.
        explanation: What it does, in plain words.
        chart: How the answer is drawn.
        columns: The result's columns.
        rows: The first rows, at most 50.
        row_count: How many rows the statement returned.
        views: The analytics views it read.
    """

    question: str
    sql: str
    explanation: str
    chart: ChartSpec
    columns: list[ResultColumn]
    rows: list[list[ResultCell]] = Field(max_length=MAX_TOOL_ROWS)
    row_count: int
    views: list[str] = Field(default_factory=list)

    def fact_lines(self) -> list[str]:
        """One line per row, such as "Engineering: 1 leaver", at most 20."""
        lines = [row_line(self.columns, row, self.chart) for row in self.rows[:MAX_TEXT_ROWS]]
        if lines and self.row_count > len(lines):
            lines.append(f"The first {len(lines)} of {self.row_count} rows.")
        return lines

    def is_sensitive(self) -> bool:
        """Whether it read pay data (`payroll_monthly`)."""
        return not SENSITIVE_VIEWS.isdisjoint(self.views)


@tool(
    name="ask_data",
    specialist=Specialist.ANALYTICS,
    permission=Permission.ANALYTICS_QUERY,
    effect=Effect.READ,
    scope=Scope.ANALYTICS_READ,
)
async def ask_data(ctx: ToolContext, args: AskDataArgs) -> AnalyticsToolResult:
    """Answer a question about counts, trends and rates from the analytics views, with a chart."""
    outcome = await service.answer(
        _deps(ctx),
        ctx.context,
        args.question,
        # The assistant's calls are logged as `agent`, an MCP client's as `mcp`.
        channel=AnalyticsQueryChannel(ctx.context.channel),
        run_id=ctx.run_id,
        run_budget=ctx.run_budget,
    )
    if outcome.sql is None or outcome.chart is None:
        raise ToolError(ToolErrorKind.DOMAIN, UNAVAILABLE)
    return AnalyticsToolResult(
        question=outcome.question,
        sql=outcome.sql,
        explanation=outcome.explanation or "",
        chart=outcome.chart,
        columns=list(outcome.columns),
        rows=[list(row) for row in outcome.rows[:MAX_TOOL_ROWS]],
        row_count=outcome.row_count,
        views=list(outcome.views),
    )


@tool(
    name="get_dashboard",
    specialist=Specialist.ANALYTICS,
    permission=Permission.ANALYTICS_QUERY,
    effect=Effect.READ,
    scope=Scope.ANALYTICS_READ,
)
async def get_dashboard(ctx: ToolContext, args: GetDashboardArgs) -> AnalyticsToolResult:
    """Return a prebuilt dashboard's data for the asker."""
    dashboard = dashboard_named(args.name)
    if dashboard not in dashboards_for(ctx.principal.role):
        raise ToolError(ToolErrorKind.NOT_PERMITTED, NOT_YOURS)
    ran = await run_dashboard(
        _analytics_sessions(ctx), Catalogue.load(), ctx.context, dashboard, today=ctx.today
    )
    if ran.result is None:
        raise ToolError(ToolErrorKind.DOMAIN, ran.problem or UNAVAILABLE)
    return AnalyticsToolResult(
        question=dashboard.title,
        sql=ran.sql,
        explanation=f"The prebuilt {dashboard.title} dashboard.",
        chart=ran.chart,
        columns=list(ran.result.columns),
        rows=[list(row) for row in ran.result.rows[:MAX_TOOL_ROWS]],
        row_count=ran.result.row_count,
        views=list(ran.views),
    )


def row_line(columns: Sequence[ResultColumn], row: Sequence[ResultCell], chart: ChartSpec) -> str:
    """Return a row as one line: its labels, then each measure with its column's name.

    "Engineering: 1 leaver", "September 2026, CL: 3 days"; a row of one number reads
    "headcount: 42", and an amount in rupees "Engineering: ₹12,34,567 gross".
    """
    labels: list[str] = []
    measures: list[tuple[str, str | None]] = []
    for column, cell in zip(columns, row, strict=False):
        if column.kind is ColumnKind.NUMBER and not isinstance(cell, bool | str):
            measures.append((column.name, None if cell is None else _amount(cell, column, chart)))
        else:
            labels.append(_label(column, cell))
    label = LABEL_SEPARATOR.join(labels)
    if not measures:
        return label
    if not label and len(measures) == 1:
        name, value = measures[0]
        return f"{_words(name)}: {value or EMPTY}"
    said = LABEL_SEPARATOR.join(_measure(name, value) for name, value in measures)
    return f"{label}: {said}" if label else said


def _amount(cell: int | float, column: ResultColumn, chart: ChartSpec) -> str:
    value = Decimal(str(cell))
    if chart.unit == RUPEE_UNIT and column.name in chart.y:
        return rupees(value)
    return number(value)


def _measure(name: str, value: str | None) -> str:
    noun = _noun(name, value)
    return f"no {noun}" if value is None else f"{value} {noun}"


def _words(name: str) -> str:
    """Return a column's name as words: `headcount_start` reads "headcount start"."""
    return " ".join(name.replace("_", " ").split())


def _noun(name: str, value: str | None) -> str:
    """Return a column's name as words, singular when its value is exactly one."""
    words = _words(name)
    if value == "1" and words.endswith("s") and not words.endswith("ss"):
        return words[:-1]
    return words


def _label(column: ResultColumn, cell: ResultCell) -> str:
    if cell is None:
        return EMPTY
    if isinstance(cell, bool):
        return YES if cell else NO
    text = str(cell)
    if column.kind is ColumnKind.DATE:
        return _date_label(column.name, text)
    return " ".join(text.split())


def _date_label(name: str, text: str) -> str:
    """Return a date as its quarter or month in such a column, else as "Thu 29 Oct 2026"."""
    try:
        day = date.fromisoformat(text[:10])
    except ValueError:
        return text
    if "quarter" in name:
        return quarter_label(day)
    if "month" in name:
        return month_label(f"{day.year}-{day.month:02d}")
    return human_date(day)


def _analytics_sessions(ctx: ToolContext) -> async_sessionmaker[AsyncSession]:
    if ctx.analytics_sessions is None:
        raise ToolError(ToolErrorKind.DOMAIN, UNAVAILABLE)
    return ctx.analytics_sessions


def _deps(ctx: ToolContext) -> AnalyticsDeps:
    return AnalyticsDeps(
        sessions=ctx.sessions,
        analytics_sessions=_analytics_sessions(ctx),
        gateway=ctx.gateway,
        clock=ctx.clock,
        catalogue=Catalogue.load(),
    )
