"""Routes of payroll runs, their anomalies and rules (`/payroll/...`) and payslips (`/payslips`).

Runs need `payroll.run`, and finalizing or marking a run paid `payroll.finalize`; payslips need
`compensation.read`, and the service decides whose. Creating a run accepts an
`Idempotency-Key`; every step of a run and accepting an anomaly need `If-Match` with the version
that was read.
"""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response
from fastapi.responses import JSONResponse

from verve.core.context import ContextDep
from verve.core.db import SessionDep, SessionFactoryDep
from verve.core.errors import NotFound
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.payroll_rules import PayrollRulesDep
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.org.schemas import BreakGlassReason
from verve.modules.payroll import anomalies, payslips, runs
from verve.modules.payroll.models import AnomalySeverity, AnomalyStatus
from verve.modules.payroll.periods import book_year
from verve.modules.payroll.rules import Rules
from verve.modules.payroll.schemas import (
    AnomalyAccept,
    BulkAnomalyAccept,
    BulkAnomalyResult,
    FinancialYear,
    PayrollAnomaly,
    PayrollRules,
    PayrollRuleSource,
    PayrollRun,
    PayrollRunCreate,
    PayrollRunReopen,
    PayrollRunSubmit,
    Payslip,
    PayslipListItem,
    RunPayslipRow,
    RunSummary,
)

router = APIRouter(tags=["payroll"])

Runner = Annotated[Principal, require(Permission.PAYROLL_RUN)]
Finalizer = Annotated[Principal, require(Permission.PAYROLL_FINALIZE)]
PayReader = Annotated[Principal, require(Permission.COMPENSATION_READ)]
BreakGlassQuery = Annotated[
    BreakGlassReason | None,
    Query(description="Admins only: why you need this person's payslips. The read is audited."),
]


# Runs


@router.get("/payroll/runs", name="list_payroll_runs")
async def list_payroll_runs(
    principal: Runner,
    session: SessionDep,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[PayrollRun]:
    """List payroll runs, newest month first."""
    items, next_cursor = await runs.list_runs(session, principal, cursor=cursor, limit=limit)
    return Page[PayrollRun](items=items, next_cursor=next_cursor)


@router.post(
    "/payroll/runs",
    name="create_payroll_run",
    status_code=HTTPStatus.CREATED,
    response_model=PayrollRun,
)
async def create_payroll_run(
    body: PayrollRunCreate,
    principal: Runner,
    session: SessionDep,
    idempotency: IdempotencyDep,
    rules: PayrollRulesDep,
    response: Response,
) -> PayrollRun | JSONResponse:
    """Create the run of the current or the previous month, in `draft`."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    run = await runs.create_run(session, principal, body, rules)
    await idempotency.save(session, HTTPStatus.CREATED, run)
    set_etag(response, run.version)
    return run


@router.get("/payroll/runs/{run_id}", name="get_payroll_run")
async def get_payroll_run(
    run_id: uuid.UUID, principal: Runner, session: SessionDep, response: Response
) -> PayrollRun:
    """Return a run, with its `ETag` and the steps you may take."""
    run = await runs.get_run(session, principal, run_id)
    set_etag(response, run.version)
    return run


@router.post(
    "/payroll/runs/{run_id}/compute",
    name="compute_payroll_run",
    status_code=HTTPStatus.ACCEPTED,
)
async def compute_payroll_run(
    run_id: uuid.UUID,
    principal: Runner,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> PayrollRun:
    """Compute a draft or computed run again, in the background; progress arrives by `/stream`."""
    run = await runs.request_compute(session, principal, run_id, if_match)
    set_etag(response, run.version)
    return run


@router.post("/payroll/runs/{run_id}/submit-review", name="submit_payroll_run")
async def submit_payroll_run(
    run_id: uuid.UUID,
    body: PayrollRunSubmit,
    principal: Runner,
    if_match: IfMatchDep,
    session: SessionDep,
    rules: PayrollRulesDep,
    response: Response,
) -> PayrollRun:
    """Send a computed run for review by another HR user (409 while a high anomaly is open)."""
    run = await runs.submit_run(session, principal, run_id, body, if_match, rules)
    set_etag(response, run.version)
    return run


@router.post("/payroll/runs/{run_id}/finalize", name="finalize_payroll_run")
async def finalize_payroll_run(
    run_id: uuid.UUID,
    principal: Finalizer,
    if_match: IfMatchDep,
    session: SessionDep,
    rules: PayrollRulesDep,
    response: Response,
) -> PayrollRun:
    """Finalize a run in review and release its payslips; never by who computed or submitted it."""
    run = await runs.finalize_run(session, principal, run_id, if_match, rules)
    set_etag(response, run.version)
    return run


@router.post("/payroll/runs/{run_id}/reopen", name="reopen_payroll_run")
async def reopen_payroll_run(
    run_id: uuid.UUID,
    body: PayrollRunReopen,
    principal: Runner,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> PayrollRun:
    """Take a run in review back to `draft`; its approval is cancelled."""
    run = await runs.reopen_run(session, principal, run_id, body, if_match)
    set_etag(response, run.version)
    return run


@router.post("/payroll/runs/{run_id}/mark-paid", name="mark_payroll_run_paid")
async def mark_payroll_run_paid(
    run_id: uuid.UUID,
    principal: Finalizer,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> PayrollRun:
    """Record that a finalized run has been paid."""
    run = await runs.mark_paid(session, principal, run_id, if_match)
    set_etag(response, run.version)
    return run


@router.get("/payroll/runs/{run_id}/summary", name="get_payroll_run_summary")
async def get_payroll_run_summary(
    run_id: uuid.UUID, _runner: Runner, session: SessionDep
) -> RunSummary:
    """Return a run's totals, by department and by pay component."""
    return await payslips.run_summary(session, run_id)


@router.get("/payroll/runs/{run_id}/payslips", name="list_run_payslips")
async def list_run_payslips(
    run_id: uuid.UUID,
    _runner: Runner,
    session: SessionDep,
    department: Annotated[uuid.UUID | None, Query(description="Only this department.")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Name or employee code.")] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[RunPayslipRow]:
    """List a run's payslips, by employee code."""
    items, next_cursor = await payslips.list_run_payslips(
        session, run_id, department_id=department, q=q, cursor=cursor, limit=limit
    )
    return Page[RunPayslipRow](items=items, next_cursor=next_cursor)


# Anomalies


@router.get("/payroll/runs/{run_id}/anomalies", name="list_payroll_anomalies")
async def list_payroll_anomalies(
    run_id: uuid.UUID,
    _runner: Runner,
    session: SessionDep,
    status: AnomalyStatus | None = None,
    severity: AnomalySeverity | None = None,
) -> list[PayrollAnomaly]:
    """List a run's anomalies: high severity first, then by employee code."""
    return await anomalies.list_anomalies(session, run_id, status=status, severity=severity)


@router.post("/payroll/anomalies/accept", name="accept_payroll_anomalies")
async def accept_payroll_anomalies(
    body: BulkAnomalyAccept, principal: Runner, context: ContextDep, sessions: SessionFactoryDep
) -> BulkAnomalyResult:
    """Accept several anomalies with one note; each is accepted, or fails, on its own."""
    return await anomalies.accept_many(sessions, context, principal, body)


@router.post("/payroll/anomalies/{anomaly_id}/accept", name="accept_payroll_anomaly")
async def accept_payroll_anomaly(
    anomaly_id: uuid.UUID,
    body: AnomalyAccept,
    principal: Runner,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> PayrollAnomaly:
    """Accept an open anomaly of a computed run, with a note."""
    anomaly = await anomalies.accept(session, principal, anomaly_id, body, if_match)
    set_etag(response, anomaly.version)
    return anomaly


# Rules


@router.get("/payroll/rules/{fy}", name="get_payroll_rules")
async def get_payroll_rules(
    fy: Annotated[FinancialYear, Path(description="The financial year, such as `FY2026-27`.")],
    _runner: Runner,
    rules: PayrollRulesDep,
) -> PayrollRules:
    """Return a financial year's payroll rules as loaded, with their version and sources."""
    loaded = rules.get(book_year(fy))
    if loaded is None:
        raise NotFound(f"No payroll rules file covers {fy}.")
    return _rules_body(fy, loaded)


def _rules_body(fy: str, rules: Rules) -> PayrollRules:
    """Return a loaded rules file as the API shows it: the parsed file, version and sources."""
    return PayrollRules(
        fy=fy,
        version=rules.version,
        effective_from=rules.effective_from,
        effective_to=rules.effective_to,
        sources=[PayrollRuleSource.model_validate(source.model_dump()) for source in rules.sources],
        rules=rules.model_dump(mode="json"),
    )


# Payslips


@router.get("/payslips", name="list_payslips")
async def list_payslips(
    principal: PayReader,
    session: SessionDep,
    employee: Annotated[uuid.UUID | None, Query(description="Whose; yours when left out.")] = None,
    fy: Annotated[FinancialYear | None, Query(description="Only this financial year.")] = None,
    break_glass_reason: BreakGlassQuery = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[PayslipListItem]:
    """List someone's payslips, newest month first: yours once released, or anyone's (HR)."""
    items, next_cursor = await payslips.list_payslips(
        session,
        principal,
        employee_id=employee,
        fy=fy,
        break_glass_reason=break_glass_reason,
        cursor=cursor,
        limit=limit,
    )
    return Page[PayslipListItem](items=items, next_cursor=next_cursor)


@router.get("/payslips/{payslip_id}", name="get_payslip")
async def get_payslip(
    payslip_id: uuid.UUID,
    principal: PayReader,
    session: SessionDep,
    break_glass_reason: BreakGlassQuery = None,
) -> Payslip:
    """Return a payslip in full: the person as they were, every line and the tax projection."""
    return await payslips.get_payslip(session, principal, payslip_id, break_glass_reason)
