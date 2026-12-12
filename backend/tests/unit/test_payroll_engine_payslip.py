"""Whole payslips on the fixture's made-up rules, worked by hand.

October 2026: 21 working days (a holiday on the 2nd), computed on the 26th. The Standard
structure pays basic at 50% of the monthly CTC and HRA at 40% of basic, with the employer's
provident fund inside the CTC.
"""

import uuid
from collections.abc import Collection, Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest

from verve.core.workdays import dates_between, is_weekend
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.payslip import compute_payslip
from verve.modules.payroll.engine.split import pay_segments
from verve.modules.payroll.engine.types import (
    AttendanceSummary,
    EmployeeFacts,
    Line,
    LineCode,
    LineKind,
    PayRevision,
    PayrollInputError,
    Payslip,
    Period,
    Structure,
    TaxToDate,
)
from verve.modules.payroll.rules import read_rules_file
from verve.modules.time.models import AttendanceStatus

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
STANDARD: Final = Structure(uuid.UUID(int=1), "Standard", Decimal("0.5"), Decimal("0.4"), True)
OCTOBER: Final = Period(2026, 10)
HOLIDAY: Final = date(2026, 10, 2)
WORKING: Final = tuple(
    day
    for day in dates_between(OCTOBER.start, OCTOBER.end)
    if not is_weekend(day) and day != HOLIDAY
)
AS_OF: Final = date(2026, 10, 26)
LONG_AGO: Final = date(2024, 1, 1)
REVISED: Final = date(2026, 10, 16)
NOTHING_YET: Final = TaxToDate(Decimal(0), Decimal(0), None, None)
YEAR_SO_FAR: Final = TaxToDate(Decimal("900000.00"), Decimal("60000.00"), None, None)


def person(state: str = "KA", join: date = LONG_AGO, exit_on: date | None = None) -> EmployeeFacts:
    return EmployeeFacts(uuid.UUID(int=10), uuid.UUID(int=20), state, join, exit_on, True)


def month_of(
    who: EmployeeFacts,
    *,
    absent: Collection[date] = (),
    unpaid: Mapping[date, str] | None = None,
) -> AttendanceSummary:
    unpaid_leave = {day: Decimal(days) for day, days in (unpaid or {}).items()}
    return summarise_attendance(
        period=OCTOBER,
        as_of=AS_OF,
        join_date=who.join_date,
        exit_date=who.exit_date,
        working_dates=WORKING,
        attendance={
            day: AttendanceStatus.PRESENT for day in WORKING if day < AS_OF and day not in absent
        },
        unpaid_leave=unpaid_leave,
        leave_dates=set(unpaid_leave),
        rules=RULES,
    )


def compute(
    who: EmployeeFacts,
    revisions: Collection[PayRevision],
    summary: AttendanceSummary,
    tax_to_date: TaxToDate = YEAR_SO_FAR,
) -> Payslip:
    segments = pay_segments(list(revisions), OCTOBER)
    return compute_payslip(who, segments, OCTOBER, summary, RULES, tax_to_date=tax_to_date)


def ctc(amount: str, start: date = LONG_AGO) -> PayRevision:
    return PayRevision(start, Decimal(amount), STANDARD)


def amounts(lines: Collection[Line]) -> dict[str, str]:
    return {line.code.value: str(line.amount) for line in lines}


def test_a_month_with_half_a_day_of_unpaid_leave() -> None:
    who = person()
    summary = month_of(who, unpaid={date(2026, 10, 5): "0.5"})

    payslip = compute(who, [ctc("1800000")], summary)

    # Earnings: 20.5 of 21 days of 75,000, 30,000 and 43,000. PF on the 20,000 ceiling;
    # professional tax 150 above 20,000; TDS (2,08,839 - 60,000) / 6 -> 24,807.
    assert amounts(payslip.earnings) == {
        "BASIC": "73214.29",
        "HRA": "29285.71",
        "SPECIAL": "41976.19",
    }
    assert amounts(payslip.deductions) == {"PF_EE": "2000.00", "PT": "150.00", "TDS": "24807.00"}
    assert amounts(payslip.employer) == {"PF_ER": "2000.00"}
    assert payslip.gross == Decimal("144476.19")
    assert payslip.total_deductions == Decimal("26957.00")
    assert payslip.net == Decimal("117519.19")
    assert payslip.employer_total == Decimal("2000.00")
    assert payslip.monthly_ctc == Decimal("150000.00")
    # Out of the CTC: gross pay and the employer's PF. Half a day of the 1,48,000 full-month
    # gross, 3,523.81, was not paid.
    assert payslip.ctc == Decimal("146476.19")
    assert (payslip.working_days, payslip.eligible_days) == (Decimal(21), Decimal(21))
    assert (payslip.lop_days, payslip.paid_days) == (Decimal("0.5"), Decimal("20.5"))
    assert payslip.esi_eligible is False
    assert payslip.tax.annual_tax == Decimal("208839.00")
    assert payslip.tax.tds == Decimal("24807.00")
    assert payslip.rules_version == RULES.version
    assert payslip.employee_id == who.id
    assert payslip.period == OCTOBER


def test_lines_carry_their_kind_label_and_basis() -> None:
    who = person()
    payslip = compute(who, [ctc("1800000")], month_of(who))

    kinds = {line.code: line.kind for line in payslip.lines}
    tds = next(line for line in payslip.deductions if line.code == LineCode.TDS)

    assert kinds[LineCode.BASIC] is LineKind.EARNING
    assert kinds[LineCode.PT] is LineKind.DEDUCTION
    assert kinds[LineCode.PF_ER] is LineKind.EMPLOYER
    assert all(line.label == RULES.labels[line.code] for line in payslip.lines)
    assert all(
        list(line.basis)[:5] == ["rate", "base", "cap", "rounding", "source"]
        for line in payslip.lines
    )
    assert tds.basis["section"] == "Fixture salary deduction"
    assert tds.basis["months_left"] == 6


def test_a_low_earner_pays_state_insurance_and_no_tax() -> None:
    who = person()

    payslip = compute(who, [ctc("300000")], month_of(who), NOTHING_YET)

    # 25,000 a month: basic 12,500, HRA 5,000, special 6,250 (gross 23,750 after PF of
    # 1,250 inside the CTC). ESI 1% of 23,750 = 237.50 -> 238 and 3% = 712.50 -> 713.
    # Projected 1,42,500 a year: nothing above the nil slab after the standard deduction.
    assert amounts(payslip.deductions) == {
        "PF_EE": "1250.00",
        "ESI_EE": "238.00",
        "PT": "150.00",
        "TDS": "0.00",
    }
    assert amounts(payslip.employer) == {"PF_ER": "1250.00", "ESI_ER": "713.00"}
    assert payslip.net == Decimal("22112.00")
    assert payslip.employer_total == Decimal("1963.00")
    assert payslip.esi_eligible is True


def test_the_ctc_pays_the_employer_s_pf_and_esi_is_paid_on_top() -> None:
    who = person()

    payslip = compute(who, [ctc("300000")], month_of(who), NOTHING_YET)

    pf, esi = payslip.employer
    # Gross 23,750 and the employer's PF of 1,250 make up the monthly CTC of 25,000; the
    # employer's ESI of 713 is paid on top of it.
    assert (pf.code, pf.basis["in_ctc"], pf.in_ctc) == (LineCode.PF_ER, True, True)
    assert (esi.code, esi.basis["in_ctc"], esi.in_ctc) == (LineCode.ESI_ER, False, False)
    assert payslip.ctc == payslip.monthly_ctc == Decimal("25000.00")
    assert payslip.gross + payslip.employer_total - payslip.ctc == Decimal("713.00")


def test_a_structure_that_pays_the_pf_on_top_of_the_ctc_says_so_on_its_line() -> None:
    who = person()
    on_top = Structure(uuid.UUID(int=2), "PF on top", Decimal("0.5"), Decimal("0.4"), False)
    segments = pay_segments([PayRevision(LONG_AGO, Decimal(300000), on_top)], OCTOBER)

    payslip = compute_payslip(who, segments, OCTOBER, month_of(who), RULES, tax_to_date=NOTHING_YET)

    # The whole 25,000 is gross pay; the employer's PF of 1,250 and ESI of 750 are on top.
    assert amounts(payslip.employer) == {"PF_ER": "1250.00", "ESI_ER": "750.00"}
    assert [line.basis["in_ctc"] for line in payslip.employer] == [False, False]
    assert payslip.ctc == payslip.gross == Decimal("25000.00")


def test_deductions_never_take_more_than_the_pay_left() -> None:
    who = person()
    unpaid = {day: "1" for day in WORKING if day != WORKING[0]}

    payslip = compute(who, [ctc("1800000")], month_of(who, unpaid=unpaid))

    # One day paid of 21: gross 3,571.43 + 1,428.57 + 2,047.62 = 7,047.62; PF 357; PT 0.
    # TDS would be (1,79,978 - 60,000) / 6 = 19,996; only the 6,690.62 left is taken.
    tds = next(line for line in payslip.deductions if line.code == LineCode.TDS)
    assert payslip.gross == Decimal("7047.62")
    assert amounts(payslip.deductions) == {"PF_EE": "357.00", "PT": "0.00", "TDS": "6690.62"}
    assert payslip.net == Decimal("0.00")
    assert tds.basis["computed"] == "19996.00"
    assert tds.basis["limited_by_pay"] is True
    assert tds.basis["base"] == "119978.00"
    assert payslip.tax.tds == Decimal("6690.62")


def test_a_revision_mid_month_with_loss_of_pay_on_both_sides() -> None:
    who = person()
    summary = month_of(who, absent=[date(2026, 10, 6)], unpaid={date(2026, 10, 20): "0.5"})

    payslip = compute(who, [ctc("1800000"), ctc("2400000", REVISED)], summary)

    # 9 days at 18,00,000 and 10.5 at 24,00,000. The projection counts the new full-month
    # gross (1,98,000) for the 5 months to come: 9,00,000 + 1,62,428.57 + 9,90,000 =
    # 20,52,428.57 -> 20,12,420 taxable; tax 2,53,105 + cess 12,655.25 -> 2,65,760;
    # TDS (2,65,760 - 60,000) / 6 = 34,293.33 -> 34,293.
    assert amounts(payslip.earnings) == {
        "BASIC": "82142.86",
        "HRA": "32857.14",
        "SPECIAL": "47428.57",
    }
    assert payslip.gross == Decimal("162428.57")
    assert payslip.monthly_ctc == Decimal("200000.00")
    assert payslip.tax.projected_income == Decimal("2052428.57")
    assert payslip.tax.tds == Decimal("34293.00")
    assert payslip.net == Decimal("125985.57")
    assert payslip.lop_days == Decimal("1.5")


def test_a_joiner_mid_month_is_paid_from_their_first_day() -> None:
    joined = date(2026, 10, 12)
    who = person(join=joined)

    payslip = compute(who, [ctc("1800000", joined)], month_of(who), NOTHING_YET)

    # 15 of 21 days; the projection (8,45,714.29) stays under the rebate limit.
    assert amounts(payslip.earnings) == {
        "BASIC": "53571.43",
        "HRA": "21428.57",
        "SPECIAL": "30714.29",
    }
    assert payslip.eligible_days == Decimal(15)
    assert payslip.tax.rebate == Decimal("30571.00")
    assert payslip.tax.tds == Decimal("0.00")
    assert payslip.net == Decimal("103564.29")


def test_a_leaver_s_last_month_has_no_months_after_it() -> None:
    who = person(exit_on=date(2026, 10, 15))

    payslip = compute(who, [ctc("1800000")], month_of(who))

    # 10 of 21 days. The year comes to 9,70,476.19: under the rebate limit, so no tax, and
    # nothing is deducted though 60,000 was before.
    assert payslip.gross == Decimal("70476.19")
    assert payslip.tax.months_left == 1
    assert payslip.tax.annual_tax == Decimal("0.00")
    assert payslip.tax.tds == Decimal("0.00")
    assert payslip.net == Decimal("68326.19")


def test_a_state_without_rules_is_refused_naming_the_person() -> None:
    who = person(state="TN")

    with pytest.raises(PayrollInputError) as raised:
        compute(who, [ctc("1800000")], month_of(who))

    assert raised.value.code == "unknown-state"
    assert raised.value.employee_id == who.id


def test_no_pay_revision_is_refused_naming_the_person() -> None:
    who = person()

    with pytest.raises(PayrollInputError) as raised:
        compute(who, [], month_of(who))

    assert raised.value.code == "no-pay"
    assert raised.value.employee_id == who.id


def test_computing_again_gives_the_same_payslip() -> None:
    who = person()
    summary = month_of(who, unpaid={date(2026, 10, 5): "0.5"})

    assert compute(who, [ctc("1800000")], summary) == compute(who, [ctc("1800000")], summary)


def test_rules_for_another_year_are_refused_naming_the_person() -> None:
    who = person()
    april = Period(2027, 4)

    with pytest.raises(PayrollInputError) as raised:
        compute_payslip(
            who,
            pay_segments([ctc("1800000")], april),
            april,
            month_of(who),
            RULES,
            tax_to_date=NOTHING_YET,
        )

    assert raised.value.code == "rules-year"
    assert raised.value.message == "The payroll rules are for FY2026-27, not for 2027-04."
    assert raised.value.employee_id == who.id


def test_a_state_that_levies_no_professional_tax_has_no_pt_line() -> None:
    states = dict(RULES.professional_tax.states)
    states["HR"] = states["HR"].model_copy(update={"levied": False, "includes": None, "slabs": ()})
    rules = RULES.model_copy(
        update={"professional_tax": RULES.professional_tax.model_copy(update={"states": states})}
    )
    who = person(state="HR")
    segments = pay_segments([ctc("1800000")], OCTOBER)

    payslip = compute_payslip(who, segments, OCTOBER, month_of(who), rules, tax_to_date=YEAR_SO_FAR)

    # A full month, 1,48,000 gross: 9,00,000 + 1,48,000 + 5 x 1,48,000 - 40,000 = 17,48,000
    # taxable; tax 1,99,600 + cess 9,980 = 2,09,580; TDS (2,09,580 - 60,000) / 6 = 24,930.
    assert amounts(payslip.deductions) == {"PF_EE": "2000.00", "TDS": "24930.00"}
    assert payslip.net == Decimal("121070.00")


def test_any_pay_of_the_month_within_the_insurance_ceiling_covers_the_whole_month() -> None:
    who = person()

    payslip = compute(who, [ctc("360000"), ctc("480000", REVISED)], month_of(who), NOTHING_YET)

    # Full-month ESI wages 28,500 before the 16th (within 30,000) and 38,000 from it. Both
    # shares are charged on the month's earned gross: 10 days of the first pay and 11 of the
    # second come to 17,619.05 + 7,047.62 + 8,809.52 = 33,476.19; 1% -> 335 and 3% -> 1,005.
    insurance = next(line for line in payslip.deductions if line.code == LineCode.ESI_EE)
    assert payslip.gross == Decimal("33476.19")
    assert payslip.esi_eligible is True
    assert amounts(payslip.employer) == {"PF_ER": "1762.00", "ESI_ER": "1005.00"}
    assert insurance.amount == Decimal("335.00")
    assert insurance.basis["eligibility"] == {
        "tested": "contractual",
        "wage": "28500.00",
        "ceiling": "30000.00",
        "covered_earlier_in_period": False,
    }
