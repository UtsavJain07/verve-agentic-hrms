"""Golden payslips: thirteen worked cases, matched line by line to the paisa.

Each file in `tests/golden_payslips` states a person, their pay revisions and one or more months
with what the compute job passes in for them (the office's holidays, attendance and leave, and
the year to date), then every figure of the payslip, its tax projection and its anomalies. Its
`worked` block shows the arithmetic step by step. The cases run on the rules the package ships.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

from verve.core.workdays import dates_between, is_weekend
from verve.modules.payroll.engine.anomalies import detect_anomalies
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.payslip import compute_payslip
from verve.modules.payroll.engine.split import pay_changed, pay_segments
from verve.modules.payroll.engine.tax import EarlierPayslip, tax_to_date
from verve.modules.payroll.engine.types import (
    Anomaly,
    AttendanceSummary,
    EmployeeFacts,
    Line,
    LineCode,
    PayRevision,
    Payslip,
    Period,
    PreviousPayslip,
    Structure,
    TaxToDate,
)
from verve.modules.payroll.rules import default_rules_dir, read_rules_file
from verve.modules.time.models import AttendanceStatus

GOLDEN: Final = Path(__file__).resolve().parents[1] / "golden_payslips"
FILES: Final = sorted(GOLDEN.glob("*.yaml"))
RULES: Final = read_rules_file(default_rules_dir() / "FY2026-27.yaml")
DEPARTMENT: Final = uuid.UUID(int=500)
STRUCTURE: Final = uuid.UUID(int=600)
TAX_FIELDS: Final = (
    "projected_income",
    "standard_deduction",
    "taxable_income",
    "slab_tax",
    "rebate",
    "marginal_relief",
    "surcharge",
    "cess",
    "annual_tax",
    "tds_to_date",
    "tds",
)

type Case = dict[str, Any]
type Month = dict[str, Any]


def load(file: Path) -> Case:
    case: Case = yaml.safe_load(file.read_text())
    return case


CASES: Final = {file.stem: load(file) for file in FILES}
MONTHS: Final = [
    pytest.param(case, month, id=f"{name}-{month['month']}")
    for name, case in CASES.items()
    for month in case["months"]
]


def person(case: Case) -> EmployeeFacts:
    facts = case["person"]
    return EmployeeFacts(
        uuid.UUID(int=case["case"]),
        DEPARTMENT,
        facts["state"],
        facts["joined"],
        facts["left"],
        facts["has_bank"],
    )


def revisions(case: Case) -> list[PayRevision]:
    shape = case["structure"]
    structure = Structure(
        STRUCTURE,
        shape["name"],
        Decimal(shape["basic_pct"]),
        Decimal(shape["hra_pct_of_basic"]),
        shape["employer_pf_in_ctc"],
    )
    return [
        PayRevision(item["from"], Decimal(item["annual_ctc"]), structure) for item in case["pay"]
    ]


def employed(who: EmployeeFacts, day: date) -> bool:
    return who.join_date <= day and (who.exit_date is None or day <= who.exit_date)


def summary(who: EmployeeFacts, month: Month) -> AttendanceSummary:
    """Count the month as the compute job would, with a present record on every other day."""
    period = Period.parse(month["month"])
    holidays = set(month["holidays"])
    records = month["attendance"]
    unpaid = {day: Decimal(days) for day, days in records["unpaid_leave"].items()}
    leave = set(records["paid_leave"]) | set(unpaid)
    absent = set(records["absent"])
    working = [
        day
        for day in dates_between(period.start, period.end)
        if not is_weekend(day) and day not in holidays
    ]
    present = {
        day: AttendanceStatus.PRESENT
        for day in working
        if employed(who, day) and day not in absent | leave and day < month["computed_on"]
    }
    return summarise_attendance(
        period=period,
        as_of=month["computed_on"],
        join_date=who.join_date,
        exit_date=who.exit_date,
        working_dates=working,
        attendance=present,
        unpaid_leave=unpaid,
        leave_dates=leave,
        rules=RULES,
    )


def year_to_date(month: Month) -> TaxToDate:
    so_far = month["year_to_date"]
    previous = so_far["previous"]
    return TaxToDate(
        Decimal(so_far["taxable_paid"]),
        Decimal(so_far["tds_paid"]),
        None
        if previous is None
        else PreviousPayslip(
            Period.parse(previous["month"]),
            Decimal(previous["net"]),
            Decimal(previous["tds"]),
            previous["esi_eligible"],
        ),
        so_far["esi_period_eligible"],
    )


def compute(case: Case, month: Month, so_far: TaxToDate) -> tuple[Payslip, AttendanceSummary]:
    who = person(case)
    period = Period.parse(month["month"])
    days = summary(who, month)
    pay = pay_segments(revisions(case), period)
    return compute_payslip(who, pay, period, days, RULES, tax_to_date=so_far), days


def lines(found: tuple[Line, ...]) -> list[tuple[str, str]]:
    return [(line.code.value, str(line.amount)) for line in found]


def expected_lines(expected: dict[str, str]) -> list[tuple[str, str]]:
    return list(expected.items())


def anomalies(found: tuple[Anomaly, ...]) -> list[dict[str, Any]]:
    return [
        {"rule": item.rule.value, "severity": item.severity.value, "details": dict(item.details)}
        for item in found
    ]


def full_month(period: Period) -> Month:
    """A month paid in full: no holiday, no leave and a present record on every working day."""
    return {
        "month": period.key,
        "computed_on": period.end + timedelta(days=1),
        "holidays": [],
        "attendance": {"absent": [], "unpaid_leave": {}, "paid_leave": []},
    }


def test_there_are_thirteen_cases_numbered_in_order() -> None:
    assert [int(name[:2]) for name in CASES] == list(range(1, 14))
    assert [case["case"] for case in CASES.values()] == list(range(1, 14))


@pytest.mark.parametrize(("case", "month"), MONTHS)
def test_a_golden_month_matches_line_by_line_to_the_paisa(case: Case, month: Month) -> None:
    expected = month["expected"]

    payslip, days = compute(case, month, year_to_date(month))

    assert (payslip.working_days, payslip.eligible_days, payslip.lop_days, payslip.paid_days) == (
        Decimal(expected["days"]["working"]),
        Decimal(expected["days"]["eligible"]),
        Decimal(expected["days"]["lop"]),
        Decimal(expected["days"]["paid"]),
    )
    assert str(payslip.monthly_ctc) == expected["monthly_ctc"]
    assert lines(payslip.earnings) == expected_lines(expected["earnings"])
    assert lines(payslip.deductions) == expected_lines(expected["deductions"])
    assert lines(payslip.employer) == expected_lines(expected["employer"])
    assert str(payslip.gross) == expected["gross"]
    assert str(payslip.total_deductions) == expected["total_deductions"]
    assert str(payslip.net) == expected["net"]
    assert str(payslip.employer_total) == expected["employer_total"]
    assert str(payslip.ctc) == expected["ctc"]
    assert payslip.esi_eligible is expected["esi_eligible"]
    tax = expected["tax"]
    assert {field: str(getattr(payslip.tax, field)) for field in TAX_FIELDS} == {
        field: tax[field] for field in TAX_FIELDS
    }
    assert payslip.tax.months_left == tax["months_left"]
    assert payslip.rules_version == RULES.version
    found = detect_anomalies(
        payslip,
        error=None,
        previous=year_to_date(month).previous,
        comp_changed=pay_changed(revisions(case), payslip.period),
        attendance=days,
        has_bank=case["person"]["has_bank"],
        rules=RULES,
    )
    assert anomalies(found) == expected["anomalies"]
    for code, basis in expected.get("bases", {}).items():
        line = next(line for line in payslip.lines if line.code == LineCode(code))
        assert {key: line.basis[key] for key in basis} == basis


@pytest.mark.parametrize("name", list(CASES))
def test_a_case_s_year_to_date_follows_from_the_months_before_it(name: str) -> None:
    case = CASES[name]
    who = person(case)
    listed = {Period.parse(month["month"]): month for month in case["months"]}
    period = max(Period(2026, 4), Period.of(who.join_date))
    earlier: list[EarlierPayslip] = []

    while period <= max(listed):
        month = listed.get(period, full_month(period))
        so_far = tax_to_date(period, earlier, RULES)
        if period in listed:
            assert so_far == year_to_date(month), period
        payslip, _ = compute(case, month, so_far)
        earlier.append(
            EarlierPayslip(
                period=period,
                gross=payslip.gross,
                professional_tax=payslip.amount(LineCode.PT),
                tds=payslip.amount(LineCode.TDS),
                net=payslip.net,
                esi_eligible=payslip.esi_eligible,
            )
        )
        period = period.next()


@pytest.mark.parametrize("name", list(CASES))
def test_every_month_of_a_case_names_its_month_and_shows_its_working(name: str) -> None:
    for month in CASES[name]["months"]:
        period = Period.parse(month["month"])
        heading = f"{period.start:%B} {period.year}"

        assert month["computed_on"] == period.end + timedelta(days=1)
        assert month["worked"].startswith(f"Days. {heading} has ")
        assert "Totals. Deductions = " in month["worked"]
