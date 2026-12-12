"""The compute's side of the pay engine, on inputs built by hand and the rules the package ships.

These tests check what the adapter does around the engine: which structure splits each pay
revision, who is refused, what each row stores (lines numbered within their kind, bases and tax
as text), the run's totals, and which earlier months a compute reads. The engine's arithmetic
has tests of its own.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Final

import pytest

from verve.modules.payroll.calculate import NO_DEFAULT_STRUCTURE, history_start, prepare
from verve.modules.payroll.engine.records import TAX_AMOUNTS
from verve.modules.payroll.inputs import (
    Person,
    Revision,
    RunInputs,
    StructureInput,
    working_dates_of,
)
from verve.modules.payroll.models import AnomalyRule, AnomalySeverity, LineKind
from verve.modules.payroll.periods import Month
from verve.modules.payroll.results import ComputeDataError, PayslipResult
from verve.modules.payroll.rules import Rules, default_rules_dir, load_rules_dir

OCTOBER: Final = Month(2026, 10)
RULES: Final = load_rules_dir(default_rules_dir()).get("2026-27")
STANDARD: Final = StructureInput(
    uuid.uuid4(), "Standard", Decimal("0.5000"), Decimal("0.4000"), True
)
LEAN: Final = StructureInput(uuid.uuid4(), "Lean", Decimal("0.6000"), Decimal("0.3000"), False)
ENGINEERING: Final = uuid.uuid4()
FINANCE: Final = uuid.uuid4()
BENGALURU: Final = uuid.uuid4()
PUNE: Final = uuid.uuid4()


def rules() -> Rules:
    assert RULES is not None, "the package's rules must cover FY2026-27"
    return RULES


def person(code: str, name: str, *, office: uuid.UUID = BENGALURU, bank: bool = True) -> Person:
    in_pune = office == PUNE
    return Person(
        id=uuid.uuid4(),
        code=code,
        name=name,
        title="Engineer",
        grade="L3",
        department_id=FINANCE if in_pune else ENGINEERING,
        department_name="Finance" if in_pune else "Engineering",
        location_id=office,
        location_name="Pune" if in_pune else "Bengaluru",
        state="MH" if in_pune else "KA",
        join_date=date(2024, 4, 1),
        exit_date=None,
        bank_masked="XXXXXXXX1234" if bank else None,
        pan_masked="XXXXXX123A",
    )


PRIYA: Final = person("EMP-1001", "Priya Nair")
ARJUN: Final = person("EMP-1002", "Arjun Mehta", office=PUNE)
KIRAN: Final = person("EMP-1003", "Kiran Rao")
DEV: Final = person("EMP-1004", "Dev Shah", bank=False)


def inputs(
    *revisions: tuple[Person, Revision], default: StructureInput | None = STANDARD
) -> RunInputs:
    """October's inputs for everyone above; nobody absent, as computed on its first day."""
    days_off = {date(2026, 10, 2)}
    by_person: dict[uuid.UUID, tuple[Revision, ...]] = {}
    for who, revision in revisions:
        by_person[who.id] = (*by_person.get(who.id, ()), revision)
    return RunInputs(
        month=OCTOBER,
        as_of=OCTOBER.start,
        people=(PRIYA, ARJUN, KIRAN, DEV),
        revisions=by_person,
        structures={STANDARD.id: STANDARD, LEAN.id: LEAN},
        default_structure=default,
        working_dates={
            BENGALURU: working_dates_of(OCTOBER, days_off),
            PUNE: working_dates_of(OCTOBER, days_off),
        },
        attendance={},
        unpaid_leave={},
        leave_dates={},
        earlier={},
    )


PAY: Final = (
    (PRIYA, Revision(date(2024, 4, 1), Decimal("1800000.00"), None)),
    (ARJUN, Revision(date(2025, 4, 1), Decimal("2400000.00"), LEAN.id)),
    (DEV, Revision(date(2024, 4, 1), Decimal("600000.00"), None)),
)


def paid(pay: PayslipResult | None) -> PayslipResult:
    assert pay is not None
    return pay


def test_each_revision_is_split_by_its_own_structure_or_else_the_default() -> None:
    calculator = prepare(inputs(*PAY), rules())

    priya = paid(calculator.pay(PRIYA).payslip)
    arjun = paid(calculator.pay(ARJUN).payslip)

    assert (priya.structure, arjun.structure) == (STANDARD, LEAN)
    basic = {payslip.person.code: payslip.lines[0] for payslip in (priya, arjun)}
    assert basic["EMP-1001"].code == "BASIC"
    assert basic["EMP-1001"].basis["rate"] == "0.5000"
    assert basic["EMP-1002"].basis["rate"] == "0.6000"
    assert calculator.rules_version == rules().version


def test_a_payslip_is_stored_as_text_with_its_lines_numbered_within_their_kind() -> None:
    pay = prepare(inputs(*PAY), rules()).pay(PRIYA)

    payslip = paid(pay.payslip)
    assert pay.anomalies == ()
    assert payslip.working_days == payslip.eligible_days == payslip.paid_days == Decimal(21)
    assert payslip.monthly_ctc == Decimal("150000.00")
    kinds = [(line.kind, line.code, line.sort_order) for line in payslip.lines]
    assert kinds[:3] == [
        (LineKind.EARNING, "BASIC", 1),
        (LineKind.EARNING, "HRA", 2),
        (LineKind.EARNING, "SPECIAL", 3),
    ]
    for kind in LineKind:
        orders = [order for line_kind, _, order in kinds if line_kind is kind]
        assert orders == list(range(1, len(orders) + 1))
    assert all(isinstance(value, str) for line in payslip.lines for value in line.basis.values())
    employer_pf = next(line for line in payslip.lines if line.code == "PF_ER")
    assert employer_pf.basis["in_ctc"] == "true"
    assert set(payslip.tax) == {*TAX_AMOUNTS, "months_left"}
    assert payslip.tax["months_left"] == 6
    earnings = sum(line.amount for line in payslip.lines if line.kind is LineKind.EARNING)
    deductions = sum(line.amount for line in payslip.lines if line.kind is LineKind.DEDUCTION)
    assert (payslip.gross, payslip.deductions) == (earnings, deductions)
    assert payslip.net == payslip.gross - payslip.deductions


def test_someone_without_pay_gets_a_compute_error_and_no_payslip() -> None:
    pay = prepare(inputs(*PAY), rules()).pay(KIRAN)

    assert pay.payslip is None
    (refused,) = pay.anomalies
    assert (refused.employee_id, refused.rule, refused.severity) == (
        KIRAN.id,
        AnomalyRule.COMPUTE_ERROR,
        AnomalySeverity.HIGH,
    )
    assert refused.details["code"] == "no-pay"
    assert refused.details["message"]


def test_no_bank_account_on_record_is_a_high_anomaly() -> None:
    pay = prepare(inputs(*PAY), rules()).pay(DEV)

    assert pay.payslip is not None
    assert [(anomaly.rule, anomaly.severity) for anomaly in pay.anomalies] == [
        (AnomalyRule.MISSING_BANK, AnomalySeverity.HIGH)
    ]


def test_the_totals_add_up_the_payslips_by_department_and_by_line() -> None:
    calculator = prepare(inputs(*PAY), rules())
    payslips = [calculator.pay(someone).payslip for someone in (PRIYA, ARJUN, KIRAN, DEV)]

    totals = calculator.totals()

    made = [payslip for payslip in payslips if payslip is not None]
    assert totals.employees == len(made) == 3
    assert totals.gross == sum(payslip.gross for payslip in made)
    assert totals.net == sum(payslip.net for payslip in made)
    assert totals.employer == sum(payslip.employer for payslip in made)
    # Arjun's structure pays the employer's provident fund on top of the CTC.
    inside = sum(
        line.amount
        for payslip in made
        if payslip.structure == STANDARD
        for line in payslip.lines
        if line.code == "PF_ER"
    )
    assert totals.ctc == totals.gross + inside
    assert [item["department_name"] for item in totals.by_department] == [
        "Engineering",
        "Finance",
    ]
    assert [item["employees"] for item in totals.by_department] == [2, 1]
    assert all(isinstance(item["gross"], str) for item in totals.by_department)
    codes = [(item["kind"], item["code"]) for item in totals.by_component]
    assert codes[:3] == [("earning", "BASIC"), ("earning", "HRA"), ("earning", "SPECIAL")]
    assert codes[-1][0] == "employer"


def test_revisions_without_a_structure_need_a_default_one() -> None:
    with pytest.raises(ComputeDataError, match=NO_DEFAULT_STRUCTURE):
        prepare(inputs(*PAY, default=None), rules())

    named = (ARJUN, Revision(date(2025, 4, 1), Decimal("2400000.00"), LEAN.id))
    assert prepare(inputs(named, default=None), rules()).pay(ARJUN).payslip is not None


@pytest.mark.parametrize(
    ("month", "first"),
    [
        (Month(2026, 10), Month(2026, 4)),
        (Month(2026, 4), Month(2026, 3)),
        (Month(2027, 3), Month(2026, 4)),
    ],
)
def test_a_compute_reads_the_year_so_far_and_last_month(month: Month, first: Month) -> None:
    assert history_start(month, rules()) == first
