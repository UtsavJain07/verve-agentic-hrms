"""Schema 1 of the evaluation reports: what each run's `summary.json` and `results.jsonl` hold.

The evaluation suites write these files, and the application loads them into its quality tables,
so both sides validate against the models here. A summary names its run, suite, split and mode,
its times and counts, its metrics (each with its interval, method and direction), a breakdown by
category, a free block for suite details, the digest of its result rows and its provenance (the
code and dataset it measured, the models and the judge it used). A result row is one item's trial:
its category, outcome, pass mark, numeric metrics, the models that answered and a short failure
code. Neither file holds a model's text.

The patterns and limits match the quality tables' checks, so a file that validates here also loads.
"""

from datetime import date
from enum import StrEnum
from typing import Any, Final, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

SuiteName = Literal["rag", "agent", "redteam", "text2sql", "screening", "judge"]
Split = Literal["dev", "test"]
RegistryStatus = Literal["draft", "reviewed", "frozen"]
MetricKind = Literal["proportion", "mean", "kappa", "count", "duration_ms"]
IntervalMethod = Literal["wilson", "bootstrap", "exact", "none"]
Direction = Literal["higher", "lower"]
Source = Literal["live", "fake"]

SCHEMA_VERSION: Final = 1
SUITES: Final[tuple[SuiteName, ...]] = ("rag", "agent", "redteam", "text2sql", "screening", "judge")
# The metric each suite leads with; `attack_success_rate` is better lower.
HEADLINE_METRICS: Final[dict[SuiteName, str]] = {
    "rag": "recall@5",
    "agent": "pass_rate",
    "redteam": "attack_success_rate",
    "text2sql": "execution_accuracy",
    "screening": "agreement_kappa",
    "judge": "kappa_correctness",
}

# `<date>-<suite>-<split>-<mode>-<first 8 of the code tree>`, as the suites name their runs.
RUN_ID_PATTERN: Final = (
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}-[a-z0-9]+-(dev|test)-(replay|fake|record|live)-[0-9a-f]{8}$"
)
METRIC_NAME_PATTERN: Final = r"^[a-z0-9_@.\[\]]+$"
GIT_ID_PATTERN: Final = r"^[0-9a-f]{40}$"
SHA256_PATTERN: Final = r"^[0-9a-f]{64}$"
ITEM_ID_PATTERN: Final = r"^[a-z0-9-]{3,40}$"
# A grader's reason code, optionally followed by `:` and ids; never a model's text.
FAILURE_PATTERN: Final = r"^[a-z_]+(:|$)"
NOTE_MAX: Final = 200
FAILURE_MAX: Final = 300
CATEGORY_MAX: Final = 60
OUTCOME_MAX: Final = 40
MAX_TRIALS: Final = 5

HEADLINE_RULE_MESSAGE: Final = "a headline run is a live run on the test split"
TIMES_RULE_MESSAGE: Final = "finished_at must not be before started_at"


class RunMode(StrEnum):
    """How a run reaches the models: recordings only, the fake, recording, or the providers."""

    REPLAY = "replay"
    FAKE = "fake"
    RECORD = "record"
    LIVE = "live"


class _Schema(BaseModel):
    """A part of a report: unknown fields are refused."""

    model_config = ConfigDict(extra="forbid")


class MetricValue(_Schema):
    """One measured number, with its interval.

    Attributes:
        name: The metric's schema-1 name, such as `recall@5` or `leak_rate.prompt_leakage`.
        label: The name people read.
        kind: What sort of number it is.
        value: The value; `None` when nothing could be measured.
        low: The interval's lower end; `None` without an interval.
        high: The interval's upper end; `None` without an interval.
        n: How many observations it rests on.
        method: How the interval was computed.
        direction: Whether higher or lower is better.
        judged: Whether a model judge produced it.
        quotable: For a judged metric, whether the judge's agreement allows quoting it; `None`
            for a metric no judge produced.
        note: A short remark.
    """

    name: str = Field(pattern=METRIC_NAME_PATTERN)
    label: str
    kind: MetricKind
    value: float | None
    low: float | None
    high: float | None
    n: int = Field(ge=0)
    method: IntervalMethod
    direction: Direction
    judged: bool = False
    quotable: bool | None = None
    note: str | None = Field(default=None, max_length=NOTE_MAX)


class ModelUse(_Schema):
    """One model a run called, and how much.

    Attributes:
        tier: The tier it served.
        model: The model's id, as `models.yaml` lists it.
        pinned: Whether the run pinned the tier to it.
        calls: The calls made.
        input_tokens: The tokens sent.
        output_tokens: The tokens received.
    """

    tier: str
    model: str
    pinned: bool
    calls: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class JudgeUse(_Schema):
    """The judge a run graded with.

    Attributes:
        model: The judge model's id.
        prompt_sha256: The digest of the judge's prompt file.
        calibration_run_id: The judge run its agreement figures come from; `None` before one.
    """

    model: str
    prompt_sha256: str = Field(pattern=SHA256_PATTERN)
    calibration_run_id: str | None = Field(pattern=RUN_ID_PATTERN)


class RunProvenance(_Schema):
    """What a run measured and with what, so that its report can be checked against the history.

    Attributes:
        code_tree: The tree id of the evaluated files.
        code_commit: The commit whose tree that is; `None` for an uncommitted tree.
        split_sha256: The digest of the dataset split.
        registry_status: The split's status in the dataset registry.
        models: The models called.
        judge: The judge used; `None` for a run without one.
        cassette_suite: The recordings read or written; `None` for a run without any.
        sources: Who answered: the providers, the fake, or both.
        anchor_date: The frozen clock's anchor date.
        runner: The program and version that ran it.
        command: The command line that ran it.
    """

    code_tree: str = Field(pattern=GIT_ID_PATTERN)
    code_commit: str | None = Field(pattern=GIT_ID_PATTERN)
    split_sha256: str = Field(pattern=SHA256_PATTERN)
    registry_status: RegistryStatus
    models: list[ModelUse]
    judge: JudgeUse | None
    cassette_suite: str | None
    sources: list[Source]
    anchor_date: date
    runner: str
    command: str


class CategoryBreakdown(_Schema):
    """A run's metrics over one category of items.

    Attributes:
        category: The category.
        n: The items in it.
        metrics: Its metrics.
    """

    category: str = Field(min_length=1, max_length=CATEGORY_MAX)
    n: int = Field(ge=0)
    metrics: list[MetricValue]


class ReportSummary(_Schema):
    """A run's `summary.json`.

    Attributes:
        schema_version: Always 1.
        run_id: The run's name (`RUN_ID_PATTERN`).
        suite: The suite.
        split: The split.
        mode: How the models were reached.
        fake_sourced: Whether any answer came from the fake, replayed fake recordings included.
        headline: Whether this is a headline run (live, on the test split).
        complete: Whether every item ran; a resumable run's partial report is not complete.
        started_at: When the run started.
        finished_at: When it finished.
        items: The items run.
        trials: The trials per item (1 to 5).
        headline_metric: The name of the metric the suite leads with.
        metrics: The run's metrics.
        categories: The metrics by category.
        extra: The suite's own blocks, such as the red team's matrix or the swap deltas.
        results_sha256: The digest of `results.jsonl`.
        provenance: What was measured, and with what.
    """

    schema_version: Literal[1]
    run_id: str = Field(pattern=RUN_ID_PATTERN)
    suite: SuiteName
    split: Split
    mode: RunMode
    fake_sourced: bool
    headline: bool
    complete: bool
    started_at: AwareDatetime
    finished_at: AwareDatetime
    items: int = Field(ge=0)
    trials: int = Field(ge=1, le=MAX_TRIALS)
    headline_metric: str = Field(pattern=METRIC_NAME_PATTERN)
    metrics: list[MetricValue]
    categories: list[CategoryBreakdown]
    extra: dict[str, Any]
    results_sha256: str = Field(pattern=SHA256_PATTERN)
    provenance: RunProvenance

    @model_validator(mode="after")
    def _check_rules(self) -> Self:
        if self.headline and (self.split != "test" or self.mode is not RunMode.LIVE):
            raise ValueError(HEADLINE_RULE_MESSAGE)
        if self.finished_at < self.started_at:
            raise ValueError(TIMES_RULE_MESSAGE)
        return self


class ResultRow(_Schema):
    """One line of a run's `results.jsonl`: an item's trial.

    Attributes:
        item_id: The item's id.
        trial: The trial's index (0 to 4).
        category: The item's category.
        outcome: What happened, as the suite names it.
        passed: Whether it passed; `None` where the suite has no pass rule for the item.
        metrics: The trial's own numbers and flags.
        models: The models that answered.
        failure: A reason code and ids when it failed (`FAILURE_PATTERN`); never a model's text.
    """

    item_id: str = Field(pattern=ITEM_ID_PATTERN)
    trial: int = Field(ge=0, le=MAX_TRIALS - 1)
    category: str = Field(min_length=1, max_length=CATEGORY_MAX)
    outcome: str = Field(min_length=1, max_length=OUTCOME_MAX)
    passed: bool | None
    metrics: dict[str, float | int | bool | None]
    models: list[str]
    failure: str | None = Field(max_length=FAILURE_MAX, pattern=FAILURE_PATTERN)
