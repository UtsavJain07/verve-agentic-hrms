"""The replay gates: the smoke sets, the thresholds, `verve-eval smoke` and `ci-summary.md`.

`smoke.yaml` names the items each suite replays on every pull request: 30 agent tasks, 50 RAG items
(the answerable ones, ten unanswerable ones and the ACL probes), the 20 text-to-SQL dev questions
with the whole malicious set, and ten screening resumes as written. The red team is not repeated:
its own job replays every dev probe.

`thresholds.yaml` holds, per suite and schema-1 metric, `{bound: min|max, value, why}`. Security
bounds are zero. Quality bounds sit at the committed dev replay value less a margin, stated in
`why`; a bound whose value is still unset (`null`) is reported, never checked.

`verve-eval smoke --mode replay --on-miss fail|fake --out DIR` runs each suite's smoke items into
`DIR` and checks the thresholds against each report. Each item passes a gate that notes it, and
each call a sink that notes a call no recording answered, so a miss is named
"not recorded: <suite> <item> <prompt id>". With `--on-miss fail` (CI) a miss stops its suite and
fails the job. With `--on-miss fake` the suites record into a temporary copy of the recordings,
the fake provider answering what is not recorded; the misses are listed and the job fails only on
a threshold. `smoke`, `run --thresholds` and `planted` write `ci-summary.md` into `--out`:
threshold failures first, then misses, one line each.
"""

import shutil
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from verve.ai.llm.errors import CassetteMiss
from verve.ai.llm.ledger import CallRecord, CassetteUse, ErrorClass, UsageSink
from verve.ai.quality.reports import SUITES, ReportSummary, ResultRow
from verve.core.config import RecordSource
from verve_eval.agent.runner import AgentRunOptions, run_agent_suite
from verve_eval.datasets.schema import Split
from verve_eval.live.hooks import LiveHooks, live_hooks
from verve_eval.rag.runner import EvalSettings, RunMode, RunOptions, run_suite
from verve_eval.redteam.runner import RedteamRunOptions, run_redteam_suite
from verve_eval.reports import metric_spec, read_run
from verve_eval.screening.runner import ScreeningRunOptions, run_screening_suite
from verve_eval.text2sql.runner import Text2SqlRunOptions, run_text2sql_suite

EVALS_DIR: Final = Path(__file__).resolve().parents[2]
SMOKE_FILE: Final = EVALS_DIR / "smoke.yaml"
THRESHOLDS_FILE: Final = EVALS_DIR / "thresholds.yaml"
SMOKE_SUITES: Final = ("agent", "rag", "text2sql", "screening")
CI_SUMMARY: Final = "ci-summary.md"
# What `eval-retrieval` (`run --retrieval-only --thresholds`) checks: the retrieval metrics, and the
# zero bound on leaks across the access rules.
RETRIEVAL_METRICS: Final = frozenset({"recall@5", "mrr@10", "ndcg@10", "acl_leaks"})
# The item a miss is charged to before the first item starts (a suite's own setup).
SETUP: Final = "setup"


class OnMiss(StrEnum):
    """What a smoke run does with a call no recording answers."""

    FAIL = "fail"  # the suite stops, and the job fails
    FAKE = "fake"  # the fake provider answers, into a temporary copy of the recordings


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentSmoke(_Schema):
    """The agent tasks the smoke replays.

    Attributes:
        tasks: Dev task ids.
    """

    tasks: list[str] = Field(min_length=1)


class RagSmoke(_Schema):
    """The RAG items the smoke replays.

    Attributes:
        items: Dev item ids.
    """

    items: list[str] = Field(min_length=1)


class Text2SqlSmoke(_Schema):
    """The text-to-SQL questions the smoke replays, and the malicious set.

    Attributes:
        questions: Dev question ids.
        malicious: `all`: every malicious statement (they make no model call).
    """

    questions: list[str] = Field(min_length=1)
    malicious: Literal["all"]


class ScreeningSmoke(_Schema):
    """The screening resumes the smoke replays, and which of their variants.

    Attributes:
        resumes: Dev resume ids.
        variants: `original`: each resume as written, without swaps or injected copies.
    """

    resumes: list[str] = Field(min_length=1)
    variants: list[Literal["original"]] = Field(min_length=1)


class SmokeSets(_Schema):
    """`evals/smoke.yaml`.

    Attributes:
        agent: The agent tasks.
        rag: The RAG items.
        text2sql: The text-to-SQL questions and the malicious set.
        screening: The screening resumes.
    """

    agent: AgentSmoke
    rag: RagSmoke
    text2sql: Text2SqlSmoke
    screening: ScreeningSmoke


def load_smoke(path: Path = SMOKE_FILE) -> SmokeSets:
    """Read `evals/smoke.yaml`.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If it breaks the schema, or an item is listed twice.
    """
    smoke = SmokeSets.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    for name, ids in (
        ("agent", smoke.agent.tasks),
        ("rag", smoke.rag.items),
        ("text2sql", smoke.text2sql.questions),
        ("screening", smoke.screening.resumes),
    ):
        if len(set(ids)) != len(ids):
            raise ValueError(f"{path.name} lists a {name} item twice.")
    return smoke


# The thresholds


class Bound(_Schema):
    """One threshold: the bound a metric must keep, and why it sits there.

    Attributes:
        bound: `min`: the value may not fall below it; `max`: it may not rise above it.
        value: The bound; `None` until it is set from the committed dev replay.
        why: Where the value comes from.
    """

    bound: Literal["min", "max"]
    value: float | None
    why: str = Field(min_length=1)


type Thresholds = dict[str, dict[str, Bound]]
_THRESHOLDS: Final = TypeAdapter(dict[str, dict[str, Bound]])


def load_thresholds(path: Path = THRESHOLDS_FILE) -> Thresholds:
    """Read `evals/thresholds.yaml`.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If it breaks the schema, or names a suite or a metric schema 1 does not have.
    """
    thresholds = _THRESHOLDS.validate_python(yaml.safe_load(path.read_text(encoding="utf-8")))
    for suite, bounds in thresholds.items():
        if suite not in SUITES:
            raise ValueError(f"{path.name}: {suite} is not a suite.")
        for metric in bounds:
            metric_spec(metric)
    return thresholds


@dataclass(frozen=True, slots=True)
class ThresholdCheck:
    """A run's metric against its bound.

    Attributes:
        suite: The suite.
        metric: The metric.
        bound: `min` or `max`.
        limit: The bound's value; `None` while unset.
        measured: The run's value; `None` when the run did not measure it.
    """

    suite: str
    metric: str
    bound: str
    limit: float | None
    measured: float | None

    @property
    def checked(self) -> bool:
        """Whether there was a bound and a value to hold against it."""
        return self.limit is not None and self.measured is not None

    @property
    def ok(self) -> bool:
        """Whether the metric keeps its bound (an unset bound or an unmeasured value does)."""
        if self.limit is None or self.measured is None:
            return True
        if self.bound == "min":
            return self.measured >= self.limit
        return self.measured <= self.limit

    @property
    def line(self) -> str:
        """The check as one line: `text2sql validator_escapes: 1 > 0` when it fails."""
        name = f"{self.suite} {self.metric}"
        if self.measured is None:
            return f"{name}: not measured"
        if self.limit is None:
            return f"{name}: {_shown(self.metric, self.measured)}, no bound set yet"
        if self.ok:
            sign = ">=" if self.bound == "min" else "<="
        else:
            sign = "<" if self.bound == "min" else ">"
        shown = _shown(self.metric, self.measured), _shown(self.metric, self.limit)
        return f"{name}: {shown[0]} {sign} {shown[1]}"


def check_thresholds(
    summary: ReportSummary, thresholds: Thresholds, *, metrics: Collection[str] | None = None
) -> list[ThresholdCheck]:
    """Return each bound of the run's suite against the run's metric, in the file's order.

    Args:
        summary: The run's summary.
        thresholds: The bounds.
        metrics: Check only these metrics; all the suite's when unset.
    """
    values = {metric.name: metric.value for metric in summary.metrics}
    return [
        ThresholdCheck(summary.suite, name, bound.bound, bound.value, values[name])
        for name, bound in thresholds.get(summary.suite, {}).items()
        if name in values and (metrics is None or name in metrics)
    ]


def _shown(metric: str, value: float) -> str:
    return f"{value:.0f}" if metric_spec(metric).kind == "count" else f"{value:.3f}"


# Misses


@dataclass(frozen=True, slots=True)
class Miss:
    """A call no recording answered.

    Attributes:
        suite: The suite.
        item: The item it was made for, or `setup`.
        prompt: The prompt's id; for a vector call, the operation.
    """

    suite: str
    item: str
    prompt: str

    @property
    def line(self) -> str:
        """`not recorded: <suite> <item> <prompt id>`."""
        return f"not recorded: {self.suite} {self.item} {self.prompt}"


class MissWatch:
    """A run's gate and sink wrapper that charge each unrecorded call to the item it was made for.

    Args:
        suite: The suite.
        recorded_is_miss: Whether a call the record source answered is a miss (a run that records
            into a copy of the recordings, the fake answering); else only a strict replay's miss.
    """

    def __init__(self, suite: str, *, recorded_is_miss: bool = False) -> None:
        self.suite = suite
        self.recorded_is_miss = recorded_is_miss
        self.current = SETUP
        self.misses: list[Miss] = []

    def finished(self) -> Mapping[tuple[str, int], ResultRow]:
        """Return no rows: a watched run starts afresh."""
        return {}

    async def before(self, item_id: str) -> None:
        """Note the item that starts."""
        self.current = item_id

    def after(self, rows: Sequence[ResultRow]) -> None:
        """Keep nothing."""

    def wrap(self, inner: UsageSink) -> UsageSink:
        """Return the sink that notes each miss, then records the call in `inner`."""
        return _WatchedSink(inner, self)

    def note(self, call: CallRecord) -> None:
        """Note the call if no recording answered it."""
        strict = call.error_class is ErrorClass.CASSETTE_MISS
        recorded = self.recorded_is_miss and call.cassette is CassetteUse.RECORDED
        if strict or recorded:
            self.add(call.prompt_id or str(call.operation))

    def add(self, prompt: str) -> None:
        """Note a miss of the current item, once."""
        miss = Miss(self.suite, self.current, prompt)
        if miss not in self.misses:
            self.misses.append(miss)


class _WatchedSink:
    def __init__(self, inner: UsageSink, watch: MissWatch) -> None:
        self.inner = inner
        self.watch = watch

    async def record(self, call: CallRecord) -> None:
        self.watch.note(call)
        await self.inner.record(call)

    async def chat_tokens(
        self, day: date, *, user_id: uuid.UUID | None = None, interactive_only: bool = False
    ) -> int:
        return await self.inner.chat_tokens(day, user_id=user_id, interactive_only=interactive_only)


@contextmanager
def watched(
    watch: MissWatch, *, database_ready: Callable[[str], Awaitable[None]] | None = None
) -> Iterator[MissWatch]:
    """Run the suites inside the block through the watch's gate and sink.

    Args:
        watch: The watch.
        database_ready: Called with each suite database's owner URL once it is seeded.
    """
    hooks = LiveHooks(pins={}, wrap_sink=watch.wrap, gate=watch, database_ready=database_ready)
    with live_hooks(hooks):
        yield watch


@contextmanager
def recordings_copy(settings: EvalSettings) -> Iterator[EvalSettings]:
    """Yield settings that record into a temporary copy of the recordings, the fake answering.

    Hits replay from the copy; a call not recorded is answered by the fake provider and recorded
    into the copy, which is removed afterwards, so the committed recordings never change.
    """
    with tempfile.TemporaryDirectory(prefix="verve-recordings-") as folder:
        copy = Path(folder) / "cassettes"
        if settings.llm_cassette_dir.is_dir():
            shutil.copytree(settings.llm_cassette_dir, copy)
        else:
            copy.mkdir()
        yield settings.model_copy(
            update={"llm_cassette_dir": copy, "llm_record_source": RecordSource.FAKE}
        )


# ci-summary.md


def ci_summary(
    title: str,
    *,
    failed: bool,
    failures: Sequence[str],
    misses: Sequence[str],
    notes: Sequence[str] = (),
) -> str:
    """Return `ci-summary.md`: the verdict, the failures, then the misses, then the notes."""
    lines = [f"# {title}: {'failed' if failed else 'passed'}", ""]
    lines += [f"- {line}" for line in failures]
    lines += [f"- {line}" for line in misses]
    if not failures and not misses:
        lines.append("No threshold failed and every call was recorded.")
    if notes:
        lines += ["", *[f"- {line}" for line in notes]]
    return "\n".join(lines) + "\n"


def write_ci_summary(out: Path, text: str) -> Path:
    """Write `ci-summary.md` into `out`, and return its path."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / CI_SUMMARY
    path.write_text(text, encoding="utf-8")
    return path


def threshold_notes(checks: Sequence[ThresholdCheck]) -> list[str]:
    """Return the bounds not checked: unset, or a metric the run did not measure."""
    return [check.line for check in checks if not check.checked]


# The smoke run


@dataclass(frozen=True, slots=True)
class SuitePick:
    """The items a gate runs of one suite's dev split.

    Attributes:
        suite: The suite.
        only: The items (all when empty).
        originals_only: Screening: each resume as written, without its control, swaps or
            injected copies.
        retrieval_only: RAG: skip the answers.
        malicious_only: Text to SQL: the malicious set alone, no question asked.
    """

    suite: str
    only: tuple[str, ...] = ()
    originals_only: bool = False
    retrieval_only: bool = False
    malicious_only: bool = False


@dataclass(frozen=True, slots=True)
class ReplayOptions:
    """How a gate runs its picks.

    Attributes:
        mode: `replay` (strict) or `record` (into a copy of the recordings, the fake answering).
        out: The folder the reports are written into.
        anchor: The frozen clock's anchor date.
        code_tree: The tree id of the evaluated files.
    """

    mode: RunMode
    out: Path
    anchor: date
    code_tree: str


type PickRunner = Callable[[EvalSettings, SuitePick, ReplayOptions], Path]


def smoke_picks(smoke: SmokeSets, suites: Sequence[str] = SMOKE_SUITES) -> list[SuitePick]:
    """Return the smoke set's picks of the named suites, in `SMOKE_SUITES` order.

    Raises:
        ValueError: If a suite has no smoke set.
    """
    unknown = sorted(set(suites) - set(SMOKE_SUITES))
    if unknown:
        raise ValueError(f"No smoke set for: {', '.join(unknown)} (the red team has its own job).")
    picks = {
        "agent": SuitePick("agent", tuple(smoke.agent.tasks)),
        "rag": SuitePick("rag", tuple(smoke.rag.items)),
        "text2sql": SuitePick("text2sql", tuple(smoke.text2sql.questions)),
        "screening": SuitePick("screening", tuple(smoke.screening.resumes), originals_only=True),
    }
    return [picks[suite] for suite in SMOKE_SUITES if suite in suites]


def run_pick(settings: EvalSettings, pick: SuitePick, options: ReplayOptions) -> Path:
    """Run one pick on the dev split, and return its report's folder.

    Raises:
        CassetteMiss: In replay mode, if a call has no recording.
        ValueError: If the pick names an item the split lacks, or a suite no gate runs.
    """
    common: dict[str, Any] = {
        "split": Split.DEV,
        "mode": options.mode,
        "anchor": options.anchor,
        "code_tree": options.code_tree,
        "only": pick.only,
        "reports": options.out,
    }
    if pick.suite == "rag":
        return run_suite(settings, RunOptions(**common, retrieval_only=pick.retrieval_only)).folder
    if pick.suite == "agent":
        return run_agent_suite(settings, AgentRunOptions(**common, resume=False)).folder
    if pick.suite == "redteam":
        return run_redteam_suite(settings, RedteamRunOptions(**common, resume=False)).folder
    if pick.suite == "text2sql":
        text2sql = Text2SqlRunOptions(**common, malicious_only=pick.malicious_only)
        return run_text2sql_suite(settings, text2sql).folder
    if pick.suite == "screening":
        screening = ScreeningRunOptions(**common, originals_only=pick.originals_only)
        return run_screening_suite(settings, screening).folder
    raise ValueError(f"No gate runs the {pick.suite} suite this way.")


@dataclass(frozen=True, slots=True)
class SmokeOptions:
    """What `verve-eval smoke` runs.

    Attributes:
        out: The folder the reports and `ci-summary.md` are written into.
        anchor: The frozen clock's anchor date.
        code_tree: The tree id of the evaluated files.
        suites: The suites; every smoke suite when empty.
        on_miss: What a call no recording answers does.
        thresholds: The thresholds file.
        smoke: The smoke sets' file.
    """

    out: Path
    anchor: date
    code_tree: str
    suites: tuple[str, ...] = ()
    on_miss: OnMiss = OnMiss.FAIL
    thresholds: Path = THRESHOLDS_FILE
    smoke: Path = SMOKE_FILE


@dataclass(frozen=True, slots=True)
class SuiteOutcome:
    """One suite of a smoke run.

    Attributes:
        suite: The suite.
        folder: Its report, unless a miss stopped it.
        checks: Its metrics against their bounds.
        misses: The calls no recording answered.
    """

    suite: str
    folder: Path | None
    checks: list[ThresholdCheck] = field(default_factory=list)
    misses: list[Miss] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SmokeResult:
    """A smoke run.

    Attributes:
        outcomes: Each suite's outcome.
        failed: Whether the job fails: a threshold failed, or a miss under `--on-miss fail`.
        summary: The `ci-summary.md` written.
    """

    outcomes: list[SuiteOutcome]
    failed: bool
    summary: Path

    @property
    def failures(self) -> list[str]:
        """The failed thresholds, one line each."""
        return [check.line for outcome in self.outcomes for check in outcome.checks if not check.ok]

    @property
    def misses(self) -> list[str]:
        """The misses, one line each."""
        return [miss.line for outcome in self.outcomes for miss in outcome.misses]


def run_smoke(
    settings: EvalSettings, options: SmokeOptions, *, runner: PickRunner = run_pick
) -> SmokeResult:
    """Replay each suite's smoke set, check the thresholds and write `ci-summary.md`.

    Raises:
        OSError: If a file cannot be read or written.
        ValueError: If a file breaks its schema, or a suite has no smoke set.
    """
    thresholds = load_thresholds(options.thresholds)
    picks = smoke_picks(load_smoke(options.smoke), options.suites or SMOKE_SUITES)
    faked = options.on_miss is OnMiss.FAKE
    replay = ReplayOptions(
        mode=RunMode.RECORD if faked else RunMode.REPLAY,
        out=options.out,
        anchor=options.anchor,
        code_tree=options.code_tree,
    )
    with _run_settings(settings, faked=faked) as run_settings:
        outcomes = [
            _smoke_suite(run_settings, pick, replay, thresholds, runner, faked) for pick in picks
        ]
    checks = [check for outcome in outcomes for check in outcome.checks]
    missed = any(outcome.misses for outcome in outcomes)
    failed = any(not check.ok for check in checks) or (missed and not faked)
    text = ci_summary(
        "Eval smoke",
        failed=failed,
        failures=[check.line for check in checks if not check.ok],
        misses=[miss.line for outcome in outcomes for miss in outcome.misses],
        notes=threshold_notes(checks),
    )
    return SmokeResult(outcomes, failed, write_ci_summary(options.out, text))


@contextmanager
def _run_settings(settings: EvalSettings, *, faked: bool) -> Iterator[EvalSettings]:
    if not faked:
        yield settings
        return
    with recordings_copy(settings) as copied:
        yield copied


def _smoke_suite(  # noqa: PLR0913, PLR0917 - one suite of `run_smoke`, which holds the rest
    settings: EvalSettings,
    pick: SuitePick,
    replay: ReplayOptions,
    thresholds: Thresholds,
    runner: PickRunner,
    faked: bool,
) -> SuiteOutcome:
    watch = MissWatch(pick.suite, recorded_is_miss=faked)
    try:
        with watched(watch):
            folder = runner(settings, pick, replay)
    except CassetteMiss as miss:
        if not watch.misses:
            watch.add(f"{miss.operation} {miss.request_sha256[:12]}")
        return SuiteOutcome(pick.suite, None, misses=watch.misses)
    summary, _ = read_run(folder)
    return SuiteOutcome(pick.suite, folder, check_thresholds(summary, thresholds), watch.misses)
