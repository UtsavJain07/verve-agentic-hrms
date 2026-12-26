"""How an analytics tool's result reads: one line a row, at most 20, and pay marked sensitive."""

from typing import Final

import pytest

from verve.ai.analytics.charts import ChartSpec, ChartType, ColumnKind, ResultCell, ResultColumn
from verve.ai.tools.analytics import MAX_TEXT_ROWS, AnalyticsToolResult, row_line
from verve.ai.tools.render import facts

DEPARTMENT: Final = ResultColumn(name="department", kind=ColumnKind.TEXT)
MONTH: Final = ResultColumn(name="month", kind=ColumnKind.DATE)
LEAVE_TYPE: Final = ResultColumn(name="leave_type", kind=ColumnKind.TEXT)
LEAVERS: Final = ResultColumn(name="leavers", kind=ColumnKind.NUMBER)
DAYS: Final = ResultColumn(name="days", kind=ColumnKind.NUMBER)
GROSS: Final = ResultColumn(name="gross", kind=ColumnKind.NUMBER)
BAR: Final = ChartSpec(type=ChartType.BAR, title="Leavers", x="department", y=["leavers"])


def result(
    columns: list[ResultColumn],
    rows: list[list[ResultCell]],
    *,
    chart: ChartSpec = BAR,
    row_count: int | None = None,
    views: tuple[str, ...] = ("attrition_monthly",),
) -> AnalyticsToolResult:
    return AnalyticsToolResult(
        question="Attrition by department, last two quarters",
        sql="SELECT 1",
        explanation="Leavers by department.",
        chart=chart,
        columns=columns,
        rows=rows,
        row_count=len(rows) if row_count is None else row_count,
        views=list(views),
    )


def test_each_row_reads_as_its_labels_then_its_measures() -> None:
    read = result([DEPARTMENT, LEAVERS], [["Engineering", 1], ["Finance", 2]])

    assert read.fact_lines() == ["Engineering: 1 leaver", "Finance: 2 leavers"]


@pytest.mark.parametrize(
    ("columns", "row", "chart", "line"),
    [
        ([LEAVERS], [2], BAR, "leavers: 2"),
        ([LEAVERS], [1], BAR, "leavers: 1"),
        (
            [MONTH, LEAVE_TYPE, DAYS],
            ["2026-09-01", "CL", 1.5],
            BAR,
            "September 2026, CL: 1.5 days",
        ),
        (
            [DEPARTMENT, GROSS],
            ["Engineering", 1234567.5],
            ChartSpec(type=ChartType.BAR, title="Pay", x="department", y=["gross"], unit="inr"),
            "Engineering: ₹12,34,567.50 gross",
        ),
        ([DEPARTMENT, LEAVERS], ["Engineering", None], BAR, "Engineering: no leavers"),
        ([DEPARTMENT, LEAVERS, DAYS], ["Sales", 1, 3], BAR, "Sales: 1 leaver, 3 days"),
        ([DEPARTMENT], [None], BAR, "none"),
        (
            [ResultColumn(name="day", kind=ColumnKind.DATE), DAYS],
            ["2026-10-29", 1],
            BAR,
            "Thu 29 Oct 2026: 1 day",
        ),
        (
            [ResultColumn(name="paid", kind=ColumnKind.BOOLEAN), DAYS],
            [True, 4],
            BAR,
            "yes: 4 days",
        ),
    ],
)
def test_a_row_reads_as_one_line(
    columns: list[ResultColumn], row: list[ResultCell], chart: ChartSpec, line: str
) -> None:
    assert row_line(columns, row, chart) == line


def test_at_most_twenty_rows_are_read_and_the_rest_counted() -> None:
    rows: list[list[ResultCell]] = [[f"D{n:02d}", n] for n in range(30)]
    read = result([DEPARTMENT, LEAVERS], rows, row_count=120)

    lines = read.fact_lines()

    assert len(lines) == MAX_TEXT_ROWS + 1
    assert lines[-1] == f"The first {MAX_TEXT_ROWS} of 120 rows."


def test_no_rows_read_as_nothing() -> None:
    assert result([DEPARTMENT, LEAVERS], []).fact_lines() == []


def test_every_line_s_numbers_are_facts_an_answer_may_cite() -> None:
    read = result([DEPARTMENT, LEAVERS], [["Engineering", 1], ["Finance", 2]])

    found = facts(read.fact_lines())

    assert [[float(number) for number in fact.numbers] for fact in found] == [[1.0], [2.0]]


def test_only_a_result_that_read_payroll_is_sensitive() -> None:
    assert not result([LEAVERS], [[1]]).is_sensitive()
    assert result([GROSS], [[1]], views=("payroll_monthly",)).is_sensitive()
    assert result([GROSS], [[1]], views=("employees_dim", "payroll_monthly")).is_sensitive()
