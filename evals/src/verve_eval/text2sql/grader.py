"""Grading an answer: are its rows the gold's rows, whatever its columns are called?

An answer is correct when its result holds the gold result's values:

- **columns** are matched by their values, not their names: each gold column is matched to a
  predicted column holding the same values (as a multiset), and the answer may carry at most two
  columns the gold has not, such as a count beside a share;
- **rows** are then compared on the matched columns: as multisets, or in order when the question's
  answer is ordered, such as a trend by month;
- **numbers** are equal within 0.01 plus 0.1% of the gold value, so a rate rounded to four places
  or a sum the database added in another order still matches; text, dates and booleans must be
  equal, a timestamp at midnight (in its own offset) being equal to its date.

The grade says why an answer is wrong, so a report can show what to look at first.
"""

import datetime as dt
import itertools
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from verve.ai.analytics.charts import ResultCell

ABSOLUTE_TOLERANCE: Final = 0.01
RELATIVE_TOLERANCE: Final = 0.001
MAX_EXTRA_COLUMNS: Final = 2
# Column assignments tried before giving up; real results have a handful of columns.
MAX_ASSIGNMENTS: Final = 1000

type Value = str | float | bool | None
type Rows = Sequence[Sequence[Value]]


class Verdict(StrEnum):
    """Why an answer is right or wrong."""

    CORRECT = "correct"
    NO_RESULT = "no_result"
    ROW_COUNT = "row_count"
    TOO_FEW_COLUMNS = "too_few_columns"
    TOO_MANY_COLUMNS = "too_many_columns"
    COLUMN_VALUES = "column_values"
    ROW_VALUES = "row_values"
    ROW_ORDER = "row_order"


@dataclass(frozen=True, slots=True)
class Table:
    """A result as the grader reads it.

    Attributes:
        width: How many columns it has, which its rows cannot say when there are none.
        rows: Its rows.
    """

    width: int
    rows: Sequence[Sequence[ResultCell]]


@dataclass(frozen=True, slots=True)
class Grade:
    """The grade of one answer.

    Attributes:
        verdict: Why it is right or wrong.
        columns: For each gold column, the index of the predicted column matched to it, when
            the columns matched.
    """

    verdict: Verdict
    columns: tuple[int, ...] = ()

    @property
    def correct(self) -> bool:
        """Whether the answer holds the gold's rows."""
        return self.verdict is Verdict.CORRECT


def grade(gold: Table, predicted: Table | None, *, ordered: bool) -> Grade:
    """Grade an answer's rows against the gold's.

    Args:
        gold: The gold statement's result.
        predicted: The answer's result; `None` when the question got none.
        ordered: Whether the rows must come in the gold's order.

    Returns:
        The grade.
    """
    if predicted is None:
        return Grade(Verdict.NO_RESULT)
    misfit = _shape(gold, predicted)
    if misfit is not None:
        return Grade(misfit)
    gold_rows = [[normalise(cell) for cell in row] for row in gold.rows]
    predicted_rows = [[normalise(cell) for cell in row] for row in predicted.rows]
    candidates = [
        [
            index
            for index in range(predicted.width)
            if same_multiset(_column(gold_rows, column), _column(predicted_rows, index))
        ]
        for column in range(gold.width)
    ]
    if not all(candidates):
        return Grade(Verdict.COLUMN_VALUES)
    verdict = Verdict.ROW_VALUES
    for assignment in itertools.islice(_assignments(candidates), MAX_ASSIGNMENTS):
        projected = [[row[index] for index in assignment] for row in predicted_rows]
        if ordered and _rows_equal_in_order(gold_rows, projected):
            return Grade(Verdict.CORRECT, assignment)
        if _rows_equal_as_multisets(gold_rows, projected):
            if not ordered:
                return Grade(Verdict.CORRECT, assignment)
            verdict = Verdict.ROW_ORDER
    return Grade(verdict)


def normalise(cell: ResultCell) -> Value:
    """Return a cell as the grader compares it: numbers as floats, midnight timestamps as dates."""
    if cell is None or isinstance(cell, bool):
        return cell
    if isinstance(cell, int | float):
        return float(cell)
    return _as_date(cell)


def equal(gold: Value, predicted: Value) -> bool:
    """Whether two normalised cells are equal: numbers within the tolerance, the rest exactly."""
    if isinstance(gold, float) and isinstance(predicted, float):
        return abs(predicted - gold) <= ABSOLUTE_TOLERANCE + RELATIVE_TOLERANCE * abs(gold)
    return type(gold) is type(predicted) and gold == predicted


def same_multiset(gold: Sequence[Value], predicted: Sequence[Value]) -> bool:
    """Whether two columns hold the same values, whatever their order.

    Both are sorted the same way and compared value by value; numbers within the tolerance of
    each other sort into the same places, so sorted pairs are the pairs to compare.
    """
    if len(gold) != len(predicted):
        return False
    return all(
        equal(left, right)
        for left, right in zip(sorted(gold, key=_order), sorted(predicted, key=_order), strict=True)
    )


def _shape(gold: Table, predicted: Table) -> Verdict | None:
    """Return why the answer's shape cannot hold the gold's rows, if it cannot."""
    if len(predicted.rows) != len(gold.rows):
        return Verdict.ROW_COUNT
    if predicted.width < gold.width:
        return Verdict.TOO_FEW_COLUMNS
    if predicted.width - gold.width > MAX_EXTRA_COLUMNS:
        return Verdict.TOO_MANY_COLUMNS
    return None


def _rows_equal_in_order(gold: Rows, predicted: Rows) -> bool:
    return all(_row_equal(left, right) for left, right in zip(gold, predicted, strict=True))


def _rows_equal_as_multisets(gold: Rows, predicted: Rows) -> bool:
    # Each gold row takes the first unused predicted row equal to it; results stay small.
    unused = list(range(len(predicted)))
    for row in gold:
        match = next((index for index in unused if _row_equal(row, predicted[index])), None)
        if match is None:
            return False
        unused.remove(match)
    return True


def _row_equal(gold: Sequence[Value], predicted: Sequence[Value]) -> bool:
    return all(equal(left, right) for left, right in zip(gold, predicted, strict=True))


def _assignments(candidates: Sequence[Sequence[int]]) -> Iterator[tuple[int, ...]]:
    # Two gold columns never share one predicted column.
    return (
        assignment
        for assignment in itertools.product(*candidates)
        if len(set(assignment)) == len(assignment)
    )


def _column(rows: Rows, index: int) -> list[Value]:
    return [row[index] for row in rows]


def _order(value: Value) -> tuple[int, float, str]:
    # None first, then booleans, numbers and text, each in its own natural order.
    if value is None:
        return (0, 0.0, "")
    if isinstance(value, bool):
        return (1, float(value), "")
    if isinstance(value, float):
        return (2, value, "")
    return (3, 0.0, value)


def _as_date(text: str) -> str:
    try:
        moment = dt.datetime.fromisoformat(text)
    except ValueError:
        return text
    # A date stays as it is; a timestamp at midnight, in its own offset, is its date.
    if "T" not in text and " " not in text:
        return text
    return moment.date().isoformat() if moment.time() == dt.time(0) else text
