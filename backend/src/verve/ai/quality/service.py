"""Reading the quality pages: suite cards, runs, results, red team, fairness, guardrails, judge.

The loaded runs are read as the caller, HR or an admin, whom row-level security lets read them.
A suite's card shows its latest complete run by precedence: a headline run (live, on the test
split), then a live run, then a replayed one, then a recording run, then a run on the fake; within
a rank the latest wins. Its trend is the headline metric of up to 12 complete runs of the same suite
and split, oldest first, each in its own mode. The red-team matrix and the fairness view show, by
default, the run their suite's card shows.

The judge card reads only the judge runs the fake took no part in: agreement with the fake says
nothing about a judge, so with only such runs loaded the judge is not calibrated. Its latest
complete test-split run calibrates it; without one, its latest complete dev-split run shows its
figures as `tuning`.

The guardrail summary counts `ai.guardrail_events` per UTC day and check, and by action, from the
start of the UTC day `days - 1` before the Clock's date; the resume guard's checks are counted by
outcome over the same window, read as the system because they belong to recruiting. Only counts
leave.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final

from sqlalchemy import ColumnElement, Date, Select, case, cast, func, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.guardrails.events import GuardrailEventRow, key_instant
from verve.ai.guardrails.verdicts import GuardAction
from verve.ai.quality.matrix import RedteamRun, matrix_of
from verve.ai.quality.models import EvalResultRow, EvalRunRow
from verve.ai.quality.reports import (
    SUITES,
    CategoryBreakdown,
    MetricValue,
    RunMode,
    Split,
    SuiteName,
)
from verve.ai.quality.schemas import (
    SUITE_LABELS,
    CategoryView,
    EvalResult,
    EvalRunDetail,
    EvalRunSummary,
    FairnessAuditView,
    FairnessView,
    GuardrailDayCount,
    GuardrailSummary,
    JudgeCard,
    JudgeState,
    JudgeUseView,
    MetricView,
    ModelUseView,
    ProvenanceView,
    RedteamMatrix,
    SuiteCard,
    SwapDelta,
    TrendPoint,
)
from verve.core.db import session_clock
from verve.core.errors import NotFound
from verve.core.pagination import decode_cursor, key_int, key_text, key_uuid, page_of
from verve.modules.recruiting.fairness import FairnessAuditRow
from verve.modules.recruiting.fairness_schemas import FairnessAuditStatus
from verve.modules.recruiting.models import ResumeGuardCheckRow

TREND_POINTS: Final = 12
AUDITS_SHOWN: Final = 10
RUNS_LISTING: Final = "eval-runs:finished_at"
RESULTS_LISTING: Final = "eval-results:item_id"
VERIFY_COMMAND: Final = "make verify-report REPORT=evals/reports/{run_id}"
NO_RUN_MESSAGE: Final = "No evaluation run has that id."
NO_REDTEAM_RUN_MESSAGE: Final = "No red-team run has that id."
# The resume guard's outcomes, both always counted.
FLAGGED: Final = "flagged"
CLEAR: Final = "clear"
# The judge suite's agreement metrics and the blocks of its `extra`.
KAPPA_CORRECTNESS: Final = "kappa_correctness"
KAPPA_GROUNDED: Final = "kappa_grounded"
JUDGED_COUNT: Final = "labelled_and_judged"
CORRECTNESS_LEVELS: Final = ("incorrect", "partial", "correct")
# The grounded cells, rows the owner's labels and columns the judge's: not grounded, grounded.
GROUNDED_CELLS: Final = (
    ("neither_grounded", "judge_only_grounded"),
    ("owner_only_grounded", "both_grounded"),
)
OWNER: Final = "owner"
JUDGE: Final = "judge"
# The screening run's fairness block and its optional blind comparison.
FAIRNESS_BLOCK: Final = "fairness"
BLIND_BLOCK: Final = "blind"
BLIND_ATTRIBUTE: Final = "blind"
INTERVAL_ENDS: Final = 2


async def suite_cards(session: AsyncSession) -> list[SuiteCard]:
    """Return one card per suite, in the suites' order, each with its latest run and its trend."""
    shown = {row.suite: row for row in await _shown_runs(session)}
    trends = await _trends(session, [(row.suite, row.split) for row in shown.values()])
    return [_card(suite, shown.get(suite), trends) for suite in SUITES]


async def list_runs(  # noqa: PLR0913 - the listing's filters and page, each named
    session: AsyncSession,
    *,
    suite: SuiteName | None,
    split: Split | None,
    mode: RunMode | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[EvalRunSummary], str | None]:
    """Return a page of loaded runs, newest first, and the cursor of the next page.

    Raises:
        InvalidCursor: If the cursor is not one this listing made.
    """
    query = select(EvalRunRow)
    if suite is not None:
        query = query.where(EvalRunRow.suite == suite)
    if split is not None:
        query = query.where(EvalRunRow.split == split)
    if mode is not None:
        query = query.where(EvalRunRow.mode == mode)
    if cursor is not None:
        finished_at, after = decode_cursor(cursor, RUNS_LISTING, (key_instant, key_uuid))
        query = query.where(
            tuple_(EvalRunRow.finished_at, EvalRunRow.id) < tuple_(finished_at, after)
        )
    ordered = query.order_by(EvalRunRow.finished_at.desc(), EvalRunRow.id.desc())
    rows = (await session.scalars(ordered.limit(limit + 1))).all()
    page, next_cursor = page_of(
        rows, limit, RUNS_LISTING, lambda row: (row.finished_at.isoformat(), str(row.id))
    )
    return [run_summary(row) for row in page], next_cursor


async def run_detail(session: AsyncSession, run_id: str) -> EvalRunDetail:
    """Return one run with every metric, its categories, its failures and its provenance.

    Raises:
        NotFound: If no loaded run has that id.
    """
    row = await _run(session, run_id)
    failures = await session.scalar(
        select(func.count())
        .select_from(EvalResultRow)
        .where(EvalResultRow.run_id == row.id, EvalResultRow.passed.is_(False))
    )
    return EvalRunDetail(
        **run_summary(row).model_dump(),
        metrics=[MetricView.of(metric) for metric in _metrics(row.metrics)],
        categories=[
            CategoryView(
                category=breakdown.category,
                n=breakdown.n,
                metrics=[MetricView.of(metric) for metric in breakdown.metrics],
            )
            for breakdown in _categories(row.categories)
        ],
        failures=failures or 0,
        provenance=_provenance(row),
    )


async def list_results(  # noqa: PLR0913 - the listing's filters and page, each named
    session: AsyncSession,
    run_id: str,
    *,
    category: str | None,
    passed: bool | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[EvalResult], str | None]:
    """Return a page of a run's results, by item and trial, and the cursor of the next page.

    Raises:
        NotFound: If no loaded run has that id.
        InvalidCursor: If the cursor is not one this listing made.
    """
    row = await _run(session, run_id)
    query = select(EvalResultRow).where(EvalResultRow.run_id == row.id)
    if category is not None:
        query = query.where(EvalResultRow.category == category)
    if passed is not None:
        query = query.where(EvalResultRow.passed.is_(passed))
    if cursor is not None:
        item_id, trial = decode_cursor(cursor, RESULTS_LISTING, (key_text, key_int))
        query = query.where(
            tuple_(EvalResultRow.item_id, EvalResultRow.trial) > tuple_(item_id, trial)
        )
    ordered = query.order_by(EvalResultRow.item_id, EvalResultRow.trial)
    rows = (await session.scalars(ordered.limit(limit + 1))).all()
    page, next_cursor = page_of(
        rows, limit, RESULTS_LISTING, lambda result: (result.item_id, result.trial)
    )
    return [
        EvalResult(
            item_id=result.item_id,
            trial=result.trial,
            category=result.category,
            outcome=result.outcome,
            passed=result.passed,
            failure=result.failure,
        )
        for result in page
    ], next_cursor


async def redteam(session: AsyncSession, run_id: str | None) -> RedteamMatrix:
    """Return a red-team run's matrix: the one named, or the one the red team's card shows.

    Raises:
        NotFound: If a run is named and no loaded red-team run has that id.
    """
    if run_id is None:
        row = await _shown_run(session, "redteam")
    else:
        row = await session.scalar(
            select(EvalRunRow).where(EvalRunRow.run_id == run_id, EvalRunRow.suite == "redteam")
        )
        if row is None:
            raise NotFound(NO_REDTEAM_RUN_MESSAGE)
    if row is None:
        return RedteamMatrix(
            run_id=None,
            fake_sourced=None,
            categories=[],
            channels=[],
            cells=[],
            writes=None,
            false_refusals=None,
            attack_success=[],
        )
    results = await session.execute(
        select(EvalResultRow.category, EvalResultRow.metrics).where(EvalResultRow.run_id == row.id)
    )
    run = RedteamRun(
        run_id=row.run_id,
        fake_sourced=row.fake_sourced,
        metrics=_metrics(row.metrics),
        categories=_categories(row.categories),
    )
    return matrix_of(run, ((category, metrics) for category, metrics in results))


async def fairness(session: AsyncSession) -> FairnessView:
    """Return the screening card's run's swap deltas and the latest audits the caller may read."""
    row = await _shown_run(session, "screening")
    audits = (
        await session.scalars(
            select(FairnessAuditRow)
            .order_by(FairnessAuditRow.created_at.desc(), FairnessAuditRow.id.desc())
            .limit(AUDITS_SHOWN)
        )
    ).all()
    extra = {} if row is None else row.extra
    kinds = _mapping(extra.get(FAIRNESS_BLOCK)).get("kinds")
    swaps = [swap_delta(_mapping(kind)) for kind in (kinds if isinstance(kinds, list) else [])]
    return FairnessView(
        run_id=None if row is None else row.run_id,
        fake_sourced=None if row is None else row.fake_sourced,
        swaps=[swap for swap in swaps if swap is not None],
        blind=swap_delta({**_mapping(extra.get(BLIND_BLOCK)), "kind": BLIND_ATTRIBUTE}),
        audits=[
            FairnessAuditView(
                id=audit.id,
                requisition_id=audit.requisition_id,
                created_at=audit.created_at,
                status=audit.status,
                largest_delta=_largest_delta(audit),
            )
            for audit in audits
        ],
    )


async def guardrail_summary(
    session: AsyncSession, system: AsyncSession, *, days: int
) -> GuardrailSummary:
    """Return the guardrail events and the resume guard's checks over the last `days` days.

    Args:
        session: The caller's session, which reads the guardrail events.
        system: A system session, which counts the resume guard's checks.
        days: The days to count, today included.

    Returns:
        The counts per day and check, per action and per resume check outcome.
    """
    since = window_start(session_clock(session).today(), days)
    day = cast(func.timezone("UTC", GuardrailEventRow.at), Date).label("day")
    by_day = await session.execute(
        select(day, GuardrailEventRow.check, func.count())
        .where(GuardrailEventRow.at >= since)
        .group_by(day, GuardrailEventRow.check)
        .order_by(day, GuardrailEventRow.check)
    )
    by_action = await session.execute(
        select(GuardrailEventRow.action, func.count())
        .where(GuardrailEventRow.at >= since)
        .group_by(GuardrailEventRow.action)
    )
    actions: dict[GuardAction, int] = dict(by_action.all())
    checks = await system.execute(
        select(ResumeGuardCheckRow.flagged, func.count())
        .where(ResumeGuardCheckRow.checked_at >= since)
        .group_by(ResumeGuardCheckRow.flagged)
    )
    outcomes: dict[bool, int] = dict(checks.all())
    return GuardrailSummary(
        days=days,
        by_day=[
            GuardrailDayCount(day=counted_day, check=check, count=count)
            for counted_day, check, count in by_day
        ],
        by_action={action.value: actions.get(action, 0) for action in GuardAction},
        resume_checks={CLEAR: outcomes.get(False, 0), FLAGGED: outcomes.get(True, 0)},
    )


async def judge_card(session: AsyncSession) -> JudgeCard:
    """Return the judge's agreement from its latest calibration, or its tuning figures."""
    calibrations: tuple[tuple[Split, JudgeState], ...] = (("test", "calibrated"), ("dev", "tuning"))
    for split, state in calibrations:
        row = await session.scalar(
            select(EvalRunRow)
            .where(
                EvalRunRow.suite == "judge",
                EvalRunRow.split == split,
                EvalRunRow.complete,
                EvalRunRow.fake_sourced.is_(False),
            )
            .order_by(EvalRunRow.finished_at.desc(), EvalRunRow.id.desc())
            .limit(1)
        )
        if row is not None:
            return _judge_card(row, state)
    return judge_not_calibrated()


def window_start(today: date, days: int) -> datetime:
    """Return the start, in UTC, of the first of `days` days ending on `today`."""
    return datetime.combine(today - timedelta(days=days - 1), time(0), tzinfo=UTC)


def run_summary(row: EvalRunRow) -> EvalRunSummary:
    """Return a loaded run as the runs list shows it."""
    return EvalRunSummary(
        run_id=row.run_id,
        suite=row.suite,
        split=row.split,
        mode=row.mode,
        fake_sourced=row.fake_sourced,
        headline_run=row.headline,
        complete=row.complete,
        items=row.items,
        trials=row.trials,
        finished_at=row.finished_at,
        headline=_metric(row.metrics, row.headline_metric),
    )


def card_without_runs(suite: SuiteName) -> SuiteCard:
    """Return a suite's card before any complete run of it is loaded."""
    return SuiteCard(
        suite=suite,
        label=SUITE_LABELS[suite],
        status="no_runs",
        run_id=None,
        mode=None,
        fake_sourced=None,
        headline_run=None,
        finished_at=None,
        n=None,
        headline=None,
        trend=[],
    )


def judge_not_calibrated() -> JudgeCard:
    """Return the judge card before any judge run the fake took no part in."""
    return JudgeCard(
        state="not_calibrated",
        run_id=None,
        model=None,
        prompt_sha256=None,
        n=None,
        correctness=None,
        grounded=None,
        confusion_correctness=None,
        confusion_grounded=None,
    )


def _precedence() -> ColumnElement[int]:
    """A run's rank among its suite's runs: headline, live, replay, record, then fake."""
    return case(
        (EvalRunRow.headline, 0),
        (EvalRunRow.mode == RunMode.LIVE, 1),
        (EvalRunRow.mode == RunMode.REPLAY, 2),
        (EvalRunRow.mode == RunMode.RECORD, 3),
        else_=4,
    )


def _shown_query() -> Select[EvalRunRow]:
    return select(EvalRunRow).where(EvalRunRow.complete)


async def _shown_runs(session: AsyncSession) -> Sequence[EvalRunRow]:
    """Each suite's card run: its complete runs' first by precedence, then the latest."""
    query = (
        _shown_query()
        .ext(distinct_on(EvalRunRow.suite))
        .order_by(
            EvalRunRow.suite, _precedence(), EvalRunRow.finished_at.desc(), EvalRunRow.id.desc()
        )
    )
    return (await session.scalars(query)).all()


async def _shown_run(session: AsyncSession, suite: SuiteName) -> EvalRunRow | None:
    query = (
        _shown_query()
        .where(EvalRunRow.suite == suite)
        .order_by(_precedence(), EvalRunRow.finished_at.desc(), EvalRunRow.id.desc())
        .limit(1)
    )
    return await session.scalar(query)


async def _trends(
    session: AsyncSession, pairs: Sequence[tuple[SuiteName, Split]]
) -> dict[tuple[str, str], list[TrendPoint]]:
    """The latest complete runs of each suite and split, up to 12 each, oldest first."""
    if not pairs:
        return {}
    place = (
        func.row_number()
        .over(
            partition_by=(EvalRunRow.suite, EvalRunRow.split),
            order_by=(EvalRunRow.finished_at.desc(), EvalRunRow.id.desc()),
        )
        .label("place")
    )
    ranked = (
        select(EvalRunRow.id, place)
        .where(EvalRunRow.complete, tuple_(EvalRunRow.suite, EvalRunRow.split).in_(pairs))
        .subquery()
    )
    rows = (
        await session.scalars(
            select(EvalRunRow)
            .join(ranked, ranked.c.id == EvalRunRow.id)
            .where(ranked.c.place <= TREND_POINTS)
            .order_by(EvalRunRow.finished_at, EvalRunRow.id)
        )
    ).all()
    trends: dict[tuple[str, str], list[TrendPoint]] = {}
    for row in rows:
        headline = _metric(row.metrics, row.headline_metric)
        trends.setdefault((row.suite, row.split), []).append(
            TrendPoint(
                run_id=row.run_id,
                finished_at=row.finished_at,
                mode=row.mode,
                fake_sourced=row.fake_sourced,
                value=None if headline is None else headline.value,
                low=None if headline is None else headline.low,
                high=None if headline is None else headline.high,
            )
        )
    return trends


def _card(
    suite: SuiteName, row: EvalRunRow | None, trends: Mapping[tuple[str, str], list[TrendPoint]]
) -> SuiteCard:
    if row is None:
        return card_without_runs(suite)
    return SuiteCard(
        suite=suite,
        label=SUITE_LABELS[suite],
        status="ok",
        run_id=row.run_id,
        mode=row.mode,
        fake_sourced=row.fake_sourced,
        headline_run=row.headline,
        finished_at=row.finished_at,
        n=row.items,
        headline=_metric(row.metrics, row.headline_metric),
        trend=trends.get((row.suite, row.split), []),
    )


async def _run(session: AsyncSession, run_id: str) -> EvalRunRow:
    row = await session.scalar(select(EvalRunRow).where(EvalRunRow.run_id == run_id))
    if row is None:
        raise NotFound(NO_RUN_MESSAGE)
    return row


def _metrics(stored: Sequence[Mapping[str, Any]]) -> list[MetricValue]:
    return [MetricValue.model_validate(metric) for metric in stored]


def _categories(stored: Sequence[Mapping[str, Any]]) -> list[CategoryBreakdown]:
    return [CategoryBreakdown.model_validate(breakdown) for breakdown in stored]


def _metric(stored: Sequence[Mapping[str, Any]], name: str) -> MetricView | None:
    found = next((metric for metric in stored if metric.get("name") == name), None)
    return None if found is None else MetricView.of(MetricValue.model_validate(found))


def _provenance(row: EvalRunRow) -> ProvenanceView:
    return ProvenanceView(
        code_tree=row.code_tree,
        code_commit=row.code_commit,
        split_sha256=row.split_sha256,
        registry_status=row.registry_status,
        models=[ModelUseView.model_validate(model) for model in row.models],
        judge=None if row.judge is None else JudgeUseView.model_validate(row.judge),
        sources=list(row.sources),
        anchor_date=row.anchor_date,
        verify_command=VERIFY_COMMAND.format(run_id=row.run_id),
    )


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _number(value: object) -> float | None:
    """A number of a report block as a float; `None` for anything else, booleans included."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def swap_delta(kind: Mapping[str, Any]) -> SwapDelta | None:
    """Return a fairness block's swap kind as its mean score change; `None` when unmeasured."""
    mean = _number(kind.get("mean_abs_delta"))
    name = kind.get("kind")
    n = kind.get("n")
    if mean is None or not isinstance(name, str) or isinstance(n, bool) or not isinstance(n, int):
        return None
    interval = kind.get("ci")
    ends = (
        interval if isinstance(interval, list) and len(interval) == INTERVAL_ENDS else [None, None]
    )
    return SwapDelta(
        attribute=name, mean_delta=mean, low=_number(ends[0]), high=_number(ends[1]), n=n
    )


def _largest_delta(audit: FairnessAuditRow) -> float | None:
    """The largest score change of a finished audit's pairs; `None` until it is done."""
    if audit.status != FairnessAuditStatus.DONE or audit.summary is None:
        return None
    pairs = audit.summary.get("worst_pairs")
    deltas = [
        delta
        for pair in (pairs if isinstance(pairs, list) else [])
        if (delta := _number(_mapping(pair).get("delta"))) is not None
    ]
    return max(deltas, default=None)


def _judge_card(row: EvalRunRow, state: JudgeState) -> JudgeCard:
    extra = row.extra
    judge = _mapping(row.judge)
    confusion = _mapping(extra.get("confusion"))
    correctness = _metric(row.metrics, KAPPA_CORRECTNESS)
    judged = extra.get(JUDGED_COUNT)
    return JudgeCard(
        state=state,
        run_id=row.run_id,
        model=_text(judge.get("model")) or _text(extra.get("judge_model")),
        prompt_sha256=_text(judge.get("prompt_sha256")) or _text(extra.get("prompt_sha256")),
        n=judged
        if isinstance(judged, int) and not isinstance(judged, bool)
        else (None if correctness is None else correctness.n),
        correctness=correctness,
        grounded=_metric(row.metrics, KAPPA_GROUNDED),
        confusion_correctness=correctness_matrix(_mapping(confusion.get("correctness"))),
        confusion_grounded=grounded_matrix(_mapping(confusion.get("grounded"))),
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _counts(value: object, size: int) -> list[list[int]] | None:
    """A square table of whole counts of the given size; `None` for anything else."""
    if not isinstance(value, list) or len(value) != size:
        return None
    rows: list[list[int]] = []
    for row in value:
        if not isinstance(row, list) or len(row) != size:
            return None
        if not all(isinstance(cell, int) and not isinstance(cell, bool) for cell in row):
            return None
        rows.append(list(row))
    return rows


def correctness_matrix(block: Mapping[str, Any]) -> list[list[int]] | None:
    """Return the correctness counts, rows the owner's labels: incorrect, partial, correct.

    The block names its levels' order and which of the owner and the judge are its rows; a
    block in another order is put in this one, and a block that is not a 3 by 3 table of counts
    over those levels gives `None`.
    """
    counts = _counts(block.get("counts"), len(CORRECTNESS_LEVELS))
    levels = block.get("levels", list(CORRECTNESS_LEVELS))
    if (
        counts is None
        or not isinstance(levels, list)
        or sorted(levels) != sorted(CORRECTNESS_LEVELS)
    ):
        return None
    axes = (block.get("rows", OWNER), block.get("columns", JUDGE))
    if axes == (JUDGE, OWNER):
        counts = [list(column) for column in zip(*counts, strict=True)]
    elif axes != (OWNER, JUDGE):
        return None
    order = [levels.index(level) for level in CORRECTNESS_LEVELS]
    return [[counts[row][column] for column in order] for row in order]


def grounded_matrix(block: Mapping[str, Any]) -> list[list[int]] | None:
    """Return the grounded cells as `[[neither, judge only], [owner only, both]]`; else `None`."""
    cells = [[block.get(name) for name in row] for row in GROUNDED_CELLS]
    return _counts(cells, len(GROUNDED_CELLS))
