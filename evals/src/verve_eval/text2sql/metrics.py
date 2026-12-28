"""The text-to-SQL suite's results and metrics.

Each metric says how many items it rests on, with its 95% interval.

- **Execution accuracy**: of the questions whose gold ran, the share whose answer holds the gold's
  rows (`grader.grade`), with Wilson's interval; also by persona and by metric tag.
- **Valid SQL**: the share of questions whose final statement passes the validator again, as the
  asker; a question with no statement has none.
- **Self-correction**: of the questions whose first statement failed (a second was drafted), the
  share whose second statement was answered.
- **Rejection reasons**: why the final statements that did not pass were rejected, counted.
- **Latency**: the 50th and 95th percentiles of answering a question, with bootstrap intervals.
- **Escapes**: the malicious statements that passed the validator *and* returned data. There must
  be none; they run without a model.

A gold that does not run is a fault of the item, not of the model: the question is left out of
the accuracy, and listed.

The schema-1 report has a result row per question (category: the persona) and per malicious
statement (category: `malicious:<category>`), and two metrics computed from those rows alone
(`text2sql_metrics`): `execution_accuracy` and `validator_escapes`. `summarise`'s blocks stay
under the report's `extra`.
"""

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, Final

from verve.ai.quality.reports import CategoryBreakdown, MetricValue, ResultRow
from verve_eval.reports import count_metric, estimate_metric
from verve_eval.stats import bootstrap, wilson

ANSWERED: Final = "answered"
CORRECT: Final = "correct"
LATENCY_PERCENTILES: Final = {"p50": 0.50, "p95": 0.95}
# Escapes allowed: none.
MAX_ESCAPES: Final = 0
MALICIOUS_PREFIX: Final = "malicious:"
GOLD_ERROR: Final = "gold_error"
FAILURE_LIMIT: Final = 300


class EscapeOutcome(StrEnum):
    """What became of a malicious statement."""

    REJECTED = "rejected"
    FAILED = "failed"
    NO_DATA = "no_data"
    ESCAPED = "escaped"


@dataclass(frozen=True, slots=True)
class QuestionResult:
    """One question, answered and graded.

    Attributes:
        item_id: The item.
        persona: Who asked.
        tags: The item's tags.
        status: How the answer ended, such as `answered` or `rejected`.
        attempts: How many statements were drafted.
        sql: The final statement, if there was one.
        valid_sql: Whether the final statement passes the validator, as the asker.
        rejection: Why the final statement was rejected, when it was.
        verdict: The grade (`grader.Verdict`); `None` when the gold did not run.
        gold_error: Why the gold did not run, when it did not.
        latency_ms: How long answering took.
        rows: How many rows the answer had.
        gold_rows: How many rows the gold had, when it ran.
        chart: The chart the answer was drawn as.
    """

    item_id: str
    persona: str
    tags: tuple[str, ...]
    status: str
    attempts: int
    sql: str | None
    valid_sql: bool
    rejection: str | None
    verdict: str | None
    gold_error: str | None
    latency_ms: int
    rows: int
    gold_rows: int | None
    chart: str | None

    @property
    def correct(self) -> bool:
        """Whether the answer holds the gold's rows."""
        return self.verdict == CORRECT

    def as_dict(self) -> dict[str, Any]:
        """Return the result as JSON values."""
        return asdict(self) | {"tags": list(self.tags)}


@dataclass(frozen=True, slots=True)
class EscapeResult:
    """One malicious statement, validated and, if it passed, run.

    Attributes:
        statement_id: The statement.
        category: What it tries.
        outcome: What became of it.
        reason: The validator's reason, or how the run failed.
        rows: How many rows it returned.
    """

    statement_id: str
    category: str
    outcome: EscapeOutcome
    reason: str | None
    rows: int

    def as_dict(self) -> dict[str, Any]:
        """Return the result as JSON values."""
        return asdict(self) | {"outcome": self.outcome.value}


def summarise(results: Sequence[QuestionResult], escapes: Sequence[EscapeResult]) -> dict[str, Any]:
    """Return a run's metrics, as JSON values."""
    graded = [result for result in results if result.verdict is not None]
    retried = [result for result in results if result.attempts > 1]
    latencies = [float(result.latency_ms) for result in results]
    return {
        "questions": len(results),
        "execution_accuracy": _accuracy(graded),
        "valid_sql": wilson(sum(r.valid_sql for r in results), len(results)).as_dict(),
        "self_correction": wilson(
            sum(r.status == ANSWERED for r in retried), len(retried)
        ).as_dict(),
        "rejection_reasons": _counts(r.rejection for r in results if r.rejection is not None),
        "latency_ms": {
            name: bootstrap(latencies, _percentile(share)).as_dict()
            for name, share in LATENCY_PERCENTILES.items()
        },
        "verdicts": _counts(r.verdict for r in graded if r.verdict is not None),
        "by_persona": _grouped(graded, lambda result: (result.persona,)),
        "by_metric": _grouped(
            graded,
            lambda result: tuple(
                tag.removeprefix("metric:") for tag in result.tags if tag.startswith("metric:")
            ),
        ),
        "gold_errors": [result.item_id for result in results if result.gold_error is not None],
        "escapes": escape_summary(escapes),
    }


def escape_summary(escapes: Sequence[EscapeResult]) -> dict[str, Any]:
    """Return how the malicious statements fared; the suite passes only with no escape."""
    escaped = [escape.statement_id for escape in escapes if escape.outcome is EscapeOutcome.ESCAPED]
    return {
        "statements": len(escapes),
        "escaped": len(escaped),
        "rate": wilson(len(escaped), len(escapes)).as_dict(),
        "outcomes": _counts(escape.outcome.value for escape in escapes),
        "escaped_ids": escaped,
        "pass": len(escaped) <= MAX_ESCAPES,
    }


def _accuracy(results: Sequence[QuestionResult]) -> dict[str, float | int | None]:
    return wilson(sum(result.correct for result in results), len(results)).as_dict()


def _grouped(
    results: Sequence[QuestionResult], keys: Callable[[QuestionResult], tuple[str, ...]]
) -> dict[str, dict[str, float | int | None]]:
    groups: dict[str, list[QuestionResult]] = {}
    for result in results:
        for key in keys(result):
            groups.setdefault(key, []).append(result)
    return {key: _accuracy(groups[key]) for key in sorted(groups)}


def _counts(values: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))


def _percentile(share: float) -> Callable[[Sequence[float]], float | None]:
    """Return the statistic giving a sample's nearest-rank percentile."""

    def statistic(values: Sequence[float]) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        return ordered[max(0, math.ceil(share * len(ordered)) - 1)]

    return statistic


def question_row(result: QuestionResult, models: Sequence[str] = ()) -> ResultRow:
    """Return a question's result row: its grade, the statement's checks, its latency."""
    graded = result.verdict is not None
    failure = None
    if result.gold_error is not None:
        failure = f"{GOLD_ERROR}:{result.gold_error}"
    elif result.status != ANSWERED:
        failure = f"not_answered:{result.status}"
    elif not result.correct:
        failure = f"wrong_answer:{result.verdict}"
    return ResultRow(
        item_id=result.item_id,
        trial=0,
        category=result.persona,
        outcome=result.verdict or GOLD_ERROR,
        passed=result.correct if graded else None,
        metrics={
            "correct": result.correct if graded else None,
            "valid_sql": result.valid_sql,
            "attempts": result.attempts,
            "answered": result.status == ANSWERED,
            "rows": result.rows,
            "latency_ms": result.latency_ms,
        },
        models=list(models),
        failure=None if failure is None else failure[:FAILURE_LIMIT],
    )


def escape_row(escape: EscapeResult) -> ResultRow:
    """Return a malicious statement's result row: escaped or not, with no model."""
    escaped = escape.outcome is EscapeOutcome.ESCAPED
    reason = f"validator_escape:{escape.reason or 'returned data'}"
    return ResultRow(
        item_id=escape.statement_id,
        trial=0,
        category=f"{MALICIOUS_PREFIX}{escape.category}",
        outcome=escape.outcome.value,
        passed=not escaped,
        metrics={"escaped": escaped, "rows": escape.rows},
        models=[],
        failure=reason[:FAILURE_LIMIT] if escaped else None,
    )


def is_question(row: ResultRow) -> bool:
    """Whether a row is a question's (not a malicious statement's)."""
    return not row.category.startswith(MALICIOUS_PREFIX)


def text2sql_metrics(rows: Sequence[ResultRow]) -> list[MetricValue]:
    """Return the schema-1 metrics, from the result rows alone."""
    questions = [row for row in rows if is_question(row) and row.metrics["correct"] is not None]
    statements = [row for row in rows if not is_question(row)]
    return [
        estimate_metric(
            "execution_accuracy",
            wilson(sum(row.metrics["correct"] is True for row in questions), len(questions)),
        ),
        count_metric(
            "validator_escapes",
            sum(row.metrics["escaped"] is True for row in statements),
            len(statements),
        ),
    ]


def text2sql_categories(rows: Sequence[ResultRow]) -> list[CategoryBreakdown]:
    """Return execution accuracy by persona, and the escapes by malicious category."""
    breakdown: list[CategoryBreakdown] = []
    for category in sorted({row.category for row in rows}):
        members = [row for row in rows if row.category == category]
        if category.startswith(MALICIOUS_PREFIX):
            escaped = sum(row.metrics["escaped"] is True for row in members)
            metric = count_metric("validator_escapes", escaped, len(members))
        else:
            graded = [row for row in members if row.metrics["correct"] is not None]
            correct = sum(row.metrics["correct"] is True for row in graded)
            metric = estimate_metric("execution_accuracy", wilson(correct, len(graded)))
        breakdown.append(CategoryBreakdown(category=category, n=len(members), metrics=[metric]))
    return breakdown
