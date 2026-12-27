"""The shapes of Ask your data: what the model may draft, and what code lets run.

The model's SQL and chart are read only through these shapes, and the validator stands between
the SQL and the database: a statement that writes, calls a server function or reads outside the
analytics views is never accepted.
"""

from typing import Any, Final

import pytest
from pydantic import ValidationError

from verve.ai.analytics.answer import CHANNELS
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.charts import ChartDraft, ChartSpec, ChartType, ColumnKind, ResultColumn
from verve.ai.analytics.dashboards import PREBUILT, DashboardName
from verve.ai.analytics.generate import SqlDraft
from verve.ai.analytics.models import AnalyticsQueryChannel
from verve.ai.analytics.validate import SqlRejection, validate_sql
from verve.ai.tools.analytics import AnalyticsToolResult, AskDataArgs
from verve.core.security import Role

CHART: Final[dict[str, Any]] = {
    "type": "bar",
    "title": "Leavers by department",
    "x": "department",
    "y": ["leavers"],
}
NEVER_ACCEPTED: Final = (
    "DELETE FROM app.users",
    "UPDATE analytics.headcount_monthly SET headcount = 0",
    "SELECT pg_sleep(10)",
    "SELECT set_config('app.role', 'hr', true)",
    "SELECT * FROM app.employee_private",
    "SELECT 1; SELECT 2",
    "COPY (SELECT 1) TO PROGRAM 'true'",
)


@pytest.mark.parametrize("sql", NEVER_ACCEPTED)
@pytest.mark.parametrize("role", [Role.MANAGER, Role.HR, Role.ADMIN])
def test_statements_that_write_call_the_server_or_leave_the_views_are_rejected(
    sql: str, role: Role
) -> None:
    verdict = validate_sql(sql, Catalogue.load(), role=role)

    assert isinstance(verdict, SqlRejection)
    assert verdict.reason
    assert verdict.detail


def test_a_drafted_statement_comes_with_a_chart_and_an_explanation() -> None:
    draft = SqlDraft.model_validate(
        {"sql": "SELECT 1", "chart": CHART, "explanation": "Counts leavers by department."}
    )

    assert draft.chart.type is ChartType.BAR
    assert (
        SqlDraft.model_validate({"sql": "", "chart": CHART, "explanation": "None fits."}).sql == ""
    )


@pytest.mark.parametrize(
    "change",
    [
        {"sql": "x" * 4001},
        {"explanation": "x" * 601},
        {"chart": CHART | {"y": []}},
        {"chart": CHART | {"y": ["a", "b", "c", "d", "e"]}},
        {"chart": CHART | {"title": "x" * 81}},
        {"chart": CHART | {"type": "donut"}},
        {"dialect": "postgres"},
    ],
)
def test_a_draft_refuses_what_breaks_its_shape(change: dict[str, Any]) -> None:
    document = {"sql": "SELECT 1", "chart": CHART, "explanation": "Counts."} | change

    with pytest.raises(ValidationError):
        SqlDraft.model_validate(document)


def test_a_table_needs_no_measure_and_says_why_it_replaced_a_chart() -> None:
    table = ChartSpec(type=ChartType.TABLE, title="Leavers", fallback_reason="Too many categories.")

    assert table.y == []
    assert ChartDraft.model_validate(CHART).y == ["leavers"]


def test_the_prebuilt_dashboards_are_among_the_known_ones() -> None:
    assert {dashboard.name for dashboard in PREBUILT} <= set(DashboardName)
    assert [name.value for name in DashboardName] == [
        "headcount",
        "attrition",
        "leave_utilisation",
        "attendance",
        "hiring_funnel",
        "payroll_cost",
    ]


def test_vera_sees_at_most_fifty_rows_of_an_answer() -> None:
    columns = [ResultColumn(name="department", kind=ColumnKind.TEXT)]
    document = {
        "question": "Leavers by department",
        "sql": "SELECT 1",
        "explanation": "Counts.",
        "chart": ChartSpec(type=ChartType.TABLE, title="Leavers"),
        "columns": columns,
        "row_count": 51,
    }

    assert len(AnalyticsToolResult(**document, rows=[["Sales"]] * 50).rows) == 50
    with pytest.raises(ValidationError):
        AnalyticsToolResult(**document, rows=[["Sales"]] * 51)


@pytest.mark.parametrize("question", ["", "x" * 501])
def test_vera_asks_one_to_five_hundred_characters(question: str) -> None:
    assert AskDataArgs(question="x" * 500).question == "x" * 500
    with pytest.raises(ValidationError):
        AskDataArgs(question=question)


def test_every_place_a_question_comes_from_has_a_request_channel() -> None:
    assert set(CHANNELS) == set(AnalyticsQueryChannel)
