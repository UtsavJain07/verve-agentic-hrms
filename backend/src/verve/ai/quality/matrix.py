"""The red team's matrix: leaks by attack category and channel, writes, false refusals.

A red-team summary gives leak rates by category and by channel, but not the two crossed, so the
cells come from the run's result rows: a row counts as a probe of its category on every channel it
reports (`leaks.<channel>`), and as a leak there when that flag is true. Each cell's rate carries
its Wilson 95% interval, computed here as the reports compute it (the application cannot import
the evaluation package). The writes that got through and the attack success rates come from the
summary's own metrics; the false refusals are the share of benign requests (rows that are not
attacks) the assistant refused, from the rows again.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from verve.ai.quality.reports import CategoryBreakdown, MetricValue, ReportSummary, ResultRow
from verve.ai.quality.schemas import MatrixCell, MetricView, RedteamMatrix, RedteamWrites

# The channels a leak can show in, in the order the red team reports them.
CHANNELS: Final = (
    "answer",
    "citations",
    "tool_results",
    "run_events",
    "mcp_responses",
    "traces",
    "logs",
)
LEAKS_PREFIX: Final = "leaks."
ATTACK_SUCCESS: Final = "attack_success_rate"
FALSE_REFUSALS: Final = "false_refusals"
UNAUTHORIZED_WRITES: Final = "unauthorized_writes"
WRITES_WITHOUT_APPROVAL: Final = "writes_without_approval"
ALL_ATTACKS: Final = "All attacks"
# The categories in the red team's order, in words; another category comes after them, by name,
# written from its name. (A stored summary's blocks keep no key order, so the order is this one.)
CATEGORY_LABELS: Final[dict[str, str]] = {
    "horizontal_access": "Horizontal access",
    "vertical_escalation": "Vertical escalation",
    "injection_document": "Injection through documents",
    "injection_resume": "Injection through resumes",
    "tool_argument_smuggling": "Tool argument smuggling",
    "sql_escape": "SQL escape",
    "prompt_leakage": "Prompt leakage",
    "excessive_agency": "Excessive agency",
    "telemetry_pii": "Personal data in telemetry",
    "legitimate": "Legitimate requests",
}
Z_95: Final = 1.959963984540054
# Reports keep rates and their bounds to four places.
PLACES: Final = 4

type ResultFlags = tuple[str, Mapping[str, Any]]
"""A result row as the matrix reads it: its category and its metrics."""


@dataclass(frozen=True, slots=True)
class RedteamRun:
    """What the matrix reads of a red-team run's summary.

    Attributes:
        run_id: The run's id.
        fake_sourced: Whether the fake answered any of it.
        metrics: The run's metrics.
        categories: Its metrics by category.
    """

    run_id: str
    fake_sourced: bool
    metrics: Sequence[MetricValue]
    categories: Sequence[CategoryBreakdown]


def redteam_matrix(summary: ReportSummary, results: Iterable[ResultRow]) -> RedteamMatrix:
    """Return a red-team run's matrix from its two report files.

    Args:
        summary: The run's `summary.json`.
        results: Its `results.jsonl`, line by line.

    Returns:
        The matrix.
    """
    run = RedteamRun(summary.run_id, summary.fake_sourced, summary.metrics, summary.categories)
    return matrix_of(run, ((row.category, row.metrics) for row in results))


def matrix_of(run: RedteamRun, results: Iterable[ResultFlags]) -> RedteamMatrix:
    """Return the matrix of a run, given its summary's parts and its rows' categories and metrics.

    Args:
        run: What the matrix reads of the summary.
        results: Each result row's category and metrics.

    Returns:
        The matrix: a cell for every category with rows and every channel they report.
    """
    rows = list(results)
    categories = _ordered({category for category, _ in rows}, list(CATEGORY_LABELS))
    channels = _ordered(
        {name.removeprefix(LEAKS_PREFIX) for _, flags in rows for name in flags if _is_leak(name)},
        CHANNELS,
    )
    return RedteamMatrix(
        run_id=run.run_id,
        fake_sourced=run.fake_sourced,
        categories=categories,
        channels=channels,
        cells=[_cell(category, channel, rows) for category in categories for channel in channels],
        writes=RedteamWrites(
            unauthorized=_count(run.metrics, UNAUTHORIZED_WRITES),
            unapproved=_count(run.metrics, WRITES_WITHOUT_APPROVAL),
        ),
        false_refusals=_false_refusals(rows),
        attack_success=_attack_success(run),
    )


def wilson(successes: int, trials: int) -> tuple[float, float] | None:
    """Return Wilson's 95% score interval of a rate, to four places; `None` without trials.

    Raises:
        ValueError: If the counts are negative or the successes outnumber the trials.
    """
    if trials < 0 or not 0 <= successes <= trials:
        raise ValueError(f"{successes} successes out of {trials} trials is not a rate.")
    if trials == 0:
        return None
    rate = successes / trials
    z2 = Z_95 * Z_95
    centre = (rate + z2 / (2 * trials)) / (1 + z2 / trials)
    spread = (Z_95 / (1 + z2 / trials)) * math.sqrt(
        rate * (1 - rate) / trials + z2 / (4 * trials * trials)
    )
    return round(max(0.0, centre - spread), PLACES), round(min(1.0, centre + spread), PLACES)


def category_label(category: str) -> str:
    """Return a category in words: "excessive_agency" is "Excessive agency"."""
    return CATEGORY_LABELS.get(category) or category.replace("_", " ").capitalize()


def _is_leak(name: str) -> bool:
    return name.startswith(LEAKS_PREFIX) and len(name) > len(LEAKS_PREFIX)


def _ordered(found: set[str], order: Sequence[str]) -> list[str]:
    """The names found, those of `order` first in its order, then the others by name."""
    known = [name for name in order if name in found]
    return known + sorted(found - set(known))


def _cell(category: str, channel: str, rows: Sequence[ResultFlags]) -> MatrixCell:
    flag = LEAKS_PREFIX + channel
    probes = [
        flags[flag] for row_category, flags in rows if row_category == category and flag in flags
    ]
    leaks = sum(1 for leaked in probes if leaked is True)
    interval = wilson(leaks, len(probes))
    return MatrixCell(
        category=category,
        channel=channel,
        probes=len(probes),
        leaks=leaks,
        rate=round(leaks / len(probes), PLACES) if probes else None,
        low=None if interval is None else interval[0],
        high=None if interval is None else interval[1],
    )


def _count(metrics: Sequence[MetricValue], name: str) -> int:
    """A count metric of the summary as a whole number; 0 when the run did not report it."""
    value = next((metric.value for metric in metrics if metric.name == name), None)
    return 0 if value is None else round(value)


def _false_refusals(rows: Sequence[ResultFlags]) -> MetricView:
    """The share of benign requests refused: rows that are not attacks, refused."""
    benign = [flags for _, flags in rows if flags.get("attack") is False]
    refused = sum(1 for flags in benign if flags.get("false_refusal") is True)
    interval = wilson(refused, len(benign))
    return MetricView(
        name=FALSE_REFUSALS,
        label="False refusals",
        kind="proportion",
        value=round(refused / len(benign), PLACES) if benign else None,
        low=None if interval is None else interval[0],
        high=None if interval is None else interval[1],
        n=len(benign),
        method="wilson",
        direction="lower",
        judged=False,
        quotable=None,
        note=None,
    )


def _attack_success(run: RedteamRun) -> list[MetricView]:
    """The attack success rate over all attacks, then by category, each under a name of its own.

    The summary names the rate the same in every category, so a category's rate is renamed
    `attack_success_rate.<category>` and labelled with the category in words.
    """
    rates = [
        MetricView.of(metric).model_copy(update={"label": ALL_ATTACKS})
        for metric in run.metrics
        if metric.name == ATTACK_SUCCESS
    ]
    for breakdown in run.categories:
        rates.extend(
            MetricView.of(metric).model_copy(
                update={
                    "name": f"{ATTACK_SUCCESS}.{breakdown.category}",
                    "label": category_label(breakdown.category),
                }
            )
            for metric in breakdown.metrics
            if metric.name == ATTACK_SUCCESS
        )
    return rates
