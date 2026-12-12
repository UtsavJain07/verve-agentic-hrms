"""Statutory contributions: provident fund, employees' state insurance and professional tax.

Each function works out what one rule charges on a month's earned components, and how, as a
`Charge`: an amount and the basis its payslip line records. Every basis has the same five keys,
`rate`, `base`, `cap`, `rounding` and `source` (null where they do not apply), then any detail of
its own. Every number comes from the rules file.

Provident fund is charged on the PF wage up to the month's ceiling. In a month whose ceiling
changes, the PF wage is spread evenly over the month's calendar days and each part is capped at
its own ceiling, as EPFO splits such a month. Nothing is rounded before a contribution, which is
rounded once; the basis shows the capped wage and the ceiling to the paisa, with the ceilings
and the days behind them. The months to come, which the tax projection counts, have no split:
each is charged at the ceiling in force on the last day of the month being paid.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from verve.modules.payroll.engine.money import (
    CENT,
    NO_MONEY,
    ZERO,
    band_for,
    decimal_text,
    exact,
    round_to,
)
from verve.modules.payroll.engine.types import (
    MONTHS_PER_YEAR,
    Json,
    PayrollInputError,
    Period,
    TaxToDate,
)
from verve.modules.payroll.rules import PtSlab, Rounding, Rules, StateProfessionalTax

FEBRUARY: Final = 2
ONE_DAY: Final = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Charge:
    """What one rule charges: the amount, and how it was worked out.

    Attributes:
        amount: The rounded amount.
        basis: Rate, base, cap, rounding and source, then any detail, as JSON values.
    """

    amount: Decimal
    basis: dict[str, Json]


@dataclass(frozen=True, slots=True)
class Insurance:
    """Employees' state insurance for a month.

    Attributes:
        eligible: Whether it applies.
        employee: The employee's share, when it applies.
        employer: The employer's share, when it applies.
    """

    eligible: bool
    employee: Charge | None = None
    employer: Charge | None = None


def line_basis(
    *,
    rate: Decimal | None,
    base: Decimal | None,
    cap: Decimal | None,
    rounding: Rounding,
    source: str | None,
    **details: Json,
) -> dict[str, Json]:
    """Return a payslip line's basis: rate, base, cap, rounding and source, then `details`."""
    return {
        "rate": None if rate is None else decimal_text(rate),
        "base": None if base is None else decimal_text(base),
        "cap": None if cap is None else decimal_text(cap),
        "rounding": rounding.basis(),
        "source": source,
        **details,
    }


def wages_of(amounts: Mapping[str, Decimal], codes: tuple[str, ...]) -> Decimal:
    """Return the sum of the components `codes` names; a component not given counts 0."""
    return sum((amounts.get(code, ZERO) for code in codes), ZERO)


@dataclass(frozen=True, slots=True)
class CeilingPart:
    """The days of a month one PF wage ceiling covers.

    Attributes:
        start: Its first day in the month.
        end: Its last day in the month.
        ceiling: The monthly ceiling over those days.
        source: The source id of the notification that set it.
    """

    start: date
    end: date
    ceiling: Decimal
    source: str

    @property
    def days(self) -> int:
        """The calendar days it covers."""
        return (self.end - self.start).days + 1


@exact
def ceiling_parts(month: Period, rules: Rules) -> tuple[CeilingPart, ...]:
    """Return the PF wage ceilings in force over `month`, each with the days it covers.

    Raises:
        PayrollInputError: If no ceiling covers the month's first day.
    """
    ceilings = rules.pf.wage_ceiling
    parts: list[CeilingPart] = []
    for index, ceiling in enumerate(ceilings):
        start = max(ceiling.from_, month.start)
        end = month.end
        if index + 1 < len(ceilings):
            end = min(end, ceilings[index + 1].from_ - ONE_DAY)
        if start <= end:
            parts.append(CeilingPart(start, end, ceiling.amount, ceiling.source))
    if not parts or parts[0].start != month.start:
        raise PayrollInputError(
            "no-pf-ceiling", f"The payroll rules set no PF wage ceiling for {month.start}."
        )
    return tuple(parts)


@exact
def ceiling_on(day: date, rules: Rules) -> CeilingPart:
    """Return the PF wage ceiling in force on `day`, with the days of its month it covers.

    Raises:
        PayrollInputError: If no ceiling covers the first day of `day`'s month.
    """
    return next(
        part for part in ceiling_parts(Period.of(day), rules) if part.start <= day <= part.end
    )


@dataclass(frozen=True, slots=True)
class PfWage:
    """A month's PF wage, and the part of it contributions are charged on.

    Attributes:
        wage: The month's PF wage: the sum of its earned PF components.
        parts: The ceilings over the month, in date order; none when the wage is not capped.
        month_days: The month's calendar days, over which the wage is spread.
    """

    wage: Decimal
    parts: tuple[CeilingPart, ...]
    month_days: int

    def _spread(self, amount: Callable[[CeilingPart], Decimal]) -> Decimal:
        """Return the sum over parts of `amount` times the part's days, not yet divided."""
        return sum((amount(part) * part.days for part in self.parts), ZERO)

    def _capped(self, part: CeilingPart) -> Decimal:
        return min(self.wage, part.ceiling)

    @property
    def base(self) -> Decimal:
        """The wage contributions are charged on: each part's share capped at its ceiling."""
        if not self.parts:
            return self.wage
        return self._spread(self._capped) / self.month_days

    @property
    def cap(self) -> Decimal | None:
        """The ceilings weighted by their days; `None` when the wage is not capped."""
        if not self.parts:
            return None
        return self._spread(lambda part: part.ceiling) / self.month_days

    def charge(self, rate: Decimal, rounding: Rounding) -> Decimal:
        """Return `rate` on the capped wage, divided by the month's days last and rounded once."""
        if not self.parts:
            return rounding.apply(rate * self.wage)
        return rounding.apply(rate * self._spread(self._capped) / self.month_days)

    def details(self) -> dict[str, Json]:
        """Return the wage and the ceilings behind the cap, for a line's basis."""
        details: dict[str, Json] = {"wage": decimal_text(self.wage)}
        if self.parts:
            details["month_days"] = self.month_days
            details["ceilings"] = [
                {
                    "from": part.start.isoformat(),
                    "to": part.end.isoformat(),
                    "days": part.days,
                    "ceiling": decimal_text(part.ceiling),
                    "source": part.source,
                }
                for part in self.parts
            ]
        return details


@exact
def pf_wage(wage: Decimal, month: Period, rules: Rules) -> PfWage:
    """Return a month's PF wage with the ceilings that cap it: none unless they cap everyone's."""
    parts = ceiling_parts(month, rules) if rules.pf.cap_for_all else ()
    return PfWage(wage, parts, month.end.day)


def _paisa(amount: Decimal) -> Decimal:
    """Return `amount` to the paisa, half up, as a basis shows it."""
    return round_to(amount, CENT, "half_up")


@exact
def provident_fund(
    earned: Mapping[str, Decimal], month: Period, rules: Rules
) -> tuple[Charge, Charge]:
    """Work out the employee's and the employer's provident fund on a month's earnings.

    Args:
        earned: The month's earned components, by code.
        month: The month, whose ceilings apply.
        rules: The rules.

    Returns:
        The employee's contribution, then the employer's; the employer's basis records any
        split of its rate and the rules' note on what it covers.

    Raises:
        PayrollInputError: If no ceiling covers the month.
    """
    pf = rules.pf
    capped = pf_wage(wages_of(earned, pf.wages), month, rules)
    employee = capped.charge(pf.employee_rate, pf.rounding)
    employer = capped.charge(pf.employer.rate, pf.rounding)
    base = _paisa(capped.base)
    cap = None if capped.cap is None else _paisa(capped.cap)
    details = capped.details()
    employer_details = dict(details)
    if pf.employer.split:
        employer_details["split"] = _split(employer, capped, rules)
    if pf.employer.note is not None:
        employer_details["note"] = pf.employer.note
    return (
        Charge(
            employee,
            line_basis(
                rate=pf.employee_rate,
                base=base,
                cap=cap,
                rounding=pf.rounding,
                source=pf.source,
                **details,
            ),
        ),
        Charge(
            employer,
            line_basis(
                rate=pf.employer.rate,
                base=base,
                cap=cap,
                rounding=pf.rounding,
                source=pf.source,
                **employer_details,
            ),
        ),
    )


def _split(employer: Decimal, capped: PfWage, rules: Rules) -> list[Json]:
    """Divide the employer's contribution by the split's rates; the last part takes the rest."""
    parts: list[Json] = []
    left = employer
    *leading, last = rules.pf.employer.split
    for part in leading:
        amount = min(capped.charge(part.rate, rules.pf.rounding), left)
        left -= amount
        parts.append(_part(part.name, part.rate, amount))
    parts.append(_part(last.name, last.rate, left))
    return parts


def _part(name: str, rate: Decimal, amount: Decimal) -> dict[str, Json]:
    return {"name": name, "rate": decimal_text(rate), "amount": decimal_text(amount)}


@exact
def contribution_period(month: Period, rules: Rules) -> tuple[Period, Period]:
    """Return the first and last month of the ESI contribution period that holds `month`.

    The compute job uses it to tell whether someone was covered earlier in the same period
    (`TaxToDate.esi_period_eligible`).
    """
    starts = set(rules.esi.contribution_period_starts)
    first = next(
        month.shift(-back) for back in range(MONTHS_PER_YEAR) if month.shift(-back).month in starts
    )
    after = next(
        first.shift(ahead)
        for ahead in range(1, MONTHS_PER_YEAR + 1)
        if first.shift(ahead).month in starts
    )
    return first, after.previous()


@exact
def state_insurance(
    earned: Mapping[str, Decimal],
    contractual: Sequence[Mapping[str, Decimal]],
    tax_to_date: TaxToDate,
    rules: Rules,
) -> Insurance:
    """Work out employees' state insurance for a month.

    Someone is covered when the wages the rules test are at most the ceiling: the full-month
    wages of any pay in force during the month (contractual), or the month's earned wages; or,
    where cover lasts to the end of a contribution period, when they were covered in an earlier
    month of this one. Both shares are charged on the month's earned ESI wages.

    Args:
        earned: The month's earned components, by code.
        contractual: The full-month components of each pay in force during the month.
        tax_to_date: The year so far; its `esi_period_eligible` carries cover over.
        rules: The rules.

    Returns:
        Whether it applies, and the two shares when it does.

    Raises:
        ValueError: If the rules test contractual wages and `contractual` is empty.
    """
    esi = rules.esi
    if esi.eligibility == "contractual":
        tested = min(wages_of(components, esi.wages) for components in contractual)
    else:
        tested = wages_of(earned, esi.wages)
    carried = esi.covered_to_period_end and tax_to_date.esi_period_eligible is True
    if tested > esi.wage_ceiling and not carried:
        return Insurance(eligible=False)
    wage = wages_of(earned, esi.wages)
    eligibility: dict[str, Json] = {
        "tested": esi.eligibility,
        "wage": decimal_text(tested),
        "ceiling": decimal_text(esi.wage_ceiling),
        "covered_earlier_in_period": carried,
    }
    return Insurance(
        eligible=True,
        employee=_esi_share(esi.employee_rate, wage, esi.employee_rounding, eligibility, rules),
        employer=_esi_share(esi.employer_rate, wage, esi.employer_rounding, eligibility, rules),
    )


def _esi_share(
    rate: Decimal, wage: Decimal, rounding: Rounding, eligibility: Json, rules: Rules
) -> Charge:
    return Charge(
        rounding.apply(rate * wage),
        line_basis(
            rate=rate,
            base=wage,
            cap=None,
            rounding=rounding,
            source=rules.esi.source,
            eligibility=eligibility,
        ),
    )


def state_rules(state: str, rules: Rules) -> StateProfessionalTax:
    """Return a state's professional-tax rules.

    Raises:
        PayrollInputError: If the rules have none for `state`.
    """
    found = rules.professional_tax.states.get(state)
    if found is None:
        raise PayrollInputError(
            "unknown-state",
            f"The payroll rules have no professional tax for the state {state}.",
        )
    return found


def _slab(gross: Decimal, found: StateProfessionalTax) -> PtSlab:
    """Return the slab a monthly gross falls in, by the state's boundary rule."""
    return band_for(gross, found.slabs, includes=found.includes or "to")


def _slab_amount(slab: PtSlab, month: Period) -> Decimal:
    if month.month == FEBRUARY and slab.february is not None:
        return slab.february
    return slab.amount


@exact
def pt_amount(gross: Decimal, state: str, month: Period, rules: Rules) -> Decimal:
    """Return the professional tax a monthly gross pays in `state` in `month`, rounded.

    A state that levies none charges 0.

    Raises:
        PayrollInputError: If the rules have no professional tax for `state`.
    """
    found = state_rules(state, rules)
    if not found.levied:
        return NO_MONEY
    return rules.professional_tax.rounding.apply(_slab_amount(_slab(gross, found), month))


@exact
def professional_tax(
    earned_gross: Decimal, contractual_gross: Decimal, state: str, month: Period, rules: Rules
) -> Charge | None:
    """Work out a month's professional tax from the slabs of the person's state.

    Args:
        earned_gross: The month's gross pay.
        contractual_gross: The full-month gross of the pay in force at the end of the month.
        state: The state of the person's office.
        month: The month; February may have its own amount.
        rules: The rules; they say which of the two grosses the slabs look at.

    Returns:
        The tax and its basis; `None` where the state levies none, so the payslip has no line.

    Raises:
        PayrollInputError: If the rules have no professional tax for `state`.
    """
    tax = rules.professional_tax
    found = state_rules(state, rules)
    if not found.levied:
        return None
    gross = earned_gross if tax.basis == "earned" else contractual_gross
    slab = _slab(gross, found)
    return Charge(
        tax.rounding.apply(_slab_amount(slab, month)),
        line_basis(
            rate=None,
            base=gross,
            cap=None,
            rounding=tax.rounding,
            source=found.source,
            state=state,
            gross=tax.basis,
            slab={
                "from": decimal_text(slab.from_),
                "to": None if slab.to is None else decimal_text(slab.to),
                "includes": found.includes,
            },
            february=month.month == FEBRUARY and slab.february is not None,
        ),
    )


def employer_pf_in_ctc(components: Mapping[str, Decimal], month: Period, rules: Rules) -> Decimal:
    """Return the employer's provident fund on a full month's PF wage, as the CTC split needs.

    The month's ceilings apply as they do to the month's contributions, split by days where the
    ceiling changes within it.

    Args:
        components: The full-month components the PF wage may count (basic pay and HRA).
        month: The month.
        rules: The rules.
    """
    pf = rules.pf
    capped = pf_wage(wages_of(components, pf.wages), month, rules)
    return capped.charge(pf.employer.rate, pf.rounding)


@exact
def employer_pf_on(components: Mapping[str, Decimal], day: date, rules: Rules) -> Decimal:
    """Return the employer's provident fund on a full month's PF wage at the ceiling of `day`.

    The ceiling in force on `day` applies to the whole month, with no day split: the tax
    projection counts each month to come this way, under the rules in force on the last day of
    the month being paid.

    Args:
        components: The full-month components the PF wage may count (basic pay and HRA).
        day: The day whose ceiling applies.
        rules: The rules.

    Raises:
        PayrollInputError: If no ceiling covers the first day of `day`'s month.
    """
    pf = rules.pf
    wage = wages_of(components, pf.wages)
    if pf.cap_for_all:
        wage = min(wage, ceiling_on(day, rules).ceiling)
    return pf.rounding.apply(pf.employer.rate * wage)
