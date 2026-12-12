"""Income tax and TDS on the fixture's made-up rules.

Standard deduction 40,000; taxable income rounded down to 10; slabs 0 to 5,00,000 at 0, to
10,00,000 at 10%, to 20,00,000 at 20%, above at 25%; a rebate of up to 50,000 at incomes up to
10,00,000, with marginal relief; surcharge 5% above 40,00,000 and 10% above 80,00,000, with
marginal relief; cess 5%; the tax and TDS rounded to the rupee, half up.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest

from verve.modules.payroll.engine.tax import (
    EarlierPayslip,
    annual_tax,
    monthly_tds,
    months_after,
    project_tax,
    tax_to_date,
    taxable_pay,
)
from verve.modules.payroll.engine.types import Period, PreviousPayslip, TaxToDate
from verve.modules.payroll.rules import Rules, read_rules_file

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
OCTOBER: Final = Period(2026, 10)
YEAR_SO_FAR: Final = TaxToDate(Decimal("900000.00"), Decimal("60000.00"), None, None)


def with_income_tax(**changes: object) -> Rules:
    return RULES.model_copy(update={"income_tax": RULES.income_tax.model_copy(update=changes)})


def without_surcharge_relief() -> Rules:
    surcharge = RULES.income_tax.surcharge.model_copy(update={"marginal_relief": False})
    return with_income_tax(surcharge=surcharge)


def without_rebate_relief() -> Rules:
    rebate = RULES.income_tax.rebate.model_copy(update={"marginal_relief": False})
    return with_income_tax(rebate=rebate)


def money(amount: str) -> Decimal:
    return Decimal(amount)


# The year's tax


def test_no_income_pays_no_tax() -> None:
    projection = annual_tax(money("0"), RULES)

    assert projection.standard_deduction == projection.taxable_income == money("0.00")
    assert projection.annual_tax == money("0.00")
    assert (projection.tds_to_date, projection.months_left, projection.tds) == (0, 0, 0)


def test_the_standard_deduction_never_exceeds_the_salary() -> None:
    projection = annual_tax(money("25000"), RULES)

    assert projection.standard_deduction == money("25000.00")
    assert projection.taxable_income == money("0.00")


@pytest.mark.parametrize(
    ("salary", "income", "slab", "rebate", "relief", "tax"),
    [
        # 5,00,000 after the deduction: inside the nil slab.
        ("540000", "500000", "0", "0", "0", "0"),
        # At the limit, the rebate takes all 50,000.
        ("1040000", "1000000", "50000", "50000", "0", "0"),
        # 10 above the limit: tax is capped at the 10 above it; with cess 10.50 -> 11.
        ("1040010", "1000010", "50002", "0", "49992", "11"),
        # Rounding down to 10 first: 10,00,019 -> 10,00,010.
        ("1040019", "1000010", "50002", "0", "49992", "11"),
        # 60,000 above: slab tax 62,000 capped at 60,000; with cess 63,000.
        ("1100000", "1060000", "62000", "0", "2000", "63000"),
        # Where relief runs out: 62,500 of slab tax on 62,500 above the limit.
        ("1102500", "1062500", "62500", "0", "0", "65625"),
    ],
)
def test_the_rebate_and_its_marginal_relief(
    salary: str, income: str, slab: str, rebate: str, relief: str, tax: str
) -> None:
    projection = annual_tax(money(salary), RULES)

    assert projection.taxable_income == money(income)
    assert projection.slab_tax == money(slab)
    assert projection.rebate == money(rebate)
    assert projection.marginal_relief == money(relief)
    assert projection.annual_tax == money(tax)


def test_without_marginal_relief_the_rebate_simply_stops_at_its_limit() -> None:
    projection = annual_tax(money("1040010"), without_rebate_relief())

    # 50,002 + 5% cess = 52,502.10 -> 52,502.
    assert projection.marginal_relief == money("0")
    assert projection.annual_tax == money("52502.00")


@pytest.mark.parametrize(
    ("salary", "slab", "surcharge", "cess", "tax"),
    [
        # 40,00,000 is the top of the band without surcharge.
        ("4040000", "750000", "0", "37500", "787500"),
        # 10 above it: 5% of 7,50,002.50 = 37,500.125, capped at 7,50,000 + 10 - 7,50,002.50.
        ("4040010", "750002.5", "7.5", "37500.5", "787511"),
        # 1,00,000 above: 5% of 7,75,000 = 38,750, below the cap of 75,000.
        ("4140000", "775000", "38750", "40687.5", "854438"),
        # 10 above 80,00,000: capped at 17,50,000 x 1.05 + 10 - 17,50,002.50.
        ("8040010", "1750002.5", "87507.5", "91875.5", "1929386"),
    ],
)
def test_the_surcharge_and_its_marginal_relief(
    salary: str, slab: str, surcharge: str, cess: str, tax: str
) -> None:
    projection = annual_tax(money(salary), RULES)

    assert projection.slab_tax == money(slab)
    assert projection.surcharge == money(surcharge)
    assert projection.cess == money(cess)
    assert projection.annual_tax == money(tax)


def test_without_marginal_relief_the_surcharge_applies_in_full() -> None:
    projection = annual_tax(money("4040010"), without_surcharge_relief())

    # 7,50,002.50 + 37,500.125 + 5% cess (39,375.13125) = 8,26,877.75625 -> 8,26,878.
    assert projection.surcharge == money("37500.125")
    assert projection.annual_tax == money("826878.00")


def test_amounts_are_shown_with_two_places_when_that_loses_nothing() -> None:
    projection = annual_tax(money("1784476.19"), RULES)

    assert str(projection.slab_tax) == "198894.00"
    assert str(projection.cess) == "9944.70"
    assert str(projection.annual_tax) == "208839.00"


# Taxable pay


def test_professional_tax_reduces_taxable_pay_only_where_the_rules_say_so() -> None:
    assert taxable_pay(money("50000.00"), money("200.00"), RULES) == money("50000.00")
    assert taxable_pay(
        money("50000.00"), money("200.00"), with_income_tax(pt_deductible=True)
    ) == money("49800.00")


# Months and the monthly deduction


@pytest.mark.parametrize(
    ("month", "exit_on", "after"),
    [
        (Period(2026, 10), None, 5),
        (Period(2026, 4), None, 11),
        (Period(2027, 3), None, 0),
        (Period(2026, 10), date(2026, 12, 15), 2),
        (Period(2026, 10), date(2026, 10, 20), 0),
        (Period(2026, 10), date(2027, 6, 30), 5),
    ],
)
def test_the_projection_runs_to_march_or_to_the_exit_month(
    month: Period, exit_on: date | None, after: int
) -> None:
    assert months_after(month, exit_on) == after


@pytest.mark.parametrize(
    ("annual", "paid", "months", "tds"),
    [
        ("208839.00", "60000.00", 6, "24807.00"),
        ("100.00", "0.00", 3, "33.00"),
        ("1000.00", "2000.00", 3, "0.00"),
        ("1200.00", "0.00", 0, "1200.00"),
    ],
)
def test_the_monthly_deduction_spreads_what_is_left_over_the_months_left(
    annual: str, paid: str, months: int, tds: str
) -> None:
    assert monthly_tds(money(annual), money(paid), months, RULES) == money(tds)


def test_a_month_projects_the_year_and_deducts_its_share() -> None:
    projection = project_tax(
        month=OCTOBER,
        taxable_this_month=money("144476.19"),
        contractual_gross=money("148000.00"),
        state="KA",
        exit_date=None,
        tax_to_date=YEAR_SO_FAR,
        rules=RULES,
    )

    # 9,00,000 paid + 1,44,476.19 now + 1,48,000 x 5 to come = 17,84,476.19; less 40,000 and
    # rounded down: 17,44,470; slab tax 50,000 + 20% of 7,44,470 = 1,98,894; cess 9,944.70;
    # tax 2,08,839. TDS: (2,08,839 - 60,000) / 6 = 24,806.50 -> 24,807.
    assert projection.projected_income == money("1784476.19")
    assert projection.taxable_income == money("1744470.00")
    assert projection.slab_tax == money("198894.00")
    assert projection.annual_tax == money("208839.00")
    assert projection.tds_to_date == money("60000.00")
    assert projection.months_left == 6
    assert projection.tds == money("24807.00")


def test_a_leaver_s_projection_stops_at_their_exit_month() -> None:
    projection = project_tax(
        month=OCTOBER,
        taxable_this_month=money("144476.19"),
        contractual_gross=money("148000.00"),
        state="KA",
        exit_date=date(2026, 12, 15),
        tax_to_date=YEAR_SO_FAR,
        rules=RULES,
    )

    # 9,00,000 + 1,44,476.19 + 1,48,000 x 2 = 13,40,476.19 -> 13,00,470; slab tax 1,10,094;
    # with cess 1,15,598.70 -> 1,15,599. TDS: 55,599 / 3 = 18,533.
    assert projection.projected_income == money("1340476.19")
    assert projection.annual_tax == money("115599.00")
    assert projection.months_left == 3
    assert projection.tds == money("18533.00")


def test_deductible_professional_tax_to_come_comes_off_the_projection() -> None:
    projection = project_tax(
        month=OCTOBER,
        taxable_this_month=money("144476.19"),
        contractual_gross=money("148000.00"),
        state="MH",
        exit_date=None,
        tax_to_date=YEAR_SO_FAR,
        rules=with_income_tax(pt_deductible=True),
    )

    # November to March: 200 a month and 400 in February, 1,200 in all.
    assert projection.projected_income == money("1783276.19")
    # 17,43,270 taxable; 50,000 + 20% of 7,43,270 = 1,98,654; with cess 2,08,586.70 -> 2,08,587.
    assert projection.annual_tax == money("208587.00")
    assert projection.tds == money("24765.00")


# The year so far


def earlier(period: Period, *, tds: str = "5000.00", esi: bool = False) -> EarlierPayslip:
    return EarlierPayslip(
        period=period,
        gross=money("100000.00"),
        professional_tax=money("200.00"),
        tds=money(tds),
        net=money("90000.00"),
        esi_eligible=esi,
    )


HISTORY: Final = (
    earlier(Period(2026, 3), tds="1000.00"),
    earlier(Period(2026, 4)),
    earlier(Period(2026, 5), tds="6000.00"),
    earlier(Period(2026, 6)),
)


def test_the_year_so_far_sums_earlier_months_of_the_same_year() -> None:
    so_far = tax_to_date(Period(2026, 6), HISTORY, RULES)

    # April and May only: March is last year's, June is the month itself.
    assert so_far == TaxToDate(
        taxable_paid=money("200000.00"),
        tds_paid=money("11000.00"),
        previous=PreviousPayslip(Period(2026, 5), money("90000.00"), money("6000.00"), False),
        esi_period_eligible=False,
    )


def test_deductible_professional_tax_comes_off_taxable_pay_so_far() -> None:
    so_far = tax_to_date(Period(2026, 6), HISTORY, with_income_tax(pt_deductible=True))

    assert so_far.taxable_paid == money("199600.00")


def test_april_starts_a_new_year_but_remembers_march() -> None:
    so_far = tax_to_date(Period(2026, 4), HISTORY, RULES)

    assert (so_far.taxable_paid, so_far.tds_paid) == (money("0.00"), money("0.00"))
    assert so_far.previous is not None
    assert so_far.previous.period == Period(2026, 3)
    # March belongs to the contribution period before April's.
    assert so_far.esi_period_eligible is None


def test_cover_earlier_in_the_contribution_period_carries_over() -> None:
    history = (earlier(Period(2026, 4)), earlier(Period(2026, 5), esi=True))

    assert tax_to_date(Period(2026, 6), history, RULES).esi_period_eligible is True
    # October starts a new period.
    assert tax_to_date(Period(2026, 10), history, RULES).esi_period_eligible is None


def test_nobody_s_first_month_has_nothing_so_far() -> None:
    assert tax_to_date(OCTOBER, (), RULES) == TaxToDate(money("0.00"), money("0.00"), None, None)


def test_a_gap_last_month_leaves_no_previous_payslip() -> None:
    assert tax_to_date(Period(2026, 8), HISTORY, RULES).previous is None
