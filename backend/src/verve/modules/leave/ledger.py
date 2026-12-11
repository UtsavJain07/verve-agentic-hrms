"""The leave ledger's rules as pure functions: what to credit, what to debit, and what to refuse.

Balances are never stored. A balance is the sum of one person's entries for one leave type,
with credits positive and debits negative:

    balance = accrued + carried forward - consumed + reversed - expired +/- adjusted

The service decides every change with these functions while it holds the person's lock row, so
each check sees every entry already committed, and then writes what they return. The property
tests drive the same functions through random histories and check that the sum stays exact and
never drops below zero for a type that does not allow it.

Periods are months (`2026-11`) for monthly credits and anything that happens on a date, and
years (`2026`) for upfront credits, opening balances and year-end expiry.
"""

import calendar
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, ROUND_FLOOR, Decimal
from typing import Final

from verve.modules.leave.models import AccrualKind, EntryType, LeaveType

ZERO: Final = Decimal(0)
CENT: Final = Decimal("0.01")
MONTHS_PER_YEAR: Final = 12
# Entry types that add to a balance; the others take away, except adjustments, which do either.
CREDITS: Final = frozenset({EntryType.ACCRUAL, EntryType.CARRY_FORWARD, EntryType.REVERSE})
DEBITS: Final = frozenset({EntryType.CONSUME, EntryType.EXPIRE})


@dataclass(frozen=True, slots=True)
class Policy:
    """The parts of a leave type that decide credits, debits and checks.

    Attributes:
        annual_quota: Days per year.
        accrual: Monthly or upfront.
        carry_forward_cap: Days that survive the end of a year.
        allow_negative: Whether the balance may go below zero.
        half_day_allowed: Whether half days may be taken.
        max_consecutive: The longest leave before it is flagged, in working days.
        doc_after_days: Leave longer than this needs a document.
    """

    annual_quota: Decimal
    accrual: AccrualKind
    carry_forward_cap: Decimal = ZERO
    allow_negative: bool = False
    half_day_allowed: bool = True
    max_consecutive: int | None = None
    doc_after_days: int | None = None

    @classmethod
    def of(cls, leave_type: LeaveType) -> "Policy":
        """Return the policy of a stored leave type."""
        return cls(
            annual_quota=leave_type.annual_quota,
            accrual=leave_type.accrual,
            carry_forward_cap=leave_type.carry_forward_cap,
            allow_negative=leave_type.allow_negative,
            half_day_allowed=leave_type.half_day_allowed,
            max_consecutive=leave_type.max_consecutive,
            doc_after_days=leave_type.doc_after_days,
        )


@dataclass(frozen=True, slots=True)
class NewEntry:
    """An entry to write.

    Attributes:
        entry_type: What it records.
        days: Signed days.
        period: The month or year it belongs to.
    """

    entry_type: EntryType
    days: Decimal
    period: str


def month_period(day: date) -> str:
    """Return the month period of `day`, such as `2026-11`."""
    return f"{day.year:04d}-{day.month:02d}"


def year_period(year: int) -> str:
    """Return the year period, such as `2026`."""
    return f"{year:04d}"


def period_year(period: str) -> int:
    """Return the year a month or year period belongs to."""
    return int(period[:4])


def round_down_to_half(days: Decimal) -> Decimal:
    """Round down to a whole or half day, as prorated credits are."""
    return (days * 2).to_integral_value(rounding=ROUND_FLOOR) / 2


def monthly_amount(policy: Policy) -> Decimal:
    """Return a month's credit of a monthly type, such as 1.5 for 18 days a year."""
    return (policy.annual_quota / MONTHS_PER_YEAR).quantize(CENT, rounding=ROUND_DOWN)


def monthly_credit(policy: Policy, month: date, joined_on: date) -> Decimal:
    """Return the credit of a monthly type for the month of `month`.

    Someone who joins during the month gets the share of the month's days from their joining
    day on, rounded down to a half day.
    """
    days_in_month = calendar.monthrange(month.year, month.month)[1]
    first, last = month.replace(day=1), month.replace(day=days_in_month)
    if joined_on > last:
        return ZERO
    if joined_on <= first:
        return monthly_amount(policy)
    share = Decimal(days_in_month - joined_on.day + 1) / days_in_month
    return round_down_to_half(monthly_amount(policy) * share)


def upfront_credit(policy: Policy, year: int, joined_on: date) -> Decimal:
    """Return the credit of an upfront type for `year`.

    Someone who joins during the year gets the share of the months from their joining month on,
    rounded down to a half day.
    """
    if joined_on.year > year:
        return ZERO
    if joined_on.year < year:
        return policy.annual_quota
    months = MONTHS_PER_YEAR - joined_on.month + 1
    return round_down_to_half(policy.annual_quota * months / MONTHS_PER_YEAR)


def accrual_for(
    policy: Policy, month: date, joined_on: date, left_on: date | None
) -> NewEntry | None:
    """Return the accrual a person earns for the month of `month`, or `None`.

    Monthly types credit each month; upfront types credit the whole year once, in whichever
    month the job first runs for that year after the person joined. Nobody earns before they
    join, or for a period that starts after they left.

    Args:
        policy: The leave type's policy.
        month: Any date of the month being accrued.
        joined_on: The person's joining date.
        left_on: Their exit date, if any.

    Returns:
        The accrual entry, or `None` when nothing is due.
    """
    month_end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    if joined_on > month_end:
        # Not joined yet: an upfront credit waits for the month they join.
        return None
    if policy.accrual is AccrualKind.MONTHLY:
        start, period = month.replace(day=1), month_period(month)
        days = monthly_credit(policy, month, joined_on)
    else:
        start, period = date(month.year, 1, 1), year_period(month.year)
        days = upfront_credit(policy, month.year, joined_on)
    if left_on is not None and left_on < start:
        return None
    return NewEntry(EntryType.ACCRUAL, days, period) if days > ZERO else None


def can_reserve(policy: Policy, balance: Decimal, pending: Decimal, days: Decimal) -> bool:
    """Return whether a new request of `days` fits what is not already promised.

    Pending requests reserve their days, so two requests can never spend the same balance.
    """
    return policy.allow_negative or balance - pending - days >= ZERO


def can_consume(policy: Policy, balance: Decimal, days: Decimal) -> bool:
    """Return whether approving a request of `days` keeps the balance at zero or above.

    It normally does, since the request reserved its days; an adjustment or the year-end
    expiry since then may have taken them.
    """
    return policy.allow_negative or balance - days >= ZERO


def can_adjust(policy: Policy, balance: Decimal, pending: Decimal, days: Decimal) -> bool:
    """Return whether an adjustment of `days` keeps the unpromised balance at zero or above."""
    return days >= ZERO or policy.allow_negative or balance - pending + days >= ZERO


def consume_entry(days: Decimal, on: date) -> NewEntry:
    """Return the debit of an approved request starting on `on`."""
    return NewEntry(EntryType.CONSUME, -days, month_period(on))


def reverse_entry(days: Decimal, on: date) -> NewEntry | None:
    """Return the credit that gives back `days` of a consumed request, or `None` for none."""
    return NewEntry(EntryType.REVERSE, days, month_period(on)) if days > ZERO else None


def adjustment_entry(days: Decimal, on: date) -> NewEntry:
    """Return HR's correction of `days` (either sign)."""
    return NewEntry(EntryType.ADJUST, days, month_period(on))


def opening_entry(days: Decimal, year: int) -> NewEntry | None:
    """Return the opening balance carried into `year`, or `None` for none."""
    return NewEntry(EntryType.CARRY_FORWARD, days, year_period(year)) if days > ZERO else None


def expiry_entry(policy: Policy, balance: Decimal, year: int) -> NewEntry | None:
    """Return what expires at the end of `year`: everything above the carry-forward cap.

    Args:
        policy: The leave type's policy.
        balance: The balance of the entries that belong to `year` and earlier.
        year: The year that ends.

    Returns:
        The expiry entry, or `None` when nothing is above the cap.
    """
    excess = balance - policy.carry_forward_cap
    return NewEntry(EntryType.EXPIRE, -excess, year_period(year)) if excess > ZERO else None


def balance_of(days: Iterable[Decimal]) -> Decimal:
    """Return the balance: the plain sum of the signed entries."""
    return sum(days, ZERO)


def breakdown(entries: Iterable[tuple[EntryType, Decimal]]) -> dict[EntryType, Decimal]:
    """Return the total of each entry type, as signed days."""
    totals = dict.fromkeys(EntryType, ZERO)
    for entry_type, days in entries:
        totals[entry_type] += days
    return totals
