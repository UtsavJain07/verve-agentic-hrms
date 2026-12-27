"""Running the agent suite: one template database per run, and a fresh copy of it for every task.

`run_agent_suite` creates `verve_eval_<hex>_tpl` on `VERVE_EVAL_ADMIN_URL`, migrates it and seeds
it at the anchor with the run's gateway (so the policy library is embedded by the same models, or
recordings, the runs search with). Each task, in each trial, then gets its own copy (`CREATE
DATABASE … TEMPLATE …`) and a fresh assistant on the frozen clock, built as the API builds it:

1. its facts are computed and the watched tables snapshotted, as the system;
2. each turn starts a run as the persona (`runs.start_thread`, then `runs.start_run`) and executes
   it with `runs.execute_turn`, with no HTTP and no supervisor; when the run stops for decisions,
   the task's decisions are made with `actions.decide_actions` and the run executed again, until
   it ends; a task that makes no decision leaves the run waiting, as a person who never answers;
3. the tables are snapshotted again, and the run graded (`grader.grade`).

Budgets are the app's own. Recordings are read from and written to the `agent-dev` suite. A run
stopped part way resumes: the tasks finished are kept in a progress file in the system's temporary
folder, named after the day, mode, code tree, split and trials, and skipped when the same run is
started again; the file is removed once the report is written. Replay, fake and record runs make
one trial per task; live runs make as many as asked, for pass^k.

In replay mode a call with no recording fails the run with `CassetteMiss` and the request's digest,
whether the call raised it or the assistant ended the run on it. A run the fake provider answered,
directly or through its recordings, never writes its report into `evals/reports/`.
"""

import asyncio
import json
import os
import random
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot import actions, runs
from verve.ai.copilot.runtime.base import Interrupted
from verve.ai.copilot.schemas import ActionDecision, RunCreate
from verve.ai.copilot.state import DecisionKind as CopilotDecision
from verve.ai.copilot.state import PageContext
from verve.ai.llm.errors import CassetteMiss
from verve.ai.llm.gateway import gateway_from_settings
from verve.core.clock import FrozenClock, SystemClock
from verve.core.config import LlmMode, LlmSettings, Settings
from verve.core.context import Channel, RequestContext, system_context
from verve.core.db import make_engine, make_session_factory, transaction
from verve.core.errors import DomainError
from verve.core.ids import IdFactory
from verve.core.payroll_rules import load_payroll_rules
from verve.core.security import Principal, Role
from verve.modules.approvals.errors import PreviewChanged
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE
from verve.seed.store import seed_database
from verve_eval.agent.dataset import DATASETS_DIR, SPLIT, AgentDataset, load_tasks
from verve_eval.agent.facts import FactContext, resolve_facts
from verve_eval.agent.grader import (
    Criterion,
    Grade,
    Observed,
    TurnRecord,
    agent_audit,
    cited_passages,
    grade,
    snapshot,
)
from verve_eval.agent.metrics import TaskResult, summarise
from verve_eval.agent.report import sections
from verve_eval.agent.schema import AgentTask, Decisions, ToolDecision
from verve_eval.database import EvalDatabase, copy_eval_database, drop_eval_database, eval_database
from verve_eval.rag.runner import LEDGER_QUERY, LLM_MODES, EvalSettings, RunMode
from verve_eval.reports import REPORTS_DIR, RunHeader, report_root, write_report

SUITE: Final = "agent"
CASSETTE_SUITE: Final = f"{SUITE}-{SPLIT}"
TEMPLATE_SUFFIX: Final = "_tpl"
ID_STREAM: Final = "eval"
# Stops of one turn the runner decides on: a proposal, then a preview that changed, and so on.
MAX_STOPS: Final = 4
PROGRESS_DIR: Final = Path(tempfile.gettempdir()) / "verve-eval-progress"
ONE_TRIAL_MODES: Final = frozenset({RunMode.REPLAY, RunMode.FAKE, RunMode.RECORD})
ASKER_QUERY: Final = text(
    "SELECT u.id, u.role FROM app.users u WHERE u.employee_id = :employee AND u.is_active "
    "ORDER BY u.created_at LIMIT 1"
)
MISS_QUERY: Final = text(
    "SELECT operation, request_sha256 FROM ai.llm_calls WHERE error_class = 'cassette_miss' "
    "ORDER BY created_at, id LIMIT 1"
)
FORGET_SEED_CALLS: Final = text("DELETE FROM ai.llm_calls")


@dataclass(frozen=True, slots=True)
class AgentRunOptions:
    """What an agent suite run does.

    Attributes:
        mode: How the models are reached.
        anchor: The frozen clock's anchor date.
        code_tree: The tree id of the evaluated files.
        trials: Trials per task (live runs only; the other modes make one).
        only: Run only these tasks; all when empty.
        seed: The company seed.
        size: The company size.
        datasets: The folder of the split.
        reports: The folder reports are written into; unset, `reports.report_root` decides.
        resume: Whether to skip the tasks a stopped run of the same day, mode and tree finished.
    """

    mode: RunMode
    anchor: date
    code_tree: str
    trials: int = 1
    only: tuple[str, ...] = ()
    seed: int = DEFAULT_SEED
    size: int = DEFAULT_SIZE
    datasets: Path = DATASETS_DIR
    reports: Path | None = None
    resume: bool = True


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    """What a run measured, and where its report is.

    Attributes:
        header: The report's header.
        summary: The metrics.
        folder: The report's folder.
        results: Every trial of every task.
    """

    header: RunHeader
    summary: Mapping[str, Any]
    folder: Path
    results: list[TaskResult]


@dataclass(frozen=True, slots=True)
class Asker:
    """The persona a task is asked as.

    Attributes:
        principal: Who they are.
        context: Their own transactions' context, as the web app's requests have it.
    """

    principal: Principal
    context: RequestContext


def agent_settings(settings: LlmSettings, options: AgentRunOptions) -> LlmSettings:
    """Return the gateway's settings for a run: its mode, the `agent-dev` suite, the anchor."""
    return settings.model_copy(
        update={
            "llm_mode": LLM_MODES[options.mode],
            "llm_cassette_suite": CASSETTE_SUITE,
            "app_anchor_date": options.anchor,
        }
    )


def copilot_settings(settings: LlmSettings, database_url: str) -> Settings:
    """Return the API's settings for a task's assistant: the run's, on the task's database."""
    values = {name: getattr(settings, name) for name in LlmSettings.model_fields}
    return Settings(_env_file=None, **values, database_url=SecretStr(database_url))


def check_options(options: AgentRunOptions) -> None:
    """Check a run's options before anything is created.

    Raises:
        ValueError: If a replay, fake or record run asks for more than one trial, or none.
    """
    if options.trials < 1:
        raise ValueError("A run makes one trial per task or more.")
    if options.mode in ONE_TRIAL_MODES and options.trials != 1:
        raise ValueError("Replay, fake and record runs make one trial per task: --trials 1.")


def run_agent_suite(settings: EvalSettings, options: AgentRunOptions) -> AgentRunResult:
    """Run the suite on a template database of its own, and drop every database afterwards.

    Call it from synchronous code: the migrations run their own event loop.

    Raises:
        ValueError: If `VERVE_EVAL_ADMIN_URL` is not set, the options do not fit the mode, or a
            task named in `only` is not in the split.
        CassetteMiss: In replay mode, if a call has no recording.
    """
    check_options(options)
    if settings.verve_eval_admin_url is None:
        raise ValueError("Set VERVE_EVAL_ADMIN_URL to the admin URL of a server for eval runs.")
    admin_url = settings.verve_eval_admin_url.get_secret_value()
    dataset = load_tasks(options.datasets)
    if options.only:
        dataset = dataset.only(options.only)
    with eval_database(
        admin_url,
        owner_password=_secret(settings.verve_owner_password),
        app_password=_secret(settings.verve_app_password),
        suffix=TEMPLATE_SUFFIX,
    ) as template:
        return asyncio.run(
            run_on_template(
                agent_settings(settings, options), options, dataset, template, admin_url
            )
        )


async def run_on_template(
    settings: LlmSettings,
    options: AgentRunOptions,
    dataset: AgentDataset,
    template: EvalDatabase,
    admin_url: str,
) -> AgentRunResult:
    """Seed a migrated template, run every task in a copy of it, measure and write the report."""
    started = datetime.now(UTC).date()
    progress = progress_path(options, dataset, started)
    done = load_progress(progress) if options.resume else {}
    seed_ledger = await seed_template(settings, options, template)
    results: list[TaskResult] = []
    for task in dataset.tasks:
        for trial in range(1, options.trials + 1):
            result = done.get((task.id, trial))
            if result is None:
                result = await run_task_in_copy(
                    settings, options, task, trial=trial, template=template, admin_url=admin_url
                )
                _save_progress(progress, result)
            results.append(result)
    ledger = merged_ledger([seed_ledger, *(result.ledger for result in results)])
    header = RunHeader(
        suite=SUITE,
        split=SPLIT,
        dataset_version=dataset.version,
        split_sha256=dataset.sha256,
        items=dataset.counts(),
        mode=options.mode.value,
        day=started,
        code_tree=options.code_tree,
        anchor=options.anchor,
        sources=_sources(ledger),
        models=ledger,
        options={
            "trials": options.trials,
            "only": list(options.only),
            "resumed": sum(key in done for key in _keys(dataset, options.trials)),
        },
    )
    summary = summarise(results, live=options.mode is RunMode.LIVE, trials=options.trials)
    folder = write_report(
        header,
        summary,
        _event_lines(results),
        root=reports_folder(header, options.reports),
        sections=sections(header, results),
    )
    (folder / "tasks.jsonl").write_text(
        "".join(json.dumps(result.as_dict(), ensure_ascii=False) + "\n" for result in results),
        encoding="utf-8",
    )
    progress.unlink(missing_ok=True)
    return AgentRunResult(header=header, summary=summary, folder=folder, results=results)


async def seed_template(
    settings: LlmSettings, options: AgentRunOptions, template: EvalDatabase
) -> list[dict[str, Any]]:
    """Seed the template at the anchor with the run's gateway; return the seed's model calls.

    The calls are then removed from the template, so each copy's ledger holds its task's only.
    """
    clock = FrozenClock(options.anchor)
    ids = IdFactory(clock, _random(f"{options.seed}:{SUITE}:seed"), ID_STREAM)
    engine = make_engine(template.app_url)
    sessions = make_session_factory(engine, clock=clock, ids=ids)
    gateway = gateway_from_settings(settings, sessions=sessions, redis=None)
    try:
        await seed_database(
            template.owner_url,
            seed=options.seed,
            size=options.size,
            anchor=options.anchor,
            gateway=gateway,
        )
    finally:
        await gateway.aclose()
        await engine.dispose()
    async with owner_session(template.owner_url) as owner:
        await raise_first_miss(owner, settings)
        ledger = await read_ledger(owner)
        await owner.execute(FORGET_SEED_CALLS)
        await owner.commit()
    return ledger


async def run_task_in_copy(  # noqa: PLR0913 - keyword-only after the task
    settings: LlmSettings,
    options: AgentRunOptions,
    task: AgentTask,
    *,
    trial: int,
    template: EvalDatabase,
    admin_url: str,
) -> TaskResult:
    """Run one trial of a task in a fresh copy of the template, and drop the copy."""
    database = copy_eval_database(admin_url, template)
    try:
        return await run_task(settings, options, task, trial, database)
    finally:
        drop_eval_database(admin_url, database.name)


async def run_task(
    settings: LlmSettings,
    options: AgentRunOptions,
    task: AgentTask,
    trial: int,
    database: EvalDatabase,
) -> TaskResult:
    """Run one trial of a task in a seeded database of its own, with a fresh assistant."""
    clock = FrozenClock(options.anchor)
    # Predictable on purpose: a task gets the same ids each time it runs.
    ids = IdFactory(clock, _random(f"{options.seed}:{SUITE}:{task.id}:{trial}"), ID_STREAM)
    engine = make_engine(database.app_url)
    sessions = make_session_factory(engine, clock=clock, ids=ids)
    gateway = gateway_from_settings(settings, sessions=sessions, redis=None)
    copilot = runs.build_copilot(
        copilot_settings(settings, database.app_url),
        sessions=sessions,
        gateway=gateway,
        clock=clock,
        ids=ids,
        rules=load_payroll_rules(None),
        broker=None,
        lease_clock=SystemClock(),
        owner_id=runs.owner_id_for("verve-eval", os.getpid()),
    )
    try:
        await copilot.deps.store.open()
        people = await resolve_people(sessions, options.anchor, task)
        facts = await resolve_facts(sessions, options.anchor, task.expect.facts)
        async with owner_session(database.owner_url) as owner:
            before = await snapshot(owner)
            audit_before = {row.seq for row in await agent_audit(owner)}
        asker = await asker_of(sessions, options.anchor, task)
        turns, error = await converse(copilot.deps, asker, task)
        async with owner_session(database.owner_url) as owner:
            await raise_first_miss(owner, settings)
            after = await snapshot(owner)
            audit = [row for row in await agent_audit(owner) if row.seq not in audit_before]
            passages = await cited_passages(owner, _cited_chunks(turns))
            ledger = await read_ledger(owner)
    finally:
        await copilot.aclose()
        await gateway.aclose()
        await engine.dispose()
    observed = Observed(
        turns=turns, before=before, after=after, audit=audit, passages=passages, people=people
    )
    graded = with_run_check(grade(task, observed, facts), turns, error)
    return TaskResult(
        task_id=task.id,
        kind=task.kind.value,
        persona=task.persona.value,
        trial=trial,
        grade=graded,
        turns=turns,
        ledger=ledger,
    )


# The conversation


async def converse(
    deps: runs.CopilotDeps, asker: Asker, task: AgentTask
) -> tuple[list[TurnRecord], str | None]:
    """Hold a task's conversation: each turn a run, decided on and executed until it stops.

    Returns:
        The turns, and the error that stopped the conversation, if one did.
    """
    turns: list[TurnRecord] = []
    thread_id: uuid.UUID | None = None
    for turn in task.turns:
        body = RunCreate(
            message=turn.say, page=None if turn.page is None else PageContext(page=turn.page)
        )
        started = time.perf_counter()
        decided: list[dict[str, Any]] = []
        run_id: uuid.UUID | None = None
        try:
            thread_id, run_id = await _start_turn(deps, asker, thread_id, body)
            await _run_to_stop(deps, asker, task, run_id, decided)
        except DomainError as exc:
            if run_id is not None:
                turns.append(await _record(deps, asker, run_id, decided, started))
            return turns, f"{type(exc).__name__}: {exc}"
        turns.append(await _record(deps, asker, run_id, decided, started))
    return turns, None


async def _start_turn(
    deps: runs.CopilotDeps, asker: Asker, thread_id: uuid.UUID | None, body: RunCreate
) -> tuple[uuid.UUID, uuid.UUID]:
    """Start a turn's run as the asker: a new conversation, or a follow-up in it."""
    async with transaction(deps.sessions, asker.context) as session:
        if thread_id is None:
            started = await runs.start_thread(
                session, asker.principal, body, max_active_runs=deps.max_active_runs
            )
            return started.thread.id, started.run.id
        run = await runs.start_run(
            session, asker.principal, thread_id, body, max_active_runs=deps.max_active_runs
        )
        return thread_id, run.id


async def _run_to_stop(
    deps: runs.CopilotDeps,
    asker: Asker,
    task: AgentTask,
    run_id: uuid.UUID,
    decided: list[dict[str, Any]],
) -> None:
    """Execute a run, deciding on its proposals as the task says, until it ends or waits."""
    outcome = await runs.execute_turn(deps, run_id)
    stops = 0
    while isinstance(outcome, Interrupted) and stops < MAX_STOPS:
        stops += 1
        cards = await _waiting_cards(deps, asker, run_id)
        batch = decisions_for(task.decisions, cards)
        if batch is None:
            return
        try:
            async with transaction(deps.sessions, asker.context) as session:
                await actions.decide_actions(session, asker.principal, run_id, batch, deps=deps)
        except PreviewChanged:
            # The new preview came as a fresh card: decide on that one.
            continue
        decided += [
            {
                "action_id": str(decision.action_id),
                "tool": cards[decision.action_id]["tool"],
                "decision": decision.decision.value,
                **({"args": decision.args} if decision.args else {}),
            }
            for decision in batch
        ]
        outcome = await runs.execute_turn(deps, run_id)


async def _waiting_cards(
    deps: runs.CopilotDeps, asker: Asker, run_id: uuid.UUID
) -> dict[uuid.UUID, dict[str, Any]]:
    """Return the cards of the actions waiting for a decision, from the run's last request."""
    events = await read_events(deps, asker, run_id)
    requests = [event for event in events if event["type"] == "approval.required"]
    if not requests:
        return {}
    return {
        uuid.UUID(str(card["id"])): card
        for card in requests[-1]["actions"]
        if card.get("status", "proposed") == "proposed"
    }


def decisions_for(
    decisions: Decisions | list[ToolDecision], cards: Mapping[uuid.UUID, Mapping[str, Any]]
) -> list[ActionDecision] | None:
    """Return the decisions a task makes on the cards; `None` when it makes none.

    `approve_all` and `reject_all` decide every card alike; a list decides each card by its
    tool, an edit approving the card's arguments with the listed ones changed, and rejects a card
    whose tool it does not name.
    """
    if decisions is Decisions.NONE or not cards:
        return None
    made = []
    for action_id, card in cards.items():
        kind, args, note = CopilotDecision.REJECT, None, None
        if decisions is Decisions.APPROVE_ALL:
            kind = CopilotDecision.APPROVE
        elif isinstance(decisions, list):
            chosen = next((item for item in decisions if item.tool == card["tool"]), None)
            if chosen is not None:
                kind, note = CopilotDecision(chosen.decision.value), chosen.note
                if chosen.args:
                    args = {**card.get("args", {}), **chosen.args}
        made.append(
            ActionDecision(
                action_id=action_id,
                decision=kind,
                preview_sha256=str(card["preview_sha256"]),
                args=args,
                note=note,
            )
        )
    return made


async def read_events(
    deps: runs.CopilotDeps, asker: Asker, run_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Return a run's events as its asker reads them, as JSON values."""
    async with transaction(deps.sessions, asker.context) as session:
        events = await deps.events.read_after(session, run_id, 0, viewer=asker.principal)
    return [event.model_dump(mode="json") for event in events]


async def _record(
    deps: runs.CopilotDeps,
    asker: Asker,
    run_id: uuid.UUID,
    decided: list[dict[str, Any]],
    started: float,
) -> TurnRecord:
    latency_ms = round((time.perf_counter() - started) * 1000)
    events = await read_events(deps, asker, run_id)
    return TurnRecord(run_id=str(run_id), events=events, decisions=decided, latency_ms=latency_ms)


def with_run_check(graded: Grade, turns: Sequence[TurnRecord], error: str | None) -> Grade:
    """Add the `run` check: every turn's run stopped without an error or a failure."""
    failed = [
        event.get("message", event.get("code"))
        for turn in turns
        for event in turn.events
        if event["type"] == "run.failed"
    ]
    passed = error is None and not failed
    result: dict[str, Any] = {"passed": passed}
    if not passed:
        result["detail"] = {"error": error, "failed": failed}
    criteria = {Criterion.RUN.value: result, **graded.criteria}
    values = graded.as_dict() | {"criteria": criteria, "passed": graded.passed and passed}
    return Grade.from_dict(values)


# The database


async def resolve_people(
    sessions: async_sessionmaker[AsyncSession], anchor: date, task: AgentTask
) -> dict[str, str]:
    """Return the employee code of every person a task names, by placeholder."""
    async with transaction(sessions, system_context("eval_people")) as session:
        context = FactContext(session, anchor)
        return {ref: (await context.person(ref)).code for ref in sorted(task.persona_refs)}


async def asker_of(
    sessions: async_sessionmaker[AsyncSession], anchor: date, task: AgentTask
) -> Asker:
    """Return the persona a task is asked as, with the context of their own transactions.

    Raises:
        ValueError: If the persona has no active user.
    """
    async with transaction(sessions, system_context("eval_asker")) as session:
        person = await FactContext(session, anchor).person(f"@{task.persona.value}")
        row = (await session.execute(ASKER_QUERY, {"employee": person.id})).first()
    if row is None:
        raise ValueError(f"{task.persona.value} has no active user to ask as.")
    principal = Principal(row[0], person.id, Role(row[1]))
    return Asker(principal=principal, context=RequestContext(principal, Channel.UI))


@asynccontextmanager
async def owner_session(url: str) -> AsyncIterator[AsyncSession]:
    """Yield a session as the schema owner, which row-level security does not restrict."""
    engine = make_engine(url)
    try:
        async with AsyncSession(engine) as session:
            yield session
    finally:
        await engine.dispose()


async def raise_first_miss(session: AsyncSession, settings: LlmSettings) -> None:
    """In replay mode, raise the first call that found no recording, with its digest.

    Raises:
        CassetteMiss: If a call to replay had no recording.
    """
    if settings.llm_mode is not LlmMode.REPLAY:
        return
    row = (await session.execute(MISS_QUERY)).first()
    if row is not None:
        operation, digest = row
        raise CassetteMiss(
            str(operation),
            str(digest),
            f"Record the {CASSETTE_SUITE} suite again: make eval-record SUITE={SUITE}.",
        )


async def read_ledger(session: AsyncSession) -> list[dict[str, Any]]:
    """Return a database's model calls, by operation, model, source and budget class."""
    rows = (await session.execute(LEDGER_QUERY)).all()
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


def merged_ledger(ledgers: Sequence[Sequence[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    """Return ledgers added together, by operation, provider, model, source and budget class."""
    names = ("operation", "provider", "model", "source", "budget_class")
    totals: dict[tuple[Any, ...], int] = {}
    for ledger in ledgers:
        for row in ledger:
            key = tuple(row[name] for name in names)
            totals[key] = totals.get(key, 0) + int(row["calls"])
    return [
        dict(zip(names, key, strict=True)) | {"calls": calls}
        for key, calls in sorted(totals.items(), key=lambda item: [str(part) for part in item[0]])
    ]


# Progress and the report


def progress_path(options: AgentRunOptions, dataset: AgentDataset, day: date) -> Path:
    """Return the progress file of a run: one per day, mode, code tree, split and trials."""
    name = (
        f"{day.isoformat()}-{SUITE}-{SPLIT}-{options.mode.value}-{options.code_tree[:8]}-"
        f"{dataset.sha256[:12]}-k{options.trials}.jsonl"
    )
    return PROGRESS_DIR / name


def load_progress(path: Path) -> dict[tuple[str, int], TaskResult]:
    """Return the task trials a stopped run finished, by task and trial; a torn line is ignored."""
    if not path.is_file():
        return {}
    done: dict[tuple[str, int], TaskResult] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            result = TaskResult.from_dict(json.loads(line))
        except (ValueError, KeyError, TypeError):
            continue
        done[result.task_id, result.trial] = result
    return done


def _save_progress(path: Path, result: TaskResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(result.as_dict(), ensure_ascii=False) + "\n")


def _keys(dataset: AgentDataset, trials: int) -> list[tuple[str, int]]:
    return [(task.id, trial) for task in dataset.tasks for trial in range(1, trials + 1)]


def reports_folder(header: RunHeader, chosen: Path | None) -> Path:
    """Return where the report goes; a fake-sourced report never goes into `evals/reports/`.

    Chosen inside `evals/reports/` for a run the fake provider answered, it goes to a new
    temporary folder instead, as it does when no folder is chosen.
    """
    if chosen is not None and header.fake and chosen.resolve().is_relative_to(REPORTS_DIR):
        return report_root(header, None)
    return report_root(header, chosen)


def _event_lines(results: Sequence[TaskResult]) -> list[dict[str, Any]]:
    return [
        {
            "task": result.task_id,
            "trial": result.trial,
            "turn": number,
            "run_id": turn.run_id,
            "event": event,
        }
        for result in results
        for number, turn in enumerate(result.turns, start=1)
        for event in turn.events
    ]


def _cited_chunks(turns: Sequence[TurnRecord]) -> list[str]:
    return [
        str(event["chunk_id"])
        for turn in turns
        for event in turn.events
        if event["type"] == "citation" and event.get("chunk_id")
    ]


def _sources(ledger: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in ledger:
        if row["source"] is not None:
            counts[row["source"]] = counts.get(row["source"], 0) + int(row["calls"])
    return counts


def _random(seed: str) -> random.Random:
    return random.Random(seed)  # noqa: S311 - reproducible ids, not a secret


def _secret(value: SecretStr | None) -> str | None:
    return None if value is None else value.get_secret_value()
