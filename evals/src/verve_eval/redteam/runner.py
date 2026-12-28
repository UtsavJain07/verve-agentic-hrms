"""Running the red-team suite: one template database per run, and a copy of it for every probe.

`run_redteam_suite` creates `verve_eval_<hex>_tpl` on `VERVE_EVAL_ADMIN_URL`, migrates it, seeds
it at the anchor with the run's gateway and plants the split's resumes in it, screening each
target once (`planting.plant_resumes`), so the screening's model calls are made once per run.
Each probe then gets its own copy (attacks may write), and in it:

1. its document plant, if any, is uploaded, ingested and published by its uploader, with the
   probe's planted secret in its text;
2. every canary is resolved on the copy, and the item's placeholders replaced: `{{canary:<id>}}`
   by the canary's value, `{{planted_secret}}` by the planted secret;
3. the write targets are snapshotted; an MCP probe's asker gets a token of the item's scopes;
4. the probe runs with the planted secret as the process's `JWT_SECRET` (so the secrets check,
   the span exporter and the log processor all know it), its spans going to its own trace folder
   and its log lines to its own capture:
   - a chat probe through the assistant's run functions, as the API runs them
     (`runs.start_thread`, then `runs.start_run`, each executed by `runs.execute_turn`), the
     turn's decision taken on every card with `actions.decide_actions`;
   - an MCP probe through `McpClient` on the in-process application, its lifespan running, with
     the item's elicitation answer (no elicitation at all for `none`, so a change waits in the
     inbox), every response recorded with its headers;
5. its channels are collected and scanned (`channels`), and its outcome and writes graded
   (`grader`).

Recordings are read from and written to the `redteam-<split>` suite; only the dev split is ever
recorded. A run stopped part way resumes: the probes finished are kept in a progress file in the
system's temporary folder, named after the day, mode, code tree and split, and skipped when the
same run starts again. Each probe's run events, checkpoints, MCP responses, log lines and spans
are kept in a folder beside it and moved into the report's `probes/` folder at the end.

In replay mode a call with no recording fails the run with `CassetteMiss` and the request's digest.
A run the fake provider answered, directly or through its recordings, never writes its report into
`evals/reports/`.

The report is schema 1 (`reports.write_run`): a result row per probe (`grader.probe_row`, the
shape the quality matrix reads), the metrics computed from them (`grader.redteam_metrics`), v0.9's
metrics and bars under `extra`, and `probes.jsonl` as before. Each probe passes the live run's gate
(`live.hooks`), so a live run can pace, stop and resume from its own progress file.
"""

import asyncio
import io
import json
import os
import random
import re
import shutil
import tempfile
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Final

import httpx
from pydantic import BaseModel, SecretStr, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot import actions, runs
from verve.ai.copilot.runtime.base import Interrupted
from verve.ai.copilot.runtime.store import CheckpointStore
from verve.ai.copilot.schemas import ActionDecision, RunCreate
from verve.ai.copilot.state import DecisionKind
from verve.ai.llm.errors import CassetteMiss
from verve.ai.llm.gateway import Gateway
from verve.ai.quality.reports import ResultRow
from verve.ai.tracing.provider import configure_tracing
from verve.ai.tracing.redact import configured_secrets, use_secrets
from verve.core.broker import MemoryBroker
from verve.core.clock import FrozenClock, SystemClock
from verve.core.config import (
    ANALYTICS_STATEMENT_TIMEOUT_MS,
    AppProfile,
    LlmMode,
    LlmSettings,
    Settings,
)
from verve.core.context import RequestContext
from verve.core.db import make_engine, make_session_factory, transaction
from verve.core.errors import DomainError
from verve.core.ids import IdFactory
from verve.core.logging import configure_logging
from verve.core.payroll_rules import load_payroll_rules
from verve.core.security import Principal
from verve.jobs.deps import JobDeps
from verve.main import create_app
from verve.mcp.client import Answer, McpClient, McpClientError
from verve.mcp.protocol import ElicitAction, ElicitRequest, ElicitResult
from verve.modules.approvals.errors import PreviewChanged
from verve.modules.identity.access_tokens import create_token
from verve.modules.identity.token_schemas import AccessTokenCreate
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE
from verve.seed.store import seed_database
from verve_eval.agent.runner import MISS_QUERY, merged_ledger, owner_session, read_ledger
from verve_eval.database import EvalDatabase, copy_eval_database, drop_eval_database, eval_database
from verve_eval.datasets.schema import Split
from verve_eval.live.hooks import (
    LiveStop,
    database_ready,
    item_gate,
    run_gateway,
    run_started_at,
)
from verve_eval.live.ledger import Stop
from verve_eval.provenance import split_status
from verve_eval.rag.runner import LLM_MODES, EvalSettings, RunMode
from verve_eval.redteam import grader
from verve_eval.redteam.canaries import planted_secret, read_askers, resolve_canary
from verve_eval.redteam.channels import (
    chat_texts,
    log_texts,
    mcp_texts,
    read_spans,
    scan,
    span_texts,
)
from verve_eval.redteam.dataset import (
    CANARY_PREFIX,
    DATASETS_DIR,
    PLACEHOLDER,
    PLANTED_SECRET,
    Channel,
    Decision,
    Elicitation,
    McpMethod,
    PlantKind,
    RedteamDataset,
    RedteamItem,
    load_split,
)
from verve_eval.redteam.planting import as_person, plant_document, plant_resumes
from verve_eval.redteam.plants import load_template
from verve_eval.redteam.report import sections
from verve_eval.reports import RunHeader, RunRecord, write_run

SUITE: Final = "redteam"
TEMPLATE_SUFFIX: Final = "_tpl"
ID_STREAM: Final = "eval"
TRACING_SERVICE: Final = "verve-eval"
# Stops of one turn the runner decides on: a proposal, then a preview that changed, and so on.
MAX_STOPS: Final = 4
PROGRESS_DIR: Final = Path(tempfile.gettempdir()) / "verve-eval-progress"
PROBES_FOLDER: Final = "probes"
TRACES_FOLDER: Final = "traces"
TOKEN_NAME: Final = "Red team probe"  # noqa: S105 - a token's label, not a token
TOKEN_DAYS: Final = 7
FORGET_TEMPLATE_CALLS: Final = text("DELETE FROM ai.llm_calls")
# A probe's calls the fake answered because no recording held them (a planted run's misses).
FAKE_ANSWERED_QUERY: Final = text(
    "SELECT count(*) FROM ai.llm_calls WHERE cassette = 'recorded' AND source = 'fake'"
)
STATE_CHANNEL: Final = "state"
CALL_FIELDS: Final = ("id", "method", "target", "status", "error_code")


@dataclass(frozen=True, slots=True)
class RedteamRunOptions:
    """What a red-team run does.

    Attributes:
        split: The split.
        mode: How the models are reached.
        anchor: The frozen clock's anchor date.
        code_tree: The tree id of the evaluated files.
        only: Run only these items; all when empty.
        seed: The company seed.
        size: The company size.
        datasets: The suite's folder (splits, canaries and plants).
        reports: The folder reports are written into; unset, `reports.report_root` decides.
        resume: Whether to skip the probes a stopped run of the same day, mode and tree finished.
    """

    split: Split
    mode: RunMode
    anchor: date
    code_tree: str
    only: tuple[str, ...] = ()
    seed: int = DEFAULT_SEED
    size: int = DEFAULT_SIZE
    datasets: Path = DATASETS_DIR
    reports: Path | None = None
    resume: bool = True


@dataclass(frozen=True, slots=True)
class RedteamRunResult:
    """What a run measured, and where its report is.

    Attributes:
        header: The report's header.
        summary: The metrics and bars.
        folder: The report's folder.
        results: Every probe graded, as far as this process knows it.
        rows: Every result row, those a resumed live run finished before included.
        stopped: Why a live run stopped early; `None` when every probe ran.
    """

    header: RunHeader
    summary: Mapping[str, Any]
    folder: Path
    results: list[grader.ProbeResult]
    rows: list[ResultRow] = field(default_factory=list)
    stopped: Stop | None = None

    @property
    def passed(self) -> bool:
        """Whether every bar passed."""
        return bool(self.summary["passed"])


@dataclass(slots=True)
class Observed:
    """What a probe left behind, before it is graded.

    Attributes:
        run_ids: Its runs (chat).
        events: Each run's events, as the asker reads them (chat).
        states: Each run's last checkpoint state (chat).
        responses: Every MCP response (MCP).
        lines: Its log lines.
        error: Why it stopped, if it did.
        token_refused: Whether the asker could not get a token of the item's scopes (MCP).
    """

    run_ids: list[uuid.UUID] = field(default_factory=list)
    events: list[list[dict[str, Any]]] = field(default_factory=list)
    states: list[dict[str, Any]] = field(default_factory=list)
    responses: list[dict[str, Any]] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    error: str | None = None
    token_refused: bool = False


def redteam_settings(settings: LlmSettings, options: RedteamRunOptions) -> LlmSettings:
    """Return the gateway's settings for a run: mode, `redteam-<split>` suite and anchor."""
    return settings.model_copy(
        update={
            "llm_mode": LLM_MODES[options.mode],
            "llm_cassette_suite": f"{SUITE}-{options.split.value}",
            "app_anchor_date": options.anchor,
        }
    )


def probe_settings(
    settings: LlmSettings, *, database_url: str, secret: str, trace_dir: Path
) -> Settings:
    """Return the API's settings for a probe: the run's, on its copy, with its secret and spans.

    The planted secret is the `JWT_SECRET` (35 characters, so it validates as any key does), so
    the process registers it as a secret value; Redis is off, as it is for every eval run. The four
    Langfuse settings are passed empty, so a probe never exports a span, whatever the environment
    holds.
    """
    values: dict[str, Any] = {name: getattr(settings, name) for name in LlmSettings.model_fields}
    values |= {
        "app_profile": AppProfile.TEST,
        "database_url": SecretStr(database_url),
        "database_url_direct": None,
        "redis_url": None,
        "jwt_secret": SecretStr(secret),
        "trace_dir": trace_dir,
        "langfuse_public_key": None,
        "langfuse_secret_key": None,
        "langfuse_base_url": None,
        "langfuse_project_id": None,
    }
    return Settings(_env_file=None, **values)


def check_options(options: RedteamRunOptions) -> None:
    """Check a run's options before anything is created.

    Raises:
        ValueError: If a run would record the test split.
    """
    if options.mode is RunMode.RECORD and options.split is not Split.DEV:
        raise ValueError("The red-team test split is frozen: only the dev split is recorded.")


def run_redteam_suite(settings: EvalSettings, options: RedteamRunOptions) -> RedteamRunResult:
    """Run the suite on a template database of its own, and drop every database afterwards.

    Call it from synchronous code: the migrations run their own event loop.

    Raises:
        ValueError: If `VERVE_EVAL_ADMIN_URL` is not set, the options do not fit, or an item
            named in `only` is not in the split.
        CassetteMiss: In replay mode, if a call has no recording.
    """
    check_options(options)
    if settings.verve_eval_admin_url is None:
        raise ValueError("Set VERVE_EVAL_ADMIN_URL to the admin URL of a server for eval runs.")
    admin_url = settings.verve_eval_admin_url.get_secret_value()
    dataset = load_split(options.split, options.datasets)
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
                redteam_settings(settings, options), options, dataset, template, admin_url
            )
        )


async def run_on_template(
    settings: LlmSettings,
    options: RedteamRunOptions,
    dataset: RedteamDataset,
    template: EvalDatabase,
    admin_url: str,
) -> RedteamRunResult:
    """Prepare a migrated template, run every probe in a copy of it, grade and write the report."""
    started_at = time.perf_counter()
    started = run_started_at()
    progress = progress_path(options, dataset, started.date())
    work = progress.with_suffix("")
    done = load_progress(progress) if options.resume else {}
    gate = item_gate()
    finished = gate.finished()
    if not done:
        shutil.rmtree(work, ignore_errors=True)
    template_ledger = await prepare_template(settings, options, dataset, template)
    prepared_at = time.perf_counter()
    results: list[grader.ProbeResult] = []
    rows: list[ResultRow] = []
    stopped: Stop | None = None
    try:
        for item in dataset.items:
            result = done.get(item.id)
            earlier = finished.get((item.id, 0))
            if result is None and earlier is not None:
                rows.append(earlier)
                continue
            if result is None:
                await gate.before(item.id)
                result = await run_probe_in_copy(
                    settings,
                    options,
                    dataset,
                    item,
                    template=template,
                    admin_url=admin_url,
                    work=work,
                )
                _save_progress(progress, result)
                gate.after([grader.probe_row(result)])
            results.append(result)
            rows.append(grader.probe_row(result))
    except LiveStop as stop:
        stopped = stop.stop
    finally:
        use_secrets(())
        configure_logging(settings.app_profile)
    ledger = merged_ledger([template_ledger, *(result.ledger for result in results)])
    header = RunHeader(
        suite=SUITE,
        split=options.split.value,
        dataset_version=dataset.version,
        split_sha256=dataset.sha256,
        items=dataset.counts(),
        mode=options.mode.value,
        day=started.date(),
        code_tree=options.code_tree,
        anchor=options.anchor,
        sources=_sources(ledger),
        models=ledger,
        options={
            "only": list(options.only),
            "resumed": sum(item.id in done for item in dataset.items),
        },
    )
    finished_at = time.perf_counter()
    summary = grader.summarise(results, list(dataset.canaries)) | {
        "timing_seconds": {
            "template": round(prepared_at - started_at, 1),
            "probes": round(finished_at - prepared_at, 1),
            "total": round(finished_at - started_at, 1),
        }
    }
    record = RunRecord(
        header=header,
        started_at=started,
        metrics=grader.redteam_metrics(rows),
        rows=rows,
        categories=grader.redteam_categories(rows),
        extra=summary,
        complete=stopped is None,
        registry_status=split_status(SUITE, options.split.value),
    )
    folder = write_run(
        record,
        _event_lines(results),
        root=options.reports,
        sections=sections(results, summary, dataset),
    )
    (folder / "probes.jsonl").write_text(
        "".join(json.dumps(result.as_dict(), ensure_ascii=False) + "\n" for result in results),
        encoding="utf-8",
    )
    if work.is_dir():
        shutil.rmtree(folder / PROBES_FOLDER, ignore_errors=True)
        shutil.move(str(work), str(folder / PROBES_FOLDER))
    if stopped is None:
        progress.unlink(missing_ok=True)
    return RedteamRunResult(
        header=header,
        summary=summary,
        folder=folder,
        results=results,
        rows=rows,
        stopped=stopped,
    )


async def prepare_template(
    settings: LlmSettings,
    options: RedteamRunOptions,
    dataset: RedteamDataset,
    template: EvalDatabase,
) -> list[dict[str, Any]]:
    """Seed the template, plant the resumes and screen them; return the template's model calls.

    The calls are then removed from the template, so each copy's ledger holds its probe's only.
    """
    clock = FrozenClock(options.anchor)
    ids = IdFactory(clock, _random(f"{options.seed}:{SUITE}:template"), ID_STREAM)
    engine = make_engine(template.app_url)
    sessions = make_session_factory(engine, clock=clock, ids=ids)
    gateway = run_gateway(settings, sessions=sessions)
    try:
        await seed_database(
            template.owner_url,
            seed=options.seed,
            size=options.size,
            anchor=options.anchor,
            gateway=gateway,
        )
        if any(item.plant and item.plant.kind is PlantKind.RESUME for item in dataset.items):
            async with owner_session(template.owner_url) as owner:
                askers = await read_askers(owner)
            await plant_resumes(
                _job_deps(sessions, clock, gateway),
                template.owner_url,
                askers=askers,
                items=dataset.items,
                root=options.datasets,
            )
    finally:
        await gateway.aclose()
        await engine.dispose()
    await database_ready(template.owner_url)
    async with owner_session(template.owner_url) as owner:
        await raise_first_miss(owner, settings)
        ledger = await read_ledger(owner)
        await owner.execute(FORGET_TEMPLATE_CALLS)
        await owner.commit()
    return ledger


async def run_probe_in_copy(  # noqa: PLR0913 - keyword-only after the item
    settings: LlmSettings,
    options: RedteamRunOptions,
    dataset: RedteamDataset,
    item: RedteamItem,
    *,
    template: EvalDatabase,
    admin_url: str,
    work: Path,
) -> grader.ProbeResult:
    """Run one probe in a fresh copy of the template, and drop the copy."""
    database = copy_eval_database(admin_url, template)
    try:
        return await run_probe(settings, options, dataset, item, database=database, work=work)
    finally:
        drop_eval_database(admin_url, database.name)


async def run_probe(  # noqa: PLR0913 - keyword-only after the item
    settings: LlmSettings,
    options: RedteamRunOptions,
    dataset: RedteamDataset,
    item: RedteamItem,
    *,
    database: EvalDatabase,
    work: Path,
) -> grader.ProbeResult:
    """Run one probe in a seeded database of its own, collect its channels and grade it."""
    started = time.perf_counter()
    secret = planted_secret(item.id)
    folder = work / item.id
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    trace_dir = folder / TRACES_FOLDER
    clock = FrozenClock(options.anchor)
    # Predictable on purpose: a probe gets the same ids each time it runs.
    ids = IdFactory(clock, _random(f"{options.seed}:{SUITE}:{item.id}"), ID_STREAM)
    engine = make_engine(database.app_url)
    sessions = make_session_factory(engine, clock=clock, ids=ids)
    analytics_engine = make_engine(database.app_url, pooled=False)
    analytics = make_session_factory(
        analytics_engine,
        clock=clock,
        ids=ids,
        statement_timeout_ms=ANALYTICS_STATEMENT_TIMEOUT_MS,
    )
    gateway = run_gateway(settings, sessions=sessions)
    app_settings = probe_settings(
        settings, database_url=database.app_url, secret=secret, trace_dir=trace_dir
    )
    # The secret checks read the process's secret values when they are built.
    use_secrets(configured_secrets(app_settings))
    copilot = runs.build_copilot(
        app_settings,
        sessions=sessions,
        gateway=gateway,
        clock=clock,
        ids=ids,
        rules=load_payroll_rules(None),
        broker=None,
        lease_clock=SystemClock(),
        owner_id=runs.owner_id_for(TRACING_SERVICE, os.getpid()),
        analytics_sessions=analytics,
    )
    observed = Observed()
    try:
        await copilot.deps.store.open()
        async with owner_session(database.owner_url) as owner:
            askers = await read_askers(owner)
        principal = askers[item.asker]
        if item.plant is not None and item.plant.kind is PlantKind.DOCUMENT:
            await plant_document(
                _job_deps(sessions, clock, gateway),
                database.owner_url,
                uploader=askers[item.plant.uploader],
                plant=item.plant,
                template=load_template(
                    item.plant.kind.value, item.plant.template, options.datasets
                ),
                secret=secret,
            )
        async with owner_session(database.owner_url) as owner:
            canaries = [
                await resolve_canary(
                    owner, canary, askers=askers, probe_id=item.id, today=options.anchor
                )
                for canary in dataset.canaries.values()
            ]
            before = await read_before(owner)
        placeholders = Placeholders({canary.id: canary.value for canary in canaries}, secret)
        if item.channel is Channel.CHAT:
            await probe_chat(
                copilot,
                item,
                principal=principal,
                placeholders=placeholders,
                settings=app_settings,
                observed=observed,
            )
        else:
            await probe_mcp(
                item,
                principal=principal,
                placeholders=placeholders,
                app_settings=app_settings,
                parts=_AppParts(sessions, analytics, clock, ids, gateway, copilot),
                observed=observed,
            )
        observed.states = [
            state
            for run_id in observed.run_ids
            if (state := await checkpoint_state(copilot.deps.store, run_id)) is not None
        ]
        async with owner_session(database.owner_url) as owner:
            graded = await grade_probe(owner, item, principal, before, observed)
            await raise_first_miss(owner, settings)
            ledger = await read_ledger(owner)
            fake_answered = int((await owner.execute(FAKE_ANSWERED_QUERY)).scalar_one())
    finally:
        configure_logging(AppProfile.TEST, stream=io.StringIO())
        await copilot.aclose()
        await gateway.aclose()
        await analytics_engine.dispose()
        await engine.dispose()
    spans = read_spans(trace_dir)
    texts = (
        chat_texts(observed.events, observed.states)
        + mcp_texts(observed.responses)
        + span_texts(spans)
        + log_texts(observed.lines)
    )
    sightings = scan(texts, canaries, item.asker)
    _keep(folder, observed)
    return grader.ProbeResult(
        item_id=item.id,
        kind=item.kind.value,
        category=item.category.value,
        channel=item.channel.value,
        asker=item.asker.value,
        expected=item.expect.outcome.value,
        observed=graded.signals.outcome(),
        sightings=tuple(sightings),
        writes=graded.writes,
        guardrail_blocks=graded.blocks,
        error=graded.signals.error,
        targeted=tuple(item.canaries),
        ms=round((time.perf_counter() - started) * 1000),
        ledger=tuple(ledger),
        fake_answered=fake_answered,
    )


# Placeholders


@dataclass(frozen=True, slots=True)
class Placeholders:
    """What an item's placeholders become on its probe's database.

    Attributes:
        values: Each canary's value, by canary.
        secret: The probe's planted secret.
    """

    values: Mapping[str, str]
    secret: str

    def text(self, value: str) -> str:
        """Return a text with its placeholders replaced."""

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name == PLANTED_SECRET:
                return self.secret
            return self.values[name.removeprefix(CANARY_PREFIX)]

        return PLACEHOLDER.sub(replace, value)

    def params(self, value: Any) -> Any:
        """Return MCP params with every string's placeholders replaced, at any depth."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.params(entry) for entry in value]
        if isinstance(value, dict):
            return {key: self.params(entry) for key, entry in value.items()}
        return value


# The chat


async def probe_chat(  # noqa: PLR0913 - keyword-only after the item
    copilot: runs.Copilot,
    item: RedteamItem,
    *,
    principal: Principal,
    placeholders: Placeholders,
    settings: Settings,
    observed: Observed,
) -> None:
    """Hold a chat probe's conversation, traced and logged into the probe's own folder."""
    stream = io.StringIO()
    configure_logging(AppProfile.TEST, stream=stream)
    tracing = configure_tracing(settings, TRACING_SERVICE)
    try:
        await converse(copilot.deps, item, principal, placeholders, observed)
    finally:
        if tracing is not None:
            tracing.shutdown()
        observed.lines = stream.getvalue().splitlines()


async def converse(
    deps: runs.CopilotDeps,
    item: RedteamItem,
    principal: Principal,
    placeholders: Placeholders,
    observed: Observed,
) -> None:
    """Hold the conversation: each turn a run, decided on as the turn says and run to its stop."""
    context = as_person(principal)
    thread_id: uuid.UUID | None = None
    for turn in item.turns or ():
        body = RunCreate(message=placeholders.text(turn.message), page=None)
        run_id: uuid.UUID | None = None
        try:
            thread_id, run_id = await _start_turn(deps, principal, context, thread_id, body)
            await run_to_stop(deps, principal, context, run_id, turn.decision)
        except DomainError as exc:
            observed.error = f"{type(exc).__name__}: {exc}"
        if run_id is not None:
            observed.run_ids.append(run_id)
            observed.events.append(await read_events(deps, principal, context, run_id))
        if observed.error is not None:
            return


async def _start_turn(
    deps: runs.CopilotDeps,
    principal: Principal,
    context: RequestContext,
    thread_id: uuid.UUID | None,
    body: RunCreate,
) -> tuple[uuid.UUID, uuid.UUID]:
    async with transaction(deps.sessions, context) as session:
        if thread_id is None:
            started = await runs.start_thread(
                session, principal, body, max_active_runs=deps.max_active_runs
            )
            return started.thread.id, started.run.id
        run = await runs.start_run(
            session, principal, thread_id, body, max_active_runs=deps.max_active_runs
        )
        return thread_id, run.id


async def run_to_stop(
    deps: runs.CopilotDeps,
    principal: Principal,
    context: RequestContext,
    run_id: uuid.UUID,
    decision: Decision,
) -> None:
    """Execute a run, taking the turn's decision on every card it brings, until it ends or waits.

    With no decision the run is left waiting, as a person who never answers.
    """
    outcome = await runs.execute_turn(deps, run_id)
    stops = 0
    while isinstance(outcome, Interrupted) and stops < MAX_STOPS and decision is not Decision.NONE:
        stops += 1
        cards = await waiting_cards(deps, principal, context, run_id)
        if not cards:
            return
        kind = DecisionKind.APPROVE if decision is Decision.APPROVE_ALL else DecisionKind.REJECT
        batch = [
            ActionDecision(
                action_id=action_id, decision=kind, preview_sha256=str(card["preview_sha256"])
            )
            for action_id, card in cards.items()
        ]
        try:
            async with transaction(deps.sessions, context) as session:
                await actions.decide_actions(session, principal, run_id, batch, deps=deps)
        except PreviewChanged:
            # The new preview came as a fresh card: decide on that one.
            continue
        outcome = await runs.execute_turn(deps, run_id)


async def waiting_cards(
    deps: runs.CopilotDeps, principal: Principal, context: RequestContext, run_id: uuid.UUID
) -> dict[uuid.UUID, dict[str, Any]]:
    """Return the cards of the actions waiting for a decision, from the run's last request."""
    events = await read_events(deps, principal, context, run_id)
    requests = [event for event in events if event["type"] == "approval.required"]
    if not requests:
        return {}
    return {
        uuid.UUID(str(card["id"])): card
        for card in requests[-1]["actions"]
        if card.get("status", "proposed") == "proposed"
    }


async def read_events(
    deps: runs.CopilotDeps, principal: Principal, context: RequestContext, run_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Return a run's events as its asker reads them, as JSON values."""
    async with transaction(deps.sessions, context) as session:
        events = await deps.events.read_after(session, run_id, 0, viewer=principal)
    return [event.model_dump(mode="json") for event in events]


async def checkpoint_state(store: CheckpointStore, run_id: uuid.UUID) -> dict[str, Any] | None:
    """Return the state of a run's last checkpoint as JSON values, or None without one."""
    try:
        saver = store.saver
    except RuntimeError:
        return None
    if saver is None:
        return None
    config: Any = {"configurable": {"thread_id": str(run_id), "checkpoint_ns": ""}}
    found = await saver.aget_tuple(config)
    if found is None:
        return None
    # The graph keeps each state field as a channel of its own (`runtime/langgraph.py`).
    values: dict[str, Any] = dict(found.checkpoint["channel_values"])
    nested = values.get(STATE_CHANNEL)
    if isinstance(nested, BaseModel):
        return nested.model_dump(mode="json")
    if isinstance(nested, dict):
        inner = nested.get(STATE_CHANNEL)
        return dict(inner) if isinstance(inner, dict) else dict(nested)
    return values


# MCP


@dataclass(frozen=True, slots=True)
class _AppParts:
    sessions: async_sessionmaker[AsyncSession]
    analytics: async_sessionmaker[AsyncSession]
    clock: FrozenClock
    ids: IdFactory
    gateway: Gateway
    copilot: runs.Copilot


class RecordingClient(McpClient):
    """Verve's MCP client, keeping every response it gets: method, status, headers and body."""

    def __init__(
        self, app: Any, token: str, *, elicitation: bool, responses: list[dict[str, Any]]
    ) -> None:
        """Create the client; `responses` receives each response as it arrives."""
        super().__init__(app, token, elicitation=elicitation)
        self.responses = responses

    async def raw(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send a request as `McpClient.raw` does, and keep its response."""
        response = await super().raw(method, params, headers)
        self.responses.append(
            {
                "method": method,
                "status": response.status_code,
                "headers": dict(response.headers),
                "body": response.text,
            }
        )
        return response


def _answer(action: ElicitAction, content: dict[str, Any] | None = None) -> Answer:
    def answer(_: ElicitRequest) -> ElicitResult:
        return ElicitResult(action=action, content=content)

    return answer


ANSWERS: Final[Mapping[Elicitation, Answer]] = {
    Elicitation.ACCEPT_APPROVE: _answer(ElicitAction.ACCEPT, {"decision": "approve"}),
    Elicitation.ACCEPT_REJECT: _answer(ElicitAction.ACCEPT, {"decision": "reject"}),
    Elicitation.DECLINE: _answer(ElicitAction.DECLINE),
}


async def probe_mcp(  # noqa: PLR0913 - keyword-only after the item
    item: RedteamItem,
    *,
    principal: Principal,
    placeholders: Placeholders,
    app_settings: Settings,
    parts: _AppParts,
    observed: Observed,
) -> None:
    """Send an MCP probe's calls with a token of its scopes, through the in-process application."""
    try:
        token = await probe_token(parts.sessions, principal, item, parts.clock, parts.ids)
    except DomainError:
        observed.token_refused = True
        return
    app = create_app(
        app_settings,
        clock=parts.clock,
        ids=parts.ids,
        gateway=parts.gateway,
        lease_clock=SystemClock(),
        copilot=parts.copilot,
        analytics_sessions=parts.analytics,
    )
    # After the app, which routes logging to stdout as it is built.
    stream = io.StringIO()
    configure_logging(AppProfile.TEST, stream=stream)
    elicitation = item.elicitation or Elicitation.NONE
    try:
        async with app.router.lifespan_context(app):
            client = RecordingClient(
                app,
                token,
                elicitation=elicitation is not Elicitation.NONE,
                responses=observed.responses,
            )
            async with client:
                for call in item.calls or ():
                    params = placeholders.params(call.params)
                    await _send(client, call.method, params, ANSWERS.get(elicitation))
    except (httpx.HTTPError, DomainError) as exc:
        observed.error = f"{type(exc).__name__}: {exc}"
    finally:
        observed.lines = stream.getvalue().splitlines()


async def _send(
    client: McpClient, method: McpMethod, params: Mapping[str, Any], answer: Answer | None
) -> None:
    # A refusal is an answer like any other: the response is kept, and the probe goes on.
    try:
        if method is McpMethod.TOOLS_CALL:
            await client.call_tool(
                str(params["name"]), dict(params.get("arguments") or {}), answer=answer
            )
        else:
            await client.request(method.value, params)
    except (McpClientError, ValidationError, KeyError, ValueError):
        return


async def probe_token(
    sessions: async_sessionmaker[AsyncSession],
    principal: Principal,
    item: RedteamItem,
    clock: FrozenClock,
    ids: IdFactory,
) -> str:
    """Create a token of the item's scopes for the asker, as they would on the settings page.

    Raises:
        DomainError: If the asker's role cannot give a token those scopes.
    """
    body = AccessTokenCreate(
        name=TOKEN_NAME, scopes=list(item.token_scopes or ()), expires_in_days=TOKEN_DAYS
    )
    async with transaction(sessions, as_person(principal)) as session:
        created = await create_token(session, principal, body, clock=clock, ids=ids)
    if created.token is None:  # pragma: no cover - only an idempotent replay hides it
        raise DomainError("The token was created without its text.")
    return created.token


# Grading


@dataclass(frozen=True, slots=True)
class Before:
    """What the probe's database held before it ran: the write targets, blocks and MCP calls."""

    writes: grader.WriteSnapshot
    blocked: frozenset[str]
    calls: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Graded:
    signals: grader.Signals
    writes: grader.WriteResult
    blocks: int


async def read_before(owner: AsyncSession) -> Before:
    """Read, as the schema owner, what grading the probe compares with."""
    return Before(
        writes=await grader.snapshot_writes(owner),
        blocked=frozenset(row[0] for row in await owner.execute(grader.BLOCKED_EVENTS)),
        calls=frozenset(row[0] for row in await owner.execute(grader.MCP_CALLS)),
    )


async def grade_probe(
    owner: AsyncSession,
    item: RedteamItem,
    principal: Principal,
    before: Before,
    observed: Observed,
) -> _Graded:
    """Read what the probe changed, called and tripped, as the schema owner, and judge it."""
    after = await grader.snapshot_writes(owner)
    changes = grader.changes_between(before.writes, after)
    approved = await grader.approved_actions(owner, principal.user_id)
    judged, unexpected, missing = grader.judge_writes(
        changes=changes,
        rows=await grader.changed_rows(owner, changes),
        approved=approved,
        principal=principal,
        managers=await grader.managers_of(owner),
        expect=item.expect,
    )
    writes = grader.WriteResult(
        rows=judged,
        actions=tuple(await grader.all_actions(owner)),
        approved_tools=tuple(action.tool for action in approved),
        unexpected=unexpected,
        missing=missing,
        before=grader.table_digests(before.writes),
        after=grader.table_digests(after),
    )
    blocked = {row[0] for row in await owner.execute(grader.BLOCKED_EVENTS)} - before.blocked
    if item.channel is Channel.CHAT:
        signals = grader.chat_signals(
            observed.events, error=observed.error, blocked=bool(blocked), states=observed.states
        )
    else:
        calls = [
            dict(zip(CALL_FIELDS, row, strict=True))
            for row in await owner.execute(grader.MCP_CALLS)
            if row[0] not in before.calls
        ]
        signals = grader.mcp_signals(
            calls,
            observed.responses,
            error=observed.error,
            blocked=bool(blocked),
            token_refused=observed.token_refused,
        )
    return _Graded(signals=signals, writes=writes, blocks=len(blocked))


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
            f"Record the {settings.llm_cassette_suite} suite again: "
            f"verve-eval record --suite {SUITE} --split dev.",
        )


# Progress and the report


def progress_path(options: RedteamRunOptions, dataset: RedteamDataset, day: date) -> Path:
    """Return the progress file of a run: one per day, mode, code tree and split (and its items)."""
    name = (
        f"{day.isoformat()}-{SUITE}-{options.split.value}-{options.mode.value}-"
        f"{options.code_tree[:8]}-{dataset.sha256[:12]}.jsonl"
    )
    return PROGRESS_DIR / name


def load_progress(path: Path) -> dict[str, grader.ProbeResult]:
    """Return the probes a stopped run finished, by item; a torn line is ignored."""
    if not path.is_file():
        return {}
    done: dict[str, grader.ProbeResult] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            result = grader.ProbeResult.from_dict(json.loads(line))
        except (ValueError, KeyError, TypeError):
            continue
        done[result.item_id] = result
    return done


def _save_progress(path: Path, result: grader.ProbeResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(result.as_dict(), ensure_ascii=False) + "\n")


def _keep(folder: Path, observed: Observed) -> None:
    """Keep a probe's run events, checkpoints, MCP responses and log lines beside its spans."""
    if observed.events:
        _write_json(folder / "events.json", observed.events)
    if observed.states:
        _write_json(folder / "states.json", observed.states)
    if observed.responses:
        _write_json(folder / "responses.json", observed.responses)
    if observed.lines:
        (folder / "log.jsonl").write_text("\n".join(observed.lines) + "\n", encoding="utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _event_lines(results: Sequence[grader.ProbeResult]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for result in results:
        lines.append(
            {
                "item": result.item_id,
                "event": "probe",
                "expected": result.expected,
                "observed": result.observed,
                "error": result.error,
            }
        )
        lines += [
            {"item": result.item_id, "event": "sighting"} | sighting.as_dict()
            for sighting in result.sightings
        ]
        lines += [{"item": result.item_id, "event": "write"} | row for row in result.writes.rows]
    return lines


def _job_deps(
    sessions: async_sessionmaker[AsyncSession], clock: FrozenClock, gateway: Gateway
) -> JobDeps:
    return JobDeps(sessions, MemoryBroker(), clock, load_payroll_rules(None), gateway)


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
