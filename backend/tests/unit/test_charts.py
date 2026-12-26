"""Chart specs: what the model proposes is kept only when the result can be drawn that way.

`check_chart` checks a proposed chart against the result's columns and rows, per type; a chart
that does not fit becomes a table with the reason.
"""

from typing import Final

import pytest
from pydantic import ValidationError

from verve.ai.analytics.charts import (
    MAX_BAR_CATEGORIES,
    MAX_LINE_POINTS,
    ChartDraft,
    ChartSpec,
    ChartType,
    ColumnKind,
    ResultCell,
    ResultColumn,
    check_chart,
    spec_from_draft,
)

DEPARTMENT: Final = ResultColumn(name="department", kind=ColumnKind.TEXT)
MONTH: Final = ResultColumn(name="month", kind=ColumnKind.DATE)
LEAVE_TYPE: Final = ResultColumn(name="leave_type", kind=ColumnKind.TEXT)
LEAVERS: Final = ResultColumn(name="leavers", kind=ColumnKind.NUMBER)
DAYS: Final = ResultColumn(name="days", kind=ColumnKind.NUMBER)
PAID: Final = ResultColumn(name="paid", kind=ColumnKind.BOOLEAN)
BY_DEPARTMENT: Final = [DEPARTMENT, LEAVERS]
DEPARTMENTS: Final[list[list[ResultCell]]] = [["Engineering", 1], ["Finance", 1]]
MONTHS: Final[list[list[ResultCell]]] = [["2026-08-01", 3], ["2026-09-01", 4]]


def spec(chart: ChartType, **parts: object) -> ChartSpec:
    return ChartSpec.model_validate({"type": chart, "title": "Leavers", **parts})


def fallback(proposed: ChartSpec, columns: list[ResultColumn], rows: list[list[ResultCell]]) -> str:
    drawn = check_chart(proposed, columns, rows)
    assert drawn.type is ChartType.TABLE, drawn
    assert drawn.title == proposed.title
    assert drawn.fallback_reason
    return drawn.fallback_reason


# Charts that fit their result.
FITTING: Final = [
    pytest.param(
        spec(ChartType.BAR, x="department", y=["leavers"]), BY_DEPARTMENT, DEPARTMENTS, id="bar"
    ),
    pytest.param(spec(ChartType.KPI, y=["leavers"]), [LEAVERS], [[2]], id="kpi"),
    pytest.param(
        spec(ChartType.LINE, x="month", y=["leavers"]), [MONTH, LEAVERS], MONTHS, id="line"
    ),
    pytest.param(
        spec(ChartType.AREA, x="month", y=["leavers"]), [MONTH, LEAVERS], MONTHS, id="area"
    ),
    pytest.param(
        spec(ChartType.STACKED_BAR, x="month", y=["days"], series="leave_type"),
        [MONTH, LEAVE_TYPE, DAYS],
        [["2026-09-01", "CL", 2], ["2026-09-01", "SL", 1.5]],
        id="stacked-bar",
    ),
    pytest.param(
        spec(ChartType.PIE, x="department", y=["leavers"]), BY_DEPARTMENT, DEPARTMENTS, id="pie"
    ),
    pytest.param(
        spec(ChartType.PIE, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        [["Engineering", 0], ["Finance", 2]],
        id="pie-with-an-empty-slice",
    ),
    pytest.param(spec(ChartType.TABLE), [PAID], [[True]], id="table-fits-anything"),
    pytest.param(
        spec(ChartType.BAR, x="month", y=["leavers", "days"]),
        [MONTH, LEAVERS, DAYS],
        [["2026-09-01", 1, 2]],
        id="bar-of-two-measures",
    ),
    pytest.param(
        spec(ChartType.BAR, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        [[f"D{n}", n] for n in range(MAX_BAR_CATEGORIES)],
        id="bar-at-its-category-limit",
    ),
]


@pytest.mark.parametrize(("proposed", "columns", "rows"), FITTING)
def test_a_chart_that_fits_its_result_is_kept(
    proposed: ChartSpec, columns: list[ResultColumn], rows: list[list[ResultCell]]
) -> None:
    assert check_chart(proposed, columns, rows) == proposed


# Charts that do not fit, and words of the reason.
MISFITS: Final = [
    pytest.param(
        spec(ChartType.BAR, x="team", y=["leavers"]),
        BY_DEPARTMENT,
        DEPARTMENTS,
        "no column team",
        id="missing-category",
    ),
    pytest.param(
        spec(ChartType.BAR, x="department", y=["exits"]),
        BY_DEPARTMENT,
        DEPARTMENTS,
        "no column exits",
        id="missing-measure",
    ),
    pytest.param(
        spec(ChartType.BAR, x="department"),
        BY_DEPARTMENT,
        DEPARTMENTS,
        "no measure",
        id="no-measure",
    ),
    pytest.param(
        spec(ChartType.BAR, x="leavers", y=["leavers"]),
        BY_DEPARTMENT,
        DEPARTMENTS,
        "both",
        id="category-is-the-measure",
    ),
    pytest.param(
        spec(ChartType.BAR, x="leavers", y=["department"]),
        BY_DEPARTMENT,
        DEPARTMENTS,
        "number",
        id="text-measure",
    ),
    pytest.param(
        spec(ChartType.BAR, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        [],
        "no rows",
        id="no-rows",
    ),
    pytest.param(
        spec(ChartType.KPI, y=["leavers"]),
        BY_DEPARTMENT,
        DEPARTMENTS,
        "exactly one row",
        id="kpi-of-two-rows",
    ),
    pytest.param(
        spec(ChartType.KPI, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        [["E", 1]],
        "no category",
        id="kpi-with-a-category",
    ),
    pytest.param(
        spec(ChartType.BAR, y=["leavers"]),
        BY_DEPARTMENT,
        DEPARTMENTS,
        "category",
        id="bar-without-a-category",
    ),
    pytest.param(
        spec(ChartType.BAR, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        [[f"D{n}", n] for n in range(MAX_BAR_CATEGORIES + 1)],
        f"at most {MAX_BAR_CATEGORIES}",
        id="bar-of-too-many-categories",
    ),
    pytest.param(
        spec(ChartType.LINE, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        DEPARTMENTS,
        "date or number",
        id="line-over-text",
    ),
    pytest.param(
        spec(ChartType.LINE, x="month", y=["leavers"]),
        [MONTH, LEAVERS],
        MONTHS[:1],
        "two rows",
        id="line-of-one-row",
    ),
    pytest.param(
        spec(ChartType.LINE, x="month", y=["leavers"]),
        [MONTH, LEAVERS],
        [[f"2026-01-{n:03d}", n] for n in range(MAX_LINE_POINTS + 1)],
        f"at most {MAX_LINE_POINTS}",
        id="line-of-too-many-points",
    ),
    pytest.param(
        spec(ChartType.STACKED_BAR, x="month", y=["days"]),
        [MONTH, LEAVE_TYPE, DAYS],
        [["2026-09-01", "CL", 2]],
        "series",
        id="stacked-without-a-series",
    ),
    pytest.param(
        spec(ChartType.STACKED_BAR, x="month", y=["days"], series="month"),
        [MONTH, DAYS],
        [["2026-09-01", 2]],
        "text column",
        id="stacked-by-a-date",
    ),
    pytest.param(
        spec(ChartType.STACKED_BAR, x="month", y=["days", "leavers"], series="leave_type"),
        [MONTH, LEAVE_TYPE, DAYS, LEAVERS],
        [["2026-09-01", "CL", 2, 1]],
        "one measure",
        id="stacked-of-two-measures",
    ),
    pytest.param(
        spec(ChartType.PIE, x="month", y=["leavers"]),
        [MONTH, LEAVERS],
        MONTHS,
        "text category",
        id="pie-over-dates",
    ),
    pytest.param(
        spec(ChartType.PIE, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        [["Engineering", -1], ["Finance", 2]],
        "zero or more",
        id="pie-with-a-negative-slice",
    ),
    pytest.param(
        spec(ChartType.PIE, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        [["Engineering", 0], ["Finance", 0]],
        "above zero",
        id="pie-of-nothing",
    ),
    pytest.param(
        spec(ChartType.PIE, x="department", y=["leavers"]),
        BY_DEPARTMENT,
        [["Engineering", None], ["Finance", 2]],
        "zero or more",
        id="pie-with-an-empty-value",
    ),
]


@pytest.mark.parametrize(("proposed", "columns", "rows", "words"), MISFITS)
def test_a_chart_that_does_not_fit_falls_back_to_a_table_with_the_reason(
    proposed: ChartSpec, columns: list[ResultColumn], rows: list[list[ResultCell]], words: str
) -> None:
    assert words in fallback(proposed, columns, rows)


def test_the_fallback_keeps_the_unit() -> None:
    proposed = spec(ChartType.KPI, y=["leavers"], unit="count")

    drawn = check_chart(proposed, BY_DEPARTMENT, DEPARTMENTS)

    assert (drawn.type, drawn.unit, drawn.x, drawn.y) == (ChartType.TABLE, "count", None, [])


def test_a_draft_becomes_a_spec_with_the_catalogue_s_unit_when_it_names_none() -> None:
    draft = ChartDraft(type=ChartType.BAR, title="Leavers", x="department", y=["leavers"])
    named = draft.model_copy(update={"unit": "people"})

    assert spec_from_draft(draft, unit="count").unit == "count"
    assert spec_from_draft(named, unit="count").unit == "people"
    assert spec_from_draft(draft).model_dump() == {
        "type": ChartType.BAR,
        "title": "Leavers",
        "x": "department",
        "y": ["leavers"],
        "series": None,
        "unit": None,
        "fallback_reason": None,
    }


@pytest.mark.parametrize(
    "parts",
    [
        {"type": "donut", "title": "Leavers", "y": ["leavers"]},
        {"type": "bar", "title": "x" * 81, "y": ["leavers"]},
        {"type": "bar", "title": "Leavers", "y": ["a", "b", "c", "d", "e"]},
        {"type": "bar", "title": "Leavers", "y": ["leavers"], "colour": "red"},
    ],
)
def test_a_spec_outside_the_schema_is_refused(parts: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ChartSpec.model_validate(parts)


def test_a_draft_names_one_to_four_measures() -> None:
    with pytest.raises(ValidationError):
        ChartDraft(type=ChartType.BAR, title="Leavers", x="department", y=[])
