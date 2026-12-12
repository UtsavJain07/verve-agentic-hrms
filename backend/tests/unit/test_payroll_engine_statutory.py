"""Statutory contributions on the fixture's made-up rules.

Provident fund: 10% each of basic up to 20,000, to the rupee half up, the employer's split 6%
pension and 4% provident fund. State insurance: 1% and 3% of gross, to the rupee up, for gross
up to 30,000 (contractual), periods from April and October. Professional tax by state, each slab
holding its top. Some tests change one rule, such as a ceiling that rises on 17 September.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest

from verve.modules.payroll.engine.statutory import (
    CeilingPart,
    Insurance,
    ceiling_on,
    ceiling_parts,
    contribution_period,
    employer_pf_in_ctc,
    employer_pf_on,
    line_basis,
    pf_wage,
    professional_tax,
    provident_fund,
    pt_amount,
    state_insurance,
    wages_of,
)
from verve.modules.payroll.engine.types import LineCode, PayrollInputError, Period, TaxToDate
from verve.modules.payroll.rules import (
    Ceiling,
    EmployerPf,
    Rounding,
    Rules,
    SplitPart,
    StateProfessionalTax,
    read_rules_file,
)

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
SEPTEMBER: Final = Period(2026, 9)
OCTOBER: Final = Period(2026, 10)
FEBRUARY: Final = Period(2027, 2)
PF_ROUNDING: Final = {"step": "1", "mode": "half_up"}
ESI_ROUNDING: Final = {"step": "1", "mode": "up"}
NOTHING_YET: Final = TaxToDate(Decimal(0), Decimal(0), None, None)
COVERED_BEFORE: Final = TaxToDate(Decimal(0), Decimal(0), None, esi_period_eligible=True)
OCTOBER_CEILING: Final = [
    {
        "from": "2026-10-01",
        "to": "2026-10-31",
        "days": 31,
        "ceiling": "20000.00",
        "source": "fixture_pf",
    }
]


def pay(basic: str, hra: str = "0", special: str = "0") -> dict[str, Decimal]:
    return {
        LineCode.BASIC: Decimal(basic),
        LineCode.HRA: Decimal(hra),
        LineCode.SPECIAL: Decimal(special),
    }


def ceiling(starts: date, amount: str) -> Ceiling:
    return Ceiling.model_validate({"from": starts, "amount": amount, "source": "fixture_pf"})


def with_pf(**changes: object) -> Rules:
    return RULES.model_copy(update={"pf": RULES.pf.model_copy(update=changes)})


def with_esi(**changes: object) -> Rules:
    return RULES.model_copy(update={"esi": RULES.esi.model_copy(update=changes)})


def with_state(state: str, **changes: object) -> Rules:
    states = dict(RULES.professional_tax.states)
    states[state] = states[state].model_copy(update=changes)
    return RULES.model_copy(
        update={"professional_tax": RULES.professional_tax.model_copy(update={"states": states})}
    )


# The ceiling rises from 20,000 to 30,000 on 17 September: 16 days at one, 14 at the other.
RISING: Final = with_pf(
    wage_ceiling=(ceiling(date(2026, 4, 1), "20000.00"), ceiling(date(2026, 9, 17), "30000.00"))
)


# Provident fund


def test_pf_above_the_ceiling_is_charged_on_the_ceiling() -> None:
    employee, employer = provident_fund(pay("73214.29", "29285.71", "41976.19"), OCTOBER, RULES)

    assert employee.amount == employer.amount == Decimal("2000.00")
    assert employee.basis == {
        "rate": "0.10",
        "base": "20000.00",
        "cap": "20000.00",
        "rounding": PF_ROUNDING,
        "source": "fixture_pf",
        "wage": "73214.29",
        "month_days": 31,
        "ceilings": OCTOBER_CEILING,
    }
    assert employer.basis == {
        "rate": "0.10",
        "base": "20000.00",
        "cap": "20000.00",
        "rounding": PF_ROUNDING,
        "source": "fixture_pf",
        "wage": "73214.29",
        "month_days": 31,
        "ceilings": OCTOBER_CEILING,
        "split": [
            {"name": "pension", "rate": "0.06", "amount": "1200.00"},
            {"name": "provident_fund", "rate": "0.04", "amount": "800.00"},
        ],
    }


def test_pf_below_the_ceiling_rounds_to_the_rupee_and_the_split_s_last_part_takes_the_rest() -> (
    None
):
    employee, employer = provident_fund(pay("12345.67"), OCTOBER, RULES)

    # 10% of 12,345.67 = 1,234.567 -> 1,235; pension 6% = 740.7402 -> 741; the rest 494.
    assert employee.amount == employer.amount == Decimal("1235.00")
    assert employer.basis["base"] == "12345.67"
    assert employer.basis["split"] == [
        {"name": "pension", "rate": "0.06", "amount": "741.00"},
        {"name": "provident_fund", "rate": "0.04", "amount": "494.00"},
    ]


def test_pf_without_a_cap_for_all_is_charged_on_the_whole_wage() -> None:
    employee, employer = provident_fund(pay("73214.29"), OCTOBER, with_pf(cap_for_all=False))

    assert employee.amount == employer.amount == Decimal("7321.00")
    assert employee.basis["base"] == "73214.29"
    assert employee.basis["cap"] is None
    assert "ceilings" not in employee.basis
    assert "month_days" not in employee.basis


def test_pf_without_a_split_or_a_note_records_neither() -> None:
    rules = with_pf(employer=EmployerPf(rate=Decimal("0.10")))

    _, employer = provident_fund(pay("12500"), OCTOBER, rules)

    assert "split" not in employer.basis
    assert "note" not in employer.basis


def test_the_employer_s_note_is_recorded_on_its_line_only() -> None:
    note = "Pension and provident fund together"
    rules = with_pf(employer=EmployerPf(rate=Decimal("0.10"), note=note))

    employee, employer = provident_fund(pay("12500"), OCTOBER, rules)

    assert employer.basis["note"] == note
    assert "note" not in employee.basis


def test_a_split_part_never_takes_more_than_is_left() -> None:
    three = EmployerPf(
        rate=Decimal("0.10"),
        split=(
            SplitPart(name="first", rate=Decimal("0.04")),
            SplitPart(name="second", rate=Decimal("0.03")),
            SplitPart(name="third", rate=Decimal("0.03")),
        ),
    )
    rules = with_pf(employer=three, rounding=Rounding(step=Decimal(1), mode="up"))

    _, employer = provident_fund(pay("5"), OCTOBER, rules)

    # 0.50 rounds up to 1; the first part's 0.20 rounds up to 1 and takes it all.
    assert employer.amount == Decimal("1.00")
    assert [part["amount"] for part in employer.basis["split"]] == ["1.00", "0.00", "0.00"]


def test_pf_wages_sum_the_listed_earnings() -> None:
    assert wages_of({LineCode.BASIC: Decimal(10)}, ("BASIC", "HRA")) == Decimal(10)


# Ceilings by date, and the day split of a month whose ceiling changes


def test_a_month_under_one_ceiling_has_one_part() -> None:
    assert ceiling_parts(OCTOBER, RISING) == (
        CeilingPart(date(2026, 10, 1), date(2026, 10, 31), Decimal("30000.00"), "fixture_pf"),
    )


def test_a_month_whose_ceiling_changes_is_split_at_the_change() -> None:
    parts = ceiling_parts(SEPTEMBER, RISING)

    assert parts == (
        CeilingPart(date(2026, 9, 1), date(2026, 9, 16), Decimal("20000.00"), "fixture_pf"),
        CeilingPart(date(2026, 9, 17), date(2026, 9, 30), Decimal("30000.00"), "fixture_pf"),
    )
    assert [part.days for part in parts] == [16, 14]


def test_a_change_on_the_first_of_a_month_does_not_split_it() -> None:
    rules = with_pf(
        wage_ceiling=(ceiling(date(2026, 4, 1), "20000"), ceiling(date(2026, 10, 1), "30000"))
    )

    assert [part.ceiling for part in ceiling_parts(SEPTEMBER, rules)] == [Decimal(20000)]
    assert [part.ceiling for part in ceiling_parts(OCTOBER, rules)] == [Decimal(30000)]


def test_a_month_before_the_first_ceiling_is_refused() -> None:
    with pytest.raises(PayrollInputError) as raised:
        ceiling_parts(Period(2026, 3), RULES)

    assert raised.value.code == "no-pf-ceiling"
    assert "2026-03-01" in raised.value.message


@pytest.mark.parametrize(
    ("basic", "base", "contribution"),
    [
        # (20,000 x 16 + 30,000 x 14) / 30 = 24,666.666...; 10% = 2,466.67 -> 2,467.
        ("45000.00", "24666.67", "2467.00"),
        # (20,000 x 16 + 25,000 x 14) / 30 = 22,333.333...; 10% = 2,233.33 -> 2,233.
        ("25000.00", "22333.33", "2233.00"),
        # Below both ceilings the split changes nothing.
        ("15000.00", "15000.00", "1500.00"),
    ],
)
def test_a_split_month_caps_each_part_at_its_own_ceiling(
    basic: str, base: str, contribution: str
) -> None:
    employee, employer = provident_fund(pay(basic), SEPTEMBER, RISING)

    assert employee.amount == employer.amount == Decimal(contribution)
    assert employee.basis["base"] == base
    assert employee.basis["cap"] == "24666.67"
    assert employee.basis["month_days"] == 30
    assert employee.basis["ceilings"] == [
        {
            "from": "2026-09-01",
            "to": "2026-09-16",
            "days": 16,
            "ceiling": "20000.00",
            "source": "fixture_pf",
        },
        {
            "from": "2026-09-17",
            "to": "2026-09-30",
            "days": 14,
            "ceiling": "30000.00",
            "source": "fixture_pf",
        },
    ]


def test_a_split_month_rounds_only_the_contribution() -> None:
    capped = pf_wage(Decimal(25000), SEPTEMBER, RISING)
    half_up = Rounding(step=Decimal(1), mode="half_up")

    # The capped wage is 670,000 / 30 = 22,333.333...; 0.15% of it is exactly 33.50, which
    # rounds up to 34. Rounding the wage to 22,333.33 first would give 33.499995, and 33.
    assert capped.charge(Decimal("0.0015"), half_up) == Decimal("34.00")
    assert capped.cap is not None
    assert capped.cap > capped.base > Decimal("22333.33")


def test_an_uncapped_wage_has_no_parts() -> None:
    capped = pf_wage(Decimal(45000), SEPTEMBER, with_pf(cap_for_all=False))

    assert capped.parts == ()
    assert capped.cap is None
    assert capped.base == Decimal(45000)


@pytest.mark.parametrize(
    ("month", "basic", "employer"),
    [
        (OCTOBER, "75000.00", "2000.00"),
        (OCTOBER, "12500.00", "1250.00"),
        (SEPTEMBER, "75000.00", "2000.00"),
    ],
)
def test_the_employer_pf_inside_a_ctc_is_charged_on_the_full_month(
    month: Period, basic: str, employer: str
) -> None:
    components = {LineCode.BASIC: Decimal(basic), LineCode.HRA: Decimal(0)}

    assert employer_pf_in_ctc(components, month, RULES) == Decimal(employer)


def test_the_employer_pf_inside_a_ctc_follows_the_day_split() -> None:
    components = {LineCode.BASIC: Decimal(75000), LineCode.HRA: Decimal(30000)}

    assert employer_pf_in_ctc(components, SEPTEMBER, RISING) == Decimal("2467.00")
    assert employer_pf_in_ctc(components, OCTOBER, RISING) == Decimal("3000.00")


@pytest.mark.parametrize(
    ("day", "ceiling", "days"),
    [
        (date(2026, 9, 1), "20000.00", 16),
        (date(2026, 9, 16), "20000.00", 16),
        (date(2026, 9, 17), "30000.00", 14),
        (date(2026, 9, 30), "30000.00", 14),
        (date(2026, 10, 31), "30000.00", 31),
    ],
)
def test_the_ceiling_in_force_on_a_day(day: date, ceiling: str, days: int) -> None:
    found = ceiling_on(day, RISING)

    assert (found.ceiling, found.days) == (Decimal(ceiling), days)
    assert found.start <= day <= found.end


@pytest.mark.parametrize(
    ("day", "employer"),
    [(date(2026, 9, 16), "2000.00"), (date(2026, 9, 30), "3000.00")],
)
def test_the_employer_pf_at_one_day_s_ceiling_is_not_split(day: date, employer: str) -> None:
    components = {LineCode.BASIC: Decimal(75000), LineCode.HRA: Decimal(30000)}

    assert employer_pf_on(components, day, RISING) == Decimal(employer)


def test_the_employer_pf_at_one_day_s_ceiling_is_uncapped_where_the_rules_say_so() -> None:
    components = {LineCode.BASIC: Decimal(75000), LineCode.HRA: Decimal(30000)}

    assert employer_pf_on(components, date(2026, 9, 30), with_pf(cap_for_all=False)) == Decimal(
        "7500.00"
    )


def test_a_day_before_every_ceiling_has_none() -> None:
    late = with_pf(wage_ceiling=(ceiling(date(2026, 5, 1), "20000.00"),))

    with pytest.raises(PayrollInputError) as raised:
        ceiling_on(date(2026, 4, 20), late)

    assert raised.value.code == "no-pf-ceiling"


# Contribution periods


@pytest.mark.parametrize(
    ("month", "first", "last"),
    [
        (Period(2026, 4), Period(2026, 4), Period(2026, 9)),
        (Period(2026, 9), Period(2026, 4), Period(2026, 9)),
        (Period(2026, 10), Period(2026, 10), Period(2027, 3)),
        (Period(2027, 1), Period(2026, 10), Period(2027, 3)),
        (Period(2027, 3), Period(2026, 10), Period(2027, 3)),
    ],
)
def test_a_month_falls_in_its_contribution_period(
    month: Period, first: Period, last: Period
) -> None:
    assert contribution_period(month, RULES) == (first, last)


def test_contribution_periods_follow_the_rules_starts() -> None:
    quarterly = with_esi(contribution_period_starts=(1, 4, 7, 10))
    yearly = with_esi(contribution_period_starts=(4,))

    assert contribution_period(Period(2027, 2), quarterly) == (Period(2027, 1), Period(2027, 3))
    assert contribution_period(Period(2027, 2), yearly) == (Period(2026, 4), Period(2027, 3))


# State insurance


def test_state_insurance_rounds_both_shares_up() -> None:
    wages = pay("12500.00", "5000.00", "6250.00")

    insurance = state_insurance(wages, [wages], NOTHING_YET, RULES)

    # 1% of 23,750 = 237.50 -> 238; 3% = 712.50 -> 713.
    assert insurance.eligible is True
    assert insurance.employee is not None
    assert insurance.employer is not None
    assert insurance.employee.amount == Decimal("238.00")
    assert insurance.employer.amount == Decimal("713.00")
    assert insurance.employee.basis == {
        "rate": "0.01",
        "base": "23750.00",
        "cap": None,
        "rounding": ESI_ROUNDING,
        "source": "fixture_esi",
        "eligibility": {
            "tested": "contractual",
            "wage": "23750.00",
            "ceiling": "30000.00",
            "covered_earlier_in_period": False,
        },
    }


def test_state_insurance_is_charged_on_earned_wages() -> None:
    contractual = pay("12500.00", "5000.00", "6250.00")
    earned = pay("10000.00", "4000.00", "6000.00")

    insurance = state_insurance(earned, [contractual], NOTHING_YET, RULES)

    assert insurance.employee is not None
    assert insurance.employee.amount == Decimal("200.00")


def test_wages_at_the_ceiling_are_covered_and_a_paisa_above_are_not() -> None:
    at_ceiling = pay("30000.00")
    above = pay("30000.01")

    assert state_insurance(at_ceiling, [at_ceiling], NOTHING_YET, RULES).eligible is True
    assert state_insurance(above, [above], NOTHING_YET, RULES) == Insurance(eligible=False)


def test_any_pay_of_the_month_within_the_ceiling_covers_it() -> None:
    before_raise, after_raise = pay("29000.00"), pay("31000.00")
    earned = pay("30200.00")

    covered = state_insurance(earned, [after_raise, before_raise], NOTHING_YET, RULES)

    assert covered.eligible is True
    assert covered.employee is not None
    assert covered.employee.basis["eligibility"]["wage"] == "29000.00"
    assert not state_insurance(earned, [after_raise, pay("30500")], NOTHING_YET, RULES).eligible


def test_cover_lasts_to_the_end_of_a_contribution_period() -> None:
    above = pay("31000.00")

    insurance = state_insurance(above, [above], COVERED_BEFORE, RULES)

    assert insurance.eligible is True
    assert insurance.employee is not None
    assert insurance.employee.amount == Decimal("310.00")
    assert insurance.employee.basis["eligibility"] == {
        "tested": "contractual",
        "wage": "31000.00",
        "ceiling": "30000.00",
        "covered_earlier_in_period": True,
    }


def test_cover_ends_with_the_wages_where_the_rules_do_not_carry_it() -> None:
    above = pay("31000.00")

    assert not state_insurance(
        above, [above], COVERED_BEFORE, with_esi(covered_to_period_end=False)
    ).eligible


def test_eligibility_tests_the_wages_the_rules_name() -> None:
    contractual = pay("31000.00")
    earned = pay("29000.00")

    assert not state_insurance(earned, [contractual], NOTHING_YET, RULES).eligible
    assert state_insurance(earned, [], NOTHING_YET, with_esi(eligibility="earned")).eligible


# Professional tax


@pytest.mark.parametrize(
    ("state", "gross", "month", "tax"),
    [
        ("KA", "20000.00", OCTOBER, "0.00"),
        ("KA", "20000.01", OCTOBER, "150.00"),
        ("KA", "50000.00", FEBRUARY, "150.00"),
        ("MH", "0.00", OCTOBER, "0.00"),
        ("MH", "10000.00", OCTOBER, "0.00"),
        ("MH", "10000.01", OCTOBER, "100.00"),
        ("MH", "15000.00", OCTOBER, "100.00"),
        ("MH", "15000.01", OCTOBER, "200.00"),
        ("MH", "15000.01", FEBRUARY, "400.00"),
        ("MH", "12000.00", FEBRUARY, "100.00"),
        ("HR", "40000.00", OCTOBER, "0.00"),
        ("HR", "40000.01", OCTOBER, "50.00"),
    ],
)
def test_professional_tax_follows_the_state_s_slabs_and_february(
    state: str, gross: str, month: Period, tax: str
) -> None:
    charge = professional_tax(Decimal(gross), Decimal(gross), state, month, RULES)

    assert charge is not None
    assert charge.amount == Decimal(tax)
    assert pt_amount(Decimal(gross), state, month, RULES) == Decimal(tax)


@pytest.mark.parametrize(
    ("gross", "tax"),
    [("0.00", "0.00"), ("19999.99", "0.00"), ("20000.00", "150.00"), ("20000.01", "150.00")],
)
def test_slabs_that_hold_their_start_put_a_boundary_gross_in_the_upper_slab(
    gross: str, tax: str
) -> None:
    rules = with_state("KA", includes="from")

    charge = professional_tax(Decimal(gross), Decimal(gross), "KA", OCTOBER, rules)

    assert charge is not None
    assert charge.amount == Decimal(tax)
    assert pt_amount(Decimal(gross), "KA", OCTOBER, rules) == Decimal(tax)


def test_a_state_that_levies_no_professional_tax_charges_none() -> None:
    rules = with_state("HR", levied=False, includes=None, slabs=())

    assert professional_tax(Decimal(90000), Decimal(90000), "HR", OCTOBER, rules) is None
    assert pt_amount(Decimal(90000), "HR", OCTOBER, rules) == Decimal("0.00")


def test_professional_tax_records_its_slab() -> None:
    charge = professional_tax(Decimal("144476.19"), Decimal("148000.00"), "KA", OCTOBER, RULES)

    assert charge is not None
    assert charge.basis == {
        "rate": None,
        "base": "144476.19",
        "cap": None,
        "rounding": PF_ROUNDING,
        "source": "fixture_pt_ka",
        "state": "KA",
        "gross": "earned",
        "slab": {"from": "20000", "to": None, "includes": "to"},
        "february": False,
    }


def test_professional_tax_records_a_february_amount() -> None:
    charge = professional_tax(Decimal("16000.00"), Decimal("16000.00"), "MH", FEBRUARY, RULES)

    assert charge is not None
    assert charge.basis["february"] is True
    assert charge.basis["slab"] == {"from": "15000", "to": None, "includes": "to"}


def test_professional_tax_can_look_at_the_contractual_gross() -> None:
    contractual = RULES.model_copy(
        update={
            "professional_tax": RULES.professional_tax.model_copy(update={"basis": "contractual"})
        }
    )

    charge = professional_tax(Decimal("15000.00"), Decimal("25000.00"), "MH", OCTOBER, contractual)

    assert charge is not None
    assert charge.amount == Decimal("200.00")
    assert charge.basis["base"] == "25000.00"
    assert charge.basis["gross"] == "contractual"


def test_a_state_without_rules_is_refused() -> None:
    for refused in (
        lambda: professional_tax(Decimal(1), Decimal(1), "TN", OCTOBER, RULES),
        lambda: pt_amount(Decimal(1), "TN", OCTOBER, RULES),
    ):
        with pytest.raises(PayrollInputError) as raised:
            refused()

        assert raised.value.code == "unknown-state"
        assert "TN" in raised.value.message


def test_the_state_rules_keep_their_shape() -> None:
    assert isinstance(RULES.professional_tax.states["KA"], StateProfessionalTax)


# Basis


def test_a_basis_starts_with_its_five_keys_then_its_details() -> None:
    basis = line_basis(
        rate=Decimal("0.10"),
        base=None,
        cap=Decimal(20000),
        rounding=Rounding(step=Decimal("0.01"), mode="down"),
        source=None,
        wage="1.00",
    )

    assert list(basis) == ["rate", "base", "cap", "rounding", "source", "wage"]
    assert basis == {
        "rate": "0.10",
        "base": None,
        "cap": "20000",
        "rounding": {"step": "0.01", "mode": "down"},
        "source": None,
        "wage": "1.00",
    }
