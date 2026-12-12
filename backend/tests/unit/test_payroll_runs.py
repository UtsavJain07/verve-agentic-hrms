"""Payroll runs without a database: months, the steps a run offers, and a compute's results."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

import pytest
from sqlalchemy.exc import DataError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from verve.core.security import Principal, Role
from verve.modules.payroll.bank import mask_account
from verve.modules.payroll.compute import LAST_ERROR_LENGTH, failure_reason, outage
from verve.modules.payroll.inputs import Person, StructureInput
from verve.modules.payroll.models import (
    AnomalyRule,
    AnomalySeverity,
    AnomalyStatus,
    LineKind,
    PayrollAnomaly,
    PayrollRun,
    PayrollRunStatus,
)
from verve.modules.payroll.periods import Month, book_year, month_label
from verve.modules.payroll.results import (
    AnomalyResult,
    ComputeDataError,
    LineResult,
    PayslipResult,
    RunResults,
    TotalsResult,
    merge_anomalies,
    payslip_rows,
    totals_row,
)
from verve.modules.payroll.runs import allowed_actions
from verve.modules.payroll.schemas import PayrollAction

NOW: Final = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
PREPARER: Final = Principal(uuid.uuid4(), uuid.uuid4(), Role.HR)
OTHER_HR: Final = Principal(uuid.uuid4(), uuid.uuid4(), Role.HR)
ADMIN: Final = Principal(uuid.uuid4(), uuid.uuid4(), Role.ADMIN)
EMPLOYEE: Final = Principal(uuid.uuid4(), uuid.uuid4(), Role.EMPLOYEE)
A = PayrollAction


# Months


def test_a_month_knows_its_days_and_its_financial_year() -> None:
    october = Month.parse("2026-10")

    assert (october.key, october.start, october.end) == (
        "2026-10",
        date(2026, 10, 1),
        date(2026, 10, 31),
    )
    assert october.fy == "FY2026-27"
    assert october.label == "October 2026"
    assert Month.parse("2027-03").fy == "FY2026-27"
    assert Month.parse("2027-04").fy == "FY2027-28"
    assert Month.parse("2028-02").end == date(2028, 2, 29)
    assert Month(2026, 1).previous() == Month(2025, 12)
    assert Month(2026, 12).next() == Month(2027, 1)
    assert Month.of(date(2026, 10, 26)) == october
    assert book_year("FY2026-27") == "2026-27"
    assert month_label("2026-10") == "October 2026"
    assert month_label("someday") == "someday"


@pytest.mark.parametrize("period", ["2026-13", "2026-00", "26-10", "2026/10", "2026-1x", ""])
def test_a_month_must_look_like_one(period: str) -> None:
    with pytest.raises(ValueError, match=r".+"):
        Month.parse(period)


# The steps a run offers


def run(status: PayrollRunStatus, *, requested_minutes_ago: int = 1) -> PayrollRun:
    computed = status is not PayrollRunStatus.DRAFT
    return PayrollRun(
        period="2026-10",
        fy="FY2026-27",
        status=status,
        computed_by=PREPARER.user_id if computed else None,
        submitted_by=PREPARER.user_id
        if status in (PayrollRunStatus.IN_REVIEW, PayrollRunStatus.FINALIZED)
        else None,
        compute_requested_at=NOW - timedelta(minutes=requested_minutes_ago) if computed else None,
    )


@pytest.mark.parametrize(
    ("status", "preparer", "other_hr"),
    [
        (PayrollRunStatus.DRAFT, [A.COMPUTE], [A.COMPUTE]),
        (PayrollRunStatus.COMPUTING, [], []),
        (PayrollRunStatus.COMPUTED, [A.COMPUTE, A.SUBMIT_REVIEW], [A.COMPUTE, A.SUBMIT_REVIEW]),
        (PayrollRunStatus.IN_REVIEW, [A.REOPEN], [A.FINALIZE, A.REOPEN]),
        (PayrollRunStatus.FINALIZED, [A.MARK_PAID], [A.MARK_PAID]),
        (PayrollRunStatus.PAID, [], []),
    ],
)
def test_a_run_offers_hr_the_steps_of_its_state(
    status: PayrollRunStatus, preparer: list[PayrollAction], other_hr: list[PayrollAction]
) -> None:
    current = run(status)

    assert allowed_actions(PREPARER, current, NOW) == preparer
    assert allowed_actions(OTHER_HR, current, NOW) == other_hr
    assert allowed_actions(ADMIN, current, NOW) == []
    assert allowed_actions(EMPLOYEE, current, NOW) == []


def test_a_compute_stalled_for_over_ten_minutes_may_be_asked_for_again() -> None:
    assert (
        allowed_actions(OTHER_HR, run(PayrollRunStatus.COMPUTING, requested_minutes_ago=10), NOW)
        == []
    )
    assert allowed_actions(
        OTHER_HR, run(PayrollRunStatus.COMPUTING, requested_minutes_ago=11), NOW
    ) == [A.COMPUTE]


# A compute's results


def person(code: str = "EMP-1001") -> Person:
    return Person(
        id=uuid.uuid4(),
        code=code,
        name="Priya Nair",
        title="Software Engineer",
        grade="L3",
        department_id=uuid.uuid4(),
        department_name="Engineering",
        location_id=uuid.uuid4(),
        location_name="Bengaluru",
        state="KA",
        join_date=date(2024, 10, 1),
        exit_date=None,
        bank_masked="XXXXXXXX1234",
        pan_masked="XXXXXX123A",
    )


def payslip(who: Person, structure: StructureInput | None) -> PayslipResult:
    return PayslipResult(
        person=who,
        structure=structure,
        working_days=Decimal(21),
        eligible_days=Decimal(21),
        lop_days=Decimal("1.5"),
        paid_days=Decimal("19.5"),
        monthly_ctc=Decimal("100000.00"),
        gross=Decimal("92857.14"),
        deductions=Decimal("12000.00"),
        net=Decimal("80857.14"),
        employer=Decimal("1800.00"),
        esi_eligible=False,
        tax={"tds": "8000.00", "months_left": 6},
        lines=(
            LineResult(LineKind.EARNING, "BASIC", "Basic", Decimal("46428.57"), {"rate": "0.5"}, 1),
            LineResult(LineKind.DEDUCTION, "TDS", "Income tax", Decimal("8000.00"), {}, 4),
        ),
    )


def results(*payslips: PayslipResult) -> RunResults:
    return RunResults(
        people=len(payslips) + 1,
        payslips=payslips,
        anomalies=(),
        totals=TotalsResult(
            employees=len(payslips),
            gross=Decimal("92857.14"),
            deductions=Decimal("12000.00"),
            net=Decimal("80857.14"),
            employer=Decimal("1800.00"),
            ctc=Decimal("100000.00"),
            lop_days=Decimal("1.5"),
            by_department=[],
            by_component=[],
        ),
        rules_version="FY2026-27+0123456789ab",
    )


def test_payslips_are_written_with_their_lines_and_a_snapshot_of_the_person() -> None:
    structure = StructureInput(uuid.uuid4(), "Standard", Decimal("0.5"), Decimal("0.4"), True)
    who = person()
    ids = iter(uuid.UUID(int=number) for number in range(1, 10))
    run_id = uuid.uuid4()

    payslips, lines = payslip_rows(
        results(payslip(who, structure)),
        run_id=run_id,
        period="2026-10",
        now=NOW,
        new_id=lambda: next(ids),
    )

    (row,) = payslips
    assert row["id"] == uuid.UUID(int=1)
    assert (row["run_id"], row["employee_id"], row["period"]) == (run_id, who.id, "2026-10")
    assert (row["employee_code"], row["employee_name"], row["state"]) == (
        "EMP-1001",
        "Priya Nair",
        "KA",
    )
    assert (row["structure_id"], row["structure_name"]) == (structure.id, "Standard")
    assert row["rules_version"] == "FY2026-27+0123456789ab"
    assert (row["created_at"], row["updated_at"], row["version"]) == (NOW, NOW, 1)
    assert [(line["id"], line["payslip_id"], line["code"]) for line in lines] == [
        (uuid.UUID(int=2), uuid.UUID(int=1), "BASIC"),
        (uuid.UUID(int=3), uuid.UUID(int=1), "TDS"),
    ]
    assert lines[0]["basis"] == {"rate": "0.5"}
    assert lines[1]["sort_order"] == 4


def test_a_payslip_without_a_structure_names_none() -> None:
    payslips, _ = payslip_rows(
        results(payslip(person(), None)),
        run_id=uuid.uuid4(),
        period="2026-10",
        now=NOW,
        new_id=uuid.uuid4,
    )

    assert (payslips[0]["structure_id"], payslips[0]["structure_name"]) == (None, "")


def test_the_totals_row_carries_the_rules_version() -> None:
    run_id = uuid.uuid4()

    row = totals_row(results(payslip(person(), None)), run_id=run_id, now=NOW)

    assert row["run_id"] == run_id
    assert (row["employees"], row["net"], row["lop_days"]) == (
        1,
        Decimal("80857.14"),
        Decimal("1.5"),
    )
    assert row["rules_version"] == "FY2026-27+0123456789ab"
    assert row["created_at"] == NOW


# Anomalies across recomputes

RUN: Final = uuid.uuid4()
PRIYA: Final = uuid.uuid4()
ARJUN: Final = uuid.uuid4()
DECIDER: Final = uuid.uuid4()


def anomaly(
    employee: uuid.UUID,
    rule: AnomalyRule,
    status: AnomalyStatus,
    details: dict[str, str],
    severity: AnomalySeverity = AnomalySeverity.LOW,
) -> PayrollAnomaly:
    accepted = status is AnomalyStatus.ACCEPTED
    return PayrollAnomaly(
        run_id=RUN,
        employee_id=employee,
        rule=rule,
        severity=severity,
        details=details,
        status=status,
        note="Checked with the team lead." if accepted else None,
        decided_by=DECIDER if accepted else None,
        decided_at=NOW if accepted else None,
    )


def raised(
    employee: uuid.UUID,
    rule: AnomalyRule,
    details: dict[str, str],
    severity: AnomalySeverity = AnomalySeverity.LOW,
) -> AnomalyResult:
    return AnomalyResult(employee, rule, severity, details)


def state(row: PayrollAnomaly) -> tuple[Any, ...]:
    return (row.status, row.details, row.note, row.decided_by, row.decided_at)


def test_an_accepted_anomaly_raised_with_the_same_numbers_stays_accepted() -> None:
    kept = anomaly(PRIYA, AnomalyRule.LOP_OVER, AnomalyStatus.ACCEPTED, {"lop_days": "6.0"})
    before = state(kept)

    added = merge_anomalies(RUN, [kept], [raised(PRIYA, AnomalyRule.LOP_OVER, {"lop_days": "6.0"})])

    assert added == []
    assert state(kept) == before


def test_an_accepted_anomaly_raised_with_other_numbers_opens_again() -> None:
    changed = anomaly(PRIYA, AnomalyRule.LOP_OVER, AnomalyStatus.ACCEPTED, {"lop_days": "6.0"})

    merge_anomalies(RUN, [changed], [raised(PRIYA, AnomalyRule.LOP_OVER, {"lop_days": "7.0"})])

    assert state(changed) == (AnomalyStatus.OPEN, {"lop_days": "7.0"}, None, None, None)


def test_an_anomaly_no_longer_raised_is_fixed_and_one_raised_again_opens() -> None:
    gone = anomaly(PRIYA, AnomalyRule.LOP_OVER, AnomalyStatus.ACCEPTED, {"lop_days": "6.0"})
    back = anomaly(ARJUN, AnomalyRule.ESI_FLIP, AnomalyStatus.FIXED, {"esi": "true"})

    added = merge_anomalies(
        RUN,
        [gone, back],
        [
            raised(ARJUN, AnomalyRule.ESI_FLIP, {"esi": "true"}, AnomalySeverity.MEDIUM),
            raised(ARJUN, AnomalyRule.NET_CHANGE, {"net": "1.00"}, AnomalySeverity.MEDIUM),
        ],
    )

    assert state(gone) == (AnomalyStatus.FIXED, {"lop_days": "6.0"}, None, None, None)
    assert state(back) == (AnomalyStatus.OPEN, {"esi": "true"}, None, None, None)
    assert back.severity is AnomalySeverity.MEDIUM
    (new,) = added
    assert (new.run_id, new.employee_id, new.rule, new.status) == (
        RUN,
        ARJUN,
        AnomalyRule.NET_CHANGE,
        AnomalyStatus.OPEN,
    )
    assert (new.note, new.decided_by, new.decided_at) == (None, None, None)


def test_an_open_anomaly_takes_the_new_numbers() -> None:
    still_open = anomaly(PRIYA, AnomalyRule.TDS_JUMP, AnomalyStatus.OPEN, {"tds": "100.00"})

    merge_anomalies(RUN, [still_open], [raised(PRIYA, AnomalyRule.TDS_JUMP, {"tds": "200.00"})])

    assert state(still_open) == (AnomalyStatus.OPEN, {"tds": "200.00"}, None, None, None)


# Failures


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("SELECT 1", {}, Exception("server closed the connection")),
        InterfaceError("SELECT 1", {}, Exception("connection already closed")),
        PoolTimeoutError("QueuePool limit reached"),
        ConnectionRefusedError("refused"),
        TimeoutError(),
    ],
)
def test_an_unreachable_database_is_an_outage(error: Exception) -> None:
    assert outage(error)


@pytest.mark.parametrize(
    "error",
    [
        DataError("INSERT", {}, Exception("numeric field overflow")),
        IntegrityError("INSERT", {}, Exception("check constraint")),
        ComputeDataError("No default structure."),
        ValueError("bad"),
    ],
)
def test_bad_data_is_not_an_outage(error: Exception) -> None:
    assert not outage(error)


def test_only_the_computes_own_reasons_are_shown_to_hr() -> None:
    assert failure_reason(ComputeDataError("No default structure.")) == "No default structure."
    assert failure_reason(ComputeDataError("x" * 600)) == "x" * LAST_ERROR_LENGTH
    hidden = failure_reason(DataError("INSERT ... VALUES ('secret')", {}, Exception("overflow")))
    assert "secret" not in hidden
    assert "DataError" in hidden


@pytest.mark.parametrize(
    ("account", "masked"),
    [("123456789", "XXXXXXXX6789"), ("123456789012345678", "XXXXXXXX5678")],
)
def test_an_account_number_keeps_only_its_last_four_digits(account: str, masked: str) -> None:
    assert mask_account(account) == masked
