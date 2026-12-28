"""`verve-eval live`: a suite run on the free models, pinned, within a share of their limits.

    verve-eval live --suite {rag,agent,redteam,text2sql,screening,judge} --split dev|test
                    [--only ID ...] [--trials K] [--share 0.5] [--max-requests N]
                    [--max-tokens N] [--record SUITE] [--judge] [--resume RUN_ID]
                    [--headline --rev REV] --out DIR

Every chat tier is pinned to its model in `evals/live.yaml` (no failover); the budget class is
`eval`. Before each item the run checks the day ledger, the provider's remaining-requests count and
its own caps (`live.ledger`), and paces itself within its share of each model's minute limits. A
run keeps `EVAL_RUNS_DIR/<run_id>/progress.jsonl` (one line per finished item and trial, with its
result row), `usage.json` (its use of each model, for its caps) and, at every stop, a partial
`summary.json` with `complete: false`; `--resume RUN_ID` skips what is finished, redoes an item a
crash interrupted, and counts its caps from where the run stopped.
"""

import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final, Literal

from verve.ai.llm.ledger import CallRecord, CassetteUse, UsageSink
from verve.ai.llm.registry import load_registry
from verve.ai.quality.reports import ResultRow
from verve.core.config import RecordSource
from verve_eval.live.guard import Git, GuardError, check_headline, check_live
from verve_eval.live.hooks import LiveHooks, LiveStop, current_hooks, live_hooks
from verve_eval.live.ledger import (
    Budget,
    DayLedger,
    Estimate,
    MinuteWindow,
    ModelLimits,
    ModelUsage,
    RunUsage,
    Stop,
    ledger_path,
    plus,
    read_usage,
    share_of,
    write_usage,
)
from verve_eval.live.pins import LiveConfig, load_live_config
from verve_eval.rag.runner import MAX_EVAL_LIVE_SHARE, EvalSettings, RunMode
from verve_eval.reports import CODE_TREE_PREFIX, RunHeader

LiveSuite = Literal["rag", "agent", "redteam", "text2sql", "screening", "judge"]
PROGRESS_FILE: Final = "progress.jsonl"
RUN_FILE: Final = "run.json"
RUN_USAGE_FILE: Final = "usage.json"
TRACE_DIR_VARIABLE: Final = "TRACE_DIR"
# Suites whose items run once each: trials are the agent suite's (pass^k).
TRIAL_SUITES: Final = frozenset({"agent"})

HeaderSource = Callable[[str], int | None]
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class LiveOptions:
    """What a live run does.

    Attributes:
        suite: The suite.
        split: `dev`, or `test` for a headline run only (and the judge's calibration).
        out: The folder its report is written into.
        only: Run only these items; all when empty.
        trials: Trials per item (the agent suite, for pass^k).
        share: The share of each model's limits it may use; `EVAL_LIVE_SHARE` when unset.
        max_requests: The run's cap on requests per model; none when unset.
        max_tokens: The run's cap on tokens per model; none when unset.
        record: The recordings to write the live answers into (dev splits only); none when unset.
        judge: Whether to grade the RAG answers with the judge.
        resume: The id of a stopped run to finish.
        headline: Whether this is the headline run (the test split, at a frozen revision).
        rev: The revision a headline run measures.
    """

    suite: LiveSuite
    split: Literal["dev", "test"]
    out: Path
    only: tuple[str, ...] = field(default_factory=tuple)
    trials: int = 1
    share: float | None = None
    max_requests: int | None = None
    max_tokens: int | None = None
    record: str | None = None
    judge: bool = False
    resume: str | None = None
    headline: bool = False
    rev: str | None = None


@dataclass(frozen=True, slots=True)
class SuiteRun:
    """What a suite's run gave the live runner.

    Attributes:
        header: Its report's header.
        folder: Its report's folder.
        rows: Every result row, a resumed run's earlier ones included.
        stopped: Why it stopped early; `None` when every item ran.
    """

    header: RunHeader
    folder: Path
    rows: Sequence[ResultRow]
    stopped: Stop | None


@dataclass(frozen=True, slots=True)
class LiveResult:
    """What a live run did.

    Attributes:
        run_id: The run's id (a resumed run keeps its first one).
        folder: The run's own folder under `EVAL_RUNS_DIR`, with its progress.
        report: The report's folder.
        stopped: Why it stopped early; `None` when every item ran.
        usage: What it used of each model: with what `spent` gave it or, for a resumed run, with
            what its earlier starts used.
    """

    run_id: str
    folder: Path
    report: Path
    stopped: Stop | None
    usage: Mapping[str, ModelUsage]


SuiteRunner = Callable[[EvalSettings, "SuiteCall"], SuiteRun]


@dataclass(frozen=True, slots=True)
class SuiteCall:
    """What the live runner asks of a suite's runner.

    Attributes:
        options: The live run's options.
        mode: How the models are reached (`live`, or `record` with the live source).
        anchor: The frozen clock's anchor date.
        code_tree: The tree id of the evaluated files.
    """

    options: LiveOptions
    mode: RunMode
    anchor: date
    code_tree: str


class ProgressFile:
    """A run's finished items: one line per item and trial, with its result row.

    Args:
        path: The file; appended to, never rewritten.
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    def rows(self) -> dict[tuple[str, int], ResultRow]:
        """Return the rows written, by item and trial; a later line for the same wins."""
        if not self.path.exists():
            return {}
        found: dict[tuple[str, int], ResultRow] = {}
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = ResultRow.model_validate(json.loads(line)["row"])
            found[(row.item_id, row.trial)] = row
        return found

    def append(self, rows: Sequence[ResultRow]) -> None:
        """Add finished rows, flushed to disk before returning."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as file:
            for row in rows:
                line = {
                    "item_id": row.item_id,
                    "trial": row.trial,
                    "row": row.model_dump(mode="json"),
                }
                file.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")
            file.flush()
            os.fsync(file.fileno())


@dataclass(frozen=True, slots=True)
class LedgerFailure:
    """A call whose use could not be written down: the run stops before its next item.

    Attributes:
        model: The model of the call that failed to be written.
        error: The error's kind, such as `OSError`.
    """

    model: str
    error: str


class Meter:
    """The run's use of each model: the shared day ledger, its own use, and minute windows.

    Args:
        runs_dir: Where the day ledgers are kept.
        windows: Each pinned model's minute window.
        now: The current UTC time.
        usage_file: The run's own usage file, replaced after every call; none when unset.
    """

    def __init__(
        self,
        runs_dir: Path,
        windows: Mapping[str, MinuteWindow],
        now: Callable[[], datetime],
        usage_file: Path | None = None,
    ) -> None:
        self._runs_dir = runs_dir
        self._windows = dict(windows)
        self._now = now
        self._usage_file = usage_file
        self.run = RunUsage()
        # Calls not yet in the day ledger: added with the next call that can be written.
        self._unsaved: dict[str, ModelUsage] = {}
        self.failure: LedgerFailure | None = None

    def count(self, call: CallRecord) -> None:
        """Count a call that reached a model (a replayed recording reaches none).

        Raises:
            OSError: If the day ledger or the run's usage file cannot be written; `failure` says
                so until a later call writes everything down.
            ValueError: If the day ledger is no longer a ledger.
        """
        if call.model is None or call.cassette is CassetteUse.HIT:
            return
        # The run's own counts first: they live in this process and cannot fail to be kept.
        self.run.add(call.model, input_tokens=call.tokens_in, output_tokens=call.tokens_out)
        window = self._windows.get(call.model)
        if window is not None:
            window.add(call.tokens_in + call.tokens_out)
        more = ModelUsage(requests=1, input_tokens=call.tokens_in, output_tokens=call.tokens_out)
        self._unsaved[call.model] = plus(self._unsaved.get(call.model, ModelUsage()), more)
        try:
            # Read afresh, under the lock, before the calls are added: other runs share the file.
            DayLedger(ledger_path(self._runs_dir, self._now().date())).add_all(self._unsaved)
            self._unsaved.clear()
            if self._usage_file is not None:
                write_usage(self._usage_file, self.run.models)
        except (OSError, ValueError) as error:
            self.failure = LedgerFailure(call.model, type(error).__name__)
            raise
        self.failure = None

    def unsaved(self) -> ModelUsage:
        """Return the calls of every model not yet in the day ledger, added together."""
        total = ModelUsage()
        for used in self._unsaved.values():
            total = plus(total, used)
        return total

    def today(self, model: str) -> ModelUsage:
        """Return a model's use today by every live run."""
        return DayLedger(ledger_path(self._runs_dir, self._now().date())).usage(model)

    def used(self, model: str) -> ModelUsage:
        """Return a model's use by this run."""
        return self.run.models.get(model, ModelUsage())

    def wait_for(self, model: str, estimate: Estimate) -> float:
        """Return the seconds to wait before an item fits the model's minute window."""
        window = self._windows.get(model)
        return 0.0 if window is None else window.wait_for(estimate)


class MeteredSink:
    """The gateway's usage sink, wrapped: every call also goes to the run's meter.

    Args:
        inner: The default sink (the database ledger, or memory).
        meter: The run's meter.
    """

    def __init__(self, inner: UsageSink, meter: Meter) -> None:
        self._inner = inner
        self._meter = meter

    async def record(self, call: CallRecord) -> None:
        """Record the call in the default sink, then count it; never raises."""
        await self._inner.record(call)
        try:
            self._meter.count(call)
        except (OSError, ValueError):
            # The call has been answered: the meter keeps the failure and the gate stops the run
            # before its next item.
            return

    async def chat_tokens(
        self, day: date, *, user_id: Any = None, interactive_only: bool = False
    ) -> int:
        """Return the default sink's count."""
        return await self._inner.chat_tokens(
            day, user_id=user_id, interactive_only=interactive_only
        )


class LiveGate:
    """The gate before each item of a live run: the day's share, the run's caps, the minute.

    Args:
        budget: The checks.
        estimates: What one item uses of each pinned model.
        meter: The run's meter.
        progress: The run's progress file.
        header_source: Each model's remaining requests today, from the provider's headers.
        sleep: Waits, in seconds.
        now: The current UTC time.
    """

    def __init__(  # noqa: PLR0913 - keyword-only parts, each injectable for tests
        self,
        *,
        budget: Budget,
        estimates: Mapping[str, Estimate],
        meter: Meter,
        progress: ProgressFile,
        header_source: HeaderSource,
        sleep: Sleep,
        now: Callable[[], datetime],
    ) -> None:
        self._budget = budget
        self._estimates = dict(estimates)
        self._meter = meter
        self._progress = progress
        self._header_source = header_source
        self._sleep = sleep
        self._now = now
        self._finished = progress.rows()

    def finished(self) -> Mapping[tuple[str, int], ResultRow]:
        """Return the rows a stopped run already finished."""
        return self._finished

    async def before(self, item_id: str) -> None:  # noqa: ARG002 - the budget is per model
        """Stop the run if the item would pass a share or cap, else wait for the minute window.

        Raises:
            LiveStop: If the item may not start.
        """
        failure = self._meter.failure
        if failure is not None:
            missing = self._meter.unsaved()
            detail = (
                f"day ledger not written ({failure.error}); missing requests {missing.requests}, "
                f"tokens {missing.tokens}"
            )
            raise LiveStop(Stop("ledger", failure.model, detail, None))
        for model, estimate in sorted(self._estimates.items()):
            stop = self._budget.check(
                model,
                estimate,
                today=self._meter.today(model),
                run=self._meter.used(model),
                requests_left_today=self._header_source(model),
                now=self._now(),
            )
            if stop is not None:
                raise LiveStop(stop)
        wait = max(
            (self._meter.wait_for(model, estimate) for model, estimate in self._estimates.items()),
            default=0.0,
        )
        if wait > 0:
            await self._sleep(wait)

    def after(self, rows: Sequence[ResultRow]) -> None:
        """Keep a finished item's rows in the progress file."""
        self._progress.append(rows)


def run_id_of(started: datetime, options: LiveOptions, mode: RunMode, code_tree: str) -> str:
    """Return a live run's id, as its report names it."""
    prefix = code_tree[:CODE_TREE_PREFIX]
    return f"{started.date().isoformat()}-{options.suite}-{options.split}-{mode.value}-{prefix}"


def model_limits(models: Sequence[str]) -> dict[str, ModelLimits]:
    """Return each model's limits from `models.yaml`."""
    registry = load_registry()
    limits: dict[str, ModelLimits] = {}
    for model in models:
        known = registry.models[model].limits
        limits[model] = ModelLimits(rpm=known.rpm, rpd=known.rpd, tpm=known.tpm, tpd=known.tpd)
    return limits


def item_estimates(config: LiveConfig, options: LiveOptions) -> dict[str, Estimate]:
    """Return what one item uses of each pinned model (with the judge's call for `--judge`)."""
    estimates = config.item_estimate(options.suite)
    if options.judge and options.suite != "judge":
        for model, extra in config.item_estimate("judge").items():
            known = estimates.get(model, Estimate(requests=0.0, tokens=0.0))
            estimates[model] = Estimate(
                known.requests + extra.requests, known.tokens + extra.tokens
            )
    return estimates


def headers_of_gateways(model: str) -> int | None:
    """Return a model's remaining requests today, as the run's latest gateway last heard them."""
    hooks = current_hooks()
    if hooks is None:
        return None
    for gateway in reversed(hooks.gateways):
        for status in gateway.status().models:
            if status.model == model:
                return status.requests_left_today
    return None


def check_options(options: LiveOptions) -> None:
    """Check the options that need nothing else.

    Raises:
        GuardError: If trials are asked of a suite without them, or the share is out of range.
    """
    if options.trials != 1 and options.suite not in TRIAL_SUITES:
        raise GuardError("--trials is an option of the agent suite.")
    if options.share is not None and not 0 < options.share <= MAX_EVAL_LIVE_SHARE:
        raise GuardError(f"--share is above 0 and at most {MAX_EVAL_LIVE_SHARE:g}.")
    if options.judge and options.suite != "rag":
        raise GuardError("--judge grades the rag suite's answers.")


def run_live(  # noqa: PLR0913 - keyword-only parts, each injectable for tests
    settings: EvalSettings,
    options: LiveOptions,
    *,
    anchor: date,
    code_tree: str,
    runner: SuiteRunner,
    git: Git | None = None,
    header_source: HeaderSource | None = None,
    sleep: Sleep = asyncio.sleep,
    now: Callable[[], datetime] | None = None,
    monotonic: Callable[[], float] | None = None,
    mode: RunMode = RunMode.LIVE,
    config: LiveConfig | None = None,
    spent: Mapping[str, ModelUsage] | None = None,
) -> LiveResult:
    """Run a suite live, pinned, within its share, resumable (see the module).

    Args:
        settings: The evals settings.
        options: What to run.
        anchor: The frozen clock's anchor date.
        code_tree: The working tree's id.
        runner: Runs the suite (`suite_runner` in the command line).
        git: Read-only git, for a headline run.
        header_source: Each model's remaining requests today; the gateways' headers when unset.
        sleep: Waits for the minute window.
        now: The current UTC time.
        monotonic: Monotonic seconds, for the minute windows.
        mode: `live`; tests pass `fake`, so the fake provider answers under the same pins.
        config: `evals/live.yaml`, read when unset.
        spent: What earlier runs of the same caps used of each model (the canary's runs share
            one pair of caps); a new run's caps and its usage start from it, a resumed run's from
            its own usage file.

    Raises:
        GuardError: If the run breaks a guard, or a resumed run does not match its first start or
            its usage file cannot be read.
    """
    check_options(options)
    clock = now or (lambda: datetime.now(UTC))
    live_config = config or load_live_config()
    share = options.share or settings.eval_live_share
    if options.record is not None and mode is RunMode.LIVE:
        mode = RunMode.RECORD
        settings = settings.model_copy(update={"llm_record_source": RecordSource.LIVE})
    started, run_id = _started(settings.eval_runs_dir, options, mode, code_tree, clock)
    folder = settings.eval_runs_dir / run_id
    trace = os.environ.get(TRACE_DIR_VARIABLE)
    check_live(
        suite=options.suite,
        split=options.split,
        headline=options.headline,
        rev=options.rev,
        record=options.record,
        trace_dir=Path(trace) if trace else None,
        run_folder=folder,
    )
    commit = None
    if options.headline:
        if git is None:
            raise GuardError("A headline run checks its revision with git.")
        commit = check_headline(
            suite=options.suite,
            split=options.split,
            rev=str(options.rev),
            working_tree=code_tree,
            git=git,
        ).commit
    _write_run_file(folder, started, options, code_tree)
    estimates = item_estimates(live_config, options)
    pinned = live_config.pinned()
    limits = model_limits(sorted(set(pinned.values()) | set(estimates)))
    seconds = monotonic or time.monotonic
    windows = {
        model: MinuteWindow(share_of(limit.rpm, share), share_of(limit.tpm, share), seconds)
        for model, limit in limits.items()
    }
    usage_file = folder / RUN_USAGE_FILE
    meter = Meter(settings.eval_runs_dir, windows, clock, usage_file)
    meter.run.models.update(_earlier_usage(usage_file) if options.resume else (spent or {}))
    gate = LiveGate(
        budget=Budget(share, limits, options.max_requests, options.max_tokens),
        estimates=estimates,
        meter=meter,
        progress=ProgressFile(folder / PROGRESS_FILE),
        header_source=header_source or headers_of_gateways,
        sleep=sleep,
        now=clock,
    )
    hooks = LiveHooks(
        pins=pinned,
        wrap_sink=lambda inner: MeteredSink(inner, meter),
        gate=gate,
        started_at=started,
        headline=options.headline,
        code_commit=commit,
        cassette_suite=options.record,
    )
    with live_hooks(hooks):
        result = runner(settings, SuiteCall(options, mode, anchor, code_tree))
    return LiveResult(
        run_id=run_id,
        folder=folder,
        report=result.folder,
        stopped=result.stopped,
        usage=dict(meter.run.models),
    )


def _earlier_usage(usage_file: Path) -> dict[str, ModelUsage]:
    """Return what a resumed run's earlier starts used, so its caps go on from there.

    Raises:
        GuardError: If the run's usage file cannot be read.
    """
    try:
        return read_usage(usage_file)
    except ValueError as error:
        raise GuardError(f"The run's usage file {usage_file} cannot be read: {error}") from error


def _started(
    runs_dir: Path,
    options: LiveOptions,
    mode: RunMode,
    code_tree: str,
    clock: Callable[[], datetime],
) -> tuple[datetime, str]:
    """Return a run's first start and id: now for a new run, its file's for a resumed one.

    Raises:
        GuardError: If a new run's id is taken, or a resumed run differs from its first start.
    """
    if options.resume is None:
        started = clock()
        run_id = run_id_of(started, options, mode, code_tree)
        if (runs_dir / run_id / RUN_FILE).exists():
            raise GuardError(f"A run {run_id} exists already: finish it with --resume {run_id}.")
        return started, run_id
    path = runs_dir / options.resume / RUN_FILE
    if not path.exists():
        raise GuardError(f"There is no stopped run {options.resume} in {runs_dir}.")
    first = json.loads(path.read_text(encoding="utf-8"))
    same = (first["suite"], first["split"], first["code_tree"]) == (
        options.suite,
        options.split,
        code_tree,
    )
    if not same:
        raise GuardError(
            f"{options.resume} ran {first['suite']} {first['split']} on tree "
            f"{first['code_tree'][:12]}: a resumed run keeps its suite, split and code."
        )
    return datetime.fromisoformat(first["started_at"]), options.resume


def _write_run_file(folder: Path, started: datetime, options: LiveOptions, code_tree: str) -> None:
    """Write the run's first start, once, so a resumed run keeps its id and code."""
    path = folder / RUN_FILE
    if path.exists():
        return
    folder.mkdir(parents=True, exist_ok=True)
    first = {
        "started_at": started.isoformat(),
        "suite": options.suite,
        "split": options.split,
        "code_tree": code_tree,
        "only": list(options.only),
        "trials": options.trials,
        "record": options.record,
        "judge": options.judge,
        "headline": options.headline,
        "rev": options.rev,
    }
    path.write_text(json.dumps(first, indent=2) + "\n", encoding="utf-8")


def suite_runner(settings: EvalSettings, call: SuiteCall) -> SuiteRun:
    """Run the suite a live run names, with the live run's mode, items and report folder."""
    from verve_eval.agent.runner import AgentRunOptions, run_agent_suite  # noqa: PLC0415
    from verve_eval.datasets.schema import Split  # noqa: PLC0415
    from verve_eval.judge.runner import JudgeOptions, run_judge  # noqa: PLC0415
    from verve_eval.rag.runner import RunOptions, run_suite  # noqa: PLC0415
    from verve_eval.redteam.runner import RedteamRunOptions, run_redteam_suite  # noqa: PLC0415
    from verve_eval.screening.runner import (  # noqa: PLC0415
        ScreeningRunOptions,
        run_screening_suite,
    )
    from verve_eval.text2sql.runner import Text2SqlRunOptions, run_text2sql_suite  # noqa: PLC0415

    options = call.options
    split = Split(options.split)
    common: dict[str, Any] = {
        "mode": call.mode,
        "anchor": call.anchor,
        "code_tree": call.code_tree,
        "reports": options.out,
    }
    result: Any
    if options.suite == "rag":
        result = run_suite(
            settings, RunOptions(split=split, only=options.only, judge=options.judge, **common)
        )
    elif options.suite == "judge":
        result = run_judge(settings, JudgeOptions(split=split, only=options.only, **common))
    elif options.suite == "agent":
        result = run_agent_suite(
            settings,
            AgentRunOptions(split=split, trials=options.trials, only=options.only, **common),
        )
    elif options.suite == "redteam":
        result = run_redteam_suite(
            settings, RedteamRunOptions(split=split, only=options.only, **common)
        )
    elif options.suite == "text2sql":
        result = run_text2sql_suite(
            settings, Text2SqlRunOptions(split=split, only=options.only, **common)
        )
    else:
        result = run_screening_suite(
            settings, ScreeningRunOptions(split=split, only=options.only, **common)
        )
    return SuiteRun(
        header=result.header,
        folder=result.folder,
        rows=list(getattr(result, "rows", [])),
        stopped=getattr(result, "stopped", None),
    )
