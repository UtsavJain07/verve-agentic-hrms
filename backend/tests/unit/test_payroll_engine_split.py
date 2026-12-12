"""Splitting pay: revisions into segments, a CTC into components, and proration by paid days.

Figures use the test fixture's made-up rules: provident fund at 10% of basic up to a 20,000
ceiling, rounded to the rupee; earnings and the monthly CTC to the paisa, half up.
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
from verve.modules.payroll.engine.split import (
    FullMonth,
    earn,
    earning_basis,
    full_month,
    pay_changed,
    pay_segments,
)
from verve.modules.payroll.engine.types import (
    AttendanceSummary,
    LineCode,
    PayRevision,
    PayrollInputError,
    PaySegment,
    Period,
    Structure,
)
from verve.modules.payroll.rules import read_rules_file
from verve.modules.time.models import AttendanceStatus

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
STANDARD: Final = Structure(uuid.UUID(int=1), "Standard", Decimal("0.5"), Decimal("0.4"), True)
OCTOBER: Final = Period(2026, 10)
HOLIDAY: Final = date(2026, 10, 2)
# October 2026 has 22 weekdays; with the holiday, 21 working days.
WORKING: Final = tuple(
    day for day in dates_between(OCTOBER.start, OCTOBER.end) if not is_weekend(day)
)
WORKING_DAYS: Final = tuple(day for day in WORKING if day != HOLIDAY)
AS_OF: Final = date(2026, 10, 26)
LONG_AGO: Final = date(2024, 1, 1)
REVISED: Final = date(2026, 10, 16)


def ctc(amount: str, structure: Structure = STANDARD, start: date = LONG_AGO) -> PayRevision:
    return PayRevision(start, Decimal(amount), structure)


def segment(amount: str, structure: Structure = STANDARD) -> PaySegment:
    return PaySegment(OCTOBER.start, OCTOBER.end, Decimal(amount), structure)


def month_of(
    *,
    join: date = LONG_AGO,
    absent: Collection[date] = (),
    unpaid: Mapping[date, str] | None = None,
) -> AttendanceSummary:
    unpaid_leave = {day: Decimal(days) for day, days in (unpaid or {}).items()}
    present = {day: AttendanceStatus.PRESENT for day in WORKING_DAYS if day not in absent}
    return summarise_attendance(
        period=OCTOBER,
        as_of=AS_OF,
        join_date=join,
        exit_date=None,
        working_dates=WORKING_DAYS,
        attendance={day: status for day, status in present.items() if day < AS_OF},
        unpaid_leave=unpaid_leave,
        leave_dates=set(unpaid_leave),
        rules=RULES,
    )


def fulls_of(*revisions: PayRevision) -> tuple[FullMonth, ...]:
    return tuple(full_month(part, RULES) for part in pay_segments(revisions, OCTOBER))


def amounts(*pairs: tuple[LineCode, str]) -> dict[str, Decimal]:
    return {code: Decimal(amount) for code, amount in pairs}


# Pay segments


def test_one_revision_covers_the_whole_month() -> None:
    assert pay_segments([ctc("1800000")], OCTOBER) == (segment("1800000"),)


def test_a_revision_mid_month_splits_it_in_date_order() -> None:
    revised = PayRevision(REVISED, Decimal(2400000), STANDARD)

    assert pay_segments([revised, ctc("1800000")], OCTOBER) == (
        PaySegment(OCTOBER.start, date(2026, 10, 15), Decimal(1800000), STANDARD),
        PaySegment(REVISED, OCTOBER.end, Decimal(2400000), STANDARD),
    )


def test_revisions_outside_the_month_shape_it_only_where_they_apply() -> None:
    earlier = PayRevision(date(2025, 1, 1), Decimal(1500000), STANDARD)
    current = PayRevision(date(2026, 4, 1), Decimal(1800000), STANDARD)
    later = PayRevision(date(2026, 11, 1), Decimal(2400000), STANDARD)

    assert pay_segments([later, earlier, current], OCTOBER) == (segment("1800000"),)


def test_a_joiner_s_first_revision_starts_their_segment() -> None:
    joined = PayRevision(date(2026, 10, 12), Decimal(1800000), STANDARD)

    assert pay_segments([joined], OCTOBER) == (
        PaySegment(date(2026, 10, 12), OCTOBER.end, Decimal(1800000), STANDARD),
    )


def test_no_revision_gives_no_segment() -> None:
    assert pay_segments([], OCTOBER) == ()


def test_two_revisions_on_one_day_are_refused() -> None:
    clash = [PayRevision(REVISED, Decimal(1), STANDARD), PayRevision(REVISED, Decimal(2), STANDARD)]

    with pytest.raises(PayrollInputError) as raised:
        pay_segments(clash, OCTOBER)

    assert raised.value.code == "pay-revisions-clash"


# Full-month components


def test_a_full_month_splits_the_ctc_exactly() -> None:
    full = full_month(segment("1800000"), RULES)

    # 18,00,000 / 12 = 1,50,000; basic 50% = 75,000; HRA 40% of basic = 30,000;
    # employer PF 10% of 20,000 (basic capped) = 2,000; special = the rest = 43,000.
    assert (full.monthly_ctc, full.basic, full.hra, full.employer_pf, full.special) == (
        Decimal("150000.00"),
        Decimal("75000.00"),
        Decimal("30000.00"),
        Decimal("2000.00"),
        Decimal("43000.00"),
    )
    assert full.gross == Decimal("148000.00")
    assert full.gross + full.employer_pf == full.monthly_ctc
    assert full.components == amounts(
        (LineCode.BASIC, "75000.00"), (LineCode.HRA, "30000.00"), (LineCode.SPECIAL, "43000.00")
    )


def test_a_basic_below_the_ceiling_pays_pf_on_all_of_it() -> None:
    full = full_month(segment("300000"), RULES)

    # 25,000 a month: basic 12,500; HRA 5,000; PF 10% of 12,500 = 1,250; special 6,250.
    assert (full.basic, full.hra, full.employer_pf, full.special) == (
        Decimal("12500.00"),
        Decimal("5000.00"),
        Decimal("1250.00"),
        Decimal("6250.00"),
    )


def test_paise_are_rounded_per_component_and_the_special_allowance_balances() -> None:
    full = full_month(segment("1000000"), RULES)

    # 83,333.333... -> 83,333.33; basic 41,666.665 -> 41,666.67; HRA 16,666.668 -> 16,666.67;
    # special = 83,333.33 - 41,666.67 - 16,666.67 - 2,000 = 22,999.99.
    assert (full.monthly_ctc, full.basic, full.hra, full.special) == (
        Decimal("83333.33"),
        Decimal("41666.67"),
        Decimal("16666.67"),
        Decimal("22999.99"),
    )
    assert full.basic + full.hra + full.special + full.employer_pf == full.monthly_ctc


def test_employer_pf_paid_on_top_leaves_the_ctc_to_the_earnings() -> None:
    on_top = Structure(uuid.UUID(int=2), "On top", Decimal("0.5"), Decimal("0.4"), False)

    full = full_month(segment("1800000", on_top), RULES)

    assert full.employer_pf == Decimal(0)
    assert full.special == Decimal("45000.00")
    assert full.gross == full.monthly_ctc


@pytest.mark.parametrize(
    ("basic", "hra"), [("0", "0.4"), ("1.01", "0.4"), ("0.5", "-0.01"), ("0.5", "1.01")]
)
def test_a_structure_out_of_range_is_refused(basic: str, hra: str) -> None:
    odd = Structure(uuid.UUID(int=3), "Odd", Decimal(basic), Decimal(hra), True)

    with pytest.raises(PayrollInputError) as raised:
        full_month(segment("1800000", odd), RULES)

    assert raised.value.code == "structure-invalid"
    assert "Odd" in raised.value.message


def test_a_structure_with_basic_below_the_wage_share_is_refused() -> None:
    low = Structure(uuid.UUID(int=5), "Low basic", Decimal("0.25"), Decimal("0.4"), True)

    with pytest.raises(PayrollInputError) as raised:
        full_month(segment("1800000", low), RULES)

    assert raised.value.code == "basic-below-share"
    assert raised.value.message == (
        "The salary structure Low basic puts basic pay at 25% of the CTC, below the 30% "
        "social-security wages need; allowances would then count as PF and ESI wages, which "
        "payroll does not work out."
    )


def test_a_structure_with_basic_at_the_wage_share_is_split() -> None:
    at_share = Structure(uuid.UUID(int=6), "At share", Decimal("0.3"), Decimal("0.4"), True)

    full = full_month(segment("1800000", at_share), RULES)

    assert full.basic == Decimal("45000.00")


def test_the_employer_pf_inside_the_ctc_follows_the_month_s_ceilings() -> None:
    rising = RULES.pf.model_copy(
        update={
            "wage_ceiling": (
                *RULES.pf.wage_ceiling,
                RULES.pf.wage_ceiling[0].model_copy(
                    update={"from_": date(2026, 9, 17), "amount": Decimal(30000)}
                ),
            )
        }
    )
    rules = RULES.model_copy(update={"pf": rising})
    september = PaySegment(date(2026, 9, 1), date(2026, 9, 30), Decimal(1800000), STANDARD)

    full = full_month(september, rules)

    # (20,000 x 16 + 30,000 x 14) / 30 = 24,666.67 a month; 10% = 2,466.67 -> 2,467, which the
    # special allowance gives up: 150,000 - 75,000 - 30,000 - 2,467.
    assert full.employer_pf == Decimal("2467.00")
    assert full.special == Decimal("42533.00")
    assert full_month(segment("1800000"), rules).employer_pf == Decimal("3000.00")


@pytest.mark.parametrize(
    ("day", "employer_pf", "special"),
    [
        # The months to come, as the tax projection counts them: one day's ceiling, no split.
        (date(2026, 9, 30), "3000.00", "42000.00"),
        (date(2026, 9, 16), "2000.00", "43000.00"),
    ],
)
def test_a_full_month_at_one_day_s_ceiling_is_not_split(
    day: date, employer_pf: str, special: str
) -> None:
    rising = RULES.pf.model_copy(
        update={
            "wage_ceiling": (
                *RULES.pf.wage_ceiling,
                RULES.pf.wage_ceiling[0].model_copy(
                    update={"from_": date(2026, 9, 17), "amount": Decimal(30000)}
                ),
            )
        }
    )
    rules = RULES.model_copy(update={"pf": rising})
    september = PaySegment(date(2026, 9, 1), date(2026, 9, 30), Decimal(1800000), STANDARD)

    full = full_month(september, rules, ceiling_day=day)

    assert (full.employer_pf, full.special) == (Decimal(employer_pf), Decimal(special))
    assert full.gross + full.employer_pf == full.monthly_ctc == Decimal("150000.00")


def test_a_structure_that_pays_the_pf_on_top_ignores_the_ceiling_day() -> None:
    on_top = Structure(uuid.UUID(int=2), "PF on top", Decimal("0.5"), Decimal("0.4"), False)

    full = full_month(segment("1800000", on_top), RULES, ceiling_day=OCTOBER.end)

    assert (full.employer_pf, full.gross) == (Decimal(0), Decimal("150000.00"))


def test_a_negative_ctc_is_refused() -> None:
    with pytest.raises(PayrollInputError) as raised:
        full_month(segment("-1"), RULES)

    assert raised.value.code == "ctc-negative"


def test_a_ctc_that_cannot_cover_basic_hra_and_pf_is_refused() -> None:
    heavy = Structure(uuid.UUID(int=4), "Heavy", Decimal(1), Decimal("0.5"), True)

    with pytest.raises(PayrollInputError) as raised:
        full_month(segment("1800000", heavy), RULES)

    assert raised.value.code == "special-negative"


# Earning by paid days


def test_a_month_paid_in_full_earns_the_full_month() -> None:
    earned = earn(fulls_of(ctc("1800000")), month_of(), OCTOBER, RULES)

    assert earned.amounts == amounts(
        (LineCode.BASIC, "75000.00"), (LineCode.HRA, "30000.00"), (LineCode.SPECIAL, "43000.00")
    )
    assert earned.paid_days == (Decimal(21),)
    assert earned.working_days == Decimal(21)
    assert earned.gross == Decimal("148000.00")


def test_loss_of_pay_prorates_each_component_over_working_days() -> None:
    summary = month_of(unpaid={date(2026, 10, 5): "0.5"})

    earned = earn(fulls_of(ctc("1800000")), summary, OCTOBER, RULES)

    # 20.5 of 21 days: 75,000 x 20.5 / 21 = 73,214.2857...; 30,000 -> 29,285.714...;
    # 43,000 -> 41,976.190...
    assert earned.amounts == amounts(
        (LineCode.BASIC, "73214.29"), (LineCode.HRA, "29285.71"), (LineCode.SPECIAL, "41976.19")
    )
    assert earned.paid_days == (Decimal("20.5"),)


def test_a_revision_mid_month_pays_each_segment_its_own_days() -> None:
    fulls = fulls_of(ctc("1800000"), PayRevision(REVISED, Decimal(2400000), STANDARD))

    earned = earn(fulls, month_of(), OCTOBER, RULES)

    # 10 working days at 18,00,000 (Oct 1, 5-9, 12-15), 11 at 24,00,000 (Oct 16, 19-23, 26-30).
    # Basic (75,000 x 10 + 1,00,000 x 11) / 21 = 88,095.238...; HRA (30,000 x 10 + 40,000 x 11)
    # / 21 = 35,238.095...; special (43,000 x 10 + 58,000 x 11) / 21 = 50,857.142...
    assert earned.paid_days == (Decimal(10), Decimal(11))
    assert earned.amounts == amounts(
        (LineCode.BASIC, "88095.24"), (LineCode.HRA, "35238.10"), (LineCode.SPECIAL, "50857.14")
    )


def test_loss_of_pay_on_both_sides_of_a_revision_stays_in_its_segment() -> None:
    fulls = fulls_of(ctc("1800000"), PayRevision(REVISED, Decimal(2400000), STANDARD))
    summary = month_of(absent=[date(2026, 10, 6)], unpaid={date(2026, 10, 20): "0.5"})

    earned = earn(fulls, summary, OCTOBER, RULES)

    # 9 days at 18,00,000 and 10.5 at 24,00,000: basic (6,75,000 + 10,50,000) / 21 =
    # 82,142.857...; HRA (2,70,000 + 4,20,000) / 21 = 32,857.142...; special (3,87,000 +
    # 6,09,000) / 21 = 47,428.571...
    assert earned.paid_days == (Decimal(9), Decimal("10.5"))
    assert earned.amounts == amounts(
        (LineCode.BASIC, "82142.86"), (LineCode.HRA, "32857.14"), (LineCode.SPECIAL, "47428.57")
    )


def test_an_eligible_day_without_pay_is_refused() -> None:
    joined_later = fulls_of(PayRevision(date(2026, 10, 12), Decimal(1800000), STANDARD))

    with pytest.raises(PayrollInputError) as raised:
        earn(joined_later, month_of(), OCTOBER, RULES)

    assert raised.value.code == "no-pay"
    assert raised.value.message == "No pay revision covers 2026-10-01."


def test_no_pay_at_all_is_refused() -> None:
    with pytest.raises(PayrollInputError) as raised:
        earn((), month_of(), OCTOBER, RULES)

    assert raised.value.code == "no-pay"
    assert raised.value.message == "No pay revision covers 2026-10."


def test_a_month_without_days_to_prorate_over_is_refused() -> None:
    empty = AttendanceSummary((), (), (), Decimal(0), Decimal(0), Decimal(0), 0, False)

    with pytest.raises(PayrollInputError) as raised:
        earn(fulls_of(ctc("1800000")), empty, OCTOBER, RULES)

    assert raised.value.code == "no-working-days"


def test_a_segment_outside_the_month_is_refused() -> None:
    outside = PaySegment(date(2026, 9, 30), OCTOBER.end, Decimal(1800000), STANDARD)

    with pytest.raises(PayrollInputError) as raised:
        earn([full_month(outside, RULES)], month_of(), OCTOBER, RULES)

    assert raised.value.code == "pay-segment-outside"


def test_overlapping_segments_are_refused() -> None:
    first = PaySegment(OCTOBER.start, REVISED, Decimal(1800000), STANDARD)
    second = PaySegment(REVISED, OCTOBER.end, Decimal(2400000), STANDARD)

    with pytest.raises(PayrollInputError) as raised:
        earn([full_month(first, RULES), full_month(second, RULES)], month_of(), OCTOBER, RULES)

    assert raised.value.code == "pay-segments-overlap"


# Basis


def test_an_earning_s_basis_records_each_segment() -> None:
    fulls = fulls_of(ctc("1800000"), PayRevision(REVISED, Decimal(2400000), STANDARD))
    earned = earn(fulls, month_of(), OCTOBER, RULES)

    basis = earning_basis(LineCode.BASIC, fulls, earned, RULES)

    assert basis == {
        "rate": "0.5",
        "base": "200000.00",
        "cap": None,
        "rounding": {"step": "0.01", "mode": "half_up"},
        "source": None,
        "working_days": "21",
        "segments": [
            {
                "from": "2026-10-01",
                "to": "2026-10-15",
                "structure": "Standard",
                "rate": "0.5",
                "base": "150000.00",
                "full_month": "75000.00",
                "paid_days": "10",
            },
            {
                "from": "2026-10-16",
                "to": "2026-10-31",
                "structure": "Standard",
                "rate": "0.5",
                "base": "200000.00",
                "full_month": "100000.00",
                "paid_days": "11",
            },
        ],
    }


def test_hra_is_a_share_of_basic_and_special_is_what_is_left() -> None:
    fulls = fulls_of(ctc("1800000"))
    earned = earn(fulls, month_of(), OCTOBER, RULES)

    hra = earning_basis(LineCode.HRA, fulls, earned, RULES)
    special = earning_basis(LineCode.SPECIAL, fulls, earned, RULES)

    assert (hra["rate"], hra["base"]) == ("0.4", "75000.00")
    assert (special["rate"], special["base"]) == (None, "150000.00")


# Pay changes


@pytest.mark.parametrize(
    ("effective", "changed"),
    [
        (None, False),
        # A revision on 1 September paid all of September at the new rate.
        (date(2026, 9, 1), False),
        (date(2026, 9, 2), True),
        (REVISED, True),
        (OCTOBER.end, True),
        (date(2026, 11, 1), False),
    ],
)
def test_pay_changed_since_last_month_began(effective: date | None, changed: bool) -> None:
    revisions = [ctc("1500000")]
    if effective is not None:
        revisions.append(PayRevision(effective, Decimal(1800000), STANDARD))

    assert pay_changed(revisions, OCTOBER) is changed
