"""The pure engine computes a month for 1,000 people in under a second.

Each person goes through what the compute job runs in memory: their days, their payslip and the
checks on it; then the run's totals. The month is September 2026 under the rules the package
ships, when the PF wage ceiling changes mid-month. People differ in pay, state, loss of pay,
joining dates and pay revisions, so every branch of the engine is timed.
"""

import random
import time
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from testkit.timing import budget
from verve.core.workdays import dates_between, is_weekend
from verve.modules.payroll.engine.anomalies import detect_anomalies
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.payslip import compute_payslip
from verve.modules.payroll.engine.split import pay_segments
from verve.modules.payroll.engine.summary import summarise_run
from verve.modules.payroll.engine.types import (
    EmployeeFacts,
    PayRevision,
    PaySegment,
    Period,
    PreviousPayslip,
    RunSummary,
    Structure,
    TaxToDate,
)
from verve.modules.payroll.rules import default_rules_dir, read_rules_file
from verve.modules.time.models import AttendanceStatus

RULES: Final = read_rules_file(default_rules_dir() / "FY2026-27.yaml")
PEOPLE: Final = 1000
RUNS: Final = 5
BUDGET_SECONDS: Final = 1.0
SEPTEMBER: Final = Period(2026, 9)
AS_OF: Final = date(2026, 9, 25)
WORKING: Final = tuple(
    day for day in dates_between(SEPTEMBER.start, SEPTEMBER.end) if not is_weekend(day)
)
STANDARD: Final = Structure(uuid.UUID(int=1), "Standard", Decimal("0.5"), Decimal("0.4"), True)
STATES: Final = ("KA", "MH", "HR")


@dataclass(frozen=True)
class Person:
    facts: EmployeeFacts
    segments: tuple[PaySegment, ...]
    attendance: dict[date, AttendanceStatus]
    unpaid_leave: dict[date, Decimal]
    tax_to_date: TaxToDate


def people(count: int) -> list[Person]:
    chooser = random.Random(2026)
    crowd = []
    for number in range(count):
        joined = date(2026, 9, 14) if number % 25 == 0 else date(2024, 1, 1)
        facts = EmployeeFacts(
            uuid.UUID(int=number + 100),
            uuid.UUID(int=number % 8),
            STATES[number % len(STATES)],
            joined,
            date(2026, 9, 18) if number % 40 == 1 else None,
            number % 50 != 7,
        )
        annual = Decimal(chooser.randrange(300_000, 9_000_000, 1_000))
        revisions = [PayRevision(joined, annual, STANDARD)]
        if number % 10 == 3:
            revisions.append(PayRevision(date(2026, 9, 17), annual * Decimal("1.1"), STANDARD))
        absent = set(chooser.sample(WORKING, chooser.choice((0, 0, 0, 1, 2))))
        unpaid = {day: Decimal("0.5") for day in chooser.sample(WORKING, chooser.choice((0, 0, 1)))}
        attendance = {
            day: AttendanceStatus.PRESENT for day in WORKING if day < AS_OF and day not in absent
        }
        paid_so_far = annual / 2
        tax_to_date = TaxToDate(
            paid_so_far,
            (paid_so_far / 10).quantize(Decimal(1)),
            PreviousPayslip(Period(2026, 8), annual / 13, annual / 120, False),
            False,
        )
        crowd.append(
            Person(facts, pay_segments(revisions, SEPTEMBER), attendance, unpaid, tax_to_date)
        )
    return crowd


def compute_run(crowd: list[Person]) -> RunSummary:
    payslips = []
    for person in crowd:
        summary = summarise_attendance(
            period=SEPTEMBER,
            as_of=AS_OF,
            join_date=person.facts.join_date,
            exit_date=person.facts.exit_date,
            working_dates=WORKING,
            attendance=person.attendance,
            unpaid_leave=person.unpaid_leave,
            leave_dates=set(person.unpaid_leave),
            rules=RULES,
        )
        payslip = compute_payslip(
            person.facts,
            person.segments,
            SEPTEMBER,
            summary,
            RULES,
            tax_to_date=person.tax_to_date,
        )
        detect_anomalies(
            payslip,
            error=None,
            previous=person.tax_to_date.previous,
            comp_changed=len(person.segments) > 1,
            attendance=summary,
            has_bank=person.facts.has_bank,
            rules=RULES,
        )
        payslips.append(payslip)
    return summarise_run(
        payslips, {person.facts.id: person.facts.department_id for person in crowd}
    )


def test_a_thousand_payslips_take_under_a_second() -> None:
    crowd = people(PEOPLE)
    timings = []
    for _ in range(RUNS):
        started = time.perf_counter()
        summary = compute_run(crowd)
        timings.append(time.perf_counter() - started)

    assert summary.employees == PEOPLE
    assert min(timings) < budget(BUDGET_SECONDS)
