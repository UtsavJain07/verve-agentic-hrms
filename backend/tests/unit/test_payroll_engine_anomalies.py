"""Checks on a computed month, at the fixture's thresholds (net 20%, LOP 5 days, TDS 50%)."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest

from verve.core.workdays import dates_between, is_weekend
from verve.modules.payroll.engine.anomalies import detect_anomalies
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.payslip import compute_payslip
from verve.modules.payroll.engine.split import pay_segments
from verve.modules.payroll.engine.types import (
    Anomaly,
    AnomalyRule,
    AttendanceSummary,
    EmployeeFacts,
    PayRevision,
    PayrollInputError,
    Payslip,
    Period,
    PreviousPayslip,
    Severity,
    Structure,
    TaxToDate,
)
from verve.modules.payroll.rules import read_rules_file
from verve.modules.time.models import AttendanceStatus

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
OCTOBER: Final = Period(2026, 10)
SEPTEMBER: Final = Period(2026, 9)
WORKING: Final = tuple(
    day
    for day in dates_between(OCTOBER.start, OCTOBER.end)
    if not is_weekend(day) and day != date(2026, 10, 2)
)
PERSON: Final = EmployeeFacts(
    uuid.UUID(int=10), uuid.UUID(int=20), "KA", date(2024, 1, 1), None, True
)
STANDARD: Final = Structure(uuid.UUID(int=1), "Standard", Decimal("0.5"), Decimal("0.4"), True)


def october() -> tuple[Payslip, AttendanceSummary]:
    summary = summarise_attendance(
        period=OCTOBER,
        as_of=date(2026, 10, 26),
        join_date=PERSON.join_date,
        exit_date=None,
        working_dates=WORKING,
        attendance=dict.fromkeys(WORKING, AttendanceStatus.PRESENT),
        unpaid_leave={date(2026, 10, 5): Decimal("0.5")},
        leave_dates={date(2026, 10, 5)},
        rules=RULES,
    )
    segments = pay_segments([PayRevision(date(2024, 1, 1), Decimal(1800000), STANDARD)], OCTOBER)
    year_so_far = TaxToDate(Decimal("900000.00"), Decimal("60000.00"), None, None)
    payslip = compute_payslip(PERSON, segments, OCTOBER, summary, RULES, tax_to_date=year_so_far)
    return payslip, summary


# Net 1,17,519.19 and TDS 24,807, without state insurance.
PAYSLIP, SUMMARY = october()


def last_month(net: str = "117519.19", tds: str = "24807.00", esi: bool = False) -> PreviousPayslip:
    return PreviousPayslip(SEPTEMBER, Decimal(net), Decimal(tds), esi)


def check(
    payslip: Payslip = PAYSLIP,
    *,
    previous: PreviousPayslip | None = None,
    comp_changed: bool = False,
    attendance: AttendanceSummary = SUMMARY,
    has_bank: bool = True,
) -> tuple[Anomaly, ...]:
    return detect_anomalies(
        payslip,
        error=None,
        previous=previous,
        comp_changed=comp_changed,
        attendance=attendance,
        has_bank=has_bank,
        rules=RULES,
    )


def rules_of(anomalies: tuple[Anomaly, ...]) -> list[AnomalyRule]:
    return [anomaly.rule for anomaly in anomalies]


def test_an_ordinary_month_raises_nothing() -> None:
    assert check() == ()
    assert check(previous=last_month()) == ()


def test_a_net_rise_above_the_threshold_is_flagged_with_its_numbers() -> None:
    (anomaly,) = check(previous=last_month(net="90000.00"))

    # (1,17,519.19 - 90,000) / 90,000 = 0.30576...
    assert anomaly == Anomaly(
        employee_id=PERSON.id,
        rule=AnomalyRule.NET_CHANGE,
        severity=Severity.MEDIUM,
        details={
            "change": "0.3058",
            "net": "117519.19",
            "previous_net": "90000.00",
            "previous_period": "2026-09",
            "threshold": "0.20",
        },
    )
    assert list(anomaly.details) == sorted(anomaly.details)


def test_a_net_fall_above_the_threshold_is_flagged_too() -> None:
    (anomaly,) = check(previous=last_month(net="150000.00"))

    assert anomaly.rule is AnomalyRule.NET_CHANGE
    assert anomaly.details["change"] == "-0.2165"


def test_a_change_of_exactly_the_threshold_is_not_flagged() -> None:
    payslip = replace(PAYSLIP, net=Decimal("120000.00"))

    assert check(payslip, previous=last_month(net="100000.00")) == ()


def test_a_net_change_after_a_pay_revision_or_from_nothing_is_not_flagged() -> None:
    assert check(previous=last_month(net="90000.00"), comp_changed=True) == ()
    assert check(previous=last_month(net="0.00")) == ()


def test_a_net_of_nothing_is_flagged_high() -> None:
    (anomaly,) = check(replace(PAYSLIP, net=Decimal("0.00")))

    assert (anomaly.rule, anomaly.severity, anomaly.details) == (
        AnomalyRule.NET_NOT_POSITIVE,
        Severity.HIGH,
        {"net": "0.00"},
    )


def test_loss_of_pay_above_the_limit_is_flagged_low() -> None:
    (anomaly,) = check(attendance=replace(SUMMARY, lop_days=Decimal("5.5")))

    assert (anomaly.rule, anomaly.severity, anomaly.details) == (
        AnomalyRule.LOP_OVER,
        Severity.LOW,
        {"limit": "5", "lop_days": "5.5"},
    )
    assert check(attendance=replace(SUMMARY, lop_days=Decimal(5))) == ()


def test_a_tds_rise_above_the_threshold_is_flagged() -> None:
    (anomaly,) = check(previous=last_month(tds="10000.00"))

    assert (anomaly.rule, anomaly.details) == (
        AnomalyRule.TDS_JUMP,
        {
            "change": "1.4807",
            "previous_period": "2026-09",
            "previous_tds": "10000.00",
            "tds": "24807.00",
            "threshold": "0.50",
        },
    )


def test_a_tds_fall_or_a_first_tds_is_not_flagged() -> None:
    assert check(previous=last_month(tds="30000.00")) == ()
    assert check(previous=last_month(tds="0.00")) == ()


def test_state_insurance_cover_changing_is_flagged() -> None:
    (anomaly,) = check(previous=last_month(esi=True))

    assert (anomaly.rule, anomaly.details) == (
        AnomalyRule.ESI_FLIP,
        {"esi_eligible": "false", "previous_esi_eligible": "true", "previous_period": "2026-09"},
    )


def test_a_missing_bank_account_is_flagged_high() -> None:
    (anomaly,) = check(has_bank=False)

    assert (anomaly.rule, anomaly.severity, anomaly.details) == (
        AnomalyRule.MISSING_BANK,
        Severity.HIGH,
        {"has_bank": "false"},
    )


@pytest.mark.parametrize(
    ("changes", "details"),
    [
        (
            {"outside_employment_records": 2},
            {"eligible_days": "21", "outside_employment_records": "2", "raw_lop_days": "0.5"},
        ),
        (
            {"raw_lop_days": Decimal(22)},
            {"eligible_days": "21", "outside_employment_records": "0", "raw_lop_days": "22"},
        ),
    ],
)
def test_days_that_do_not_add_up_are_flagged_high(
    changes: dict[str, object], details: dict[str, object]
) -> None:
    (anomaly,) = check(attendance=replace(SUMMARY, **changes))

    assert (anomaly.rule, anomaly.severity, anomaly.details) == (
        AnomalyRule.PRORATION_MISMATCH,
        Severity.HIGH,
        details,
    )


def test_every_check_that_fires_is_listed_in_rule_order() -> None:
    previous = last_month(net="90000.00", tds="10000.00", esi=True)
    attendance = replace(SUMMARY, lop_days=Decimal(6), outside_employment_records=1)

    anomalies = check(previous=previous, attendance=attendance, has_bank=False)

    assert rules_of(anomalies) == [
        AnomalyRule.NET_CHANGE,
        AnomalyRule.LOP_OVER,
        AnomalyRule.TDS_JUMP,
        AnomalyRule.ESI_FLIP,
        AnomalyRule.MISSING_BANK,
        AnomalyRule.PRORATION_MISMATCH,
    ]


def test_a_refused_person_gets_one_compute_error() -> None:
    error = PayrollInputError("no-pay", "No pay revision covers 2026-10-01.", employee_id=PERSON.id)

    anomalies = detect_anomalies(
        None,
        error=error,
        previous=last_month(),
        comp_changed=False,
        attendance=SUMMARY,
        has_bank=False,
        rules=RULES,
    )

    assert anomalies == (
        Anomaly(
            employee_id=PERSON.id,
            rule=AnomalyRule.COMPUTE_ERROR,
            severity=Severity.HIGH,
            details={"code": "no-pay", "message": "No pay revision covers 2026-10-01."},
        ),
    )


@pytest.mark.parametrize(
    ("current", "error"),
    [
        (None, None),
        (None, PayrollInputError("no-pay", "Nobody named.")),
        (PAYSLIP, PayrollInputError("no-pay", "Both given.", employee_id=PERSON.id)),
    ],
)
def test_the_checks_need_a_payslip_or_a_named_refusal_but_not_both(
    current: Payslip | None, error: PayrollInputError | None
) -> None:
    with pytest.raises(ValueError, match="Give"):
        detect_anomalies(
            current,
            error=error,
            previous=None,
            comp_changed=False,
            attendance=SUMMARY,
            has_bank=True,
            rules=RULES,
        )
