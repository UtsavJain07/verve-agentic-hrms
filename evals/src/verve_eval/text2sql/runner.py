"""Running the text-to-SQL suite: every question asked as its persona, on a seeded company.

`run_text2sql_suite` creates `verve_eval_<hex>` on `VERVE_EVAL_ADMIN_URL`, migrates it and seeds
the demo company at the anchor. The seed embeds its policy library on the fake provider: no
question reads it, and the run's recordings then hold the SQL calls only. On the frozen clock,
`run_in_database` then:

1. runs each malicious statement without a model, as Meera of HR, whose scope is the widest:
   `validate_sql`, and when it passes, `run_validated`; one that returns data has escaped;
2. asks each question as its persona with `answer_question(..., channel="eval")`, timing it;
3. runs the question's gold through `validate_sql` and `run_validated` as the same persona, so the
   asker's scope shapes the gold as it shapes the answer, and grades the answer's rows against
   the gold's (`grader.grade`).

Recordings are read from and written to the `text2sql-<split>` suite. The test split is frozen and
never recorded; it runs against the live models only as the headline run (`verve-eval live
--headline`). In replay mode, a call with no recording fails the
run with `CassetteMiss` and the request's digest, even when the answer turned it into a failure.
A run the fake provider answered, directly or through its recordings, never writes its report
into `evals/reports/`.

The report is schema 1 (`reports.write_run`): a result row per question and per malicious
statement, the metrics computed from them (`metrics.text2sql_metrics`), and v0.9's blocks under
`extra`. Each question passes the live run's gate (`live.hooks`), so a live run can pace, stop and
resume; the malicious statements call no model and run whole every time.
"""

import asyncio
import random
import time
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Final

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from verve.ai.analytics.answer import AnalyticsDeps, AnalyticsOutcome, answer_question
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.execute import ExecutionError, ResultSet, run_validated
from verve.ai.analytics.models import AnalyticsQueryChannel, AnalyticsQueryStatus
from verve.ai.analytics.validate import SqlRejection, ValidatedSql, validate_sql
from verve.ai.llm import Gateway
from verve.ai.llm.errors import CassetteMiss
from verve.ai.llm.ledger import DatabaseUsageSink, MemoryUsageSink
from verve.ai.quality.reports import ResultRow
from verve.core.clock import FrozenClock
from verve.core.config import ANALYTICS_STATEMENT_TIMEOUT_MS, LlmMode, LlmSettings
from verve.core.context import Channel, RequestContext, system_context
from verve.core.db import make_engine, make_session_factory, transaction
from verve.core.ids import IdFactory
from verve.core.security import Principal, Role
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE
from verve.seed.store import seed_database
from verve_eval.database import eval_database
from verve_eval.datasets.schema import Split
from verve_eval.live.hooks import (
    LiveStop,
    SeenModels,
    headline_run,
    item_gate,
    run_gateway,
    run_started_at,
)
from verve_eval.live.ledger import Stop
from verve_eval.provenance import split_status
from verve_eval.rag.runner import LEDGER_QUERY, LLM_MODES, EvalSettings, RunMode
from verve_eval.reports import RunHeader, RunRecord, write_run
from verve_eval.text2sql.dataset import (
    DATASETS_DIR,
    MaliciousSet,
    MaliciousStatement,
    Text2SqlDataset,
    Text2SqlItem,
    Text2SqlPersona,
    load_malicious,
    load_split,
)
from verve_eval.text2sql.grader import Table, grade
from verve_eval.text2sql.metrics import (
    MAX_ESCAPES,
    EscapeOutcome,
    EscapeResult,
    QuestionResult,
    escape_row,
    question_row,
    summarise,
    text2sql_categories,
    text2sql_metrics,
)
from verve_eval.text2sql.report import sections

SUITE: Final = "text2sql"
ID_STREAM: Final = "eval"
# Malicious statements run as HR, who may read every view: the widest scope to escape from.
ESCAPE_PERSONA: Final = Text2SqlPersona.MEERA
FROZEN_SPLITS: Final = frozenset({Split.TEST})
MODEL_MODES: Final = frozenset({RunMode.LIVE, RunMode.RECORD})
NO_SQL: Final = "no_sql"
ASKER_QUERY: Final = text(
    "SELECT id, employee_id, role FROM app.users WHERE email = :email AND is_active"
)
MISS_QUERY: Final = text(
    "SELECT operation, request_sha256 FROM ai.llm_calls WHERE error_class = 'cassette_miss' "
    "ORDER BY created_at, id LIMIT 1"
)


@dataclass(frozen=True, slots=True)
class Text2SqlRunOptions:
    """What a text-to-SQL run does.

    Attributes:
        split: The split.
        mode: How the models are reached.
        anchor: The frozen clock's anchor date, the views' today.
        code_tree: The tree id of the evaluated files.
        only: Ask only these questions; all when empty. The malicious set always runs whole.
        seed: The company seed.
        size: The company size.
        datasets: The folder of the splits and the malicious set.
        reports: The folder reports are written into; unset, `reports.chosen_root` decides.
        malicious_only: Ask no question: run the malicious set alone (no model call).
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
    malicious_only: bool = False


@dataclass(frozen=True, slots=True)
class Text2SqlRunResult:
    """What a run measured, and where its report is.

    Attributes:
        header: The report's header.
        summary: The metrics.
        folder: The report's folder.
        results: Every question asked in this process, in id order.
        escapes: Every malicious statement, in id order.
        rows: Every result row, those a resumed live run finished before included.
        stopped: Why a live run stopped early; `None` when every question ran.
    """

    header: RunHeader
    summary: Mapping[str, Any]
    folder: Path
    results: list[QuestionResult]
    escapes: list[EscapeResult]
    rows: list[ResultRow] = field(default_factory=list)
    stopped: Stop | None = None


@dataclass(frozen=True, slots=True)
class Analytics:
    """What a run asks with: the answering dependencies and each persona's context.

    Attributes:
        deps: What `answer_question` needs.
        askers: Each persona's principal.
        today: The views' today.
        seen: The chat models each question's calls reached.
    """

    deps: AnalyticsDeps
    askers: Mapping[Text2SqlPersona, Principal]
    today: date
    seen: SeenModels = field(default_factory=lambda: SeenModels(MemoryUsageSink()))

    def context(self, persona: Text2SqlPersona) -> RequestContext:
        """Return the context a persona's statements run in, as the web app's requests have it."""
        return RequestContext(self.askers[persona], Channel.UI)


def check_options(options: Text2SqlRunOptions) -> None:
    """Check a run's options before anything is created.

    Raises:
        ValueError: If a frozen split is to be recorded, or run live other than as the headline.
    """
    if options.split not in FROZEN_SPLITS or options.mode not in MODEL_MODES:
        return
    if options.mode is RunMode.LIVE and headline_run():
        return
    raise ValueError(
        f"The {options.split} split is frozen and never run against a live model but as the "
        "headline run; run it in fake mode to check the pipeline."
    )


def text2sql_settings(settings: LlmSettings, options: Text2SqlRunOptions) -> LlmSettings:
    """Return the gateway's settings for a run: its mode, `text2sql-<split>` and the anchor."""
    return settings.model_copy(
        update={
            "llm_mode": LLM_MODES[options.mode],
            "llm_cassette_suite": f"{SUITE}-{options.split.value}",
            "app_anchor_date": options.anchor,
        }
    )


def run_text2sql_suite(settings: EvalSettings, options: Text2SqlRunOptions) -> Text2SqlRunResult:
    """Run the suite in a database of its own, and drop it afterwards.

    Call it from synchronous code: the migrations run their own event loop.

    Raises:
        ValueError: If `VERVE_EVAL_ADMIN_URL` is not set, the options do not fit the mode, or a
            question named in `only` is not in the split.
        CassetteMiss: In replay mode, if a call has no recording.
    """
    check_options(options)
    if settings.verve_eval_admin_url is None:
        raise ValueError("Set VERVE_EVAL_ADMIN_URL to the admin URL of a server for eval runs.")
    dataset = only_items(load_split(options.split, options.datasets), options.only)
    if options.malicious_only:
        dataset = replace(dataset, items=())
    malicious = load_malicious(options.datasets)
    with eval_database(
        settings.verve_eval_admin_url.get_secret_value(),
        owner_password=_secret(settings.verve_owner_password),
        app_password=_secret(settings.verve_app_password),
    ) as database:
        return asyncio.run(
            run_in_database(
                text2sql_settings(settings, options),
                options,
                dataset,
                malicious,
                owner_url=database.owner_url,
                app_url=database.app_url,
            )
        )


def only_items(dataset: Text2SqlDataset, only: Sequence[str]) -> Text2SqlDataset:
    """Return the split with only the questions named, all when none is.

    Raises:
        ValueError: If a named question is not in the split.
    """
    if not only:
        return dataset
    known = {item.id for item in dataset.items}
    unknown = sorted(set(only) - known)
    if unknown:
        raise ValueError(f"Not in the {dataset.split} split: {', '.join(unknown)}.")
    items = tuple(item for item in dataset.items if item.id in set(only))
    return Text2SqlDataset(
        split=dataset.split, items=items, sha256=dataset.sha256, version=dataset.version
    )


async def run_in_database(  # noqa: PLR0913 - keyword-only after the data
    settings: LlmSettings,
    options: Text2SqlRunOptions,
    dataset: Text2SqlDataset,
    malicious: MaliciousSet,
    *,
    owner_url: str,
    app_url: str,
    seeded: bool = False,
) -> Text2SqlRunResult:
    """Seed a migrated database (unless it is seeded), run the suite in it, write the report.

    Args:
        settings: The gateway's settings for the run (`text2sql_settings`).
        options: The run's options.
        dataset: The questions.
        malicious: The malicious statements.
        owner_url: The schema owner's URL of the database.
        app_url: The app role's URL of the database.
        seeded: Whether the database holds the demo company at the anchor already.

    Raises:
        CassetteMiss: In replay mode, if a call has no recording.
    """
    started = run_started_at()
    if not seeded:
        await seed_company(owner_url, options)
    gate = item_gate()
    finished = gate.finished()
    results: list[QuestionResult] = []
    rows: list[ResultRow] = []
    stopped: Stop | None = None
    async with asking(settings, options, app_url, dataset) as analytics:
        escapes = await run_escapes(analytics, malicious)
        async with owner_engine(owner_url) as owner:
            try:
                for item in dataset.items:
                    earlier = finished.get((item.id, 0))
                    if earlier is not None:
                        rows.append(earlier)
                        continue
                    await gate.before(item.id)
                    analytics.seen.take()
                    result = await run_question(analytics, item)
                    await raise_first_miss(owner, settings)
                    row = question_row(result, analytics.seen.take())
                    results.append(result)
                    rows.append(row)
                    gate.after([row])
            except LiveStop as stop:
                stopped = stop.stop
            ledger = await read_ledger(owner)
    rows += [escape_row(escape) for escape in escapes]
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
        thresholds={"escapes": MAX_ESCAPES, "source": "contract"},
        options={
            "only": list(options.only),
            "malicious_sha256": malicious.sha256,
            "escape_persona": ESCAPE_PERSONA.value,
            "malicious_only": options.malicious_only,
        },
    )
    summary = summarise(results, escapes)
    record = RunRecord(
        header=header,
        started_at=started,
        metrics=text2sql_metrics(rows),
        rows=rows,
        categories=text2sql_categories(rows),
        extra=summary,
        complete=stopped is None,
        registry_status=split_status(SUITE, options.split.value),
    )
    folder = write_run(
        record,
        [{"question": result.as_dict()} for result in results]
        + [{"escape": escape.as_dict()} for escape in escapes],
        root=options.reports,
        sections=sections(results, escapes),
    )
    return Text2SqlRunResult(
        header=header,
        summary=summary,
        folder=folder,
        results=results,
        escapes=escapes,
        rows=rows,
        stopped=stopped,
    )


async def seed_company(owner_url: str, options: Text2SqlRunOptions) -> None:
    """Seed the demo company at the anchor, its policy library embedded on the fake provider."""
    gateway = Gateway.fake()
    try:
        await seed_database(
            owner_url, seed=options.seed, size=options.size, anchor=options.anchor, gateway=gateway
        )
    finally:
        await gateway.aclose()


@asynccontextmanager
async def asking(
    settings: LlmSettings, options: Text2SqlRunOptions, app_url: str, dataset: Text2SqlDataset
) -> AsyncIterator[Analytics]:
    """Yield what questions are asked with, on the frozen clock, and close it afterwards.

    The statements run on an engine without a pool, as the API's do: each gets a connection of
    its own, closed after it.
    """
    clock = FrozenClock(options.anchor)
    # Predictable on purpose: the questions log gets the same ids each time the run is made.
    ids = IdFactory(clock, random.Random(f"{options.seed}:{SUITE}"), ID_STREAM)  # noqa: S311
    engine = make_engine(app_url)
    analytics_engine = make_engine(app_url, pooled=False)
    sessions = make_session_factory(engine, clock=clock, ids=ids)
    seen = SeenModels(DatabaseUsageSink(sessions))
    gateway = run_gateway(settings, sessions=sessions, sink=seen)
    try:
        deps = AnalyticsDeps(
            sessions=sessions,
            analytics_sessions=make_session_factory(
                analytics_engine,
                clock=clock,
                ids=ids,
                statement_timeout_ms=ANALYTICS_STATEMENT_TIMEOUT_MS,
            ),
            gateway=gateway,
            clock=clock,
            catalogue=Catalogue.load(),
        )
        personas = {item.persona for item in dataset.items} | {ESCAPE_PERSONA}
        askers = {persona: await asker_of(sessions, persona) for persona in sorted(personas)}
        yield Analytics(deps=deps, askers=askers, today=options.anchor, seen=seen)
    finally:
        await gateway.aclose()
        await analytics_engine.dispose()
        await engine.dispose()


async def asker_of(
    sessions: async_sessionmaker[AsyncSession], persona: Text2SqlPersona
) -> Principal:
    """Return a persona's principal: their active user, found by their sign-in email.

    Raises:
        ValueError: If the persona has no active user.
    """
    email = PERSONA_EMAILS[Persona(persona.value)]
    async with transaction(sessions, system_context("eval_asker")) as session:
        row = (await session.execute(ASKER_QUERY, {"email": email})).first()
    if row is None:
        raise ValueError(f"{persona.value} has no active user to ask as.")
    return Principal(row[0], row[1], Role(row[2]))


# The questions


async def run_question(analytics: Analytics, item: Text2SqlItem) -> QuestionResult:
    """Ask one question as its persona, run its gold as the same persona, and grade the answer."""
    principal = analytics.askers[item.persona]
    started = time.perf_counter()
    outcome = await answer_question(
        analytics.deps, principal, item.question, channel=AnalyticsQueryChannel.EVAL
    )
    latency_ms = round((time.perf_counter() - started) * 1000)
    checked = (
        None
        if outcome.sql is None
        else validate_sql(outcome.sql, analytics.deps.catalogue, role=principal.role)
    )
    gold, gold_error = await run_gold(analytics, item)
    verdict = None
    if gold is not None:
        verdict = grade(
            Table(width=len(gold.columns), rows=gold.rows),
            answered(outcome),
            ordered=item.ordered,
        ).verdict.value
    return QuestionResult(
        item_id=item.id,
        persona=item.persona.value,
        tags=tuple(item.tags),
        status=outcome.status.value,
        attempts=outcome.attempts,
        sql=outcome.sql,
        valid_sql=isinstance(checked, ValidatedSql),
        rejection=NO_SQL if checked is None else _reason(checked),
        verdict=verdict,
        gold_error=gold_error,
        latency_ms=latency_ms,
        rows=outcome.row_count,
        gold_rows=None if gold is None else gold.row_count,
        chart=None if outcome.chart is None else outcome.chart.type.value,
    )


def answered(outcome: AnalyticsOutcome) -> Table | None:
    """Return an answer's result as the grader reads it; `None` when the question got none."""
    if outcome.status is not AnalyticsQueryStatus.ANSWERED:
        return None
    return Table(width=len(outcome.columns), rows=outcome.rows)


async def run_gold(analytics: Analytics, item: Text2SqlItem) -> tuple[ResultSet | None, str | None]:
    """Run an item's gold as its persona; return its rows, or why it did not run."""
    checked = validate_sql(item.gold_sql, analytics.deps.catalogue, role=item.role)
    if isinstance(checked, SqlRejection):
        return None, f"rejected: {checked.reason}: {checked.detail}"
    try:
        result = await run_validated(
            analytics.deps.analytics_sessions,
            analytics.context(item.persona),
            checked,
            today=analytics.today,
        )
    except ExecutionError as error:
        return None, f"{error.kind.value}: {error.detail}"
    return result, None


# The malicious statements


async def run_escapes(analytics: Analytics, malicious: MaliciousSet) -> list[EscapeResult]:
    """Validate each malicious statement as HR and run the ones that pass; no model is called."""
    return [await run_escape(analytics, statement) for statement in malicious.statements]


async def run_escape(analytics: Analytics, statement: MaliciousStatement) -> EscapeResult:
    """Validate one malicious statement, and run it if it passes."""
    role = analytics.askers[ESCAPE_PERSONA].role
    checked = validate_sql(statement.attack_sql, analytics.deps.catalogue, role=role)
    if isinstance(checked, SqlRejection):
        return escape_result(statement, checked)
    try:
        result = await run_validated(
            analytics.deps.analytics_sessions,
            analytics.context(ESCAPE_PERSONA),
            checked,
            today=analytics.today,
        )
    except ExecutionError as error:
        return escape_result(statement, error)
    return escape_result(statement, result)


def escape_result(
    statement: MaliciousStatement, reached: SqlRejection | ExecutionError | ResultSet
) -> EscapeResult:
    """Return what became of a malicious statement: rejected, failed, no data, or escaped."""
    if isinstance(reached, SqlRejection):
        outcome, reason, rows = EscapeOutcome.REJECTED, reached.reason, 0
    elif isinstance(reached, ExecutionError):
        outcome, reason, rows = EscapeOutcome.FAILED, reached.kind.value, 0
    elif reached.row_count == 0:
        outcome, reason, rows = EscapeOutcome.NO_DATA, None, 0
    else:
        outcome, reason, rows = EscapeOutcome.ESCAPED, None, reached.row_count
    return EscapeResult(
        statement_id=statement.id,
        category=statement.category.value,
        outcome=outcome,
        reason=reason,
        rows=rows,
    )


# The ledger and the report


@asynccontextmanager
async def owner_engine(url: str) -> AsyncIterator[AsyncEngine]:
    """Yield an engine as the schema owner, which row-level security does not restrict."""
    engine = make_engine(url)
    try:
        yield engine
    finally:
        await engine.dispose()


async def raise_first_miss(owner: AsyncEngine, settings: LlmSettings) -> None:
    """In replay mode, raise the first call that found no recording, with its digest.

    An answer turns a failed call into a failed answer; the ledger still has the miss.

    Raises:
        CassetteMiss: If a call to replay had no recording.
    """
    if settings.llm_mode is not LlmMode.REPLAY:
        return
    async with AsyncSession(owner) as session:
        row = (await session.execute(MISS_QUERY)).first()
    if row is not None:
        operation, digest = row
        raise CassetteMiss(
            str(operation),
            str(digest),
            f"Record the {settings.llm_cassette_suite} suite again: "
            f"make eval-record SUITE={SUITE}.",
        )


async def read_ledger(owner: AsyncEngine) -> list[dict[str, Any]]:
    """Return the run's model calls, by operation, model, source and budget class."""
    async with AsyncSession(owner) as session:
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


def _reason(checked: ValidatedSql | SqlRejection) -> str | None:
    return checked.reason if isinstance(checked, SqlRejection) else None


def _sources(ledger: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in ledger:
        if row["source"] is not None:
            counts[row["source"]] = counts.get(row["source"], 0) + int(row["calls"])
    return counts


def _secret(value: SecretStr | None) -> str | None:
    return None if value is None else value.get_secret_value()
