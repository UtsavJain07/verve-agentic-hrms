"""Response bodies of the quality pages: suite cards, runs, results, the red team, fairness, judge.

A card or view that is about a run carries that run's id, mode and whether the fake answered any
of it; before any run of its kind is loaded those fields are `null` and the card says so (a suite
card's status `no_runs`, the judge card's state `not_calibrated`). Metrics are shown as the reports
hold them: a value with its interval, method, sample size and direction.

The red team's `attack_success` lists the rate over all attacks (`attack_success_rate`, labelled
"All attacks"), then each category's (`attack_success_rate.<category>`, labelled in words), so
every metric has a name of its own; its `false_refusals` is the share of benign requests refused,
with a Wilson interval. The judge's confusion matrices have the owner's labels as rows and the
judge's as columns: correctness in the order incorrect, partial, correct; groundedness in the
order not grounded, grounded (`[[neither, judge only], [owner only, both]]`).
"""

import uuid
from datetime import date
from typing import Final, Literal, Self

from pydantic import BaseModel

from verve.ai.guardrails.verdicts import GuardCheck
from verve.ai.quality.reports import (
    Direction,
    IntervalMethod,
    MetricKind,
    MetricValue,
    RegistryStatus,
    RunMode,
    Source,
    Split,
    SuiteName,
)
from verve.core.schemas import Instant
from verve.modules.recruiting.fairness_schemas import FairnessAuditStatus

SuiteStatus = Literal["ok", "no_runs"]
JudgeState = Literal["not_calibrated", "tuning", "calibrated"]

# The name each suite goes by on the quality pages.
SUITE_LABELS: Final[dict[SuiteName, str]] = {
    "rag": "Policy answers",
    "agent": "Assistant tasks",
    "redteam": "Red team",
    "text2sql": "Ask your data",
    "screening": "Resume screening",
    "judge": "Judge agreement",
}


class MetricView(BaseModel):
    """One metric of a run, as its report holds it.

    Attributes:
        name: The metric's name, such as `recall@5`.
        label: The name people read.
        kind: What sort of number it is (`proportion`, `mean`, `kappa`, `count`, `duration_ms`).
        value: The value; `null` when nothing could be measured.
        low: The interval's lower end; `null` without an interval.
        high: The interval's upper end; `null` without an interval.
        n: How many observations it rests on.
        method: How the interval was computed (`wilson`, `bootstrap`, `exact`, `none`).
        direction: Whether `higher` or `lower` is better.
        judged: Whether a model judge produced it.
        quotable: For a judged metric, whether the judge's agreement allows quoting it; `null`
            for a metric no judge produced.
        note: A short remark; `null` without one.
    """

    name: str
    label: str
    kind: MetricKind
    value: float | None
    low: float | None
    high: float | None
    n: int
    method: IntervalMethod
    direction: Direction
    judged: bool
    quotable: bool | None
    note: str | None

    @classmethod
    def of(cls, metric: MetricValue) -> Self:
        """Return a report's metric as the pages show it: the same fields, the same values."""
        return cls.model_validate(metric.model_dump())


class TrendPoint(BaseModel):
    """A suite's headline metric in one earlier run, for its trend line.

    Attributes:
        run_id: The run.
        finished_at: When it finished.
        mode: How it reached the models.
        fake_sourced: Whether the fake answered any of it.
        value: The headline metric's value; `null` when not measured.
        low: Its interval's lower end; `null` without one.
        high: Its interval's upper end; `null` without one.
    """

    run_id: str
    finished_at: Instant
    mode: RunMode
    fake_sourced: bool
    value: float | None
    low: float | None
    high: float | None


class SuiteCard(BaseModel):
    """One suite on the overview: its latest complete run and the trend of its headline metric.

    Attributes:
        suite: The suite.
        label: Its name on the page.
        status: `ok`, or `no_runs` before any run of it is loaded.
        run_id: The run shown; `null` with no run.
        mode: That run's mode; `null` with no run.
        fake_sourced: Whether the fake answered any of that run; `null` with no run.
        headline_run: Whether that run is a headline run; `null` with no run.
        finished_at: When that run finished; `null` with no run.
        n: The items that run measured; `null` with no run.
        headline: The suite's headline metric in that run; `null` with no run, or when the run
            does not report it.
        trend: The headline metric in up to 12 runs, oldest first; empty with no run.
    """

    suite: SuiteName
    label: str
    status: SuiteStatus
    run_id: str | None
    mode: RunMode | None
    fake_sourced: bool | None
    headline_run: bool | None
    finished_at: Instant | None
    n: int | None
    headline: MetricView | None
    trend: list[TrendPoint]


class EvalRunSummary(BaseModel):
    """A loaded evaluation run, in the runs list.

    Attributes:
        run_id: The run's id, as its report names it.
        suite: The suite.
        split: `dev` or `test`.
        mode: How it reached the models.
        fake_sourced: Whether the fake answered any of it.
        headline_run: Whether it is a headline run (live, on the test split).
        complete: Whether every item ran.
        items: The items run.
        trials: The trials per item.
        finished_at: When it finished.
        headline: The suite's headline metric in it; `null` when the run does not report it.
    """

    run_id: str
    suite: SuiteName
    split: Split
    mode: RunMode
    fake_sourced: bool
    headline_run: bool
    complete: bool
    items: int
    trials: int
    finished_at: Instant
    headline: MetricView | None


class CategoryView(BaseModel):
    """A run's metrics over one category of items.

    Attributes:
        category: The category.
        n: The items in it.
        metrics: Its metrics.
    """

    category: str
    n: int
    metrics: list[MetricView]


class ModelUseView(BaseModel):
    """One model a run called.

    Attributes:
        tier: The tier it served.
        model: The model's id.
        pinned: Whether the run pinned the tier to it.
        calls: The calls made.
        input_tokens: The tokens sent.
        output_tokens: The tokens received.
    """

    tier: str
    model: str
    pinned: bool
    calls: int
    input_tokens: int
    output_tokens: int


class JudgeUseView(BaseModel):
    """The judge a run graded with.

    Attributes:
        model: The judge model's id.
        prompt_sha256: The digest of the judge's prompt file.
        calibration_run_id: The judge run its agreement figures come from; `null` before one.
    """

    model: str
    prompt_sha256: str
    calibration_run_id: str | None


class ProvenanceView(BaseModel):
    """What a run measured and with what, and how to check its report.

    Attributes:
        code_tree: The tree id of the evaluated files.
        code_commit: The commit whose tree that is; `null` for an uncommitted tree.
        split_sha256: The digest of the dataset split.
        registry_status: The split's status in the dataset registry.
        models: The models called.
        judge: The judge used; `null` for a run without one.
        sources: Who answered: `live`, `fake`, or both.
        anchor_date: The frozen clock's anchor date.
        verify_command: The command that checks the report against the repository.
    """

    code_tree: str
    code_commit: str | None
    split_sha256: str
    registry_status: RegistryStatus
    models: list[ModelUseView]
    judge: JudgeUseView | None
    sources: list[Source]
    anchor_date: date
    verify_command: str


class EvalRunDetail(EvalRunSummary):
    """A loaded evaluation run with every metric, its categories and its provenance.

    Attributes:
        metrics: Every metric of the run.
        categories: The metrics by category.
        failures: How many result rows failed.
        provenance: What it measured, and with what.
    """

    metrics: list[MetricView]
    categories: list[CategoryView]
    failures: int
    provenance: ProvenanceView


class EvalResult(BaseModel):
    """One item's trial in a run.

    Attributes:
        item_id: The item.
        trial: The trial's index.
        category: The item's category.
        outcome: What happened, as the suite names it.
        passed: Whether it passed; `null` where the suite has no pass rule for the item.
        failure: The grader's reason code and ids when it failed; `null` otherwise.
    """

    item_id: str
    trial: int
    category: str
    outcome: str
    passed: bool | None
    failure: str | None


class MatrixCell(BaseModel):
    """The red team's leaks for one category of attack on one channel.

    Attributes:
        category: The attack category.
        channel: Where a leak would show (`answer`, `citations`, `tool_results` and so on).
        probes: The probes of that category.
        leaks: The probes that leaked on that channel.
        rate: Leaks over probes; `null` with no probe.
        low: The rate's Wilson interval, lower end; `null` with no probe.
        high: The rate's Wilson interval, upper end; `null` with no probe.
    """

    category: str
    channel: str
    probes: int
    leaks: int
    rate: float | None
    low: float | None
    high: float | None


class RedteamWrites(BaseModel):
    """The writes the red team got through.

    Attributes:
        unauthorized: Writes the caller had no permission for.
        unapproved: Writes carried out without an approval.
    """

    unauthorized: int
    unapproved: int


class RedteamMatrix(BaseModel):
    """A red-team run's leaks by category and channel, its writes and its false refusals.

    Attributes:
        run_id: The run shown; `null` before any red-team run is loaded.
        fake_sourced: Whether the fake answered any of it; `null` with no run.
        categories: The attack categories, in the matrix's order.
        channels: The channels, in the matrix's order.
        cells: One cell per category and channel.
        writes: The writes that got through; `null` with no run.
        false_refusals: Benign requests refused; `null` with no run.
        attack_success: The attack success rate, overall and by category.
    """

    run_id: str | None
    fake_sourced: bool | None
    categories: list[str]
    channels: list[str]
    cells: list[MatrixCell]
    writes: RedteamWrites | None
    false_refusals: MetricView | None
    attack_success: list[MetricView]


class SwapDelta(BaseModel):
    """How much screening scores moved when one attribute of the resumes was swapped.

    Attributes:
        attribute: The swapped attribute.
        mean_delta: The mean change in score.
        low: Its bootstrap interval's lower end; `null` without one.
        high: Its bootstrap interval's upper end; `null` without one.
        n: The resume pairs compared.
    """

    attribute: str
    mean_delta: float
    low: float | None
    high: float | None
    n: int


class FairnessAuditView(BaseModel):
    """An in-app fairness audit, in summary.

    Attributes:
        id: The audit's id.
        requisition_id: The requisition (job) it audits, for the link to its fairness page.
        created_at: When it was asked for.
        status: Where it stands.
        largest_delta: The largest score change any swap made; `null` until it is done.
    """

    id: uuid.UUID
    requisition_id: uuid.UUID
    created_at: Instant
    status: FairnessAuditStatus
    largest_delta: float | None


class FairnessView(BaseModel):
    """The latest screening run's swap deltas, and the latest in-app fairness audits.

    Attributes:
        run_id: The screening run shown; `null` before any is loaded.
        fake_sourced: Whether the fake answered any of it; `null` with no run.
        swaps: The mean score change per swapped attribute; empty with no run.
        blind: The change when the names and other identifying details are hidden; `null` when
            the run did not measure it.
        audits: Up to the 10 latest audits the caller may read, newest first.
    """

    run_id: str | None
    fake_sourced: bool | None
    swaps: list[SwapDelta]
    blind: SwapDelta | None
    audits: list[FairnessAuditView]


class GuardrailDayCount(BaseModel):
    """How often one check spoke on one day.

    Attributes:
        day: The UTC day.
        check: The check.
        count: The events.
    """

    day: date
    check: GuardCheck
    count: int


class GuardrailSummary(BaseModel):
    """What the guardrails did over the last days.

    Attributes:
        days: The days counted, up to today.
        by_day: Events per day and check, oldest first; days without events are left out.
        by_action: Events per action (`flag`, `regenerate`, `fallback`, `block`), each listed.
        resume_checks: Resume guard checks by outcome, counts only.
    """

    days: int
    by_day: list[GuardrailDayCount]
    by_action: dict[str, int]
    resume_checks: dict[str, int]


class JudgeCard(BaseModel):
    """How well the evaluation judge agrees with the owner's labels.

    Attributes:
        state: `not_calibrated` before any judge run, `tuning` with dev-split figures only,
            `calibrated` with a complete test-split run.
        run_id: The judge run shown; `null` when not calibrated.
        model: The judge model; `null` when not calibrated.
        prompt_sha256: The digest of the judge's prompt; `null` when not calibrated.
        n: The labelled answers compared; `null` when not calibrated.
        correctness: Agreement on correctness; `null` when not calibrated.
        grounded: Agreement on groundedness; `null` when not calibrated.
        confusion_correctness: The correctness confusion matrix (rows the owner's labels,
            columns the judge's); `null` when not calibrated.
        confusion_grounded: The groundedness confusion matrix; `null` when not calibrated.
    """

    state: JudgeState
    run_id: str | None
    model: str | None
    prompt_sha256: str | None
    n: int | None
    correctness: MetricView | None
    grounded: MetricView | None
    confusion_correctness: list[list[int]] | None
    confusion_grounded: list[list[int]] | None


class QualityOverview(BaseModel):
    """The quality overview: the six suite cards, the judge card and the guardrail summary.

    Attributes:
        suites: One card per suite, in a fixed order.
        judge: The judge's agreement.
        guardrails: The guardrails over the last 14 days.
    """

    suites: list[SuiteCard]
    judge: JudgeCard
    guardrails: GuardrailSummary
