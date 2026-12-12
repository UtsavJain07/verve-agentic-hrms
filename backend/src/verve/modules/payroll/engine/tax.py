"""Income tax on salary under the new regime, projected over the year, and this month's TDS.

The year's salary is projected each month: taxable pay already paid this financial year, this
month's, and the contractual monthly gross for each month left (to March, or to the exit month),
as the pay and the rules in force on the last day of this month make it.
`annual_tax` turns it into the year's tax: the standard deduction, rounding of taxable income,
the slabs, the rebate (with marginal relief just above its limit), the surcharge (with its own
marginal relief above each band's start), the cess, and rounding of the tax. A month deducts the
tax not yet deducted, spread over the months left including this one. Every number comes from
the rules file; intermediate amounts stay exact and only the rules round.

`tax_to_date` sums a person's year so far from their earlier final payslips, as the compute job
and the seed need it.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from verve.modules.payroll.engine.money import (
    NO_MONEY,
    ZERO,
    exact,
    tax_on_slabs,
    two_places,
)
from verve.modules.payroll.engine.statutory import contribution_period, pt_amount
from verve.modules.payroll.engine.types import Period, PreviousPayslip, TaxProjection, TaxToDate
from verve.modules.payroll.rules import Rebate, Rules


@exact
def taxable_pay(gross: Decimal, professional_tax: Decimal, rules: Rules) -> Decimal:
    """Return a month's taxable pay: its gross, less professional tax where the rules deduct it.

    The compute job sums it over earlier final payslips of the year for `TaxToDate.taxable_paid`.
    """
    return gross - professional_tax if rules.income_tax.pt_deductible else gross


def _rebate(income: Decimal, slab_tax: Decimal, rebate: Rebate) -> tuple[Decimal, Decimal]:
    """Return the rebate and the marginal relief on `income`."""
    if income <= rebate.income_limit:
        return min(slab_tax, rebate.max_rebate), ZERO
    if rebate.marginal_relief:
        return ZERO, max(ZERO, slab_tax - (income - rebate.income_limit))
    return ZERO, ZERO


def _tax_after_rebate(income: Decimal, rules: Rules) -> Decimal:
    slab_tax = tax_on_slabs(income, rules.income_tax.slabs)
    rebate, relief = _rebate(income, slab_tax, rules.income_tax.rebate)
    return slab_tax - rebate - relief


def _surcharge(income: Decimal, tax: Decimal, rules: Rules) -> Decimal:
    """Return the surcharge on `tax`, capped by marginal relief above its band's start.

    Above a band's start, tax plus surcharge may exceed what they are at the start (where the
    band before applies, with any relief of its own) by no more than the income above it.
    """
    surcharge = rules.income_tax.surcharge
    bands = surcharge.bands
    index = next(
        (place for place, band in enumerate(bands) if band.to is None or income <= band.to), None
    )
    if index is None or bands[index].rate == ZERO:
        return ZERO
    band = bands[index]
    amount = band.rate * tax
    if not surcharge.marginal_relief or index == 0:
        return amount
    start = band.from_
    start_tax = _tax_after_rebate(start, rules)
    at_start = start_tax + _surcharge(start, start_tax, rules)
    return max(ZERO, min(amount, at_start + (income - start) - tax))


@exact
def annual_tax(taxable: Decimal, rules: Rules) -> TaxProjection:
    """Work out the year's income tax on a year's taxable salary.

    Args:
        taxable: The year's taxable salary before the standard deduction (the projected income).
        rules: The rules.

    Returns:
        The projection up to the year's tax; its monthly fields (`tds_to_date`, `months_left`,
        `tds`) are zero, for `project_tax` to fill in.
    """
    tax_rules = rules.income_tax
    salary = max(taxable, ZERO)
    standard = min(tax_rules.standard_deduction, salary)
    income = tax_rules.income_rounding.apply(salary - standard)
    slab_tax = tax_on_slabs(income, tax_rules.slabs)
    rebate, relief = _rebate(income, slab_tax, tax_rules.rebate)
    tax = slab_tax - rebate - relief
    surcharge = _surcharge(income, tax, rules)
    cess = tax_rules.cess_rate * (tax + surcharge)
    return TaxProjection(
        projected_income=two_places(taxable),
        standard_deduction=two_places(standard),
        taxable_income=two_places(income),
        slab_tax=two_places(slab_tax),
        rebate=two_places(rebate),
        marginal_relief=two_places(relief),
        surcharge=two_places(surcharge),
        cess=two_places(cess),
        annual_tax=tax_rules.tax_rounding.apply(tax + surcharge + cess),
        tds_to_date=NO_MONEY,
        months_left=0,
        tds=NO_MONEY,
    )


def months_after(month: Period, exit_date: date | None) -> int:
    """Count the months after `month` the projection includes: to March, or to the exit month."""
    last = month.fy_last
    if exit_date is not None:
        last = min(last, Period.of(exit_date))
    return month.next().months_left(last)


@exact
def monthly_tds(annual: Decimal, tds_paid: Decimal, months_left: int, rules: Rules) -> Decimal:
    """Return a month's TDS: the tax not yet deducted, spread over the months left, rounded."""
    remaining = max(ZERO, annual - tds_paid)
    return rules.income_tax.tds.rounding.apply(remaining / max(months_left, 1))


@exact
def project_tax(  # noqa: PLR0913 - the month, its pay, the pay to come, and the year so far
    *,
    month: Period,
    taxable_this_month: Decimal,
    contractual_gross: Decimal,
    state: str,
    exit_date: date | None,
    tax_to_date: TaxToDate,
    rules: Rules,
) -> TaxProjection:
    """Project the year's tax this month and work out this month's deduction.

    Args:
        month: The month.
        taxable_this_month: This month's taxable pay (see `taxable_pay`).
        contractual_gross: The full-month gross of the pay in force at the end of the month,
            under the rules in force on its last day with no day split (see `split.full_month`),
            counted for every month after this one.
        state: The person's state, for professional tax in months to come where it is deducted.
        exit_date: Their last day, if known; the projection stops at its month.
        tax_to_date: Taxable pay and tax deducted in earlier months of the year.
        rules: The rules.

    Returns:
        The projection, with this month's TDS before any limit by pay.
    """
    later = months_after(month, exit_date)
    future = contractual_gross * later
    if rules.income_tax.pt_deductible:
        future -= sum(
            (
                pt_amount(contractual_gross, state, month.shift(ahead), rules)
                for ahead in range(1, later + 1)
            ),
            ZERO,
        )
    projected = tax_to_date.taxable_paid + taxable_this_month + future
    projection = annual_tax(projected, rules)
    months_left = later + 1
    return replace(
        projection,
        tds_to_date=tax_to_date.tds_paid,
        months_left=months_left,
        tds=monthly_tds(projection.annual_tax, tax_to_date.tds_paid, months_left, rules),
    )


@dataclass(frozen=True, slots=True)
class EarlierPayslip:
    """What a person's year so far needs from one of their earlier final payslips.

    Attributes:
        period: Its month.
        gross: Its gross pay.
        professional_tax: Its professional-tax deduction.
        tds: Its TDS.
        net: Its net pay.
        esi_eligible: Whether state insurance applied.
    """

    period: Period
    gross: Decimal
    professional_tax: Decimal
    tds: Decimal
    net: Decimal
    esi_eligible: bool


@exact
def tax_to_date(month: Period, earlier: Iterable[EarlierPayslip], rules: Rules) -> TaxToDate:
    """Sum a person's year so far from their final payslips of earlier months.

    Args:
        month: The month being computed.
        earlier: Their final payslips; those of `month` or later are left out.
        rules: The rules of `month`'s financial year.

    Returns:
        Taxable pay and TDS of earlier months of the same financial year; last month's payslip,
        if any; and whether state insurance applied in an earlier month of the same
        contribution period (`None` when they have no payslip in it).
    """
    before = [payslip for payslip in earlier if payslip.period < month]
    this_year = [payslip for payslip in before if payslip.period.fy == month.fy]
    last = next((payslip for payslip in before if payslip.period == month.previous()), None)
    first, _ = contribution_period(month, rules)
    covered = [payslip.esi_eligible for payslip in before if payslip.period >= first]
    return TaxToDate(
        taxable_paid=sum(
            (taxable_pay(item.gross, item.professional_tax, rules) for item in this_year), NO_MONEY
        ),
        tds_paid=sum((item.tds for item in this_year), NO_MONEY),
        previous=None
        if last is None
        else PreviousPayslip(last.period, last.net, last.tds, last.esi_eligible),
        esi_period_eligible=any(covered) if covered else None,
    )
