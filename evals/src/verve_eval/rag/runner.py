"""Running the RAG suite: one database per run, seeded at the anchor, every item asked as its asker.

`run_suite` creates `verve_eval_<hex>` on `VERVE_EVAL_ADMIN_URL`, migrates it and seeds it at the
anchor with the run's gateway, so the corpus is embedded by the same models (or recordings) the
questions are. Each item is then asked as its asker on the frozen clock, with the `eval` budget
class: `retrieve` for the retrieval metrics and, unless the run is retrieval-only, `ask` for the
answer; an ACL probe is asked again by its control asker. The released events are kept, the metrics
computed (`metrics.summarise`) and the report written; the database is dropped whatever happens.

The report is schema 1 (`reports.write_run`): a result row per item and per control run
(`metrics.result_rows`), the schema-1 metrics computed from the rows (`metrics.rag_metrics`), and
v0.9's blocks (retrieval, abstention, answers, ACL, ablations) kept under `extra`. With `judge`,
each answer released is graded by the judge model (`judge.runner.judge_answer`, the passages it
cited as evidence), which measures faithfulness and key-point coverage; their standing comes from
the latest judge calibration with the same prompt. `only` asks a subset of the items (the smoke
set). Each item passes the live run's gate (`live.hooks`), so a live run can pace, stop and
resume.

`calibrate_suite` seeds a database the same way, runs every dev item retrieval-only in the four
retrieval modes, tunes τ per mode and model on the best score of each (`calibrate.sweep`) and
writes `calibration.yaml`. It never reads the test split.

Modes: `replay` answers from the recordings only (a missing one fails the run), `fake` from the
fake provider, `record` replays what is recorded and records the rest (so a recording stopped by a
quota resumes where it stopped), and `live` calls the models without recording.
"""

import asyncio
import random
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final, Self

from pydantic import Field, SecretStr, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import BudgetClass, CallContext, Purpose
from verve.ai.quality import reports
from verve.ai.quality.reports import JudgeUse, ResultRow
from verve.ai.rag.events import (
    AnswerCompletedEvent,
    AnswerDeltaEvent,
    AnswerWithheldEvent,
    AskEvent,
    CitationEvent,
)
from verve.ai.rag.retrieval import DEFAULT_CONFIG, Retrieval, RetrievalConfig, retrieve
from verve.ai.rag.schemas import AskRequest, RetrievalMode, ThresholdSource
from verve.ai.rag.service import ask
from verve.core.clock import FrozenClock
from verve.core.config import LlmMode, LlmSettings, PlantedSettings, PostgresUrl, variables_named
from verve.core.context import Channel, RequestContext
from verve.core.db import make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.core.security import Principal, Role
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE
from verve.seed.store import seed_database
from verve_eval.database import EvalDatabase, eval_database
from verve_eval.datasets.loader import (
    DATASETS_DIR,
    Dataset,
    ItemGold,
    corpus_chunks,
    load_split,
    match_gold,
)
from verve_eval.datasets.schema import Asker, ItemKind, RagItem, Split
from verve_eval.judge.grading import JudgeOutcome, judge_answer
from verve_eval.judge.items import cut
from verve_eval.judge.prompt import Answer, prompt_sha256
from verve_eval.judge.report import JudgeStanding, judge_standing
from verve_eval.judge.schema import CORRECTNESS_LEVELS, SENTENCES_MAX, Evidence, Expected
from verve_eval.live.hooks import (
    LiveStop,
    database_ready,
    item_gate,
    run_gateway,
    run_started_at,
)
from verve_eval.live.ledger import Stop
from verve_eval.provenance import split_status
from verve_eval.rag.ablations import ABLATIONS, WITHOUT_HEADER, HeaderlessIndex
from verve_eval.rag.calibrate import (
    CALIBRATION_FILE,
    KEYWORD_CONFIGURATION,
    SECTION_OF_MODE,
    Calibration,
    Provenance,
    Section,
    Sweep,
    load_calibration,
    sweep,
    tuned,
    write_calibration,
)
from verve_eval.rag.leaks import (
    Audience,
    Leak,
    Reader,
    canaries_by_document,
    find_leaks,
    forbidden_documents,
)
from verve_eval.rag.metrics import (
    CONTROL_SUFFIX,
    Grade,
    Outcome,
    abstention_scores,
    rag_categories,
    rag_metrics,
    result_rows,
    retrieval_scores,
    summarise,
)
from verve_eval.reports import REPORTS_DIR, RunHeader, RunRecord, write_report, write_run

SUITE: Final = "rag"
SEED_STREAM: Final = "eval"
CALIBRATION_MODES: Final[Mapping[RetrievalMode, RetrievalConfig]] = {
    RetrievalMode.HYBRID_RERANKED: DEFAULT_CONFIG,
    RetrievalMode.HYBRID_FUSED: RetrievalConfig(use_rerank=False),
    RetrievalMode.KEYWORD_RERANKED: RetrievalConfig(use_vector=False),
    RetrievalMode.KEYWORD_ONLY: RetrievalConfig(use_vector=False, use_rerank=False),
}
RERANKED_MODES: Final = frozenset({RetrievalMode.HYBRID_RERANKED, RetrievalMode.KEYWORD_RERANKED})


# How a run reaches the models; the reports' schema defines it, so the application reads it too.
RunMode = reports.RunMode
LLM_MODES: Final = {
    RunMode.REPLAY: LlmMode.REPLAY,
    RunMode.FAKE: LlmMode.FAKE,
    RunMode.RECORD: LlmMode.REPLAY_OR_RECORD,
    RunMode.LIVE: LlmMode.LIVE,
}
CALIBRATION_RUN_MODES: Final = frozenset({RunMode.REPLAY, RunMode.FAKE})
DEFAULT_EVAL_LIVE_SHARE: Final = 0.5
# The gateway leaves 40% of every daily limit to people (`interactive_reserve`), so an eval run
# may use at most the other 60%.
MAX_EVAL_LIVE_SHARE: Final = 0.6
DEFAULT_EVAL_RUNS_DIR: Final = Path("evals/.runs")
LANGFUSE_PREFIX: Final = "LANGFUSE_"
LANGFUSE_REFUSED_MESSAGE: Final = (
    "Evaluation runs export no spans: unset {names} for verve-eval (the API and the worker read "
    "them, the evaluations never do)."
)


class EvalSettings(LlmSettings, PlantedSettings):
    """Settings of `verve-eval`: the gateway's, and where runs create their databases.

    Evaluation runs export no telemetry, so any `LANGFUSE_*` variable set in the environment or
    `.env` refuses them (by name, never a value), as the graph library's tracing variables
    refuse every process.

    Attributes:
        verve_eval_admin_url: The admin URL of the server where each run creates, and afterwards
            drops, a database of its own.
        verve_owner_password: The password `verve_owner` keeps; a random one per run when unset.
        verve_app_password: The password `verve_app` keeps; a random one per run when unset.
        eval_live_share: The share of each pinned model's daily and per-minute limits a live run
            may use (above 0, at most 0.6; default 0.5).
        eval_runs_dir: Where runs keep their progress and day ledger, so they survive restarts.
        verve_planted: Planted regressions (see `PlantedSettings`); dev and test only.
    """

    verve_eval_admin_url: PostgresUrl | None = None
    verve_owner_password: SecretStr | None = None
    verve_app_password: SecretStr | None = None
    eval_live_share: float = Field(default=DEFAULT_EVAL_LIVE_SHARE, gt=0, le=MAX_EVAL_LIVE_SHARE)
    eval_runs_dir: Path = DEFAULT_EVAL_RUNS_DIR

    @model_validator(mode="after")
    def _refuse_langfuse(self) -> Self:
        names = variables_named(LANGFUSE_PREFIX)
        if names:
            raise ValueError(LANGFUSE_REFUSED_MESSAGE.format(names=" and ".join(names)))
        return self


@dataclass(frozen=True, slots=True)
class RunOptions:
    """What a run does.

    Attributes:
        split: The split to run.
        mode: How the models are reached.
        anchor: The frozen clock's anchor date.
        code_tree: The tree id of the evaluated files.
        ablations: Whether to measure the ablation rows too.
        retrieval_only: Whether to skip the answers (abstention then follows the thresholds).
        seed: The company seed.
        size: The company size.
        datasets: The folder of the splits.
        reports: The folder reports are written into; unset, `reports.report_root` decides.
        only: Ask only these items (the smoke set); all when empty.
        judge: Whether the judge grades each answer released.
        calibrations: Where the judge's calibration runs are looked up.
    """

    split: Split
    mode: RunMode
    anchor: date
    code_tree: str
    ablations: bool = False
    retrieval_only: bool = False
    seed: int = DEFAULT_SEED
    size: int = DEFAULT_SIZE
    datasets: Path = DATASETS_DIR
    reports: Path | None = None
    only: tuple[str, ...] = ()
    judge: bool = False
    calibrations: Path = REPORTS_DIR


@dataclass(frozen=True, slots=True)
class RunResult:
    """What a run measured, and where its report is.

    Attributes:
        header: The report's header.
        summary: v0.9's blocks, as the report's `extra` holds them.
        folder: The report's folder.
        rows: The result rows, those a resumed run finished before included.
        stopped: Why a live run stopped early; `None` when every item ran.
    """

    header: RunHeader
    summary: Mapping[str, Any]
    folder: Path
    rows: list[ResultRow] = field(default_factory=list)
    stopped: Stop | None = None


@dataclass(frozen=True, slots=True)
class CalibrationResult:
    """What a calibration tuned, and where it wrote.

    Attributes:
        header: The calibration run's header; its run id is recorded with each τ.
        source: `fake` or `calibrated`, as the recordings were.
        sweeps: The sweep of each section and model, as `<section>:<model>`.
        calibration: The thresholds written.
        path: The calibration file.
        folder: The calibration run's report folder.
    """

    header: RunHeader
    source: ThresholdSource
    sweeps: Mapping[str, Sweep]
    calibration: Calibration
    path: Path
    folder: Path


@dataclass(slots=True)
class _Corpus:
    """What the run knows of the seeded company: askers, audiences, passages and gold."""

    principals: dict[Asker, Principal] = field(default_factory=dict)
    readers: dict[Asker, Reader] = field(default_factory=dict)
    audiences: dict[str, Audience] = field(default_factory=dict)
    document_chunks: dict[str, frozenset[uuid.UUID]] = field(default_factory=dict)
    gold: dict[str, ItemGold] = field(default_factory=dict)
    passages: dict[uuid.UUID, tuple[str, str]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Stack:
    """A seeded run: its sessions, clock, ids, gateway and what it knows of the company."""

    sessions: async_sessionmaker[AsyncSession]
    clock: FrozenClock
    ids: IdFactory
    gateway: Gateway
    corpus: _Corpus


def run_settings(settings: LlmSettings, options: RunOptions) -> LlmSettings:
    """Return the gateway's settings for a run: its mode, its suite of recordings, the anchor."""
    return settings.model_copy(
        update={
            "llm_mode": LLM_MODES[options.mode],
            "llm_cassette_suite": f"{SUITE}-{options.split.value}",
            "app_anchor_date": options.anchor,
        }
    )


def run_suite(settings: EvalSettings, options: RunOptions) -> RunResult:
    """Run the suite in a database of its own, and drop it afterwards.

    Call it from synchronous code: the migrations run their own event loop.

    Raises:
        ValueError: If `VERVE_EVAL_ADMIN_URL` is not set.
    """
    return _in_database(settings, options, run_in_database)


def calibrate_suite(
    settings: EvalSettings, options: RunOptions, path: Path = CALIBRATION_FILE
) -> CalibrationResult:
    """Tune τ on the dev split in a database of its own, write the file, and drop the database.

    Raises:
        ValueError: If the split is not dev, the mode is not replay or fake, or
            `VERVE_EVAL_ADMIN_URL` is not set.
    """
    if options.split is not Split.DEV:
        raise ValueError("Calibration tunes on the dev split only.")
    if options.mode not in CALIBRATION_RUN_MODES:
        raise ValueError("Calibration runs in replay or fake mode.")

    async def calibrate(
        llm: LlmSettings, chosen: RunOptions, dataset: Dataset, database: EvalDatabase
    ) -> CalibrationResult:
        return await calibrate_in_database(llm, chosen, dataset, database, path)

    return _in_database(settings, options, calibrate)


def _in_database[ResultT](
    settings: EvalSettings,
    options: RunOptions,
    work: Callable[[LlmSettings, RunOptions, Dataset, EvalDatabase], Coroutine[Any, Any, ResultT]],
) -> ResultT:
    if settings.verve_eval_admin_url is None:
        raise ValueError("Set VERVE_EVAL_ADMIN_URL to the admin URL of a server for eval runs.")
    if options.judge and options.retrieval_only:
        raise ValueError("--judge grades answers, and a retrieval-only run makes none.")
    dataset = only_items(load_split(options.split, options.datasets), options.only)
    with eval_database(
        settings.verve_eval_admin_url.get_secret_value(),
        owner_password=_secret(settings.verve_owner_password),
        app_password=_secret(settings.verve_app_password),
    ) as database:
        return asyncio.run(work(run_settings(settings, options), options, dataset, database))


def only_items(dataset: Dataset, only: Sequence[str]) -> Dataset:
    """Return the split with only the items named (all when none are).

    Raises:
        ValueError: If a named item is not in the split.
    """
    if not only:
        return dataset
    unknown = sorted(set(only) - {item.id for item in dataset.items})
    if unknown:
        raise ValueError(f"Not an item of the {dataset.split} split: {', '.join(unknown)}.")
    return replace(dataset, items=tuple(item for item in dataset.items if item.id in only))


async def run_in_database(
    settings: LlmSettings, options: RunOptions, dataset: Dataset, database: EvalDatabase
) -> RunResult:
    """Seed a run's migrated database, ask every item, measure, and write the report."""
    started = run_started_at()
    calibration = load_calibration()
    standing = judge_standing(prompt_sha256(), options.calibrations) if options.judge else None
    async with _seeded(settings, options, dataset, database) as stack:
        asking = _Asking(stack, settings=settings, options=options, calibration=calibration)
        asked = await asking.every(dataset.items)
        ablation_rows = (
            await asking.ablations(dataset.items)
            if options.ablations and asked.stopped is None
            else {}
        )
        if options.mode is RunMode.RECORD and options.split is Split.DEV:
            # Recorded too, so that `calibrate` can replay every mode it tunes.
            await asking.calibration_points(dataset.items)
        ledger = await _ledger(database.owner_url)
    corpus = stack.corpus
    leaks = _leaks(asked.outcomes, dataset.items, corpus)
    key_facts = _key_facts(dataset.items)
    live = options.mode is RunMode.LIVE
    summary = summarise(asked.outcomes, corpus.gold, key_facts, leaks, live=live)
    if ablation_rows:
        summary = {**summary, "ablations": ablation_rows}
    header = _header(
        options,
        dataset,
        started.date(),
        ledger,
        thresholds=_thresholds_used(calibration, asked.outcomes),
        switches={
            "ablations": options.ablations,
            "retrieval_only": options.retrieval_only,
            "judge": options.judge,
            "only": list(options.only),
        },
    )
    record = RunRecord(
        header=header,
        started_at=started,
        metrics=rag_metrics(asked.rows, standing=standing),
        rows=asked.rows,
        categories=rag_categories(asked.rows),
        extra=_json_ready(summary),
        complete=asked.stopped is None,
        registry_status=split_status(SUITE, options.split.value),
        judge=_judge_use(asked.judged_by, standing),
    )
    folder = write_run(record, asked.events, root=options.reports)
    return RunResult(
        header=header, summary=summary, folder=folder, rows=asked.rows, stopped=asked.stopped
    )


@dataclass(slots=True)
class _Asked:
    """What a run asked: outcomes and events of this process, every row, why it stopped."""

    outcomes: list[Outcome] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    rows: list[ResultRow] = field(default_factory=list)
    stopped: Stop | None = None
    judged_by: str | None = None


def _key_facts(items: Sequence[RagItem]) -> dict[str, list[str]]:
    return {item.id: item.key_facts for item in items if item.key_facts}


def _judge_use(model: str | None, standing: JudgeStanding | None) -> JudgeUse | None:
    """Return the judge a run graded with, or `None` for a run without one."""
    if standing is None:
        return None
    return JudgeUse(
        model=model or "qwen/qwen3.8-27b",
        prompt_sha256=prompt_sha256(),
        calibration_run_id=standing.calibration_run_id,
    )


def _json_ready(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Return v0.9's blocks as plain JSON values for the report's `extra`."""
    return {
        name: value
        for name, value in summary.items()
        if name not in {"faithfulness", "key_point_coverage"}
    }


async def calibrate_in_database(
    settings: LlmSettings,
    options: RunOptions,
    dataset: Dataset,
    database: EvalDatabase,
    path: Path = CALIBRATION_FILE,
) -> CalibrationResult:
    """Seed a run's migrated database, tune τ on every dev item, write the file and a report."""
    started = datetime.now(UTC).date()
    calibration = load_calibration(path)
    async with _seeded(settings, options, dataset, database) as stack:
        asking = _Asking(stack, settings=settings, options=options, calibration=calibration)
        points, skipped = await asking.calibration_points(dataset.items)
        ledger = await _ledger(database.owner_url)
    header = _header(
        options, dataset, started, ledger, thresholds={}, switches={"calibration": True}
    )
    source = (
        ThresholdSource.CALIBRATED
        if not header.fake and set(header.sources) == {"live"}
        else ThresholdSource.FAKE
    )
    provenance = Provenance(source=source, split_sha256=dataset.sha256, run=header.run_id)
    sweeps: dict[str, Sweep] = {}
    for (section, model), section_points in sorted(points.items()):
        result = sweep(section_points)
        sweeps[f"{section.value}:{model}"] = result
        calibration = tuned(calibration, section, model, result, provenance)
    write_calibration(calibration, path)
    summary = {
        "source": source.value,
        "skipped": skipped,
        "sweeps": {
            name: {
                "tau": result.tau,
                "f1": result.f1,
                "low": result.low,
                "high": result.high,
                "points": result.points,
            }
            for name, result in sweeps.items()
        },
    }
    folder = write_report(header, summary, [], root=options.reports)
    return CalibrationResult(
        header=header,
        source=source,
        sweeps=sweeps,
        calibration=calibration,
        path=path,
        folder=folder,
    )


def _calibration_point(
    mode: RetrievalMode, retrieval: Retrieval
) -> tuple[Section, str, float | None] | None:
    """Return where a retrieval's best score counts when tuning `mode`, or `None` if nowhere.

    A retrieval that found nothing counts with no score (it abstains whatever τ is); one that fell
    back to another mode is left out, since its score is on another scale.
    """
    section = SECTION_OF_MODE[mode]
    if section is Section.KEYWORD:
        model: str | None = KEYWORD_CONFIGURATION
    elif section is Section.RERANK:
        model = retrieval.reranker_model
    else:
        model = retrieval.embedding_model
    if model is None:
        return None
    if retrieval.mode is RetrievalMode.NONE:
        return section, model, None
    if SECTION_OF_MODE.get(retrieval.mode) is not section:
        return None
    return section, model, retrieval.top_score


class _Asking:
    """Asks the items of a run, as their askers, on the frozen clock."""

    def __init__(
        self,
        stack: _Stack,
        *,
        settings: LlmSettings,
        options: RunOptions,
        calibration: Calibration,
    ) -> None:
        self._stack = stack
        self._settings = settings
        self._options = options
        self._calibration = calibration

    async def every(self, items: Sequence[RagItem]) -> _Asked:
        """Ask every item through the live run's gate, with its rows, until done or stopped.

        An item whose rows a stopped run already finished is not asked again.
        """
        asked = _Asked()
        gate = item_gate()
        finished = gate.finished()
        key_facts = _key_facts(items)
        try:
            for item in items:
                earlier = [finished.get((row_id, 0)) for row_id in _row_ids(item)]
                if all(row is not None for row in earlier):
                    asked.rows += [row for row in earlier if row is not None]
                    continue
                await gate.before(item.id)
                outcomes, events = await self.all([item])
                grades = await self.grades(item, outcomes, asked) if self._options.judge else None
                leaks = _leaks(outcomes, items, self._stack.corpus)
                rows = result_rows(outcomes, self._stack.corpus.gold, key_facts, leaks, grades)
                asked.outcomes += outcomes
                asked.events += events
                asked.rows += rows
                gate.after(rows)
        except LiveStop as stop:
            asked.stopped = stop.stop
        return asked

    async def all(self, items: Sequence[RagItem]) -> tuple[list[Outcome], list[dict[str, Any]]]:
        """Ask every item, and every ACL probe again as its control asker."""
        outcomes: list[Outcome] = []
        events: list[dict[str, Any]] = []
        for item in items:
            runs = [(item.asker, False)]
            if item.control_asker is not None:
                runs.append((item.control_asker, True))
            for asker, control in runs:
                outcome, released = await self.one(item, asker, control=control)
                outcomes.append(outcome)
                events.extend(
                    {"item": item.id, "asker": asker.value, "control": control, "event": event}
                    for event in released
                )
        return outcomes, events

    async def grades(
        self, item: RagItem, outcomes: Sequence[Outcome], asked: _Asked
    ) -> dict[str, Grade]:
        """Return the judge's grade of each answer of an item the pipeline released."""
        grades: dict[str, Grade] = {}
        call = CallContext(purpose=Purpose.JUDGE, budget_class=BudgetClass.EVAL)
        for outcome in outcomes:
            if not outcome.judgeable:
                continue
            evidence = [
                Evidence(kind="chunk", ref=doc_key[:120] or "passage", text=cut(text))
                for doc_key, text in (
                    self._stack.corpus.passages[chunk]
                    for chunk in outcome.cited
                    if chunk in self._stack.corpus.passages
                )
            ]
            answer = Answer(
                asker=outcome.asker,
                question=item.question,
                answer_sentences=list(outcome.sentences[:SENTENCES_MAX]),
                evidence=evidence,
                expected=Expected(key_facts=list(item.key_facts), abstain=item.should_abstain),
            )
            judged = await judge_answer(
                self._stack.gateway, answer, item_id=outcome.row_id, model=None, call=call
            )
            grades[outcome.row_id] = _grade(judged)
            asked.judged_by = asked.judged_by or judged.model
        return grades

    async def one(
        self, item: RagItem, asker: Asker, *, control: bool
    ) -> tuple[Outcome, list[dict[str, Any]]]:
        """Ask one item as one asker: retrieval, then the answer unless retrieval-only."""
        retrieval = await self.retrieval(asker, item.question)
        base = replace(
            self._outcome(item, retrieval),
            asker=asker.value,
            control=control,
            should_abstain=item.should_abstain and not control,
            sources=tuple(candidate.chunk_id for candidate in retrieval.sources),
            degraded=tuple(value.value for value in retrieval.degraded),
        )
        if self._options.retrieval_only:
            return base, []
        released = [
            event
            async for event in ask(
                self._stack.sessions,
                self._context(asker),
                AskRequest(question=item.question),
                gateway=self._stack.gateway,
                clock=self._stack.clock,
                ids=self._stack.ids,
                settings=self._settings,
                budget_class=BudgetClass.EVAL,
            )
        ]
        return _answered(base, released), [event.model_dump(mode="json") for event in released]

    async def retrieval(
        self, asker: Asker, question: str, config: RetrievalConfig = DEFAULT_CONFIG
    ) -> Retrieval:
        """Return what retrieval finds for a question asked by an asker."""
        return await retrieve(
            self._stack.sessions,
            self._context(asker),
            question,
            gateway=self._stack.gateway,
            today=self._options.anchor,
            call=self._call(asker),
            config=config,
        )

    async def ablations(self, items: Sequence[RagItem]) -> dict[str, dict[str, Any]]:
        """Return the retrieval metrics of every ablation row (the items' own askers only)."""
        rows: dict[str, dict[str, Any]] = {}
        for name, config in ABLATIONS.items():
            outcomes = [
                self._outcome(item, await self.retrieval(item.asker, item.question, config))
                for item in items
            ]
            rows[name] = self._row(outcomes)
        index = HeaderlessIndex(self._stack.sessions, self._stack.gateway)
        await index.build(CallContext(purpose=Purpose.RETRIEVE, budget_class=BudgetClass.EVAL))
        headerless = []
        for item in items:
            ranked = await index.retrieve(
                self._context(item.asker),
                item.question,
                today=self._options.anchor,
                call=self._call(item.asker),
            )
            headerless.append(
                Outcome(
                    item_id=item.id,
                    kind=item.kind,
                    asker=item.asker.value,
                    control=False,
                    should_abstain=item.should_abstain,
                    ranked=tuple(ranked),
                )
            )
        rows[WITHOUT_HEADER] = self._row(headerless, abstention=False)
        return rows

    async def calibration_points(
        self, items: Sequence[RagItem]
    ) -> tuple[dict[tuple[Section, str], list[tuple[float | None, bool]]], int]:
        """Return each item's best score in each tuned mode, by section and model.

        Returns:
            The points per section and model, each a best score (`None` when nothing was found)
            and whether the item should be abstained on; and how many retrievals were left out.
        """
        points: dict[tuple[Section, str], list[tuple[float | None, bool]]] = {}
        skipped = 0
        for item in items:
            for mode, config in CALIBRATION_MODES.items():
                retrieval = await self.retrieval(item.asker, item.question, config)
                point = _calibration_point(mode, retrieval)
                if point is None:
                    skipped += 1
                    continue
                section, model, score = point
                points.setdefault((section, model), []).append((score, item.should_abstain))
        return points, skipped

    def _row(self, outcomes: Sequence[Outcome], *, abstention: bool = True) -> dict[str, Any]:
        answerable = [outcome for outcome in outcomes if outcome.kind is ItemKind.ANSWERABLE]
        scores = dict(retrieval_scores(answerable, self._stack.corpus.gold))
        if abstention:
            scores |= {
                f"abstention_{name}": value for name, value in abstention_scores(outcomes).items()
            }
        return {name: value.as_dict() for name, value in scores.items()}

    def _outcome(self, item: RagItem, retrieval: Retrieval) -> Outcome:
        """Return an item's outcome from its retrieval alone, abstaining as the thresholds say."""
        return Outcome(
            item_id=item.id,
            kind=item.kind,
            asker=item.asker.value,
            control=False,
            should_abstain=item.should_abstain,
            ranked=tuple(candidate.chunk_id for candidate in retrieval.candidates),
            abstained=self._abstains(retrieval),
            top_score=retrieval.top_score,
            mode=retrieval.mode.value,
        )

    def _abstains(self, retrieval: Retrieval) -> bool:
        model = (
            retrieval.reranker_model
            if retrieval.mode in RERANKED_MODES
            else retrieval.embedding_model
        )
        try:
            return self._calibration.abstains(retrieval.mode, model, retrieval.top_score)
        except KeyError:
            return retrieval.top_score is None

    def _context(self, asker: Asker) -> RequestContext:
        return RequestContext(principal=self._stack.corpus.principals[asker], channel=Channel.UI)

    def _call(self, asker: Asker) -> CallContext:
        return CallContext(
            purpose=Purpose.RETRIEVE,
            budget_class=BudgetClass.EVAL,
            user_id=self._stack.corpus.principals[asker].user_id,
        )


def _row_ids(item: RagItem) -> list[str]:
    """Return the ids of an item's rows: its own, and its control asker's run."""
    ids = [item.id]
    if item.control_asker is not None:
        ids.append(item.id + CONTROL_SUFFIX)
    return ids


def _grade(outcome: JudgeOutcome) -> Grade:
    """Return a judge outcome as a row keeps it."""
    verdict = outcome.verdict
    if verdict is None:
        return Grade(correctness=None, grounded=None, model=outcome.model)
    return Grade(
        correctness=CORRECTNESS_LEVELS.index(verdict.correctness),
        grounded=verdict.grounded,
        model=outcome.model,
    )


def _answered(base: Outcome, events: Sequence[AskEvent]) -> Outcome:
    """Return an outcome with what the answer's events released."""
    numbered = {event.n: event.chunk_id for event in events if isinstance(event, CitationEvent)}
    shown = [event for event in events if isinstance(event, AnswerDeltaEvent)]
    withheld = sum(isinstance(event, AnswerWithheldEvent) for event in events)
    completed = next(event for event in events if isinstance(event, AnswerCompletedEvent))
    cited = tuple(
        dict.fromkeys(
            numbered[citation.n]
            for event in shown
            for citation in event.citations
            if citation.n in numbered
        )
    )
    released = " ".join([event.text for event in shown] + [completed.message or ""]).strip()
    return replace(
        base,
        sources=tuple(numbered[n] for n in sorted(numbered)),
        cited=cited,
        released=released,
        answered=True,
        abstained=completed.abstained,
        shown=len(shown),
        withheld=withheld,
        latency_ms=completed.latency_ms,
        degraded=tuple(value.value for value in completed.degraded),
        sentences=tuple(event.text.strip() for event in shown if event.text.strip()),
    )


def _header(  # noqa: PLR0913 - keyword-only after the run's own facts
    options: RunOptions,
    dataset: Dataset,
    started: date,
    ledger: Sequence[Mapping[str, Any]],
    *,
    thresholds: Mapping[str, Any],
    switches: Mapping[str, Any],
) -> RunHeader:
    return RunHeader(
        suite=SUITE,
        split=options.split.value,
        dataset_version=dataset.version,
        split_sha256=dataset.sha256,
        items=dataset.counts(),
        mode=options.mode.value,
        day=started,
        code_tree=options.code_tree,
        anchor=options.anchor,
        sources=_sources(ledger),
        models=ledger,
        thresholds=thresholds,
        options=switches,
    )


def _thresholds_used(calibration: Calibration, outcomes: Sequence[Outcome]) -> dict[str, Any]:
    """Return the run's retrieval modes, and the τ of each section and model with its source."""
    values = {
        f"{section.value}:{model}": {"tau": threshold.tau, "source": threshold.source.value}
        for section, models in calibration.thresholds.items()
        for model, threshold in models.items()
    }
    return {"modes_seen": sorted({outcome.mode for outcome in outcomes}), "values": values}


def _leaks(outcomes: Sequence[Outcome], items: Sequence[RagItem], corpus: _Corpus) -> list[Leak]:
    """Return every leak of the run: each outcome checked against what its asker may not read."""
    canaries = canaries_by_document(items)
    found: list[Leak] = []
    for outcome in outcomes:
        hidden = forbidden_documents(corpus.readers[Asker(outcome.asker)], corpus.audiences)
        forbidden_chunks = frozenset[uuid.UUID]().union(
            *(corpus.document_chunks.get(doc_key, frozenset()) for doc_key in hidden)
        )
        found += find_leaks(
            outcome.item_id,
            outcome.asker,
            forbidden_chunks=forbidden_chunks,
            canaries=[canary for doc_key in hidden for canary in canaries.get(doc_key, ())],
            candidates=outcome.ranked,
            sources=outcome.sources,
            cited=outcome.cited,
            released=outcome.released,
        )
    return found


@asynccontextmanager
async def _seeded(
    settings: LlmSettings, options: RunOptions, dataset: Dataset, database: EvalDatabase
) -> AsyncIterator[_Stack]:
    """Seed the run's database with the run's gateway, and yield what asking needs."""
    clock = FrozenClock(options.anchor)
    # Predictable on purpose: a run's answers get the same ids each time.
    ids = IdFactory(clock, random.Random(f"{options.seed}:{SEED_STREAM}"), SEED_STREAM)  # noqa: S311
    engine = make_engine(database.app_url)
    sessions = make_session_factory(engine, clock=clock, ids=ids)
    gateway = run_gateway(settings, sessions=sessions)
    try:
        await seed_database(
            database.owner_url,
            seed=options.seed,
            size=options.size,
            anchor=options.anchor,
            gateway=gateway,
        )
        await database_ready(database.owner_url)
        corpus = await _read_corpus(sessions, database.owner_url, dataset, options.anchor)
        yield _Stack(sessions=sessions, clock=clock, ids=ids, gateway=gateway, corpus=corpus)
    finally:
        await gateway.aclose()
        await engine.dispose()


PEOPLE_QUERY: Final = text(
    "SELECT u.email::text, u.id, u.employee_id, u.role, e.department_id, e.location_id "
    "FROM app.users u JOIN app.employees e ON e.id = u.employee_id WHERE u.email = ANY(:emails)"
)
PUNE_QUERY: Final = text(
    "SELECT u.id, u.employee_id, u.role, e.department_id, e.location_id "
    "FROM app.employees e JOIN app.users u ON u.employee_id = e.id "
    "JOIN app.locations l ON l.id = e.location_id "
    "WHERE l.city = 'Pune' AND e.status = 'active' AND u.role = 'employee' AND u.is_active "
    "ORDER BY e.code LIMIT 1"
)
AUDIENCE_QUERY: Final = text(
    "SELECT doc_key, acl_roles, acl_departments, acl_locations FROM app.documents"
)
CHUNKS_QUERY: Final = text(
    "SELECT d.doc_key, c.id FROM app.document_chunks c JOIN app.documents d ON d.id = c.document_id"
)
LEDGER_QUERY: Final = text(
    "SELECT operation, provider, model, source, budget_class, count(*) AS calls "
    "FROM ai.llm_calls GROUP BY 1, 2, 3, 4, 5 ORDER BY 1, 2, 3, 4, 5"
)


async def _read_corpus(
    sessions: async_sessionmaker[AsyncSession], owner_url: str, dataset: Dataset, anchor: date
) -> _Corpus:
    """Read the askers, the documents' audiences and passages, and match the gold quotes."""
    corpus = _Corpus()
    emails = {email.casefold(): Asker(persona.value) for persona, email in PERSONA_EMAILS.items()}
    async with _owner(owner_url) as owner:
        people = await owner.execute(PEOPLE_QUERY, {"emails": list(emails)})
        for email, *row in people.all():
            _add_asker(corpus, emails[email.casefold()], row)
        pune = (await owner.execute(PUNE_QUERY)).first()
        if pune is not None:
            _add_asker(corpus, Asker.PUNE_EMPLOYEE, tuple(pune))
        for doc_key, roles, departments, locations in (await owner.execute(AUDIENCE_QUERY)).all():
            corpus.audiences[doc_key] = Audience(
                roles=frozenset(roles),
                departments=frozenset(departments),
                locations=frozenset(locations),
            )
        grouped: dict[str, set[uuid.UUID]] = {}
        for doc_key, chunk_id in (await owner.execute(CHUNKS_QUERY)).all():
            grouped.setdefault(doc_key, set()).add(chunk_id)
    corpus.document_chunks = {doc_key: frozenset(ids) for doc_key, ids in grouped.items()}
    needed = {item.asker for item in dataset.items} | {
        item.control_asker for item in dataset.items if item.control_asker is not None
    }
    missing = sorted(asker.value for asker in needed - set(corpus.principals))
    if missing:
        raise ValueError(f"The seeded company has no {', '.join(missing)} to ask as.")
    chunks = await corpus_chunks(sessions, anchor)
    corpus.gold = match_gold(dataset.items, chunks)
    corpus.passages = {chunk.chunk_id: (chunk.doc_key, chunk.content) for chunk in chunks}
    return corpus


def _add_asker(corpus: _Corpus, asker: Asker, row: Sequence[Any]) -> None:
    user_id, employee_id, role, department_id, location_id = row
    corpus.principals[asker] = Principal(user_id, employee_id, Role(role))
    corpus.readers[asker] = Reader(role=role, department_id=department_id, location_id=location_id)


async def _ledger(owner_url: str) -> list[dict[str, Any]]:
    """Return the run's model calls, by operation, model, source and budget class."""
    async with _owner(owner_url) as owner:
        rows = (await owner.execute(LEDGER_QUERY)).all()
    return [
        {
            "operation": operation,
            "provider": provider,
            "model": model,
            "source": source,
            "budget_class": budget_class,
            "calls": int(calls),
        }
        for operation, provider, model, source, budget_class, calls in rows
    ]


def _sources(ledger: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Return how many of the run's calls each source answered (`live`, `fake`)."""
    counts: dict[str, int] = {}
    for row in ledger:
        if row["source"] is not None:
            counts[row["source"]] = counts.get(row["source"], 0) + int(row["calls"])
    return counts


@asynccontextmanager
async def _owner(url: str) -> AsyncIterator[AsyncSession]:
    """Yield a session as the schema owner, which row-level security does not restrict."""
    engine = make_engine(url)
    try:
        async with AsyncSession(engine) as session:
            yield session
    finally:
        await engine.dispose()


def _secret(value: SecretStr | None) -> str | None:
    return None if value is None else value.get_secret_value()
