"""The chart of an analytics answer: what the model may propose and what code lets through.

`ChartSpec` is the shape the API, Vera's `chart` event and the pins share. `check_chart` keeps a
proposed chart only when the result can be drawn that way (the named columns exist, the measures
are numbers, the row and category counts fit the type); otherwise the answer is shown as a table,
with the reason.
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

MAX_TITLE: Final = 80
MAX_MEASURES: Final = 4
MAX_BAR_CATEGORIES: Final = 30
MAX_LINE_POINTS: Final = 400
MIN_LINE_ROWS: Final = 2

type ResultCell = str | int | float | bool | None


class ChartType(StrEnum):
    """How an answer is drawn."""

    KPI = "kpi"
    BAR = "bar"
    LINE = "line"
    AREA = "area"
    STACKED_BAR = "stacked_bar"
    PIE = "pie"
    TABLE = "table"


class ColumnKind(StrEnum):
    """What a result column holds."""

    NUMBER = "number"
    TEXT = "text"
    DATE = "date"
    BOOLEAN = "boolean"


class ResultColumn(BaseModel):
    """A column of an answer's result.

    Attributes:
        name: The column's name, as the SQL named it.
        kind: What it holds.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    kind: ColumnKind


class ChartDraft(BaseModel):
    """The chart the model proposes beside its SQL.

    Attributes:
        type: How to draw the answer.
        title: The chart's title.
        x: The category or time column, if the type has one.
        y: The measured columns, one to four.
        series: The column that splits the measure into series, if any.
        unit: The measure's unit, if the model names one.
    """

    model_config = ConfigDict(extra="forbid")

    type: ChartType
    title: str = Field(max_length=MAX_TITLE)
    x: str | None = None
    y: list[str] = Field(min_length=1, max_length=MAX_MEASURES)
    series: str | None = None
    unit: str | None = None


class ChartSpec(BaseModel):
    """The chart an answer is drawn with, after code checked it.

    Attributes:
        type: How to draw the answer.
        title: The chart's title.
        x: The category or time column, if the type has one.
        y: The measured columns, at most four.
        series: The column that splits the measure into series, if any.
        unit: The measure's unit, from the model or the catalogue.
        fallback_reason: Why the proposed chart became a table, when it did.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: ChartType
    title: str = Field(max_length=MAX_TITLE)
    x: str | None = None
    y: list[str] = Field(default_factory=list, max_length=MAX_MEASURES)
    series: str | None = None
    unit: str | None = None
    fallback_reason: str | None = None


def spec_from_draft(draft: ChartDraft, *, unit: str | None = None) -> ChartSpec:
    """Return the chart a draft proposes, with `unit` when the draft names none."""
    return ChartSpec(
        type=draft.type,
        title=draft.title,
        x=draft.x,
        y=list(draft.y),
        series=draft.series,
        unit=draft.unit or unit,
    )


def check_chart(
    spec: ChartSpec, columns: Sequence[ResultColumn], rows: Sequence[Sequence[ResultCell]]
) -> ChartSpec:
    """Return the chart to draw: the proposed one when the result fits it, else a table.

    The rules: every named column exists; the measures (`y`) are numbers and not `x`; a `kpi` is
    one row and one measure without `x`; a `bar` has a text or date `x` and at most 30
    categories; a `line` or `area` has a date or number `x`, at least 2 rows and at most 400
    points a series; a `stacked_bar` has a text or date `x`, a text `series` and one measure; a
    `pie` has a text `x`, one measure, no negative value and a positive total. The browser draws
    a chart with more than eight series or slices as its table, with the reason. A `table` fits
    anything.

    Args:
        spec: The proposed chart.
        columns: The result's columns.
        rows: The result's rows.

    Returns:
        The chart, or a table with the reason the proposed one did not fit.
    """
    if spec.type is ChartType.TABLE:
        return spec
    reason = _misfit(spec, columns, rows)
    if reason is None:
        return spec
    return ChartSpec(type=ChartType.TABLE, title=spec.title, unit=spec.unit, fallback_reason=reason)


def _misfit(  # noqa: PLR0911 - one return per rule
    spec: ChartSpec, columns: Sequence[ResultColumn], rows: Sequence[Sequence[ResultCell]]
) -> str | None:
    """Return why the result cannot be drawn as `spec`, or `None` when it can."""
    kinds = {column.name: column.kind for column in columns}
    named = [name for name in (spec.x, spec.series, *spec.y) if name is not None]
    missing = [name for name in named if name not in kinds]
    if missing:
        return f"The result has no column {missing[0]}."
    if not spec.y:
        return "The chart names no measure."
    if spec.x in spec.y:
        return "A column cannot be both the category and the measure."
    if any(kinds[name] is not ColumnKind.NUMBER for name in spec.y):
        return "Every measure must be a number."
    if not rows:
        return "The result has no rows."
    match spec.type:
        case ChartType.KPI:
            return _kpi(spec, rows)
        case ChartType.BAR:
            return _bar(spec, kinds, columns, rows)
        case ChartType.LINE | ChartType.AREA:
            return _line(spec, kinds, columns, rows)
        case ChartType.STACKED_BAR:
            return _stacked(spec, kinds)
        case ChartType.PIE:
            return _pie(spec, kinds, columns, rows)
        case _:
            return None


def _kpi(spec: ChartSpec, rows: Sequence[Sequence[ResultCell]]) -> str | None:
    if spec.x is not None or len(spec.y) != 1:
        return "A single number has one measure and no category."
    if len(rows) != 1:
        return "A single number needs exactly one row."
    return None


def _bar(
    spec: ChartSpec,
    kinds: dict[str, ColumnKind],
    columns: Sequence[ResultColumn],
    rows: Sequence[Sequence[ResultCell]],
) -> str | None:
    if spec.x is None or kinds[spec.x] not in {ColumnKind.TEXT, ColumnKind.DATE}:
        return "A bar chart needs a text or date category."
    categories = {row[_index(columns, spec.x)] for row in rows}
    if len(categories) > MAX_BAR_CATEGORIES:
        return f"A bar chart shows at most {MAX_BAR_CATEGORIES} categories."
    return None


def _line(
    spec: ChartSpec,
    kinds: dict[str, ColumnKind],
    columns: Sequence[ResultColumn],
    rows: Sequence[Sequence[ResultCell]],
) -> str | None:
    if spec.x is None or kinds[spec.x] not in {ColumnKind.DATE, ColumnKind.NUMBER}:
        return "A line needs a date or number on its axis."
    if len(rows) < MIN_LINE_ROWS:
        return "A line needs at least two rows."
    if spec.series is None:
        points = len(rows)
    else:
        at = _index(columns, spec.series)
        per_series: dict[ResultCell, int] = {}
        for row in rows:
            per_series[row[at]] = per_series.get(row[at], 0) + 1
        points = max(per_series.values())
    if points > MAX_LINE_POINTS:
        return f"A line shows at most {MAX_LINE_POINTS} points."
    return None


def _stacked(spec: ChartSpec, kinds: dict[str, ColumnKind]) -> str | None:
    if spec.x is None or kinds[spec.x] not in {ColumnKind.TEXT, ColumnKind.DATE}:
        return "A stacked bar needs a text or date category."
    if spec.series is None or kinds[spec.series] is not ColumnKind.TEXT:
        return "A stacked bar needs a text column for its series."
    if len(spec.y) != 1:
        return "A stacked bar has one measure."
    return None


def _pie(
    spec: ChartSpec,
    kinds: dict[str, ColumnKind],
    columns: Sequence[ResultColumn],
    rows: Sequence[Sequence[ResultCell]],
) -> str | None:
    if spec.x is None or kinds[spec.x] is not ColumnKind.TEXT:
        return "A pie needs a text category."
    if len(spec.y) != 1:
        return "A pie has one measure."
    at = _index(columns, spec.y[0])
    values = [row[at] for row in rows]
    numbers = [value for value in values if isinstance(value, int | float)]
    if len(numbers) != len(values) or any(value < 0 for value in numbers):
        return "A pie's slices must all be zero or more."
    if sum(numbers) <= 0:
        return "A pie needs a total above zero."
    return None


def _index(columns: Sequence[ResultColumn], name: str) -> int:
    return next(index for index, column in enumerate(columns) if column.name == name)
