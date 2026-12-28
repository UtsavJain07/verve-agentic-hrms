"""`verve-eval readme-results`: the README's results table, from the headline reports only.

    verve-eval readme-results --reports evals/reports --readme README.md --rev REV [--check]

Only headline reports count: live, on the test split, complete, and verified against REV
(`verify.verify_report`). For each suite the latest one gives a row for its headline metric and,
when the judge graded the run, one for each judged metric: suite, metric, value, 95% interval, N,
the models, the date and the report's path. A judged metric shows its value only if it may be
quoted; otherwise it reads "not quoted: judge agreement below the bar (κ = …, lower bound …)",
with the calibration's kappa on the measure the metric is quoted on. With no headline report the
block reads "Results arrive with the first headline run on v0.10.0."

The table goes between `<!-- results:start -->` and `<!-- results:end -->`; `--check` only says
whether the README already holds it. `README.md` is outside `code_tree`, so filling the block
after the headline run changes no report's hashes.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from verve.ai.quality.reports import MetricValue, ReportSummary
from verve_eval.report_gen import shown_interval, shown_value
from verve_eval.reports import SUMMARY_FILE, read_run
from verve_eval.verify import (
    MEASURE_OF,
    BlobReader,
    TreeLister,
    git_lister,
    git_reader,
    verify_report,
)

START: Final = "<!-- results:start -->"
END: Final = "<!-- results:end -->"
NO_RESULTS: Final = "Results arrive with the first headline run on v0.10.0."
NO_CALIBRATION: Final = "not quoted: no judge calibration yet"
KAPPA_NAMES: Final = {"correctness": "kappa_correctness", "grounded": "kappa_grounded"}
SUITE_ORDER: Final = ("rag", "agent", "redteam", "text2sql", "screening", "judge")


@dataclass(frozen=True, slots=True)
class Headline:
    """A headline report the table quotes.

    Attributes:
        folder: Its folder.
        summary: Its summary.
    """

    folder: Path
    summary: ReportSummary


@dataclass(frozen=True, slots=True)
class ReadmeResults:
    """What `readme_results` found and wrote.

    Attributes:
        text: The README with the block filled.
        changed: Whether that differs from the README as it is.
        quoted: The reports the table quotes.
        skipped: The headline reports left out, with why.
    """

    text: str
    changed: bool
    quoted: list[Headline]
    skipped: list[str]


def headline_reports(
    reports: Path, *, rev: str, lister: TreeLister, reader: BlobReader
) -> tuple[list[Headline], list[str]]:
    """Return the latest verified headline report of each suite, and the ones left out with why."""
    latest: dict[str, Headline] = {}
    skipped: list[str] = []
    for path in sorted(reports.glob(f"*/{SUMMARY_FILE}")) if reports.is_dir() else []:
        folder = path.parent
        try:
            summary, _ = read_run(folder)
        except (OSError, ValueError):
            continue
        if not summary.headline:
            continue
        if not summary.complete:
            skipped.append(f"{folder.name}: not complete")
            continue
        verified = verify_report(folder, rev=rev, lister=lister, reader=reader)
        if not verified.ok:
            failed = ", ".join(check.name for check in verified.checks if not check.ok)
            skipped.append(f"{folder.name}: not verified against {rev} ({failed})")
            continue
        known = latest.get(summary.suite)
        if known is None or summary.finished_at > known.summary.finished_at:
            latest[summary.suite] = Headline(folder, summary)
    ordered = [latest[suite] for suite in SUITE_ORDER if suite in latest]
    return ordered, skipped


def results_block(headlines: Sequence[Headline], reports_label: str) -> str:
    """Return the block between the markers, the markers included."""
    if not headlines:
        return f"{START}\n{NO_RESULTS}\n{END}"
    lines = [
        START,
        "| Suite | Metric | Value | 95% interval | N | Models | Date | Report |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for headline in headlines:
        summary = headline.summary
        shown = [m for m in summary.metrics if m.name == summary.headline_metric]
        shown += [m for m in summary.metrics if m.judged and m.value is not None]
        for metric in shown:
            value, interval = _figures(metric, headline)
            lines.append(
                f"| {summary.suite} | {metric.label} | {value} | {interval} | {metric.n} | "
                f"{_models(summary)} | {summary.finished_at.date().isoformat()} | "
                f"`{reports_label}/{summary.run_id}` |"
            )
    lines.append(END)
    return "\n".join(lines)


def replace_block(text: str, block: str) -> str:
    """Return the README with the block between the markers replaced.

    Raises:
        ValueError: If the README lacks a marker, or has them out of order.
    """
    start, end = text.find(START), text.find(END)
    if start < 0 or end < 0 or end < start:
        raise ValueError(f"The README needs {START} and then {END}.")
    return text[:start] + block + text[end + len(END) :]


def readme_results(  # noqa: PLR0913 - keyword-only, each injectable for tests
    reports: Path,
    readme: Path,
    *,
    rev: str,
    reports_label: str | None = None,
    lister: TreeLister = git_lister,
    reader: BlobReader = git_reader,
) -> ReadmeResults:
    """Return the README with its results block filled from the headline reports (see the module).

    Raises:
        OSError: If the README cannot be read.
        ValueError: If the README lacks the markers.
    """
    headlines, skipped = headline_reports(reports, rev=rev, lister=lister, reader=reader)
    current = readme.read_text(encoding="utf-8")
    block = results_block(headlines, reports_label or reports.as_posix())
    text = replace_block(current, block)
    return ReadmeResults(text=text, changed=text != current, quoted=headlines, skipped=skipped)


def _figures(metric: MetricValue, headline: Headline) -> tuple[str, str]:
    """Return a metric's value and interval, or why a judged one is not quoted."""
    if not metric.judged or metric.quotable:
        return shown_value(metric), shown_interval(metric)
    judge = headline.summary.provenance.judge
    run_id = None if judge is None else judge.calibration_run_id
    if run_id is None:
        return NO_CALIBRATION, "-"
    try:
        calibration, _ = read_run(headline.folder.parent / run_id)
    except (OSError, ValueError):
        return NO_CALIBRATION, "-"
    name = KAPPA_NAMES[MEASURE_OF[metric.name]]
    kappa = next((m for m in calibration.metrics if m.name == name), None)
    value = "n/a" if kappa is None or kappa.value is None else f"{kappa.value:.2f}"
    low = "n/a" if kappa is None or kappa.low is None else f"{kappa.low:.2f}"
    return f"not quoted: judge agreement below the bar (κ = {value}, lower bound {low})", "-"


def _models(summary: ReportSummary) -> str:
    """Return the models a run's chat tiers were pinned to, else every model it used."""
    pinned = sorted(
        {f"{use.model} ({use.tier})" for use in summary.provenance.models if use.pinned}
    )
    used = pinned or sorted({use.model for use in summary.provenance.models})
    return ", ".join(used) or "-"
