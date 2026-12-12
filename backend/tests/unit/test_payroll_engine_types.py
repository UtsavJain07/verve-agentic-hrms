"""The engine's values: periods and financial years, line codes, errors and payslip helpers."""

import uuid
from datetime import date
from decimal import Decimal

import pytest

from verve.modules.payroll.engine.types import (
    EARNING_CODES,
    AnomalyRule,
    AttendanceSummary,
    Json,
    Line,
    LineCode,
    LineKind,
    PayrollInputError,
    Payslip,
    Period,
    Severity,
    TaxProjection,
)


def test_a_period_knows_its_days_and_key() -> None:
    october = Period(2026, 10)

    assert october.start == date(2026, 10, 1)
    assert october.end == date(2026, 10, 31)
    assert october.key == "2026-10"
    assert str(october) == "2026-10"
    assert Period(2028, 2).end == date(2028, 2, 29)
    assert Period(2027, 2).end == date(2027, 2, 28)


@pytest.mark.parametrize(
    ("period", "fy", "first", "last"),
    [
        (Period(2026, 4), "2026-27", Period(2026, 4), Period(2027, 3)),
        (Period(2026, 12), "2026-27", Period(2026, 4), Period(2027, 3)),
        (Period(2027, 3), "2026-27", Period(2026, 4), Period(2027, 3)),
        (Period(2027, 4), "2027-28", Period(2027, 4), Period(2028, 3)),
        (Period(2099, 5), "2099-00", Period(2099, 4), Period(2100, 3)),
    ],
)
def test_a_period_knows_its_financial_year(
    period: Period, fy: str, first: Period, last: Period
) -> None:
    assert period.fy == fy
    assert period.fy_first == first
    assert period.fy_last == last


def test_periods_move_by_months_across_years() -> None:
    assert Period(2026, 1).shift(-1) == Period(2025, 12)
    assert Period(2026, 11).shift(14) == Period(2028, 1)
    assert Period(2026, 12).next() == Period(2027, 1)
    assert Period(2027, 1).previous() == Period(2026, 12)


@pytest.mark.parametrize(
    ("period", "until", "left"),
    [
        (Period(2026, 10), Period(2027, 3), 6),
        (Period(2027, 3), Period(2027, 3), 1),
        (Period(2027, 4), Period(2027, 3), 0),
    ],
)
def test_months_left_counts_both_ends(period: Period, until: Period, left: int) -> None:
    assert period.months_left(until) == left


def test_periods_order_hold_their_days_and_parse_their_keys() -> None:
    assert Period(2026, 10) < Period(2026, 11) < Period(2027, 1)
    assert Period.of(date(2026, 10, 26)) == Period(2026, 10)
    assert Period.parse("2026-10") == Period(2026, 10)
    assert Period(2026, 10).contains(date(2026, 10, 31))
    assert not Period(2026, 10).contains(date(2026, 11, 1))
    assert not Period(2026, 10).contains(date(2025, 10, 1))


@pytest.mark.parametrize("key", ["2026-13", "2026-1", "26-10", "2026-10-01", ""])
def test_a_bad_key_is_refused(key: str) -> None:
    with pytest.raises(ValueError, match="A period looks like 2026-10"):
        Period.parse(key)


@pytest.mark.parametrize(("year", "month"), [(2026, 0), (2026, 13), (0, 1), (10000, 1)])
def test_a_month_that_does_not_exist_is_refused(year: int, month: int) -> None:
    with pytest.raises(ValueError, match=r"out of range|A month is 1 to 12"):
        Period(year, month)


def test_the_line_codes_and_rules_are_fixed() -> None:
    assert [code.value for code in LineCode] == [
        "BASIC",
        "HRA",
        "SPECIAL",
        "PF_EE",
        "ESI_EE",
        "PT",
        "TDS",
        "PF_ER",
        "ESI_ER",
    ]
    assert EARNING_CODES == (LineCode.BASIC, LineCode.HRA, LineCode.SPECIAL)
    assert [kind.value for kind in LineKind] == ["earning", "deduction", "employer"]
    assert [rule.value for rule in AnomalyRule] == [
        "net_change",
        "net_not_positive",
        "lop_over",
        "tds_jump",
        "esi_flip",
        "missing_bank",
        "proration_mismatch",
        "compute_error",
    ]
    assert [severity.value for severity in Severity] == ["low", "medium", "high"]


def test_an_input_error_carries_its_code_message_and_person() -> None:
    error = PayrollInputError("no-pay", "No pay revision covers 2026-10-01.")
    person = uuid.UUID(int=7)
    named = PayrollInputError("unknown-state", "No rules for TN.", employee_id=person)

    assert error.code == "no-pay"
    assert error.message == str(error) == "No pay revision covers 2026-10-01."
    assert error.employee_id is None
    assert named.employee_id == person


def test_a_summary_counts_its_days_as_decimals() -> None:
    days = (date(2026, 10, 1), date(2026, 10, 5))
    summary = AttendanceSummary(
        working_dates=days,
        eligible_dates=days[1:],
        lop_by_date=(),
        lop_days=Decimal(0),
        raw_lop_days=Decimal(0),
        paid_days=Decimal(1),
        outside_employment_records=0,
        zero_working_days=False,
    )

    assert summary.working_days == Decimal(2)
    assert summary.eligible_days == Decimal(1)


def line(kind: LineKind, code: LineCode, amount: str) -> Line:
    return Line(kind, code, code.value.title(), Decimal(amount), {})


def test_a_payslip_lists_its_lines_in_order_and_finds_amounts_by_code() -> None:
    zero = Decimal("0.00")
    tax = TaxProjection(*(zero,) * 10, 0, zero)
    basic = line(LineKind.EARNING, LineCode.BASIC, "100.00")
    pf = line(LineKind.DEDUCTION, LineCode.PF_EE, "12.00")
    employer = line(LineKind.EMPLOYER, LineCode.PF_ER, "12.00")
    payslip = Payslip(
        employee_id=uuid.UUID(int=1),
        period=Period(2026, 10),
        working_days=Decimal(21),
        eligible_days=Decimal(21),
        lop_days=Decimal(0),
        paid_days=Decimal(21),
        monthly_ctc=Decimal("112.00"),
        earnings=(basic,),
        deductions=(pf,),
        employer=(employer,),
        gross=Decimal("100.00"),
        total_deductions=Decimal("12.00"),
        net=Decimal("88.00"),
        employer_total=Decimal("12.00"),
        esi_eligible=False,
        tax=tax,
        rules_version="FY2026-27+000000000000",
    )

    assert payslip.lines == (basic, pf, employer)
    assert payslip.amount(LineCode.PF_EE) == Decimal("12.00")
    assert payslip.amount(LineCode.TDS) == Decimal("0.00")
    # The employer's line does not say the CTC pays it, so the CTC paid only gross pay.
    assert payslip.ctc == Decimal("100.00")


@pytest.mark.parametrize(
    ("kind", "code", "basis", "inside"),
    [
        (LineKind.EARNING, LineCode.SPECIAL, {}, True),
        (LineKind.DEDUCTION, LineCode.PF_EE, {"in_ctc": True}, False),
        (LineKind.EMPLOYER, LineCode.PF_ER, {"in_ctc": True}, True),
        (LineKind.EMPLOYER, LineCode.PF_ER, {"in_ctc": False}, False),
        (LineKind.EMPLOYER, LineCode.ESI_ER, {}, False),
        # Only a JSON true counts, never text that reads like one.
        (LineKind.EMPLOYER, LineCode.PF_ER, {"in_ctc": "true"}, False),
    ],
)
def test_a_line_is_inside_the_ctc_when_it_is_pay_or_its_basis_says_so(
    kind: LineKind, code: LineCode, basis: dict[str, Json], inside: bool
) -> None:
    assert Line(kind, code, code.value, Decimal("1.00"), basis).in_ctc is inside
