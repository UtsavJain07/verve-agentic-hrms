"""The prebuilt dashboards: fixed SQL over the analytics views, run like any other question.

Each dashboard's statement is built from today's date, validated and run for the viewer like an
asked question, with no model call: headcount by month (the last 12 complete months), leavers by
department (the last four complete quarters), leave days by month and type (the last 6 complete
months), office, work-from-home and leave days by month (the last 3 complete months), the hiring
funnel of open jobs and, for HR only, gross pay and the employer's cost by month (the last 12
complete months). A dashboard whose statement the viewer's role may not run is left out.
"""

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.analytics.catalogue import Catalogue, ColumnUnit
from verve.ai.analytics.charts import ChartSpec, ChartType, check_chart
from verve.ai.analytics.execute import ExecutionError, ResultSet, run_validated
from verve.ai.analytics.validate import SqlRejection, validate_sql
from verve.ai.text.dates import DateRange, complete_months, complete_quarters
from verve.core.context import RequestContext
from verve.core.security import Role

ASKERS: Final = frozenset({Role.HR, Role.ADMIN, Role.MANAGER})
NOT_AVAILABLE: Final = "This dashboard is not available right now."


class DashboardName(StrEnum):
    """A prebuilt dashboard."""

    HEADCOUNT = "headcount"
    ATTRITION = "attrition"
    LEAVE_UTILISATION = "leave_utilisation"
    ATTENDANCE = "attendance"
    HIRING_FUNNEL = "hiring_funnel"
    PAYROLL_COST = "payroll_cost"


@dataclass(frozen=True, slots=True)
class PrebuiltDashboard:
    """A prebuilt dashboard.

    Attributes:
        name: Its name.
        title: Its title.
        roles: The roles that see it.
        sql: Builds its statement from today's date.
        chart: How it is drawn.
    """

    name: DashboardName
    title: str
    roles: frozenset[Role]
    sql: Callable[[dt.date], str]
    chart: ChartSpec


@dataclass(frozen=True, slots=True)
class DashboardRun:
    """A dashboard run for one viewer.

    Attributes:
        dashboard: The dashboard.
        sql: The statement that ran.
        chart: How it is drawn, checked against the rows.
        result: The rows, when it ran.
        problem: Why there are no rows, when it did not.
        views: The views it read.
    """

    dashboard: PrebuiltDashboard
    sql: str
    chart: ChartSpec
    result: ResultSet | None
    problem: str | None
    views: tuple[str, ...] = ()


def _between(column: str, days: DateRange) -> str:
    after = days.end + dt.timedelta(days=1)
    return f"{column} >= DATE '{days.start.isoformat()}' AND {column} < DATE '{after.isoformat()}'"


def _quarters(today: dt.date) -> DateRange:
    quarters = complete_quarters(today, 4)
    return DateRange(quarters[-1].start, quarters[0].end)


def _headcount(today: dt.date) -> str:
    return (
        "SELECT month, sum(headcount) AS headcount FROM analytics.headcount_monthly "  # noqa: S608 - dates from the clock
        f"WHERE {_between('month', complete_months(today, 12))} GROUP BY month ORDER BY month"
    )


def _attrition(today: dt.date) -> str:
    return (
        "SELECT department, sum(leavers) AS leavers FROM analytics.attrition_monthly "  # noqa: S608 - dates from the clock
        f"WHERE {_between('month', _quarters(today))} GROUP BY department "
        "ORDER BY leavers DESC, department"
    )


def _leave(today: dt.date) -> str:
    return (
        "SELECT date_trunc('month', day)::date AS month, leave_type, sum(amount) AS days "  # noqa: S608 - dates from the clock
        f"FROM analytics.leave_daily WHERE {_between('day', complete_months(today, 6))} "
        "GROUP BY 1, leave_type ORDER BY 1, leave_type"
    )


def _attendance(today: dt.date) -> str:
    months = complete_months(today, 3)
    return (
        "SELECT date_trunc('month', work_date)::date AS month, mode AS kind, "  # noqa: S608 - dates from the clock
        "count(*)::numeric AS days FROM analytics.attendance_daily "
        f"WHERE mode IS NOT NULL AND {_between('work_date', months)} GROUP BY 1, mode "
        "UNION ALL "
        "SELECT date_trunc('month', day)::date AS month, 'leave' AS kind, sum(amount) AS days "
        f"FROM analytics.leave_daily WHERE {_between('day', months)} GROUP BY 1 "
        "ORDER BY 1, 2"
    )


def _funnel(today: dt.date) -> str:
    del today
    return (
        "SELECT stage, sum(reached) AS applications FROM analytics.hiring_funnel "
        "WHERE requisition_status = 'open' GROUP BY stage, stage_order ORDER BY stage_order"
    )


def _payroll(today: dt.date) -> str:
    return (
        "SELECT month, sum(gross) AS gross, sum(employer) AS employer "  # noqa: S608 - dates from the clock
        f"FROM analytics.payroll_monthly WHERE {_between('month', complete_months(today, 12))} "
        "GROUP BY month ORDER BY month"
    )


PREBUILT: Final[tuple[PrebuiltDashboard, ...]] = (
    PrebuiltDashboard(
        name=DashboardName.HEADCOUNT,
        title="Headcount by month",
        roles=ASKERS,
        sql=_headcount,
        chart=ChartSpec(
            type=ChartType.LINE,
            title="Headcount by month",
            x="month",
            y=["headcount"],
            unit=ColumnUnit.COUNT.value,
        ),
    ),
    PrebuiltDashboard(
        name=DashboardName.ATTRITION,
        title="Leavers by department, last four quarters",
        roles=ASKERS,
        sql=_attrition,
        chart=ChartSpec(
            type=ChartType.BAR,
            title="Leavers by department, last four quarters",
            x="department",
            y=["leavers"],
            unit=ColumnUnit.COUNT.value,
        ),
    ),
    PrebuiltDashboard(
        name=DashboardName.LEAVE_UTILISATION,
        title="Leave days by month and type",
        roles=ASKERS,
        sql=_leave,
        chart=ChartSpec(
            type=ChartType.STACKED_BAR,
            title="Leave days by month and type",
            x="month",
            y=["days"],
            series="leave_type",
            unit=ColumnUnit.DAYS.value,
        ),
    ),
    PrebuiltDashboard(
        name=DashboardName.ATTENDANCE,
        title="Office, work-from-home and leave days by month",
        roles=ASKERS,
        sql=_attendance,
        chart=ChartSpec(
            type=ChartType.STACKED_BAR,
            title="Office, work-from-home and leave days by month",
            x="month",
            y=["days"],
            series="kind",
            unit=ColumnUnit.DAYS.value,
        ),
    ),
    PrebuiltDashboard(
        name=DashboardName.HIRING_FUNNEL,
        title="Hiring funnel, open jobs",
        roles=ASKERS,
        sql=_funnel,
        chart=ChartSpec(
            type=ChartType.BAR,
            title="Hiring funnel, open jobs",
            x="stage",
            y=["applications"],
            unit=ColumnUnit.COUNT.value,
        ),
    ),
    PrebuiltDashboard(
        name=DashboardName.PAYROLL_COST,
        title="Payroll cost by month",
        roles=frozenset({Role.HR}),
        sql=_payroll,
        chart=ChartSpec(
            type=ChartType.LINE,
            title="Payroll cost by month",
            x="month",
            y=["gross", "employer"],
            unit=ColumnUnit.INR.value,
        ),
    ),
)


def dashboards_for(role: Role) -> tuple[PrebuiltDashboard, ...]:
    """Return the dashboards `role` sees, in their order."""
    return tuple(dashboard for dashboard in PREBUILT if role in dashboard.roles)


def dashboard_named(name: DashboardName) -> PrebuiltDashboard:
    """Return the dashboard of that name."""
    return next(dashboard for dashboard in PREBUILT if dashboard.name is name)


async def run_dashboard(
    sessions: async_sessionmaker[AsyncSession],
    catalogue: Catalogue,
    context: RequestContext,
    dashboard: PrebuiltDashboard,
    *,
    today: dt.date,
) -> DashboardRun:
    """Validate and run one dashboard's statement for `context`, as an asked question's would be.

    Args:
        sessions: The analytics session factory.
        catalogue: The catalogue the statement is checked against.
        context: Who views it.
        dashboard: The dashboard.
        today: The business date its periods count back from.

    Returns:
        The run: its rows and checked chart, or why it has none.
    """
    sql = dashboard.sql(today)
    role = context.principal.role if context.principal is not None else None
    checked = None if role is None else validate_sql(sql, catalogue, role=role)
    if checked is None or isinstance(checked, SqlRejection):
        return DashboardRun(dashboard, sql, dashboard.chart, None, NOT_AVAILABLE)
    try:
        result = await run_validated(sessions, context, checked, today=today)
    except ExecutionError:
        return DashboardRun(dashboard, checked.sql, dashboard.chart, None, NOT_AVAILABLE)
    chart = check_chart(dashboard.chart, result.columns, result.rows)
    return DashboardRun(dashboard, checked.sql, chart, result, None, checked.views)
