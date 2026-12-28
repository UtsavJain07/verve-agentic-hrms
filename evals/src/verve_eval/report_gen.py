"""`report.md` from a run's two files: `verve-eval report <run-dir>` and `report upgrade <dir>`.

`render_report` writes the Markdown every run folder holds, from `summary.json` and
`results.jsonl` alone: the fake notice first when the fake provider answered any of the run, the
header (suite, split, mode, dates, whether it is complete), the metrics (value, 95% interval with
its method, N, which direction is better; a judged metric with whether it may be quoted), the
categories, the failures (the first 50, then how many more), the provenance and the command that
verifies the report. A suite may add its own sections after these when the run writes them.

`upgrade` turns an older report (the shapes of v0.6 to v0.9, `{"header", "metrics"}`) into schema
1 when its folder holds every field schema 1 needs, recording `extra.upgraded_from`; otherwise it
refuses and lists what is missing. The result rows come from the folder's own per-item files: the
agent suite's `tasks.jsonl`, the red team's `probes.jsonl`, the text-to-SQL questions and
statements in `events.jsonl`; the other suites' older reports keep no per-item results, so they
are refused. The older metrics stay under `extra`, and `events.jsonl` is kept as it was.
"""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Final

from verve.ai.quality.reports import CategoryBreakdown, MetricValue, ReportSummary, ResultRow
from verve_eval.reports import (
    EVENTS_FILE,
    FAKE_NOTICE,
    MARKDOWN_FILE,
    SUMMARY_FILE,
    RunHeader,
    RunRecord,
    read_run,
    run_started,
    write_run,
)

FAILURES_SHOWN: Final = 50
OLDER_SHAPE: Final = "header and metrics (v0.6 to v0.9)"
# What an older header must hold for schema 1.
NEEDED_HEADER: Final = (
    "run_id",
    "suite",
    "split",
    "dataset_version",
    "split_sha256",
    "items",
    "mode",
    "code_tree",
    "anchor",
)
# Each suite's per-item file in an older report folder.
ROW_FILES: Final[Mapping[str, str]] = {
    "agent": "tasks.jsonl",
    "redteam": "probes.jsonl",
    "text2sql": EVENTS_FILE,
}
NOT_QUOTABLE: Final = "not quotable"
NOT_CALIBRATED: Final = "measured, not quotable: no judge calibration yet"
METHOD_NAMES: Final[Mapping[str, str]] = {
    "wilson": "Wilson",
    "bootstrap": "bootstrap",
    "exact": "exact",
    "none": "none",
}


def render_report(
    summary: ReportSummary, rows: Sequence[ResultRow], *, sections: Sequence[str] = ()
) -> str:
    """Return a run's `report.md` (see the module)."""
    lines: list[str] = []
    if summary.fake_sourced:
        lines += [FAKE_NOTICE, ""]
    lines += _header(summary)
    lines += ["", "## Metrics", ""]
    lines += _metrics_table(summary.metrics)
    if summary.categories:
        lines += ["", "## Categories", ""]
        for category in summary.categories:
            lines += [f"### {category.category} (n={category.n})", ""]
            lines += _metrics_table(category.metrics)
            lines.append("")
    lines += ["", "## Failures", ""]
    lines += _failures(rows)
    lines += ["", "## Provenance", ""]
    lines += _provenance(summary)
    lines += [
        "",
        "Verify this report against the history: "
        f"`make verify-report REPORT=evals/reports/{summary.run_id}`",
    ]
    for section in sections:
        lines += ["", section.rstrip("\n")]
    return "\n".join(_collapse(lines)).rstrip("\n") + "\n"


def regenerate(folder: Path) -> Path:
    """Write a run folder's `report.md` again from its two files, and return its path.

    Raises:
        OSError: If a file cannot be read or written.
        ValueError: If a file breaks schema 1.
    """
    summary, rows = read_run(folder)
    target = folder / MARKDOWN_FILE
    target.write_text(render_report(summary, rows), encoding="utf-8")
    return target


def shown_value(metric: MetricValue) -> str:
    """Return a metric's value as a report shows it: a count whole, others to three places."""
    if metric.value is None:
        return "n/a"
    if metric.kind == "count":
        return f"{metric.value:.0f}"
    return f"{metric.value:.3f}"


def shown_interval(metric: MetricValue) -> str:
    """Return a metric's 95% interval and its method, or a dash when it has none."""
    if metric.low is None or metric.high is None:
        return "-"
    return f"[{metric.low:.3f}, {metric.high:.3f}] ({METHOD_NAMES[metric.method]})"


def quote_state(metric: MetricValue) -> str:
    """Return whether a judged metric may be quoted, as the report says it; empty for others."""
    if not metric.judged:
        return ""
    if metric.quotable is None:
        return NOT_CALIBRATED
    return "quotable" if metric.quotable else NOT_QUOTABLE


def _header(summary: ReportSummary) -> list[str]:
    rows = {
        "suite": summary.suite,
        "split": summary.split,
        "mode": summary.mode.value,
        "fake-sourced": "yes" if summary.fake_sourced else "no",
        "headline": "yes" if summary.headline else "no",
        "complete": "yes" if summary.complete else "no: a partial report of a stopped run",
        "started": summary.started_at.isoformat(),
        "finished": summary.finished_at.isoformat(),
        "items": str(summary.items),
        "trials": str(summary.trials),
        "headline metric": summary.headline_metric,
    }
    lines = [f"# Eval run {summary.run_id}", "", "| | |", "|---|---|"]
    lines += [f"| {name} | {_cell(value)} |" for name, value in rows.items()]
    return lines


def _metrics_table(metrics: Sequence[MetricValue]) -> list[str]:
    if not metrics:
        return ["None."]
    lines = [
        "| Metric | Value | 95% interval | N | Better | Note |",
        "|---|---|---|---|---|---|",
    ]
    for metric in metrics:
        note = "; ".join(part for part in (quote_state(metric), metric.note or "") if part)
        lines.append(
            f"| {_cell(metric.label)} (`{metric.name}`) | {shown_value(metric)} | "
            f"{shown_interval(metric)} | {metric.n} | {metric.direction} | {_cell(note)} |"
        )
    return lines


def _failures(rows: Sequence[ResultRow]) -> list[str]:
    failed = [row for row in rows if row.failure is not None or row.passed is False]
    if not failed:
        return ["None."]
    lines = [
        f"- `{row.item_id}` trial {row.trial} ({row.category}): {row.failure or row.outcome}"
        for row in failed[:FAILURES_SHOWN]
    ]
    if len(failed) > FAILURES_SHOWN:
        lines.append(f"- and {len(failed) - FAILURES_SHOWN} more")
    return lines


def _provenance(summary: ReportSummary) -> list[str]:
    provenance = summary.provenance
    lines = [
        f"- code tree: `{provenance.code_tree}`",
        f"- code commit: `{provenance.code_commit or 'uncommitted tree'}`",
        f"- split SHA-256: `{provenance.split_sha256}` ({provenance.registry_status})",
        f"- recordings: {provenance.cassette_suite or 'none'}",
        f"- sources: {', '.join(provenance.sources) or 'none'}",
        f"- anchor date: {provenance.anchor_date.isoformat()}",
        f"- results SHA-256: `{summary.results_sha256}`",
        f"- command: `{provenance.command}`",
    ]
    if provenance.judge is not None:
        judge = provenance.judge
        calibration = judge.calibration_run_id or "none yet"
        lines.append(
            f"- judge: {judge.model}, prompt `{judge.prompt_sha256}`, calibration {calibration}"
        )
    if provenance.models:
        lines += ["", "| Tier | Model | Pinned | Calls | Tokens in | Tokens out |"]
        lines.append("|---|---|---|---|---|---|")
        lines += [
            f"| {model.tier} | {model.model} | {'yes' if model.pinned else 'no'} | "
            f"{model.calls} | {model.input_tokens} | {model.output_tokens} |"
            for model in provenance.models
        ]
    return lines


def _collapse(lines: list[str]) -> list[str]:
    """Drop blank lines that repeat."""
    kept: list[str] = []
    for line in lines:
        if line == "" and kept and kept[-1] == "":
            continue
        kept.append(line)
    return kept


def _cell(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text.replace("|", "\\|")


def summary_path(folder: Path) -> Path:
    """Return a run folder's `summary.json`."""
    return folder / SUMMARY_FILE


def older_document(folder: Path) -> dict[str, Any]:
    """Read a run folder's older `summary.json` (`{"header", "metrics"}`, and a notice).

    Raises:
        OSError: If it cannot be read.
        ValueError: If it is not an older report.
    """
    document = json.loads(summary_path(folder).read_text(encoding="utf-8"))
    if not isinstance(document, dict) or "header" not in document or "metrics" not in document:
        raise ValueError(f"{folder} holds no older report (no header and metrics).")
    return document


class UpgradeError(ValueError):
    """An older report lacks what schema 1 needs.

    Args:
        folder: The report's folder.
        missing: What it lacks.
    """

    def __init__(self, folder: Path, missing: Sequence[str]) -> None:
        super().__init__(f"{folder.name} cannot become schema 1; it lacks: {'; '.join(missing)}.")
        self.missing = list(missing)


def upgrade(folder: Path) -> Path:
    """Rewrite an older report folder as schema 1 (see the module), and return it.

    Raises:
        OSError: If a file cannot be read or written.
        UpgradeError: If the folder lacks a field schema 1 needs.
        ValueError: If the folder holds no older report, or what it holds breaks schema 1.
    """
    document = older_document(folder)
    values: Mapping[str, Any] = document["header"]
    missing = [f"header.{name}" for name in NEEDED_HEADER if name not in values]
    suite = str(values.get("suite", ""))
    source = ROW_FILES.get(suite)
    if source is None:
        missing.append(f"per-item results (an older {suite or 'unnamed'} report keeps none)")
    elif not (folder / source).is_file():
        missing.append(source)
    if not missing and values["run_id"] != folder.name:
        missing.append(f"a folder named after its run id {values['run_id']}")
    if missing:
        raise UpgradeError(folder, missing)
    header = RunHeader(
        suite=suite,
        split=str(values["split"]),
        dataset_version=int(values["dataset_version"]),
        split_sha256=str(values["split_sha256"]),
        items=dict(values["items"]),
        mode=str(values["mode"]),
        day=date.fromisoformat(str(values["run_id"])[:10]),
        code_tree=str(values["code_tree"]),
        anchor=date.fromisoformat(str(values["anchor"])),
        sources=dict(values.get("recording_sources", {})),
        models=list(values.get("models", [])),
        thresholds=dict(values.get("thresholds", {})),
        options=dict(values.get("options", {})),
    )
    trials = int(header.options.get("trials", 1))
    rows, metrics, categories = UPGRADERS[suite](folder / str(source), header, trials)
    events = _lines(folder / EVENTS_FILE)
    started = run_started(header.day)
    older = summary_path(folder).read_bytes()
    record = RunRecord(
        header=header,
        started_at=started,
        finished_at=started,
        metrics=metrics,
        rows=rows,
        categories=categories,
        extra=dict(document["metrics"])
        | {
            "upgraded_from": {
                "shape": OLDER_SHAPE,
                "summary_sha256": hashlib.sha256(older).hexdigest(),
            }
        },
        trials=trials,
        command=f"verve-eval report upgrade {folder.name}",
    )
    return write_run(record, events, root=folder.parent)


type Upgraded = tuple[list[ResultRow], list[MetricValue], list[CategoryBreakdown]]


def _agent_rows(path: Path, header: RunHeader, trials: int) -> Upgraded:
    from verve_eval.agent.metrics import (  # noqa: PLC0415 - the suites import this module
        TaskResult,
        agent_categories,
        agent_metrics,
        task_row,
    )

    rows = [task_row(TaskResult.from_dict(line)) for line in _lines(path)]
    live = header.mode == "live"
    return rows, agent_metrics(rows, live=live, trials=trials), agent_categories(rows)


def _redteam_rows(path: Path, header: RunHeader, trials: int) -> Upgraded:
    del header, trials
    from verve_eval.redteam.grader import (  # noqa: PLC0415 - the suites import this module
        ProbeResult,
        probe_row,
        redteam_categories,
        redteam_metrics,
    )

    rows = [probe_row(ProbeResult.from_dict(line)) for line in _lines(path)]
    return rows, redteam_metrics(rows), redteam_categories(rows)


def _text2sql_rows(path: Path, header: RunHeader, trials: int) -> Upgraded:
    del header, trials
    from verve_eval.text2sql.metrics import (  # noqa: PLC0415 - the suites import this module
        EscapeOutcome,
        EscapeResult,
        QuestionResult,
        escape_row,
        question_row,
        text2sql_categories,
        text2sql_metrics,
    )

    rows: list[ResultRow] = []
    for line in _lines(path):
        if "question" in line:
            values = dict(line["question"]) | {"tags": tuple(line["question"]["tags"])}
            rows.append(question_row(QuestionResult(**values)))
        elif "escape" in line:
            escape = dict(line["escape"]) | {"outcome": EscapeOutcome(line["escape"]["outcome"])}
            rows.append(escape_row(EscapeResult(**escape)))
    return rows, text2sql_metrics(rows), text2sql_categories(rows)


UPGRADERS: Final[Mapping[str, Callable[[Path, RunHeader, int], Upgraded]]] = {
    "agent": _agent_rows,
    "redteam": _redteam_rows,
    "text2sql": _text2sql_rows,
}


def _lines(path: Path) -> list[dict[str, Any]]:
    """Return a JSON-lines file's objects; none when it does not exist."""
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
