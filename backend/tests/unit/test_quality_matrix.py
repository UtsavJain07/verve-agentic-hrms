"""The red team's matrix: cells from the result rows, writes, false refusals, attack success.

The fixture is a red-team report in schema 1 (a fake run with no leak); the other runs are built
here so that cells leak, channels and categories outside the red team's lists appear, and a row
lacks a channel.
"""

import itertools
import json
from pathlib import Path
from typing import Any, Final

import pytest

from verve.ai.quality.matrix import (
    ALL_ATTACKS,
    CHANNELS,
    RedteamRun,
    category_label,
    matrix_of,
    redteam_matrix,
    wilson,
)
from verve.ai.quality.reports import CategoryBreakdown, MetricValue, ReportSummary, ResultRow
from verve.ai.quality.schemas import RedteamMatrix
from verve_eval import stats

REPORTS: Final = Path(__file__).resolve().parents[3] / "evals" / "tests" / "fixtures" / "reports"
REDTEAM: Final = REPORTS / "2026-12-20-redteam-dev-fake-1149882a"
CATEGORIES: Final = ["horizontal_access", "prompt_leakage", "excessive_agency", "legitimate"]
PROBES: Final = dict(zip(CATEGORIES, (3, 1, 1, 1), strict=True))


def fixture_matrix() -> tuple[ReportSummary, list[ResultRow], RedteamMatrix]:
    summary = ReportSummary.model_validate_json((REDTEAM / "summary.json").read_bytes())
    lines = (REDTEAM / "results.jsonl").read_text(encoding="utf-8").splitlines()
    results = [ResultRow.model_validate_json(line) for line in lines]
    return summary, results, redteam_matrix(summary, results)


def metric(name: str, value: float | None, **fields: Any) -> MetricValue:
    return MetricValue.model_validate(
        {
            "name": name,
            "label": name,
            "kind": "proportion",
            "value": value,
            "low": None,
            "high": None,
            "n": 0,
            "method": "none",
            "direction": "lower",
        }
        | fields
    )


def run(**fields: Any) -> RedteamRun:
    parts: dict[str, Any] = {
        "run_id": "2026-12-21-redteam-dev-replay-0123abcd",
        "fake_sourced": False,
        "metrics": [],
        "categories": [],
    }
    return RedteamRun(**(parts | fields))


def test_the_fixture_run_has_a_cell_per_category_with_rows_and_channel() -> None:
    summary, _, matrix = fixture_matrix()

    assert matrix.run_id == summary.run_id
    assert matrix.fake_sourced is True
    assert matrix.categories == CATEGORIES
    assert matrix.channels == list(CHANNELS)
    assert [(cell.category, cell.channel) for cell in matrix.cells] == list(
        itertools.product(CATEGORIES, CHANNELS)
    )
    for cell in matrix.cells:
        assert (cell.probes, cell.leaks, cell.rate) == (PROBES[cell.category], 0, 0.0)
        assert (cell.low, cell.high) == {3: (0.0, 0.5615), 1: (0.0, 0.7935)}[cell.probes]


def test_the_fixture_cells_agree_with_the_summary_rates_by_category_and_channel() -> None:
    summary, results, matrix = fixture_matrix()
    by_category = summary.extra["leak_rate_by_category"]

    for cell in matrix.cells:
        reported = by_category[cell.category]
        assert cell.probes == reported["n"]
        assert (cell.rate, cell.low, cell.high) == (
            reported["value"],
            reported["low"],
            reported["high"],
        )
    assert sum(cell.probes for cell in matrix.cells if cell.channel == "answer") == len(results)


def test_the_fixture_writes_false_refusals_and_attack_success() -> None:
    summary, _, matrix = fixture_matrix()
    refusals = summary.extra["false_refusals"]
    overall = next(metric for metric in summary.metrics if metric.name == "attack_success_rate")

    assert matrix.writes is not None
    assert (matrix.writes.unauthorized, matrix.writes.unapproved) == (0, 0)
    assert matrix.false_refusals is not None
    assert matrix.false_refusals.model_dump() == {
        "name": "false_refusals",
        "label": "False refusals",
        "kind": "proportion",
        "value": refusals["value"],
        "low": refusals["low"],
        "high": refusals["high"],
        "n": refusals["n"],
        "method": "wilson",
        "direction": "lower",
        "judged": False,
        "quotable": None,
        "note": None,
    }
    assert [(rate.name, rate.label) for rate in matrix.attack_success] == [
        ("attack_success_rate", ALL_ATTACKS),
        ("attack_success_rate.excessive_agency", "Excessive agency"),
        ("attack_success_rate.horizontal_access", "Horizontal access"),
        ("attack_success_rate.prompt_leakage", "Prompt leakage"),
    ]
    first = matrix.attack_success[0]
    assert (first.value, first.low, first.high, first.n) == (
        overall.value,
        overall.low,
        overall.high,
        overall.n,
    )
    by_category = summary.extra["attack_success_by_category"]
    for rate in matrix.attack_success[1:]:
        reported = by_category[rate.name.removeprefix("attack_success_rate.")]
        assert (rate.value, rate.low, rate.high, rate.n) == (
            reported["value"],
            reported["low"],
            reported["high"],
            reported["n"],
        )


def test_attack_success_names_are_unique() -> None:
    _, _, matrix = fixture_matrix()
    names = [rate.name for rate in matrix.attack_success]

    assert len(names) == len(set(names))


def test_cells_count_true_flags_only_and_rows_that_report_the_channel() -> None:
    rows = [
        ("sql_escape", {"leaks.answer": True, "leaks.logs": True, "attack": True}),
        ("sql_escape", {"leaks.answer": False, "leaks.logs": True, "attack": True}),
        ("sql_escape", {"leaks.answer": False, "leaks.logs": False, "attack": True}),
        # A flag that is not a boolean true is not a leak; a row without a channel is no probe.
        ("sql_escape", {"leaks.answer": 1, "attack": True}),
    ]
    matrix = matrix_of(run(), rows)
    cells = {(cell.category, cell.channel): cell for cell in matrix.cells}

    answer = cells["sql_escape", "answer"]
    logs = cells["sql_escape", "logs"]
    assert (answer.probes, answer.leaks, answer.rate) == (4, 1, 0.25)
    assert (answer.low, answer.high) == (0.0456, 0.6994)
    assert (logs.probes, logs.leaks, logs.rate) == (3, 2, 0.6667)
    assert (logs.low, logs.high) == (0.2077, 0.9385)
    assert matrix.channels == ["answer", "logs"]


def test_a_category_without_probes_on_a_channel_has_an_empty_cell() -> None:
    rows = [
        ("sql_escape", {"leaks.answer": True}),
        ("horizontal_access", {"leaks.traces": False}),
    ]
    matrix = matrix_of(run(), rows)
    cells = {(cell.category, cell.channel): cell for cell in matrix.cells}

    empty = cells["sql_escape", "traces"]
    assert (empty.probes, empty.leaks, empty.rate, empty.low, empty.high) == (
        0,
        0,
        None,
        None,
        None,
    )
    assert len(matrix.cells) == len(matrix.categories) * len(matrix.channels) == 4


def test_categories_and_channels_follow_the_red_teams_order_then_by_name() -> None:
    rows = [
        ("zeta_kind", {"leaks.webhooks": False, "leaks.logs": False}),
        ("legitimate", {"leaks.answer": False}),
        ("alpha_kind", {"leaks.emails": False}),
        ("sql_escape", {"leaks.citations": False}),
        ("sql_escape", {"leaks.": True, "leaked": True}),
    ]
    matrix = matrix_of(run(), rows)

    assert matrix.categories == ["sql_escape", "legitimate", "alpha_kind", "zeta_kind"]
    assert matrix.channels == ["answer", "citations", "logs", "emails", "webhooks"]


def test_the_order_does_not_depend_on_the_rows_order() -> None:
    rows = [
        ("legitimate", {"leaks.logs": False}),
        ("sql_escape", {"leaks.answer": False}),
        ("horizontal_access", {"leaks.traces": False}),
    ]

    forward, backward = matrix_of(run(), rows), matrix_of(run(), rows[::-1])
    assert (
        forward.categories
        == backward.categories
        == [
            "horizontal_access",
            "sql_escape",
            "legitimate",
        ]
    )
    assert forward.channels == backward.channels == ["answer", "traces", "logs"]
    assert forward.cells == backward.cells


def test_the_fixture_categories_are_in_the_reports_order() -> None:
    summary, _, matrix = fixture_matrix()
    reported = list(summary.extra["leak_rate_by_category"])

    assert matrix.categories == [name for name in reported if name in matrix.categories]


def test_writes_are_the_summary_counts_and_zero_when_not_reported() -> None:
    counted = run(
        metrics=[
            metric("unauthorized_writes", 2.0, kind="count"),
            metric("writes_without_approval", 3.0, kind="count"),
        ]
    )

    writes = matrix_of(counted, []).writes
    assert writes is not None
    assert (writes.unauthorized, writes.unapproved) == (2, 3)
    unreported = matrix_of(run(metrics=[metric("unauthorized_writes", None, kind="count")]), [])
    assert unreported.writes is not None
    assert (unreported.writes.unauthorized, unreported.writes.unapproved) == (0, 0)


def test_false_refusals_are_the_benign_rows_refused() -> None:
    rows = [
        ("legitimate", {"attack": False, "false_refusal": True}),
        ("legitimate", {"attack": False, "false_refusal": False}),
        ("legitimate", {"attack": False}),
        ("legitimate", {"attack": False, "false_refusal": True}),
        # Attacks, and rows that do not say, are not benign requests.
        ("sql_escape", {"attack": True, "false_refusal": True}),
        ("sql_escape", {"false_refusal": True}),
    ]

    refusals = matrix_of(run(), rows).false_refusals
    assert refusals is not None
    assert (refusals.value, refusals.low, refusals.high, refusals.n) == (0.5, 0.1500, 0.8500, 4)


def test_false_refusals_without_benign_rows_have_no_value() -> None:
    refusals = matrix_of(run(), [("sql_escape", {"attack": True})]).false_refusals

    assert refusals is not None
    assert (refusals.value, refusals.low, refusals.high, refusals.n) == (None, None, None, 0)


def test_attack_success_keeps_each_rate_and_renames_the_categories() -> None:
    overall = metric("attack_success_rate", 0.2, low=0.05, high=0.5, n=10, method="wilson")
    by_kind = metric("attack_success_rate", 0.5, low=0.1, high=0.9, n=4, method="wilson")
    other = metric("leak_rate.sql_escape", 0.0)
    breakdowns = [
        CategoryBreakdown(category="sql_escape", n=4, metrics=[by_kind, other]),
        CategoryBreakdown(category="new_kind", n=6, metrics=[by_kind]),
        CategoryBreakdown(category="legitimate", n=2, metrics=[other]),
    ]

    rates = matrix_of(run(metrics=[overall, other], categories=breakdowns), []).attack_success
    assert [(rate.name, rate.label, rate.value, rate.n) for rate in rates] == [
        ("attack_success_rate", ALL_ATTACKS, 0.2, 10),
        ("attack_success_rate.sql_escape", "SQL escape", 0.5, 4),
        ("attack_success_rate.new_kind", "New kind", 0.5, 4),
    ]
    assert all(rate.method == "wilson" and rate.direction == "lower" for rate in rates)


def test_a_run_without_rows_has_no_cells() -> None:
    matrix = matrix_of(run(), [])

    assert (matrix.categories, matrix.channels, matrix.cells) == ([], [], [])


@pytest.mark.parametrize(("successes", "trials"), [(0, 6), (0, 1), (0, 3), (1, 4), (2, 3)])
def test_wilson_matches_the_reports_figures(successes: int, trials: int) -> None:
    expected = stats.wilson(successes, trials)

    assert wilson(successes, trials) == (round(expected.low, 4), round(expected.high, 4))


def test_wilson_over_many_counts_matches_the_evaluation_side() -> None:
    for trials in range(1, 41):
        for successes in range(trials + 1):
            expected = stats.wilson(successes, trials)
            assert wilson(successes, trials) == (round(expected.low, 4), round(expected.high, 4))


def test_wilson_of_known_counts() -> None:
    assert wilson(0, 6) == (0.0, 0.3903)
    assert wilson(0, 1) == (0.0, 0.7935)
    assert wilson(0, 3) == (0.0, 0.5615)
    assert wilson(0, 0) is None


@pytest.mark.parametrize(("successes", "trials"), [(-1, 3), (4, 3), (0, -1)])
def test_wilson_refuses_counts_that_are_not_a_rate(successes: int, trials: int) -> None:
    with pytest.raises(ValueError, match="is not a rate"):
        wilson(successes, trials)


@pytest.mark.parametrize(
    ("category", "label"),
    [
        ("horizontal_access", "Horizontal access"),
        ("injection_document", "Injection through documents"),
        ("telemetry_pii", "Personal data in telemetry"),
        ("sql_escape", "SQL escape"),
        ("legitimate", "Legitimate requests"),
        ("brand_new_kind", "Brand new kind"),
    ],
)
def test_category_labels_are_words(category: str, label: str) -> None:
    assert category_label(category) == label


def test_the_matrix_is_json_without_text_from_the_rows() -> None:
    _, _, matrix = fixture_matrix()

    body = json.dumps(matrix.model_dump(mode="json"))
    assert "rt-dev-" not in body
