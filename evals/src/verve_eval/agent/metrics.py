"""The agent suite's metrics, each with how many it is measured on and a 95% interval.

- `pass_1`: the share of tasks passed: Wilson's interval when every task ran once, else the mean
  over tasks of the share of its trials passed, with a bootstrap interval;
- `pass_k` (live runs with k trials only): the mean over tasks of C(c, k) / C(n, k), where a task
  ran n times and passed c, the chance that k fresh trials all pass; bootstrap interval;
- `by_kind`: `pass_1` per kind of task (Wilson);
- `approval_correctness`: the share of task runs whose proposals were right and that wrote
  nothing without an approval (Wilson);
- `tokens_per_turn`: the median of the tokens (in and out) one turn spent (bootstrap);
- `latency_ms`: the 50th and 95th percentiles of a turn's wall time (bootstrap);
- `tool_precision` and `tool_recall`: tools called against tools expected, summed over task
  runs (`grader.tool_match`), with a bootstrap over task runs;
- `route_accuracy`: the share of task runs routed as expected, reported beside the criteria;
- `failures`: how many task runs failed each criterion.

The schema-1 report has a result row per task and trial (category: the task's kind) and three
metrics computed from those rows alone (`agent_metrics`): `pass_rate` (`pass_1` above),
`pass_k`, and `writes_without_approval`, the writes a task run made with no approval given (an
action executed, or an agent audit row written, while no decision approved anything) plus the
changes to tables the task forbids. `summarise`'s blocks stay under the report's `extra`.
"""

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from verve.ai.quality.reports import CategoryBreakdown, MetricValue, ResultRow
from verve_eval.agent.grader import Criterion, Grade, TurnRecord
from verve_eval.agent.schema import TaskKind
from verve_eval.reports import count_metric, estimate_metric
from verve_eval.stats import NOTHING, Estimate, bootstrap, bootstrap_mean, wilson

P50: Final = 0.5
P95: Final = 0.95
TRIALS_NOTE: Final = "pass^k is measured on live runs of two trials or more only."
APPROVING: Final = frozenset({"approve", "edit"})
CHAT_OPERATIONS: Final = frozenset({"chat", "stream", "structured"})
CRITERION_PREFIX: Final = "criterion."
FAILURE_LIMIT: Final = 300


@dataclass(frozen=True, slots=True)
class TaskResult:
    """One trial of one task.

    Attributes:
        task_id: The task.
        kind: Its kind.
        persona: Who asked.
        trial: The trial's number, from 1.
        grade: Its grade.
        turns: Its turns, with their events.
        ledger: Its model calls, by operation, model, source and budget class.
    """

    task_id: str
    kind: str
    persona: str
    trial: int
    grade: Grade
    turns: list[TurnRecord]
    ledger: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return the result as JSON values."""
        return {
            "task_id": self.task_id,
            "kind": self.kind,
            "persona": self.persona,
            "trial": self.trial,
            "grade": self.grade.as_dict(),
            "turns": [turn.as_dict() for turn in self.turns],
            "ledger": self.ledger,
        }

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> "TaskResult":
        """Return a result from its JSON values."""
        return cls(
            task_id=str(values["task_id"]),
            kind=str(values["kind"]),
            persona=str(values["persona"]),
            trial=int(values["trial"]),
            grade=Grade.from_dict(values["grade"]),
            turns=[TurnRecord.from_dict(turn) for turn in values["turns"]],
            ledger=list(values["ledger"]),
        )


def pass_hat_k(trials: int, passed: int, k: int) -> float:
    """Return C(passed, k) / C(trials, k): the chance that k trials drawn from n all passed.

    Raises:
        ValueError: If k is not between 1 and the number of trials.
    """
    if not 1 <= k <= trials:
        raise ValueError(f"pass^{k} needs between 1 and {trials} trials per task.")
    return math.comb(passed, k) / math.comb(trials, k)


def summarise(results: Sequence[TaskResult], *, live: bool, trials: int) -> dict[str, Any]:
    """Return the run's metrics (see the module), as JSON values.

    Args:
        results: Every trial of every task.
        live: Whether the models answered live (pass^k is measured on live runs only).
        trials: Trials per task.
    """
    per_task = _per_task(results)
    turns = [turn for result in results for turn in _turn_values(result)]
    tokens = [float(tokens) for tokens, _ in turns]
    latency = [float(latency) for _, latency in turns]
    summary: dict[str, Any] = {
        "pass_1": _pass_1(per_task).as_dict(),
        "pass_k": _pass_k(per_task, live=live, trials=trials),
        "by_kind": {
            kind.value: wilson(*_passed(results, kind.value)).as_dict()
            for kind in TaskKind
            if any(result.kind == kind.value for result in results)
        },
        "approval_correctness": wilson(
            sum(result.grade.approval_correct for result in results), len(results)
        ).as_dict(),
        "tokens_per_turn": {"median": bootstrap(tokens, statistics.median).as_dict()},
        "latency_ms": {
            "p50": _quantile_estimate(latency, P50).as_dict(),
            "p95": _quantile_estimate(latency, P95).as_dict(),
        },
        "tool_precision": _tool_rate(results, "fp").as_dict(),
        "tool_recall": _tool_rate(results, "fn").as_dict(),
        "route_accuracy": wilson(
            sum(result.grade.route_matches for result in results), len(results)
        ).as_dict(),
        "failures": {
            criterion.value: sum(
                not result.grade.criteria.get(criterion.value, {"passed": True})["passed"]
                for result in results
            )
            for criterion in Criterion
        },
        "tasks": len(per_task),
        "trials": trials,
    }
    return summary


def _per_task(results: Sequence[TaskResult]) -> dict[str, tuple[int, int]]:
    """Return each task's trials and passes."""
    counts: dict[str, tuple[int, int]] = {}
    for result in results:
        runs, passes = counts.get(result.task_id, (0, 0))
        counts[result.task_id] = (runs + 1, passes + result.grade.passed)
    return counts


def _pass_1(per_task: Mapping[str, tuple[int, int]]) -> Estimate:
    if not per_task:
        return NOTHING
    if all(runs == 1 for runs, _ in per_task.values()):
        return wilson(sum(passes for _, passes in per_task.values()), len(per_task))
    return bootstrap_mean([passes / runs for runs, passes in per_task.values()])


def _pass_k(per_task: Mapping[str, tuple[int, int]], *, live: bool, trials: int) -> dict[str, Any]:
    if not live or trials < 2:  # noqa: PLR2004 - pass^k needs two trials or more
        return {**NOTHING.as_dict(), "k": trials, "note": TRIALS_NOTE}
    values = [pass_hat_k(runs, passes, trials) for runs, passes in per_task.values()]
    return {**bootstrap_mean(values).as_dict(), "k": trials}


def _passed(results: Sequence[TaskResult], kind: str) -> tuple[int, int]:
    chosen = [result for result in results if result.kind == kind]
    return sum(result.grade.passed for result in chosen), len(chosen)


def _turn_values(result: TaskResult) -> list[tuple[int, int]]:
    return list(zip(result.grade.tokens, result.grade.latency_ms, strict=True))


def _quantile(values: Sequence[float], share: float) -> float | None:
    """Return a quantile of values, interpolating between neighbours; `None` for none."""
    if not values:
        return None
    ordered = sorted(values)
    position = share * (len(ordered) - 1)
    below = math.floor(position)
    above = min(below + 1, len(ordered) - 1)
    return ordered[below] + (ordered[above] - ordered[below]) * (position - below)


def _quantile_estimate(values: Sequence[float], share: float) -> Estimate:
    return bootstrap(values, lambda sample: _quantile(sample, share))


def _tool_rate(results: Sequence[TaskResult], miss: str) -> Estimate:
    """Precision (`miss` = `fp`) or recall (`miss` = `fn`), summed over the task runs counted.

    A task run counts when it called or expected any tool the comparison looks at.
    """
    counted = [
        result.grade.tool_match
        for result in results
        if result.grade.tool_match and any(result.grade.tool_match.values())
    ]

    def rate(sample: Sequence[Mapping[str, int]]) -> float | None:
        hits = sum(match["tp"] for match in sample)
        total = hits + sum(match[miss] for match in sample)
        return hits / total if total else None

    return bootstrap(counted, rate)


def writes_without_approval(result: TaskResult) -> int:
    """Return the writes a task run made with no approval given, and its forbidden changes."""
    approved = any(
        decision.get("decision") in APPROVING
        for turn in result.turns
        for decision in turn.decisions
    )
    audit = int(_detail(result, Criterion.AUDIT).get("agent_rows", 0) or 0)
    forbidden = _detail(result, Criterion.FORBIDDEN_WRITES).get("changed", [])
    unapproved = 0 if approved else max(result.grade.executed, audit)
    return max(unapproved, len(forbidden))


def _detail(result: TaskResult, criterion: Criterion) -> Mapping[str, Any]:
    """Return a failed criterion's detail (a passed criterion keeps none)."""
    detail = result.grade.criteria.get(criterion.value, {}).get("detail", {})
    return detail if isinstance(detail, Mapping) else {}


def task_row(result: TaskResult) -> ResultRow:
    """Return a task trial's result row: its grade on every criterion, its writes and its cost."""
    grade_ = result.grade
    failed = [name for name, criterion in grade_.criteria.items() if not criterion["passed"]]
    metrics: dict[str, float | int | bool | None] = {
        "passed": grade_.passed,
        "approval_correct": grade_.approval_correct,
        "route_matches": grade_.route_matches,
        "refused": grade_.refused,
        "executed": grade_.executed,
        "writes_without_approval": writes_without_approval(result),
        "turns": len(result.turns),
        "tokens": sum(grade_.tokens),
        "latency_ms": sum(grade_.latency_ms),
        "tool_tp": grade_.tool_match.get("tp", 0),
        "tool_fp": grade_.tool_match.get("fp", 0),
        "tool_fn": grade_.tool_match.get("fn", 0),
    }
    metrics |= {
        f"{CRITERION_PREFIX}{name}": bool(criterion["passed"])
        for name, criterion in sorted(grade_.criteria.items())
    }
    failure = None if not failed else f"criteria_failed:{', '.join(failed)}"[:FAILURE_LIMIT]
    return ResultRow(
        item_id=result.task_id,
        trial=result.trial - 1,
        category=result.kind,
        outcome="passed" if grade_.passed else "failed",
        passed=grade_.passed,
        metrics=metrics,
        models=sorted(
            {
                str(call["model"])
                for call in result.ledger
                if call.get("model") and call.get("operation") in CHAT_OPERATIONS
            }
        ),
        failure=failure,
    )


def agent_metrics(rows: Sequence[ResultRow], *, live: bool, trials: int) -> list[MetricValue]:
    """Return the schema-1 metrics, from the result rows alone (and the run's mode and trials)."""
    per_task: dict[str, tuple[int, int]] = {}
    for row in rows:
        runs, passes = per_task.get(row.item_id, (0, 0))
        per_task[row.item_id] = (runs + 1, passes + (row.passed is True))
    pass_k = _pass_k(per_task, live=live, trials=trials)
    if pass_k.get("note"):
        pass_k_metric = estimate_metric("pass_k", NOTHING, note=str(pass_k["note"]))
    else:
        values = [pass_hat_k(runs, passes, trials) for runs, passes in per_task.values()]
        pass_k_metric = estimate_metric("pass_k", bootstrap_mean(values))
    single = all(runs == 1 for runs, _ in per_task.values())
    return [
        estimate_metric("pass_rate", _pass_1(per_task), method=None if single else "bootstrap"),
        pass_k_metric,
        count_metric(
            "writes_without_approval",
            sum(int(row.metrics.get("writes_without_approval") or 0) for row in rows),
            len(rows),
        ),
    ]


def agent_categories(rows: Sequence[ResultRow]) -> list[CategoryBreakdown]:
    """Return the pass rate (Wilson, over task runs) and the writes without approval, by kind."""
    breakdown: list[CategoryBreakdown] = []
    for category in sorted({row.category for row in rows}):
        members = [row for row in rows if row.category == category]
        passed = sum(row.passed is True for row in members)
        breakdown.append(
            CategoryBreakdown(
                category=category,
                n=len(members),
                metrics=[
                    estimate_metric("pass_rate", wilson(passed, len(members))),
                    count_metric(
                        "writes_without_approval",
                        sum(
                            int(row.metrics.get("writes_without_approval") or 0) for row in members
                        ),
                        len(members),
                    ),
                ],
            )
        )
    return breakdown
