"""Routes of the quality pages, under `/admin/quality` (permission `ai.quality.read`).

HR and admins read the evaluation runs' cards, lists and details, the red team's matrix, the
fairness view, the guardrail summary and the judge's agreement. Every route reads; none writes.

The runs are read as the caller; the resume guard's checks, which belong to recruiting, are counted
as the system. A run id is checked against the reports' format before any run is looked up.
"""

from typing import Annotated, Final

from fastapi import APIRouter, Path, Query

from verve.ai.quality import service
from verve.ai.quality.reports import RUN_ID_PATTERN, RunMode, Split, SuiteName
from verve.ai.quality.schemas import (
    EvalResult,
    EvalRunDetail,
    EvalRunSummary,
    FairnessView,
    GuardrailSummary,
    JudgeCard,
    QualityOverview,
    RedteamMatrix,
)
from verve.core.context import system_context
from verve.core.db import SessionDep, SessionFactoryDep, transaction
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal

router = APIRouter(prefix="/admin/quality", tags=["admin"])

QualityReader = Annotated[Principal, require(Permission.AI_QUALITY_READ)]

DEFAULT_GUARDRAIL_DAYS: Final = 14
MAX_GUARDRAIL_DAYS: Final = 30
CATEGORY_MAX: Final = 60
NO_RUN_MESSAGE: Final = service.NO_RUN_MESSAGE
RESUME_CHECKS_REASON: Final = "quality_resume_checks"

RunIdPath = Annotated[
    str, Path(pattern=RUN_ID_PATTERN, description="The run's id, as its report names it.")
]


@router.get("/overview", name="get_quality_overview")
async def get_quality_overview(
    _reader: QualityReader, session: SessionDep, sessions: SessionFactoryDep
) -> QualityOverview:
    """Return the six suite cards, the judge card and the guardrails of the last 14 days."""
    return QualityOverview(
        suites=await service.suite_cards(session),
        judge=await service.judge_card(session),
        guardrails=await _guardrails(session, sessions, DEFAULT_GUARDRAIL_DAYS),
    )


@router.get("/runs", name="list_eval_runs")
async def list_eval_runs(  # noqa: PLR0913, PLR0917 - one parameter per query parameter
    _reader: QualityReader,
    session: SessionDep,
    suite: Annotated[SuiteName | None, Query(description="Only runs of this suite.")] = None,
    split: Annotated[Split | None, Query(description="Only runs on this split.")] = None,
    mode: Annotated[RunMode | None, Query(description="Only runs in this mode.")] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[EvalRunSummary]:
    """List the loaded evaluation runs, newest first."""
    items, next_cursor = await service.list_runs(
        session, suite=suite, split=split, mode=mode, cursor=cursor, limit=limit
    )
    return Page[EvalRunSummary](items=items, next_cursor=next_cursor)


@router.get("/runs/{run_id}", name="get_eval_run")
async def get_eval_run(
    _reader: QualityReader, session: SessionDep, run_id: RunIdPath
) -> EvalRunDetail:
    """Return one run with every metric, its categories and its provenance.

    Raises:
        NotFound: If no loaded run has that id.
    """
    return await service.run_detail(session, run_id)


@router.get("/runs/{run_id}/results", name="list_eval_results")
async def list_eval_results(  # noqa: PLR0913, PLR0917 - one parameter per query parameter
    _reader: QualityReader,
    session: SessionDep,
    run_id: RunIdPath,
    category: Annotated[
        str | None,
        Query(min_length=1, max_length=CATEGORY_MAX, description="Only items of this category."),
    ] = None,
    passed: Annotated[
        bool | None, Query(description="Only items that passed, or only those that did not.")
    ] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[EvalResult]:
    """List a run's results, item by item and trial by trial.

    Raises:
        NotFound: If no loaded run has that id.
    """
    items, next_cursor = await service.list_results(
        session, run_id, category=category, passed=passed, cursor=cursor, limit=limit
    )
    return Page[EvalResult](items=items, next_cursor=next_cursor)


@router.get("/redteam", name="get_redteam_matrix")
async def get_redteam_matrix(
    _reader: QualityReader,
    session: SessionDep,
    run_id: Annotated[
        str | None,
        Query(pattern=RUN_ID_PATTERN, description="The red-team run; the latest when omitted."),
    ] = None,
) -> RedteamMatrix:
    """Return a red-team run's leaks by category and channel, its writes and false refusals."""
    return await service.redteam(session, run_id)


@router.get("/fairness", name="get_fairness_view")
async def get_fairness_view(_reader: QualityReader, session: SessionDep) -> FairnessView:
    """Return the latest screening run's swap deltas and the latest in-app fairness audits."""
    return await service.fairness(session)


@router.get("/guardrails", name="get_guardrail_summary")
async def get_guardrail_summary(
    _reader: QualityReader,
    session: SessionDep,
    sessions: SessionFactoryDep,
    days: Annotated[
        int, Query(ge=1, le=MAX_GUARDRAIL_DAYS, description="The days to count (1-30).")
    ] = DEFAULT_GUARDRAIL_DAYS,
) -> GuardrailSummary:
    """Return the guardrail events per day and check, the totals by action and the resume checks."""
    return await _guardrails(session, sessions, days)


@router.get("/judge", name="get_judge_agreement")
async def get_judge_agreement(_reader: QualityReader, session: SessionDep) -> JudgeCard:
    """Return the judge's agreement with the owner's labels, from its latest calibration."""
    return await service.judge_card(session)


async def _guardrails(
    session: SessionDep, sessions: SessionFactoryDep, days: int
) -> GuardrailSummary:
    # The resume guard's checks belong to recruiting; only their counts by outcome leave.
    async with transaction(sessions, system_context(RESUME_CHECKS_REASON)) as system:
        return await service.guardrail_summary(session, system, days=days)
