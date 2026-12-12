"""A run's totals: the company, each department and each payslip line, on three payslips.

The run's CTC is gross pay plus the employer's provident fund, which the Standard structure puts
inside the CTC; the employer's ESI is paid on top of it.
"""

import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest

from verve.core.workdays import dates_between, is_weekend
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.payslip import compute_payslip
from verve.modules.payroll.engine.split import pay_segments
from verve.modules.payroll.engine.summary import summarise_run
from verve.modules.payroll.engine.types import (
    ComponentTotals,
    DepartmentTotals,
    EmployeeFacts,
    LineCode,
    LineKind,
    PayRevision,
    Payslip,
    Period,
    RunSummary,
    Structure,
    TaxToDate,
)
from verve.modules.payroll.rules import read_rules_file
from verve.modules.time.models import AttendanceStatus

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
OCTOBER: Final = Period(2026, 10)
WORKING: Final = tuple(
    day
    for day in dates_between(OCTOBER.start, OCTOBER.end)
    if not is_weekend(day) and day != date(2026, 10, 2)
)
STANDARD: Final = Structure(uuid.UUID(int=1), "Standard", Decimal("0.5"), Decimal("0.4"), True)
PF_ON_TOP: Final = Structure(uuid.UUID(int=2), "PF on top", Decimal("0.5"), Decimal("0.4"), False)
ENGINEERING: Final = uuid.UUID(int=20)
SUPPORT: Final = uuid.UUID(int=21)
NOTHING_YET: Final = TaxToDate(Decimal(0), Decimal(0), None, None)


def payslip(
    number: int,
    *,
    department: uuid.UUID,
    state: str,
    annual_ctc: str,
    half_day_unpaid: bool = False,
    tax_to_date: TaxToDate = NOTHING_YET,
    structure: Structure = STANDARD,
) -> Payslip:
    who = EmployeeFacts(uuid.UUID(int=number), department, state, date(2024, 1, 1), None, True)
    unpaid = {date(2026, 10, 5): Decimal("0.5")} if half_day_unpaid else {}
    summary = summarise_attendance(
        period=OCTOBER,
        as_of=date(2026, 10, 26),
        join_date=who.join_date,
        exit_date=None,
        working_dates=WORKING,
        attendance=dict.fromkeys(WORKING, AttendanceStatus.PRESENT),
        unpaid_leave=unpaid,
        leave_dates=set(unpaid),
        rules=RULES,
    )
    revision = PayRevision(date(2024, 1, 1), Decimal(annual_ctc), structure)
    segments = pay_segments([revision], OCTOBER)
    return compute_payslip(who, segments, OCTOBER, summary, RULES, tax_to_date=tax_to_date)


# Gross 1,44,476.19, deductions 26,957, net 1,17,519.19, employer 2,000, CTC 1,46,476.19,
# LOP 0.5 (KA).
FIRST: Final = payslip(
    1,
    department=ENGINEERING,
    state="KA",
    annual_ctc="1800000",
    half_day_unpaid=True,
    tax_to_date=TaxToDate(Decimal("900000.00"), Decimal("60000.00"), None, None),
)
# Gross 23,750, deductions 1,638 (with ESI 238), net 22,112, employer 1,963 (ESI 713), CTC 25,000
# (KA).
SECOND: Final = payslip(2, department=SUPPORT, state="KA", annual_ctc="300000")
# Gross 1,48,000, deductions 2,200 (PT 200 in MH, no TDS), net 1,45,800, employer 2,000,
# CTC 1,50,000.
THIRD: Final = payslip(3, department=ENGINEERING, state="MH", annual_ctc="1800000")
DEPARTMENTS: Final = {
    FIRST.employee_id: ENGINEERING,
    SECOND.employee_id: SUPPORT,
    THIRD.employee_id: ENGINEERING,
}


def money(amount: str) -> Decimal:
    return Decimal(amount)


def component(kind: LineKind, code: LineCode, amount: str, employees: int = 3) -> ComponentTotals:
    return ComponentTotals(kind, code, RULES.labels[code], money(amount), employees)


def test_a_run_totals_the_company_its_departments_and_its_lines() -> None:
    summary = summarise_run([THIRD, FIRST, SECOND], DEPARTMENTS)

    assert summary == RunSummary(
        employees=3,
        gross=money("316226.19"),
        deductions=money("30795.00"),
        net=money("285431.19"),
        employer=money("5963.00"),
        ctc=money("321476.19"),
        lop_days=money("0.5"),
        by_department=(
            DepartmentTotals(
                department_id=ENGINEERING,
                employees=2,
                gross=money("292476.19"),
                deductions=money("29157.00"),
                net=money("263319.19"),
                employer=money("4000.00"),
                ctc=money("296476.19"),
            ),
            DepartmentTotals(
                department_id=SUPPORT,
                employees=1,
                gross=money("23750.00"),
                deductions=money("1638.00"),
                net=money("22112.00"),
                employer=money("1963.00"),
                ctc=money("25000.00"),
            ),
        ),
        by_component=(
            component(LineKind.EARNING, LineCode.BASIC, "160714.29"),
            component(LineKind.EARNING, LineCode.HRA, "64285.71"),
            component(LineKind.EARNING, LineCode.SPECIAL, "91226.19"),
            component(LineKind.DEDUCTION, LineCode.PF_EE, "5250.00"),
            component(LineKind.DEDUCTION, LineCode.ESI_EE, "238.00", employees=1),
            component(LineKind.DEDUCTION, LineCode.PT, "500.00"),
            component(LineKind.DEDUCTION, LineCode.TDS, "24807.00"),
            component(LineKind.EMPLOYER, LineCode.PF_ER, "5250.00"),
            component(LineKind.EMPLOYER, LineCode.ESI_ER, "713.00", employees=1),
        ),
    )


def on_top(summary: RunSummary) -> Decimal:
    """What the employer paid on top of the CTC, by the run's employer lines."""
    return sum(
        (item.amount for item in summary.by_component if item.code is LineCode.ESI_ER),
        money("0"),
    )


def test_a_run_s_flows_balance() -> None:
    summary = summarise_run([FIRST, SECOND, THIRD], DEPARTMENTS)
    earnings = sum(
        (item.amount for item in summary.by_component if item.kind is LineKind.EARNING), money("0")
    )

    assert summary.gross == earnings == summary.deductions + summary.net
    # The CTC pays gross pay and the employer's PF; the employer's ESI is paid on top of it.
    assert summary.ctc == summary.gross + 2 * money("2000.00") + money("1250.00")
    assert summary.ctc + on_top(summary) == summary.gross + summary.employer
    assert on_top(summary) == money("713.00")
    for department in summary.by_department:
        assert department.ctc <= department.gross + department.employer


def test_full_months_take_exactly_their_monthly_ctc_out_of_it() -> None:
    # SECOND has ESI, which is paid on top; THIRD has none. Both are paid in full.
    summary = summarise_run([SECOND, THIRD], DEPARTMENTS)

    assert (SECOND.ctc, THIRD.ctc) == (SECOND.monthly_ctc, THIRD.monthly_ctc)
    assert summary.ctc == money("175000.00")
    assert summary.employer - (summary.ctc - summary.gross) == money("713.00")


def test_a_structure_that_pays_the_pf_on_top_leaves_the_ctc_to_gross_pay() -> None:
    covered = payslip(4, department=SUPPORT, state="KA", annual_ctc="300000", structure=PF_ON_TOP)
    summary = summarise_run([covered], {covered.employee_id: SUPPORT})

    # Gross is the whole monthly CTC of 25,000; the PF of 1,250 and the ESI of 750 are on top.
    assert (summary.gross, summary.ctc) == (money("25000.00"), money("25000.00"))
    assert summary.employer == money("2000.00")
    assert summary.by_department[0].ctc == money("25000.00")


def test_an_empty_run_totals_nothing() -> None:
    summary = summarise_run([], {})

    assert (summary.employees, summary.gross, summary.net, summary.ctc) == (0, 0, 0, 0)
    assert summary.by_department == summary.by_component == ()


def test_every_payslip_needs_a_department() -> None:
    with pytest.raises(ValueError, match="No department"):
        summarise_run([FIRST], {})
