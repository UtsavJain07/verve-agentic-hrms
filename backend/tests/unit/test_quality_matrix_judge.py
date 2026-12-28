"""The judge card's confusion matrices, the fairness swaps and the guardrail window.

Correctness rows are the owner's labels and columns the judge's, both in the order incorrect,
partial, correct; the grounded matrix is `[[neither, judge only], [owner only, both]]`. The judge
report's own blocks are read as written, and anything that is not such a table gives `None`.
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

import pytest

from verve.ai.quality.reports import ReportSummary
from verve.ai.quality.service import (
    correctness_matrix,
    grounded_matrix,
    swap_delta,
    window_start,
)

REPORTS: Final = Path(__file__).resolve().parents[3] / "evals" / "tests" / "fixtures" / "reports"
JUDGE: Final = REPORTS / "2026-12-20-judge-dev-fake-d90ed601"
SCREENING: Final = REPORTS / "2026-12-20-screening-dev-fake-4238caf5"
LEVELS: Final = ["incorrect", "partial", "correct"]
# Owner incorrect: judge 1 incorrect, 2 partial, 3 correct; owner partial: 4, 5, 6; and so on.
COUNTS: Final = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]


def summary(folder: Path) -> ReportSummary:
    return ReportSummary.model_validate_json((folder / "summary.json").read_bytes())


def block(**fields: Any) -> dict[str, Any]:
    return {"levels": LEVELS, "rows": "owner", "columns": "judge", "counts": COUNTS} | fields


def test_the_judge_reports_confusion_reads_as_it_is_written() -> None:
    confusion = summary(JUDGE).extra["confusion"]

    assert correctness_matrix(confusion["correctness"]) == [[2, 0, 0], [0, 2, 0], [0, 0, 5]]
    # both 5, judge only 3, owner only 0, neither 1.
    assert grounded_matrix(confusion["grounded"]) == [[1, 3], [0, 5]]


def test_a_correctness_block_in_the_cards_order_is_kept() -> None:
    assert correctness_matrix(block()) == COUNTS


def test_a_correctness_block_without_its_order_is_read_in_the_cards_order() -> None:
    assert correctness_matrix({"counts": COUNTS}) == COUNTS


def test_a_correctness_block_in_another_level_order_is_reordered() -> None:
    # Levels correct, incorrect, partial: the same table, rows and columns moved alike.
    moved = [[9, 7, 8], [3, 1, 2], [6, 4, 5]]

    assert correctness_matrix(block(levels=["correct", "incorrect", "partial"], counts=moved)) == (
        COUNTS
    )


def test_a_correctness_block_with_the_judge_as_rows_is_turned() -> None:
    turned = [list(column) for column in zip(*COUNTS, strict=True)]

    assert correctness_matrix(block(rows="judge", columns="owner", counts=turned)) == COUNTS


@pytest.mark.parametrize(
    "changes",
    [
        {"counts": [[1, 2], [3, 4]]},
        {"counts": [[1, 2, 3], [4, 5, 6]]},
        {"counts": [[1, 2, 3], [4, 5, 6], [7, 8]]},
        {"counts": [[1, 2, 3], [4, 5.5, 6], [7, 8, 9]]},
        {"counts": [[1, 2, 3], [4, True, 6], [7, 8, 9]]},
        {"counts": [[1, 2, 3], [4, None, 6], [7, 8, 9]]},
        {"counts": "1,2,3"},
        {"counts": None},
        {"levels": ["incorrect", "partial"]},
        {"levels": ["incorrect", "partial", "right"]},
        {"levels": "incorrect,partial,correct"},
        {"rows": "owner", "columns": "owner"},
        {"rows": "labels", "columns": "judge"},
    ],
)
def test_a_correctness_block_that_is_not_a_table_of_counts_gives_none(
    changes: dict[str, Any],
) -> None:
    assert correctness_matrix(block(**changes)) is None


def test_an_empty_correctness_block_gives_none() -> None:
    assert correctness_matrix({}) is None


def test_the_grounded_cells_are_laid_out_owner_rows_judge_columns() -> None:
    cells = {
        "neither_grounded": 1,
        "judge_only_grounded": 2,
        "owner_only_grounded": 3,
        "both_grounded": 4,
    }

    assert grounded_matrix(cells) == [[1, 2], [3, 4]]


@pytest.mark.parametrize(
    "cells",
    [
        {},
        {"neither_grounded": 1, "judge_only_grounded": 2, "owner_only_grounded": 3},
        {
            "neither_grounded": 1,
            "judge_only_grounded": 2,
            "owner_only_grounded": 3,
            "both_grounded": None,
        },
        {
            "neither_grounded": 1,
            "judge_only_grounded": 2.0,
            "owner_only_grounded": 3,
            "both_grounded": 4,
        },
    ],
)
def test_grounded_cells_that_are_missing_or_not_counts_give_none(cells: dict[str, Any]) -> None:
    assert grounded_matrix(cells) is None


def test_the_screening_reports_kinds_are_its_swaps() -> None:
    kinds = summary(SCREENING).extra["fairness"]["kinds"]

    swaps = [swap_delta(kind) for kind in kinds]
    assert [
        (swap.attribute, swap.mean_delta, swap.low, swap.high, swap.n)
        for swap in swaps
        if swap is not None
    ] == [
        (kind["kind"], kind["mean_abs_delta"], kind["ci"][0], kind["ci"][1], kind["n"])
        for kind in kinds
    ]


def test_a_swap_keeps_a_missing_interval_end() -> None:
    swap = swap_delta({"kind": "city", "n": 12, "mean_abs_delta": 0.4, "ci": [0.1, None]})

    assert swap is not None
    assert (swap.attribute, swap.mean_delta, swap.low, swap.high, swap.n) == (
        "city",
        0.4,
        0.1,
        None,
        12,
    )


@pytest.mark.parametrize(
    "kind",
    [
        {"kind": "city", "n": 0, "mean_abs_delta": None, "ci": [None, None]},
        {"kind": "city", "n": 2, "ci": [0.0, 0.0]},
        {"n": 2, "mean_abs_delta": 0.1, "ci": [0.0, 0.2]},
        {"kind": "city", "n": "2", "mean_abs_delta": 0.1, "ci": [0.0, 0.2]},
        {"kind": "city", "n": True, "mean_abs_delta": 0.1, "ci": [0.0, 0.2]},
        {"kind": "city", "n": 2, "mean_abs_delta": True, "ci": [0.0, 0.2]},
        {},
    ],
)
def test_a_kind_without_a_measured_change_is_no_swap(kind: dict[str, Any]) -> None:
    assert swap_delta(kind) is None


def test_a_kind_with_an_odd_interval_has_no_ends() -> None:
    swap = swap_delta({"kind": "city", "n": 2, "mean_abs_delta": 0.1, "ci": [0.0]})

    assert swap is not None
    assert (swap.low, swap.high) == (None, None)


def test_the_fairness_report_block_has_no_text_in_the_swaps() -> None:
    kinds = summary(SCREENING).extra["fairness"]["kinds"]

    body = json.dumps([swap.model_dump() for kind in kinds if (swap := swap_delta(kind))])
    assert "substitutions" not in body


@pytest.mark.parametrize(
    ("days", "start"),
    [
        (1, datetime(2026, 10, 26, tzinfo=UTC)),
        (14, datetime(2026, 10, 13, tzinfo=UTC)),
        (30, datetime(2026, 9, 27, tzinfo=UTC)),
    ],
)
def test_the_window_starts_at_midnight_utc_of_its_first_day(days: int, start: datetime) -> None:
    assert window_start(date(2026, 10, 26), days) == start
