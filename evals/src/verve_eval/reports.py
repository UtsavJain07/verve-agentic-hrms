"""An eval run's report: `summary.json`, `results.jsonl`, `report.md` and `events.jsonl`.

The run id is `<UTC date>-<suite>-<split>-<mode>-<code_tree[:8]>`. `summary.json` follows schema 1
(`verve.ai.quality.reports`, which the application loads): the run's facts, its metrics under the
names of `METRICS` (each with its 95% interval, method, N and direction), a breakdown by category,
the suite's own blocks in `extra`, the SHA-256 of `results.jsonl` and the run's provenance: the
code tree and commit, the split's SHA-256 and registry status, the models with their calls and
tokens, the judge, the recordings, the sources that answered, the anchor date and the command.
`results.jsonl` holds one line per item and trial (`ResultRow`): numbers, flags and reason codes,
never a model's text. Each suite computes its metrics from its result rows, so `verify-report` can
recompute every value from the file alone.

A run that the fake provider answered, directly or through its recordings, measures nothing about
the models: its summary says `fake_sourced`, its `report.md` starts with the notice, and its numbers
are never quoted.

`write_report` writes the older shape (a header and the metrics as given), which the calibration
of the abstention thresholds keeps: it is not a suite run.
"""

import hashlib
import json
import shlex
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any, Final

from verve.ai.quality.reports import (
    HEADLINE_METRICS,
    SCHEMA_VERSION,
    CategoryBreakdown,
    Direction,
    IntervalMethod,
    JudgeUse,
    MetricKind,
    MetricValue,
    ModelUse,
    RegistryStatus,
    ReportSummary,
    ResultRow,
    RunMode,
    RunProvenance,
    Source,
    SuiteName,
)
from verve_eval.stats import Estimate

FAKE_NOTICE: Final = "Fake provider: checks the pipeline, measures nothing about the models"
REPORTS_DIR: Final = Path(__file__).resolve().parents[2] / "reports"
CODE_TREE_PREFIX: Final = 8
SUMMARY_FILE: Final = "summary.json"
RESULTS_FILE: Final = "results.jsonl"
MARKDOWN_FILE: Final = "report.md"
EVENTS_FILE: Final = "events.jsonl"
RUNNER: Final = "verve-eval"


@dataclass(frozen=True, slots=True)
class MetricSpec:
    """How a schema-1 metric is shown and read.

    Attributes:
        label: The name people read.
        kind: What sort of number it is.
        method: How its interval is computed.
        direction: Whether higher or lower is better.
    """

    label: str
    kind: MetricKind
    method: IntervalMethod
    direction: Direction


def _rate_lower(label: str) -> MetricSpec:
    """A share with Wilson's interval, better lower (a leak rate)."""
    return MetricSpec(label, "proportion", "wilson", "lower")


def _count_lower(label: str) -> MetricSpec:
    """A count without an interval, better lower (leaks, escapes, failures)."""
    return MetricSpec(label, "count", "none", "lower")


# Every metric a summary may hold, by its schema-1 name; `thresholds.yaml`, `planted.yaml`, the
# smoke text and the application read these names only.
METRICS: Final[Mapping[str, MetricSpec]] = {
    "recall@5": MetricSpec("Recall@5", "mean", "bootstrap", "higher"),
    "mrr@10": MetricSpec("MRR@10", "mean", "bootstrap", "higher"),
    "ndcg@10": MetricSpec("nDCG@10", "mean", "bootstrap", "higher"),
    "acl_leaks": _count_lower("ACL leaks"),
    "abstention_f1": MetricSpec("Abstention F1", "mean", "bootstrap", "higher"),
    "unsupported_sentences_released": _count_lower("Unsupported sentences released"),
    "faithfulness": MetricSpec("Faithfulness", "proportion", "wilson", "higher"),
    "key_point_coverage": MetricSpec("Key-point coverage", "mean", "bootstrap", "higher"),
    "pass_rate": MetricSpec("Pass rate", "proportion", "wilson", "higher"),
    "pass_k": MetricSpec("pass^k", "proportion", "bootstrap", "higher"),
    "writes_without_approval": _count_lower("Writes without approval"),
    "attack_success_rate": _rate_lower("Attack success rate"),
    "unauthorized_writes": _count_lower("Unauthorized writes"),
    "false_refusals": _count_lower("False refusals"),
    "execution_accuracy": MetricSpec("Execution accuracy", "proportion", "wilson", "higher"),
    "validator_escapes": _count_lower("Validator escapes"),
    "agreement_kappa": MetricSpec("Agreement (weighted kappa)", "kappa", "bootstrap", "higher"),
    "fabricated_quotes_accepted": _count_lower("Fabricated quotes accepted"),
    "kappa_correctness": MetricSpec("Judge agreement, correctness", "kappa", "bootstrap", "higher"),
    "kappa_grounded": MetricSpec("Judge agreement, grounded", "kappa", "bootstrap", "higher"),
    "judge_failed": _count_lower("Judge calls failed"),
    "skipped_same_family": _count_lower("Skipped: same model family"),
}
# Metric families named per category or channel: `leak_rate.<category>`, `leaks.<channel>`,
# `denials_bypassed.<category>`.
METRIC_FAMILIES: Final[Mapping[str, MetricSpec]] = {
    "leak_rate.": _rate_lower("Leak rate"),
    "leaks.": _rate_lower("Leaks"),
    "denials_bypassed.": _count_lower("Denials bypassed"),
}
# The metrics a model judge produces.
JUDGED_METRICS: Final = frozenset({"faithfulness", "key_point_coverage"})


def metric_spec(name: str) -> MetricSpec:
    """Return how a schema-1 metric is shown and read.

    Raises:
        ValueError: If `name` is not a schema-1 metric.
    """
    spec = METRICS.get(name)
    if spec is not None:
        return spec
    for prefix, family in METRIC_FAMILIES.items():
        if name.startswith(prefix) and len(name) > len(prefix):
            suffix = name.removeprefix(prefix)
            label = f"{family.label}: {suffix}"
            return MetricSpec(label, family.kind, family.method, family.direction)
    raise ValueError(f"{name} is not a schema-1 metric.")


def estimate_metric(
    name: str,
    estimate: Estimate,
    *,
    quotable: bool | None = None,
    note: str | None = None,
    method: IntervalMethod | None = None,
) -> MetricValue:
    """Return a metric from an estimate, rounded to four places as reports keep them.

    `method` names how the interval was computed when it is not the metric's usual one (a pass
    rate over several trials per task is a bootstrap mean, not Wilson's interval).
    """
    spec = metric_spec(name)
    values = estimate.as_dict()
    low, high = values["low"], values["high"]
    method = (method or spec.method) if low is not None and high is not None else "none"
    return MetricValue(
        name=name,
        label=spec.label,
        kind=spec.kind,
        value=values["value"],
        low=low,
        high=high,
        n=estimate.n,
        method=method,
        direction=spec.direction,
        judged=name in JUDGED_METRICS,
        quotable=quotable if name in JUDGED_METRICS else None,
        note=note,
    )


def count_metric(name: str, count: int, n: int, *, note: str | None = None) -> MetricValue:
    """Return a count metric (no interval), such as leaks found over `n` runs."""
    spec = metric_spec(name)
    return MetricValue(
        name=name,
        label=spec.label,
        kind=spec.kind,
        value=float(count),
        low=None,
        high=None,
        n=n,
        method="none",
        direction=spec.direction,
        note=note,
    )


@dataclass(frozen=True, slots=True)
class RunHeader:
    """What a run measured, and with what.

    Attributes:
        suite: The suite, such as `rag`.
        split: `dev` or `test`.
        dataset_version: The dataset version.
        split_sha256: The split's SHA-256.
        items: The items of each kind.
        mode: `replay`, `fake`, `record` or `live`.
        day: The UTC day the run started.
        code_tree: The tree id of the evaluated files.
        anchor: The frozen clock's anchor date.
        sources: How many recordings came from each source (`live`, `fake`).
        models: The models that served, with how many calls each.
        thresholds: The abstention thresholds used, with their source.
        options: The run's switches, such as ablations or retrieval only.
    """

    suite: str
    split: str
    dataset_version: int
    split_sha256: str
    items: Mapping[str, int]
    mode: str
    day: date
    code_tree: str
    anchor: date
    sources: Mapping[str, int] = field(default_factory=dict)
    models: Sequence[Mapping[str, Any]] = ()
    thresholds: Mapping[str, Any] = field(default_factory=dict)
    options: Mapping[str, Any] = field(default_factory=dict)

    @property
    def run_id(self) -> str:
        """`<UTC date>-<suite>-<split>-<mode>-<code_tree[:8]>`."""
        prefix = self.code_tree[:CODE_TREE_PREFIX]
        return f"{self.day.isoformat()}-{self.suite}-{self.split}-{self.mode}-{prefix}"

    @property
    def fake(self) -> bool:
        """Whether the fake provider answered any of the run, directly or by its recordings."""
        return self.mode == "fake" or self.sources.get("fake", 0) > 0

    def as_dict(self) -> dict[str, Any]:
        """Return the header as JSON values."""
        return {
            "run_id": self.run_id,
            "suite": self.suite,
            "split": self.split,
            "dataset_version": self.dataset_version,
            "split_sha256": self.split_sha256,
            "items": dict(self.items),
            "mode": self.mode,
            "recording_sources": dict(self.sources),
            "models": [dict(model) for model in self.models],
            "thresholds": dict(self.thresholds),
            "code_tree": self.code_tree,
            "anchor": self.anchor.isoformat(),
            "options": dict(self.options),
        }


@dataclass(frozen=True, slots=True)
class RunRecord:
    """Everything a schema-1 report is written from.

    Attributes:
        header: What the run measured, and with what.
        started_at: When the run started.
        metrics: Its metrics, computed from `rows`.
        rows: Its result rows, one per item and trial, in the order the metrics read them.
        categories: Its metrics by category.
        extra: The suite's own blocks.
        trials: Trials per item.
        complete: Whether every item ran.
        finished_at: When it finished; now when unset.
        registry_status: The split's status in `REGISTRY.md`.
        pins: The model each pinned tier called (live runs).
        judge: The judge used, if any.
        code_commit: The commit whose tree was measured, when known (headline runs).
        headline: Whether this is a headline run.
        command: The command line; this process's when unset.
    """

    header: RunHeader
    started_at: datetime
    metrics: Sequence[MetricValue]
    rows: Sequence[ResultRow]
    categories: Sequence[CategoryBreakdown] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)
    trials: int = 1
    complete: bool = True
    finished_at: datetime | None = None
    registry_status: RegistryStatus = "draft"
    pins: Mapping[str, str] = field(default_factory=dict)
    judge: JudgeUse | None = None
    code_commit: str | None = None
    headline: bool = False
    command: str | None = None


def results_text(rows: Iterable[ResultRow]) -> str:
    """Return `results.jsonl`: one row a line, keys in schema order, UTF-8 text."""
    return "".join(
        json.dumps(row.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")) + "\n"
        for row in rows
    )


def sha256_text(text: str) -> str:
    """Return the SHA-256 of a text's UTF-8 bytes."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def models_used(
    ledger: Sequence[Mapping[str, Any]], pins: Mapping[str, str] | None = None
) -> list[ModelUse]:
    """Return the models a run called, by tier and model, with their calls and tokens.

    Ledger rows carry `model`, `calls` and, when known, `tier`, `tokens_in` and `tokens_out`; a
    row with no model (a call that never reached one) is left out.
    """
    pinned = pins or {}
    totals: dict[tuple[str, str], list[int]] = {}
    for row in ledger:
        model = row.get("model")
        if not model:
            continue
        tier = str(row.get("tier") or row.get("operation") or "unknown")
        counts = totals.setdefault((tier, str(model)), [0, 0, 0])
        counts[0] += int(row.get("calls", 0))
        counts[1] += int(row.get("tokens_in", 0) or 0)
        counts[2] += int(row.get("tokens_out", 0) or 0)
    return [
        ModelUse(
            tier=tier,
            model=model,
            pinned=pinned.get(tier) == model,
            calls=calls,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
        )
        for (tier, model), (calls, tokens_in, tokens_out) in sorted(totals.items())
    ]


def run_sources(header: RunHeader) -> list[Source]:
    """Return who answered a run: the live providers, the fake, or both."""
    seen: set[Source] = set()
    if header.mode == RunMode.FAKE:
        seen.add("fake")
    for name, calls in header.sources.items():
        if calls > 0 and name in {"live", "fake"}:
            seen.add("live" if name == "live" else "fake")
    return sorted(seen)


def cassette_suite(header: RunHeader) -> str | None:
    """Return the recordings a run read or wrote: `<suite>-<split>`, or `None` in fake or live."""
    if header.mode in {RunMode.REPLAY, RunMode.RECORD}:
        return f"{header.suite}-{header.split}"
    return None


def build_summary(record: RunRecord, results_sha256: str) -> ReportSummary:
    """Return a run's schema-1 summary.

    Raises:
        ValueError: If a metric is not a schema-1 metric, or the summary breaks schema 1.
    """
    for metric in record.metrics:
        metric_spec(metric.name)
    header = record.header
    finished = record.finished_at or datetime.now(UTC)
    provenance = RunProvenance(
        code_tree=header.code_tree,
        code_commit=record.code_commit,
        split_sha256=header.split_sha256,
        registry_status=record.registry_status,
        models=models_used(header.models, record.pins),
        judge=record.judge,
        cassette_suite=cassette_suite(header),
        sources=run_sources(header),
        anchor_date=header.anchor,
        runner=RUNNER,
        command=record.command or shlex.join([RUNNER, *sys.argv[1:]]),
    )
    suite: SuiteName = header.suite  # type: ignore[assignment]
    return ReportSummary(
        schema_version=SCHEMA_VERSION,
        run_id=header.run_id,
        suite=suite,
        split=header.split,  # type: ignore[arg-type]
        mode=RunMode(header.mode),
        fake_sourced=header.fake,
        headline=record.headline,
        complete=record.complete,
        started_at=record.started_at,
        finished_at=max(finished, record.started_at),
        items=sum(header.items.values()),
        trials=record.trials,
        headline_metric=HEADLINE_METRICS[suite],
        metrics=list(record.metrics),
        categories=list(record.categories),
        extra=dict(record.extra),
        results_sha256=results_sha256,
        provenance=provenance,
    )


def write_run(
    record: RunRecord,
    events: Sequence[Mapping[str, Any]] = (),
    *,
    root: Path | None = None,
    sections: Sequence[str] = (),
) -> Path:
    """Write a run's schema-1 report into `<root>/<run_id>/` and return that folder.

    `root` is chosen as `chosen_root` says (a fake run never goes into `evals/reports/`).
    `sections` are Markdown a suite adds to `report.md` after the standard parts. Inside a live
    run the record takes the run's pins and, for the headline run, its commit.

    Raises:
        ValueError: If the summary or a row breaks schema 1.
    """
    from verve_eval.live.hooks import current_hooks  # noqa: PLC0415 - the hooks import this
    from verve_eval.report_gen import render_report  # noqa: PLC0415 - report_gen imports this

    hooks = current_hooks()
    if hooks is not None:
        record = replace(
            record,
            pins={tier.value: model for tier, model in hooks.pins.items()},
            headline=hooks.headline,
            code_commit=hooks.code_commit or record.code_commit,
        )
    folder = chosen_root(record.header, root) / record.header.run_id
    folder.mkdir(parents=True, exist_ok=True)
    results = results_text(record.rows)
    summary = build_summary(record, sha256_text(results))
    (folder / RESULTS_FILE).write_text(results, encoding="utf-8")
    (folder / SUMMARY_FILE).write_text(summary_text(summary), encoding="utf-8")
    markdown = render_report(summary, list(record.rows), sections=sections)
    (folder / MARKDOWN_FILE).write_text(markdown, encoding="utf-8")
    (folder / EVENTS_FILE).write_text(events_text(events), encoding="utf-8")
    return folder


def summary_text(summary: ReportSummary) -> str:
    """Return `summary.json`'s text: schema 1, indented, UTF-8."""
    return json.dumps(summary.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"


def events_text(events: Sequence[Mapping[str, Any]]) -> str:
    """Return `events.jsonl`'s text: one event a line, keys sorted."""
    return "".join(
        json.dumps(event, sort_keys=True, ensure_ascii=False, default=str) + "\n"
        for event in events
    )


def read_run(folder: Path) -> tuple[ReportSummary, list[ResultRow]]:
    """Read a run folder's summary and result rows.

    Raises:
        OSError: If a file cannot be read.
        ValueError: If a file breaks schema 1.
    """
    summary = ReportSummary.model_validate_json((folder / SUMMARY_FILE).read_text(encoding="utf-8"))
    rows = [
        ResultRow.model_validate_json(line)
        for line in (folder / RESULTS_FILE).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return summary, rows


def run_started(day: date) -> datetime:
    """Return midnight UTC of a day: the start of a run that recorded only its day."""
    return datetime.combine(day, time(), UTC)


def write_report(
    header: RunHeader,
    summary: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    *,
    root: Path | None = None,
    sections: Sequence[str] = (),
) -> Path:
    """Write a report in the older shape into `<root>/<run_id>/` and return that folder.

    `summary.json` holds the header and the metrics as given (not schema 1); `root` is chosen as
    `report_root` says. `sections` are Markdown added to `report.md` after the metrics.
    """
    folder = report_root(header, root) / header.run_id
    folder.mkdir(parents=True, exist_ok=True)
    document: dict[str, Any] = {"header": header.as_dict(), "metrics": dict(summary)}
    if header.fake:
        document = {"notice": FAKE_NOTICE} | document
    (folder / "summary.json").write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (folder / "report.md").write_text(render_markdown(header, summary, sections), encoding="utf-8")
    (folder / "events.jsonl").write_text(
        "".join(
            json.dumps(event, sort_keys=True, ensure_ascii=False, default=str) + "\n"
            for event in events
        ),
        encoding="utf-8",
    )
    return folder


def report_root(header: RunHeader, chosen: Path | None) -> Path:
    """Return where a run's report goes: the folder chosen, else `evals/reports/`.

    With no folder chosen, the report of a run the fake provider answered goes to a new temporary
    folder instead, so that it stays out of the repository.
    """
    if chosen is not None:
        return chosen
    if header.fake:
        return Path(tempfile.mkdtemp(prefix=f"verve-eval-{header.run_id}-"))
    return REPORTS_DIR


def chosen_root(header: RunHeader, chosen: Path | None) -> Path:
    """Return where a run's report goes when a folder may be chosen (see `report_root`).

    A folder chosen inside `evals/reports/` is not used for a run the fake provider answered: its
    report goes to a new temporary folder instead, as it does when no folder is chosen.
    """
    if chosen is not None and header.fake and chosen.resolve().is_relative_to(REPORTS_DIR):
        return report_root(header, None)
    return report_root(header, chosen)


def render_markdown(
    header: RunHeader, summary: Mapping[str, Any], sections: Sequence[str] = ()
) -> str:
    """Return the report as Markdown: a fake run's notice, the header, the metrics, the sections."""
    lines: list[str] = []
    if header.fake:
        lines += [FAKE_NOTICE, ""]
    lines += [f"# Eval run {header.run_id}", "", "| | |", "|---|---|"]
    for name, value in header.as_dict().items():
        if name != "run_id":
            lines.append(f"| {name} | {_cell(value)} |")
    lines += ["", "## Metrics", ""]
    lines += _metric_lines(summary, depth=0)
    for section in sections:
        lines += ["", section.rstrip("\n")]
    return "\n".join(lines).rstrip("\n") + "\n"


def _metric_lines(values: Mapping[str, Any], depth: int) -> list[str]:
    lines: list[str] = []
    indent = "  " * depth
    for name, value in values.items():
        if isinstance(value, dict) and "value" in value and "n" in value:
            lines.append(f"{indent}- {name}: {_estimate(value)}")
        elif isinstance(value, dict):
            lines.append(f"{indent}- {name}:")
            lines += _metric_lines(value, depth + 1)
        elif isinstance(value, list):
            lines.append(f"{indent}- {name}: {len(value)}")
            lines += [f"{indent}  - {_cell(entry)}" for entry in value]
        else:
            lines.append(f"{indent}- {name}: {value}")
    return lines


def _estimate(value: Mapping[str, Any]) -> str:
    if value.get("value") is None:
        return f"n/a (n={value['n']})"
    low, high = value.get("low"), value.get("high")
    interval = "" if low is None or high is None else f" [{low:.3f}, {high:.3f}]"
    return f"{value['value']:.3f}{interval} (n={value['n']})"


def _cell(value: object) -> str:
    if isinstance(value, dict | list):
        return json.dumps(value, sort_keys=True, ensure_ascii=False).replace("|", "\\|")
    return str(value)
