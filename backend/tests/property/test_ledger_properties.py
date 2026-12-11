"""The ledger's rules through random histories.

A state machine plays one person's balance of one leave type: monthly runs of the accrual job,
requests that reserve days, approvals that consume them, rejections, cancellations that give
them back, HR corrections and year ends. After every step the balance must be the exact sum of
the entries, never below zero for a type that forbids it, and within what the policy credits.

The default profile runs a quick sample; `HYPOTHESIS_PROFILE=gate` runs a thousand histories.
"""

from datetime import date
from decimal import Decimal
from typing import Any

from hypothesis import given
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
)

from verve.modules.leave.ledger import (
    CREDITS,
    DEBITS,
    ZERO,
    NewEntry,
    Policy,
    accrual_for,
    adjustment_entry,
    balance_of,
    breakdown,
    can_adjust,
    can_consume,
    can_reserve,
    consume_entry,
    expiry_entry,
    monthly_amount,
    monthly_credit,
    period_year,
    reverse_entry,
    round_down_to_half,
    upfront_credit,
)
from verve.modules.leave.models import AccrualKind, EntryType

HALF = Decimal("0.5")
POLICIES = st.builds(
    Policy,
    annual_quota=st.sampled_from([Decimal(0), Decimal(7), Decimal(12), Decimal(18), Decimal(24)]),
    accrual=st.sampled_from(list(AccrualKind)),
    carry_forward_cap=st.sampled_from([ZERO, Decimal(5), Decimal("7.5"), Decimal(30)]),
    allow_negative=st.booleans(),
)
# Leave is taken in half days: from half a day to ten days.
REQUESTS = st.integers(min_value=1, max_value=20).map(lambda halves: Decimal(halves) * HALF)
CORRECTIONS = st.integers(min_value=-20, max_value=20).filter(bool).map(lambda n: Decimal(n) * HALF)
JOIN_DATES = st.dates(min_value=date(2024, 1, 1), max_value=date(2027, 6, 30))
MONTHS = st.dates(min_value=date(2024, 1, 1), max_value=date(2030, 12, 31))


def next_month(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1)


class LedgerHistory(RuleBasedStateMachine):
    """One person's ledger of one leave type, checked against a plain model of it."""

    def __init__(self) -> None:
        super().__init__()
        self.entries: list[NewEntry] = []
        self.pending: dict[int, Decimal] = {}
        self.approved: dict[int, Decimal] = {}
        self.requests = 0
        self.month = date(2026, 1, 1)
        self.policy = Policy(annual_quota=ZERO, accrual=AccrualKind.MONTHLY)
        self.joined = self.month

    @initialize(policy=POLICIES, joined=JOIN_DATES)
    def start(self, policy: Policy, joined: date) -> None:
        self.policy, self.joined = policy, joined

    @property
    def balance(self) -> Decimal:
        return balance_of(entry.days for entry in self.entries)

    @property
    def promised(self) -> Decimal:
        return sum(self.pending.values(), ZERO)

    @rule()
    def accrue_this_month_then_move_on(self) -> None:
        entry = accrual_for(self.policy, self.month, self.joined, None)
        # The job runs daily; the ledger's unique index keeps one accrual per period.
        if entry is not None and not any(
            old.entry_type is EntryType.ACCRUAL and old.period == entry.period
            for old in self.entries
        ):
            self.entries.append(entry)
        self.month = next_month(self.month)

    @rule(days=REQUESTS)
    def ask(self, days: Decimal) -> None:
        if can_reserve(self.policy, self.balance, self.promised, days):
            self.pending[self.requests] = days
            self.requests += 1

    @precondition(lambda self: self.pending)
    @rule(data=st.data(), approve=st.booleans())
    def decide(self, data: st.DataObject, approve: bool) -> None:
        request = data.draw(st.sampled_from(sorted(self.pending)))
        days = self.pending.pop(request)
        # An approval the balance no longer covers is refused; the approver rejects instead.
        if approve and can_consume(self.policy, self.balance, days):
            self.entries.append(consume_entry(days, self.month))
            self.approved[request] = days

    @precondition(lambda self: self.approved)
    @rule(data=st.data())
    def cancel_approved(self, data: st.DataObject) -> None:
        request = data.draw(st.sampled_from(sorted(self.approved)))
        entry = reverse_entry(self.approved.pop(request), self.month)
        assert entry is not None
        self.entries.append(entry)

    @rule(days=CORRECTIONS)
    def correct(self, days: Decimal) -> None:
        if can_adjust(self.policy, self.balance, self.promised, days):
            self.entries.append(adjustment_entry(days, self.month))

    @rule()
    def close_the_year(self) -> None:
        before = self.balance
        entry = expiry_entry(self.policy, before, self.month.year)
        if entry is not None:
            self.entries.append(entry)
        cap = self.policy.carry_forward_cap
        assert self.balance == (min(before, cap))
        self.month = date(self.month.year + 1, 1, 1)

    @invariant()
    def the_balance_is_the_sum_of_the_entries_by_type(self) -> None:
        totals = breakdown((entry.entry_type, entry.days) for entry in self.entries)
        assert sum(totals.values(), ZERO) == self.balance

    @invariant()
    def the_balance_stays_at_zero_or_above_unless_allowed(self) -> None:
        if not self.policy.allow_negative:
            assert self.balance >= ZERO

    @invariant()
    def credits_add_and_debits_take_away(self) -> None:
        for entry in self.entries:
            if entry.entry_type in CREDITS:
                assert entry.days > ZERO
            elif entry.entry_type in DEBITS:
                assert entry.days < ZERO
            else:
                assert entry.days != ZERO

    @invariant()
    def a_year_never_accrues_more_than_its_quota(self) -> None:
        accrued: dict[int, Decimal] = {}
        for entry in self.entries:
            if entry.entry_type is EntryType.ACCRUAL:
                year = period_year(entry.period)
                accrued[year] = accrued.get(year, ZERO) + entry.days
        assert all(total <= self.policy.annual_quota for total in accrued.values())

    @invariant()
    def days_are_whole_cents(self) -> None:
        assert all(entry.days == entry.days.quantize(Decimal("0.01")) for entry in self.entries)


TestLedgerHistory = LedgerHistory.TestCase


@given(policy=POLICIES, month=MONTHS, joined=JOIN_DATES)
def test_a_joiners_monthly_credit_is_a_half_day_multiple_up_to_a_full_month(
    policy: Policy, month: date, joined: date
) -> None:
    credit = monthly_credit(policy, month, joined)

    assert ZERO <= credit <= monthly_amount(policy)
    if credit != monthly_amount(policy):
        assert credit % HALF == ZERO


@given(policy=POLICIES, year=st.integers(min_value=2024, max_value=2030), joined=JOIN_DATES)
def test_an_upfront_credit_never_exceeds_the_quota(policy: Policy, year: int, joined: date) -> None:
    credit = upfront_credit(policy, year, joined)

    assert ZERO <= credit <= policy.annual_quota
    if joined.year == year:
        assert credit % HALF == ZERO


@given(days=st.decimals(min_value=0, max_value=1000, places=2))
def test_rounding_down_to_a_half_day_loses_less_than_half_a_day(days: Decimal) -> None:
    rounded = round_down_to_half(days)

    assert rounded <= days < rounded + HALF
    assert rounded % HALF == ZERO


@given(policy=POLICIES, month=MONTHS, joined=JOIN_DATES, left=st.none() | MONTHS)
def test_nobody_accrues_before_joining_or_after_leaving(
    policy: Policy, month: date, joined: date, left: date | None
) -> None:
    entry: Any = accrual_for(policy, month, joined, left)

    if entry is not None:
        assert entry.days > ZERO
        assert joined <= date(month.year, 12, 31)
        if policy.accrual is AccrualKind.MONTHLY:
            assert joined <= next_month(month)
            assert left is None or left >= month.replace(day=1)
        else:
            assert left is None or left >= date(month.year, 1, 1)
