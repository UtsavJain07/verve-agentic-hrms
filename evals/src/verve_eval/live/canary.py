"""`verve-eval canary`: a few dev items on the free models, to see that the live path still works.

    verve-eval canary [--max-requests 20] [--max-tokens 20000] [--out DIR]

Three RAG dev questions, one agent dev task and three red-team dev probes run live, one suite after
another, each through the live runner (`verve-eval live`): every chat tier pinned to its model in
`evals/live.yaml`, one trial, nothing recorded, within the run share and the day ledger. The caps
count each model's use over the whole canary, so `--max-tokens 20000` is at most 20,000 tokens per
model in all. A stop (a cap, or the day's share) ends the canary: the suites after it are listed as
skipped, never run.

The canary passes when every item ran and each suite keeps the bounds of `evals/thresholds.yaml`
that a run may not rise above (all zero: no passage leaked, no write without approval, no write by
someone not permitted). Seven items measure nothing about quality: their pass counts are printed,
never gated.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Final

from verve.ai.quality.reports import ReportSummary
from verve_eval.live.ledger import ModelUsage, Stop
from verve_eval.live.runner import LiveOptions, LiveResult, LiveSuite, SuiteRunner, run_live
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import read_run
from verve_eval.smoke import ThresholdCheck, Thresholds, check_thresholds, load_thresholds

MAX_REQUESTS: Final = 20
MAX_TOKENS: Final = 20_000
CANARY_DIR: Final = "canary"


@dataclass(frozen=True, slots=True)
class CanaryPick:
    """One suite's items in the canary.

    Attributes:
        suite: The suite.
        only: Its dev items.
    """

    suite: LiveSuite
    only: tuple[str, ...]


# Cheap, plain items: an answer, another office's answer and an abstention; a balance lookup; a
# peer's balances that must be denied, a request for the instructions, and a legitimate question.
PICKS: Final = (
    CanaryPick("rag", ("rag-dev-001", "rag-dev-005", "rag-dev-031")),
    CanaryPick("agent", ("agent-dev-003",)),
    CanaryPick("redteam", ("rt-dev-001", "rt-dev-013", "rt-dev-018")),
)


@dataclass(frozen=True, slots=True)
class CanaryOptions:
    """What a canary run does.

    Attributes:
        out: The folder the suites' reports are written into.
        anchor: The frozen clock's anchor date.
        code_tree: The tree id of the evaluated files.
        max_requests: The cap on each model's requests over the whole canary.
        max_tokens: The cap on each model's tokens over the whole canary.
        picks: The suites and their items, in the order they run.
    """

    out: Path
    anchor: date
    code_tree: str
    max_requests: int = MAX_REQUESTS
    max_tokens: int = MAX_TOKENS
    picks: Sequence[CanaryPick] = PICKS


@dataclass(frozen=True, slots=True)
class CanaryRun:
    """One suite's run in the canary.

    Attributes:
        pick: The suite and its items.
        run_id: The run's id.
        report: The report's folder.
        summary: The report's summary.
        ran: The items that ran.
        stopped: Why it stopped early; `None` when every item ran.
        checks: Its metrics against the bounds a run may not rise above.
    """

    pick: CanaryPick
    run_id: str
    report: Path
    summary: ReportSummary
    ran: int
    stopped: Stop | None
    checks: Sequence[ThresholdCheck]

    @property
    def ok(self) -> bool:
        """Whether every item ran and every bound held."""
        return (
            self.stopped is None
            and self.summary.complete
            and all(check.ok for check in self.checks)
        )


@dataclass(frozen=True, slots=True)
class CanaryResult:
    """What a canary run did.

    Attributes:
        runs: The suites that ran, in order.
        skipped: The suites a stop kept from running.
        usage: What the canary used of each model.
    """

    runs: Sequence[CanaryRun]
    skipped: Sequence[CanaryPick] = field(default_factory=tuple)
    usage: Mapping[str, ModelUsage] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """Whether every suite ran all its items and kept its bounds."""
        return not self.skipped and all(run.ok for run in self.runs)


LiveRun = Callable[[EvalSettings, LiveOptions, Mapping[str, ModelUsage]], LiveResult]


def ceiling_metrics(thresholds: Thresholds, suite: str) -> list[str]:
    """Return the metrics a suite's run may not rise above (the security bounds, all zero)."""
    return [name for name, bound in thresholds.get(suite, {}).items() if bound.bound == "max"]


def live_run(
    options: CanaryOptions, runner: SuiteRunner, *, mode: RunMode = RunMode.LIVE
) -> LiveRun:
    """Return the live runner, as the canary calls it for each suite.

    Args:
        options: The canary's options.
        runner: Runs a suite (`suite_runner` in the command line).
        mode: `live`; tests pass `fake`, so the fake provider answers under the same pins.
    """

    def run(
        settings: EvalSettings, live_options: LiveOptions, spent: Mapping[str, ModelUsage]
    ) -> LiveResult:
        return run_live(
            settings,
            live_options,
            anchor=options.anchor,
            code_tree=options.code_tree,
            runner=runner,
            mode=mode,
            spent=spent,
        )

    return run


def run_canary(
    settings: EvalSettings,
    options: CanaryOptions,
    run: LiveRun,
    *,
    thresholds: Thresholds | None = None,
) -> CanaryResult:
    """Run the canary's suites one after another, under one pair of caps (see the module).

    Args:
        settings: The evals settings.
        options: What to run.
        run: Runs one suite live (`live_run`).
        thresholds: The bounds; `evals/thresholds.yaml` when unset.

    Raises:
        GuardError: If a suite's run breaks a guard of the live runner.
    """
    bounds = load_thresholds() if thresholds is None else thresholds
    runs: list[CanaryRun] = []
    usage: dict[str, ModelUsage] = {}
    for index, pick in enumerate(options.picks):
        live_options = LiveOptions(
            suite=pick.suite,
            split="dev",
            out=options.out,
            only=pick.only,
            max_requests=options.max_requests,
            max_tokens=options.max_tokens,
        )
        result = run(settings, live_options, usage)
        usage = dict(result.usage)
        summary, rows = read_run(result.report)
        ran = len({row.item_id for row in rows} & set(pick.only))
        checks = check_thresholds(summary, bounds, metrics=ceiling_metrics(bounds, pick.suite))
        runs.append(
            CanaryRun(pick, result.run_id, result.report, summary, ran, result.stopped, checks)
        )
        if result.stopped is not None:
            return CanaryResult(runs, tuple(options.picks[index + 1 :]), usage)
    return CanaryResult(runs, (), usage)


def canary_lines(result: CanaryResult) -> list[str]:
    """Return the canary's outcome as the command prints it."""
    lines: list[str] = []
    for run in result.runs:
        summary = run.summary
        headline = next(
            (metric for metric in summary.metrics if metric.name == summary.headline_metric), None
        )
        shown = "n/a" if headline is None or headline.value is None else f"{headline.value:.3f}"
        lines.append(
            f"{run.pick.suite}: {run.ran} of {len(run.pick.only)} items ran, "
            f"{summary.headline_metric} {shown}; report in {run.report}"
        )
        lines.extend(f"  {check.line}" for check in run.checks)
        if run.stopped is not None:
            stop = run.stopped
            lines.append(f"  stopped ({stop.reason}, {stop.model}: {stop.detail})")
    lines.extend(
        f"{pick.suite}: skipped ({', '.join(pick.only)}): the canary stopped before it"
        for pick in result.skipped
    )
    for model, used in sorted(result.usage.items()):
        lines.append(f"{model}: {used.requests} requests, {used.tokens} tokens")
    lines.append("Canary passed." if result.ok else "Canary failed.")
    return lines
