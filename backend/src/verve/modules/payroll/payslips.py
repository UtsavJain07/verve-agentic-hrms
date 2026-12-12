"""Payslips, and a run's results: who reads which, and the shapes they read.

- A person reads their own payslips once their run is finalized (released). Row-level security
  hides the rest, so an unreleased payslip is simply not there.
- HR reads anyone's, of any run.
- An admin reads someone else's payslips only through a break-glass read: a written reason,
  audited. Row-level security shows them to an admin only while break-glass is on, and only of
  released runs.
- Managers never read their reports' payslips.

A run's summary and its table of payslips are HR's.
"""

import uuid
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import ColumnElement, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.errors import Forbidden, NotFound
from verve.core.pagination import decode_cursor, key_text, page_of
from verve.core.rls import enable_break_glass, system_role
from verve.core.search import LIKE_ESCAPE, contains_pattern
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit
from verve.modules.org.service import employee_row
from verve.modules.payroll.finalize import NO_SUCH_RUN
from verve.modules.payroll.models import AnomalyStatus, LineKind
from verve.modules.payroll.models import PayrollAnomaly as AnomalyRow
from verve.modules.payroll.models import PayrollRun as RunRow
from verve.modules.payroll.models import PayrollRunTotals as TotalsRow
from verve.modules.payroll.models import Payslip as PayslipRow
from verve.modules.payroll.models import PayslipLine as LineRow
from verve.modules.payroll.schemas import (
    ComponentTotal,
    DepartmentPay,
    Payslip,
    PayslipLine,
    PayslipListItem,
    RunPayslipRow,
    RunSummary,
    TaxProjection,
)

NO_SUCH_PAYSLIP: Final = "There is no such payslip."
PAYSLIPS_LISTING: Final = "payslips"
RUN_PAYSLIPS_LISTING: Final = "run-payslips"
# Lines in payslip order: earnings, deductions, then the employer's contributions.
LINE_ORDER: Final = case(
    (LineRow.kind == LineKind.EARNING, 0),
    (LineRow.kind == LineKind.DEDUCTION, 1),
    else_=2,
)


# A person's payslips


async def list_payslips(  # noqa: PLR0913 - the listing's filters, reason and page
    session: AsyncSession,
    principal: Principal,
    *,
    employee_id: uuid.UUID | None,
    fy: str | None,
    break_glass_reason: str | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[PayslipListItem], str | None]:
    """Return one page of someone's payslips, the newest month first; by default the caller's.

    Raises:
        NotFound: If there is no such person, or the caller has no employee record.
        Forbidden: If the caller may not read that person's payslips, or is an admin without a
            break-glass reason.
    """
    whose = employee_id if employee_id is not None else principal.employee_id
    if whose is None:
        raise NotFound("Your account has no employee record; say whose payslips to list.")
    await employee_row(session, whose)
    await _allow_reading(session, principal, whose, break_glass_reason, {"fy": fy})
    query = (
        select(PayslipRow, RunRow)
        .join(RunRow, RunRow.id == PayslipRow.run_id)
        .where(PayslipRow.employee_id == whose)
    )
    if fy is not None:
        query = query.where(RunRow.fy == fy)
    if cursor is not None:
        (after,) = decode_cursor(cursor, PAYSLIPS_LISTING, (key_text,))
        query = query.where(PayslipRow.period < after)
    rows = (await session.execute(query.order_by(PayslipRow.period.desc()).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, PAYSLIPS_LISTING, lambda row: (row[0].period,))
    return [PayslipListItem(**_list_fields(payslip, run)) for payslip, run in page], next_cursor


async def get_payslip(
    session: AsyncSession,
    principal: Principal,
    payslip_id: uuid.UUID,
    break_glass_reason: str | None,
) -> Payslip:
    """Return a payslip in full: the person as they were, every line and the tax projection.

    Raises:
        NotFound: If there is no such payslip, or it is the caller's own and not released.
        Forbidden: If the caller may not read that person's payslips, or is an admin without a
            break-glass reason.
    """
    # Whose it is decides who may read it, so the owner is read as the system first.
    async with system_role(session):
        owner = await session.scalar(
            select(PayslipRow.employee_id).where(PayslipRow.id == payslip_id)
        )
    if owner is None:
        raise NotFound(NO_SUCH_PAYSLIP)
    await _allow_reading(session, principal, owner, break_glass_reason, {"payslip_id": payslip_id})
    found = (
        await session.execute(
            select(PayslipRow, RunRow)
            .join(RunRow, RunRow.id == PayslipRow.run_id)
            .where(PayslipRow.id == payslip_id)
        )
    ).first()
    if found is None:
        raise NotFound(NO_SUCH_PAYSLIP)
    payslip, run = found
    lines = await session.scalars(
        select(LineRow)
        .where(LineRow.payslip_id == payslip.id)
        .order_by(LINE_ORDER, LineRow.sort_order, LineRow.code)
    )
    return Payslip(
        **_list_fields(payslip, run),
        title=payslip.title,
        grade=payslip.grade,
        department_id=payslip.department_id,
        department_name=payslip.department_name,
        location_id=payslip.location_id,
        location_name=payslip.location_name,
        state=payslip.state,
        pan_masked=payslip.pan_masked,
        bank_masked=payslip.bank_masked,
        structure_id=payslip.structure_id,
        structure_name=payslip.structure_name,
        working_days=payslip.working_days,
        eligible_days=payslip.eligible_days,
        monthly_ctc=payslip.monthly_ctc,
        employer=payslip.employer,
        esi_eligible=payslip.esi_eligible,
        lines=[
            PayslipLine(
                kind=line.kind,
                code=line.code,
                label=line.label,
                amount=line.amount,
                basis=line.basis,
            )
            for line in lines
        ],
        tax=TaxProjection.model_validate(payslip.tax),
        rules_version=payslip.rules_version,
    )


async def _allow_reading(
    session: AsyncSession,
    principal: Principal,
    employee_id: uuid.UUID,
    break_glass_reason: str | None,
    about: dict[str, Any],
) -> None:
    """Refuse a read of someone's payslips the caller may not make; audit an admin's.

    Raises:
        Forbidden: If the caller is not the person, HR, or an admin who gave a reason.
    """
    if principal.employee_id == employee_id or principal.role is Role.HR:
        return
    if principal.role is not Role.ADMIN:
        raise Forbidden("Only the person and HR see payslips.")
    if break_glass_reason is None:
        raise Forbidden(
            "Admins see other people's payslips only through an audited break-glass read: "
            "give a reason in break_glass_reason (10-200 characters)."
        )
    await enable_break_glass(session)
    await audit.record(
        session,
        action="payslip.break_glass_read",
        entity_type="employee",
        entity_id=employee_id,
        after={"reason": break_glass_reason} | about,
    )


def _list_fields(payslip: PayslipRow, run: RunRow) -> dict[str, Any]:
    """Return the fields of a payslip that its list item shows."""
    return {
        "id": payslip.id,
        "run_id": run.id,
        "period": payslip.period,
        "fy": run.fy,
        "run_status": run.status,
        "released_at": run.finalized_at,
        "employee_id": payslip.employee_id,
        "employee_code": payslip.employee_code,
        "employee_name": payslip.employee_name,
        "paid_days": payslip.paid_days,
        "lop_days": payslip.lop_days,
        "gross": payslip.gross,
        "deductions": payslip.deductions,
        "net": payslip.net,
    }


# A run's results (HR)


async def run_summary(session: AsyncSession, run_id: uuid.UUID) -> RunSummary:
    """Return a run's totals, by department and by pay component.

    Raises:
        NotFound: If there is no such run, or it has no results yet.
    """
    run = await session.get(RunRow, run_id)
    if run is None:
        raise NotFound(NO_SUCH_RUN)
    totals = await session.get(TotalsRow, run_id)
    if totals is None:
        raise NotFound("The run has no results yet; compute it first.")
    return RunSummary(
        run_id=run.id,
        period=run.period,
        employees=totals.employees,
        gross=totals.gross,
        deductions=totals.deductions,
        net=totals.net,
        employer=totals.employer,
        ctc=totals.ctc,
        lop_days=totals.lop_days,
        by_department=[DepartmentPay.model_validate(item) for item in totals.by_department],
        by_component=[ComponentTotal.model_validate(item) for item in totals.by_component],
        rules_version=totals.rules_version,
        computed_at=totals.created_at,
    )


async def list_run_payslips(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    department_id: uuid.UUID | None,
    q: str | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[RunPayslipRow], str | None]:
    """Return one page of a run's payslips, by employee code.

    Args:
        session: An HR user's session.
        run_id: The run.
        department_id: Only payslips of this department (as it was on the payslip).
        q: Only people whose name or code contains this text.
        cursor: The `next_cursor` of the previous page.
        limit: The page size.

    Raises:
        NotFound: If there is no such run.
    """
    if await session.get(RunRow, run_id) is None:
        raise NotFound(NO_SUCH_RUN)
    query = select(PayslipRow).where(PayslipRow.run_id == run_id)
    if department_id is not None:
        query = query.where(PayslipRow.department_id == department_id)
    if q is not None and q.strip():
        query = query.where(_matches(q.strip()))
    if cursor is not None:
        (after,) = decode_cursor(cursor, RUN_PAYSLIPS_LISTING, (key_text,))
        query = query.where(PayslipRow.employee_code > after)
    rows = (await session.scalars(query.order_by(PayslipRow.employee_code).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, RUN_PAYSLIPS_LISTING, lambda row: (row.employee_code,))
    open_by_person = await _open_by_person(session, run_id, [row.employee_id for row in page])
    return [
        RunPayslipRow(
            id=row.id,
            employee_id=row.employee_id,
            employee_code=row.employee_code,
            employee_name=row.employee_name,
            title=row.title,
            department_id=row.department_id,
            department_name=row.department_name,
            location_name=row.location_name,
            paid_days=row.paid_days,
            lop_days=row.lop_days,
            gross=row.gross,
            deductions=row.deductions,
            net=row.net,
            employer=row.employer,
            open_anomalies=open_by_person.get(row.employee_id, 0),
        )
        for row in page
    ], next_cursor


def _matches(text: str) -> ColumnElement[bool]:
    """Return "the payslip's name or code contains `text`", case-insensitively."""
    pattern = contains_pattern(text)
    return or_(
        func.lower(PayslipRow.employee_name).like(pattern, escape=LIKE_ESCAPE),
        func.lower(PayslipRow.employee_code).like(pattern, escape=LIKE_ESCAPE),
    )


async def _open_by_person(
    session: AsyncSession, run_id: uuid.UUID, employee_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not employee_ids:
        return {}
    rows = await session.execute(
        select(AnomalyRow.employee_id, func.count())
        .where(
            AnomalyRow.run_id == run_id,
            AnomalyRow.status == AnomalyStatus.OPEN,
            AnomalyRow.employee_id.in_(employee_ids),
        )
        .group_by(AnomalyRow.employee_id)
    )
    return dict(rows.all())
