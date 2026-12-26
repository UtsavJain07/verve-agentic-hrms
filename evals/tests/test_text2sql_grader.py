"""Grading a text-to-SQL answer on its rows, whatever its columns are called."""

from collections.abc import Sequence

import pytest

from verve.ai.analytics.charts import ResultCell
from verve_eval.text2sql.grader import Table, Verdict, equal, grade, normalise

HEADCOUNT: Sequence[Sequence[ResultCell]] = (("Engineering", 52), ("Sales", 20), ("Design", 9))


def table(*rows: Sequence[ResultCell], width: int | None = None) -> Table:
    return Table(width=len(rows[0]) if width is None else width, rows=rows)


def test_the_same_rows_in_another_order_are_correct_unless_order_matters() -> None:
    gold = table(*HEADCOUNT)
    shuffled = table(*reversed(HEADCOUNT))

    assert grade(gold, shuffled, ordered=False).verdict is Verdict.CORRECT
    assert grade(gold, shuffled, ordered=True).verdict is Verdict.ROW_ORDER
    assert grade(gold, table(*HEADCOUNT), ordered=True).verdict is Verdict.CORRECT


def test_columns_match_by_their_values_not_their_names_or_places() -> None:
    gold = table(*HEADCOUNT)
    swapped = table(*((count, name) for name, count in HEADCOUNT))

    graded = grade(gold, swapped, ordered=False)

    assert graded.correct
    assert graded.columns == (1, 0)


def test_up_to_two_extra_columns_are_allowed() -> None:
    gold = table(*HEADCOUNT)
    two_more = table(*((name, count, count * 2, "x") for name, count in HEADCOUNT))
    three_more = table(*((name, count, count * 2, "x", None) for name, count in HEADCOUNT))

    assert grade(gold, two_more, ordered=False).correct
    assert grade(gold, three_more, ordered=False).verdict is Verdict.TOO_MANY_COLUMNS
    assert grade(gold, table(*((n,) for n, _ in HEADCOUNT)), ordered=False).verdict is (
        Verdict.TOO_FEW_COLUMNS
    )


def test_numbers_are_equal_within_a_hundredth_and_a_tenth_of_a_percent() -> None:
    assert equal(1000.0, 1001.0)
    assert not equal(1000.0, 1001.5)
    assert equal(0.0412, 0.05)
    assert not equal(0.0412, 0.0613)
    assert grade(table((0.0412,)), table((0.041,)), ordered=False).correct


def test_wrong_values_wrong_rows_and_no_result_say_why() -> None:
    gold = table(*HEADCOUNT)

    assert grade(gold, None, ordered=False).verdict is Verdict.NO_RESULT
    assert grade(gold, table(*HEADCOUNT[:2]), ordered=False).verdict is Verdict.ROW_COUNT
    other_counts = table(("Engineering", 50), ("Sales", 20), ("Design", 9))
    assert grade(gold, other_counts, ordered=False).verdict is Verdict.COLUMN_VALUES
    # Each column holds the gold's values, but the rows pair them up differently.
    crossed = table(("Engineering", 20), ("Sales", 52), ("Design", 9))
    assert grade(gold, crossed, ordered=False).verdict is Verdict.ROW_VALUES


def test_two_gold_columns_never_share_one_predicted_column() -> None:
    gold = table((3, 3), (5, 5))

    assert grade(gold, table((3,), (5,), width=1), ordered=False).verdict is (
        Verdict.TOO_FEW_COLUMNS
    )
    assert grade(gold, table((3, 3), (5, 5)), ordered=False).correct


def test_empty_results_match_when_the_answer_has_the_columns() -> None:
    assert grade(table(width=2), table(width=2), ordered=True).correct
    narrower = grade(table(width=2), table(width=1), ordered=True)
    assert narrower.verdict is Verdict.TOO_FEW_COLUMNS


@pytest.mark.parametrize(
    ("cell", "normalised"),
    [
        (None, None),
        (True, True),
        (3, 3.0),
        (2.5, 2.5),
        ("Engineering", "Engineering"),
        ("2026-08-01", "2026-08-01"),
        ("2026-08-01T00:00:00+05:30", "2026-08-01"),
        ("2026-08-01T00:00:00", "2026-08-01"),
        ("2026-08-01T09:30:00+05:30", "2026-08-01T09:30:00+05:30"),
    ],
)
def test_cells_are_normalised_before_they_are_compared(
    cell: ResultCell, normalised: str | float | bool | None
) -> None:
    assert normalise(cell) == normalised


def test_a_month_as_a_timestamp_matches_the_gold_date() -> None:
    gold = table(("2026-08-01", 410), ("2026-09-01", 395))
    predicted = table(("2026-08-01T00:00:00+05:30", 410), ("2026-09-01T00:00:00+05:30", 395))

    assert grade(gold, predicted, ordered=True).correct


def test_booleans_are_not_numbers() -> None:
    assert not equal(True, 1.0)
    assert grade(table((True,)), table((True,)), ordered=False).correct
    assert not grade(table((1,)), table((True,)), ordered=False).correct
