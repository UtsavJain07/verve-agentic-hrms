"""Splitting pay: pay revisions into a month's segments, and each CTC into its components.

A month's pay can come from more than one pay revision. `pay_segments` clips each revision to
the days of the month it covers. `full_month` splits a segment's CTC as its structure says:
the monthly CTC (annual / 12), basic pay as a share of it, house rent allowance as a share of
basic, the employer's provident fund when the CTC pays it (on the month's ceilings, or on the
ceiling of one day for the months the tax projection counts), and the special allowance, which
is whatever is left. A structure whose basic share is below the one the rules set for
social-security wages is refused. `earn` prorates those full-month figures by the days paid in
each segment over the month's working days, rounding each component once.

Full-month figures are rounded by the same rules as earned ones, so a month paid in full earns
exactly its full-month figures, and those add up to the monthly CTC to the paisa.
"""

import itertools
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from verve.modules.payroll.engine.money import ONE, ZERO, decimal_text, exact
from verve.modules.payroll.engine.statutory import employer_pf_in_ctc, employer_pf_on, line_basis
from verve.modules.payroll.engine.types import (
    EARNING_CODES,
    MONTHS_PER_YEAR,
    AttendanceSummary,
    Json,
    LineCode,
    PayRevision,
    PayrollInputError,
    PaySegment,
    Period,
    Structure,
)
from verve.modules.payroll.rules import Rules

ONE_DAY: Final = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class FullMonth:
    """A segment's components for a whole month, before proration.

    Attributes:
        segment: The segment.
        monthly_ctc: The annual CTC divided by 12, rounded.
        basic: Basic pay.
        hra: House rent allowance.
        special: The special allowance: what the monthly CTC leaves.
        employer_pf: The employer's provident fund paid out of the CTC; 0 when it is paid on top.
    """

    segment: PaySegment
    monthly_ctc: Decimal
    basic: Decimal
    hra: Decimal
    special: Decimal
    employer_pf: Decimal

    @property
    def gross(self) -> Decimal:
        """The full-month gross pay."""
        return self.basic + self.hra + self.special

    @property
    def components(self) -> dict[str, Decimal]:
        """The earnings, by code."""
        return {LineCode.BASIC: self.basic, LineCode.HRA: self.hra, LineCode.SPECIAL: self.special}


@dataclass(frozen=True, slots=True)
class Earned:
    """A month's earned components.

    Attributes:
        amounts: Each earning, prorated and rounded, by code.
        paid_days: The days paid in each segment, in segment order.
        working_days: The days the month is prorated over.
    """

    amounts: dict[str, Decimal]
    paid_days: tuple[Decimal, ...]
    working_days: Decimal

    @property
    def gross(self) -> Decimal:
        """The month's gross pay."""
        return sum(self.amounts.values(), ZERO)


@exact
def pay_segments(revisions: Sequence[PayRevision], period: Period) -> tuple[PaySegment, ...]:
    """Clip pay revisions to the days of `period` each one covers.

    A revision applies from its effective date to the day before the next one starts.

    Args:
        revisions: A person's pay revisions, in any order.
        period: The month.

    Returns:
        The segments, in date order; days before the first revision have none.

    Raises:
        PayrollInputError: If two revisions start on the same day.
    """
    ordered = sorted(revisions, key=lambda revision: revision.effective_from)
    segments: list[PaySegment] = []
    for index, revision in enumerate(ordered):
        following = ordered[index + 1] if index + 1 < len(ordered) else None
        if following is not None and following.effective_from == revision.effective_from:
            raise PayrollInputError(
                "pay-revisions-clash", f"Two pay revisions start on {revision.effective_from}."
            )
        start = max(revision.effective_from, period.start)
        end = period.end
        if following is not None:
            end = min(end, following.effective_from - ONE_DAY)
        if start <= end:
            segments.append(PaySegment(start, end, revision.annual_ctc, revision.structure))
    return tuple(segments)


def pay_changed(revisions: Iterable[PayRevision], period: Period) -> bool:
    """Whether a pay revision took effect after last month began, up to the end of `period`.

    `detect_anomalies` takes it as `comp_changed`: a net change explained by new pay is no anomaly.
    """
    since = period.previous().start
    return any(since < revision.effective_from <= period.end for revision in revisions)


def _check_structure(structure: Structure, rules: Rules) -> None:
    if not (ZERO < structure.basic_pct <= ONE and ZERO <= structure.hra_pct_of_basic <= ONE):
        raise PayrollInputError(
            "structure-invalid",
            f"The salary structure {structure.name} needs basic above 0 and at most 1, and HRA "
            "from 0 to 1.",
        )
    share = rules.code_wages.min_basic_share
    if structure.basic_pct < share:
        basic = _percent(structure.basic_pct)
        raise PayrollInputError(
            "basic-below-share",
            f"The salary structure {structure.name} puts basic pay at {basic} of the CTC, below "
            f"the {_percent(share)} social-security wages need; allowances would then count as "
            "PF and ESI wages, which payroll does not work out.",
        )


def _percent(share: Decimal) -> str:
    """Return a share as a percentage, such as `50%` for 0.5."""
    return f"{decimal_text((share * 100).normalize())}%"


@exact
def full_month(segment: PaySegment, rules: Rules, *, ceiling_day: date | None = None) -> FullMonth:
    """Split a segment's CTC into full-month components.

    The employer's provident fund inside the CTC is worked out on the ceilings of the segment's
    month, so in a month whose ceiling changes the special allowance follows it.

    Args:
        segment: The segment.
        rules: The rules.
        ceiling_day: When given, the employer's provident fund is worked out at the ceiling in
            force that day for the whole month, with no day split, as the tax projection counts
            the months to come.

    Raises:
        PayrollInputError: If the CTC is negative, the structure's shares are out of range or
            put basic pay below the rules' share for social-security wages, or the CTC does not
            cover basic, HRA and the employer's provident fund.
    """
    structure = segment.structure
    _check_structure(structure, rules)
    if segment.annual_ctc < ZERO:
        raise PayrollInputError("ctc-negative", "An annual CTC cannot be negative.")
    earnings = rules.rounding.earnings
    monthly = rules.rounding.monthly_ctc.apply(segment.annual_ctc / MONTHS_PER_YEAR)
    basic = earnings.apply(monthly * structure.basic_pct)
    hra = earnings.apply(basic * structure.hra_pct_of_basic)
    employer_pf = ZERO
    if structure.employer_pf_in_ctc:
        components: dict[str, Decimal] = {LineCode.BASIC: basic, LineCode.HRA: hra}
        if ceiling_day is None:
            employer_pf = employer_pf_in_ctc(components, Period.of(segment.start), rules)
        else:
            employer_pf = employer_pf_on(components, ceiling_day, rules)
    special = monthly - basic - hra - employer_pf
    if special < ZERO:
        raise PayrollInputError(
            "special-negative",
            f"A CTC of {segment.annual_ctc} a year does not cover basic pay, HRA and the "
            f"employer's provident fund under the {structure.name} structure.",
        )
    return FullMonth(segment, monthly, basic, hra, special, employer_pf)


def _check_segments(segments: Sequence[PaySegment], period: Period) -> None:
    for segment in segments:
        if not period.start <= segment.start <= segment.end <= period.end:
            raise PayrollInputError(
                "pay-segment-outside",
                f"A pay segment from {segment.start} to {segment.end} is not inside {period}.",
            )
    for before, after in itertools.pairwise(segments):
        if after.start <= before.end:
            raise PayrollInputError(
                "pay-segments-overlap",
                f"Pay segments overlap or are out of order around {after.start}.",
            )


def _covered(day: date, segments: Sequence[PaySegment]) -> bool:
    """Whether a segment covers `day`."""
    return any(segment.start <= day <= segment.end for segment in segments)


def _uncovered(day: date) -> PayrollInputError:
    """The error for an eligible day no pay revision covers."""
    return PayrollInputError("no-pay", f"No pay revision covers {day}.")


@exact
def earn(
    fulls: Sequence[FullMonth], summary: AttendanceSummary, period: Period, rules: Rules
) -> Earned:
    """Prorate full-month components by the days paid in each segment.

    Each component is the sum over segments of its full-month figure times the segment's paid
    days, divided by the month's working days, rounded once.

    Args:
        fulls: The segments' full-month components, in date order.
        summary: The month's days.
        period: The month.
        rules: The rules.

    Returns:
        The earned components and the days behind them.

    Raises:
        PayrollInputError: If there is no pay, segments overlap or leave the month, or an
            eligible day has no pay revision.
    """
    if not fulls:
        raise PayrollInputError("no-pay", f"No pay revision covers {period}.")
    segments = [full.segment for full in fulls]
    _check_segments(segments, period)
    eligible = sorted(summary.eligible_dates)
    paid_days: list[Decimal] = []
    covered = 0
    for segment in segments:
        days = bisect_right(eligible, segment.end) - bisect_left(eligible, segment.start)
        covered += days
        lost = sum(
            (lop for day, lop in summary.lop_by_date if segment.start <= day <= segment.end), ZERO
        )
        paid_days.append(Decimal(days) - lost)
    if covered < len(eligible):
        raise _uncovered(next(day for day in eligible if not _covered(day, segments)))
    working = summary.working_days
    if working == ZERO:
        raise PayrollInputError("no-working-days", f"{period} has no days to prorate over.")
    amounts: dict[str, Decimal] = {}
    for code in EARNING_CODES:
        total = sum(
            (full.components[code] * paid for full, paid in zip(fulls, paid_days, strict=True)),
            ZERO,
        )
        amounts[code] = rules.rounding.earnings.apply(total / working)
    return Earned(amounts, tuple(paid_days), working)


def earning_basis(
    code: LineCode, fulls: Sequence[FullMonth], earned: Earned, rules: Rules
) -> dict[str, Json]:
    """Return how an earned component was worked out, segment by segment.

    The top-level rate and base are those of the pay in force at the end of the month; each
    segment records its own, with its full-month figure and the days it paid.
    """
    segments: list[Json] = []
    for full, paid in zip(fulls, earned.paid_days, strict=True):
        rate, base = _rate_and_base(code, full)
        segments.append(
            {
                "from": full.segment.start.isoformat(),
                "to": full.segment.end.isoformat(),
                "structure": full.segment.structure.name,
                "rate": None if rate is None else decimal_text(rate),
                "base": decimal_text(base),
                "full_month": decimal_text(full.components[code]),
                "paid_days": decimal_text(paid),
            }
        )
    rate, base = _rate_and_base(code, fulls[-1])
    return line_basis(
        rate=rate,
        base=base,
        cap=None,
        rounding=rules.rounding.earnings,
        source=None,
        working_days=decimal_text(earned.working_days),
        segments=segments,
    )


def _rate_and_base(code: LineCode, full: FullMonth) -> tuple[Decimal | None, Decimal]:
    """Return the share of what a full-month component is: the special allowance is the rest."""
    structure = full.segment.structure
    if code == LineCode.BASIC:
        return structure.basic_pct, full.monthly_ctc
    if code == LineCode.HRA:
        return structure.hra_pct_of_basic, full.basic
    return None, full.monthly_ctc
