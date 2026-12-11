"""The impact brief's arithmetic: coverage per day and the policy flags."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Final

from verve.modules.approvals.impact import coverage_by_day, impact_flags
from verve.modules.approvals.schemas import ImpactFlag
from verve.modules.leave.ledger import Policy
from verve.modules.leave.models import AccrualKind

MONDAY: Final = date(2026, 11, 2)
TUESDAY: Final = date(2026, 11, 3)
ASKING, AWAY, ALSO_AWAY = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
CASUAL: Final = Policy(
    annual_quota=Decimal(12), accrual=AccrualKind.MONTHLY, max_consecutive=3, doc_after_days=2
)


def test_coverage_counts_each_person_out_once_a_day_and_rounds_down() -> None:
    out = [
        (ASKING, MONDAY, TUESDAY),
        (AWAY, MONDAY, MONDAY),
        # Two overlapping absences of one person still make one person out.
        (ALSO_AWAY, MONDAY, MONDAY),
        (ALSO_AWAY, MONDAY, TUESDAY),
    ]

    days = coverage_by_day(6, [MONDAY, TUESDAY], out)

    assert [(day.date, day.out, day.present, day.coverage) for day in days] == [
        (MONDAY, 3, 3, 50),
        (TUESDAY, 2, 4, 66),
    ]


def test_a_team_of_nobody_is_fully_covered_and_never_below_zero() -> None:
    assert coverage_by_day(0, [MONDAY], [])[0].coverage == 100
    assert (
        coverage_by_day(1, [MONDAY], [(ASKING, MONDAY, MONDAY), (AWAY, MONDAY, MONDAY)])[0].present
        == 0
    )


def test_the_flags_name_each_policy_point_in_a_fixed_order() -> None:
    assert impact_flags(CASUAL, Decimal(2), Decimal(5)) == []
    assert impact_flags(CASUAL, Decimal(4), Decimal(-1)) == [
        ImpactFlag.OVER_MAX_CONSECUTIVE,
        ImpactFlag.DOCUMENT_NEEDED,
        ImpactFlag.NEGATIVE_BALANCE,
    ]
    assert impact_flags(Policy(Decimal(12), AccrualKind.UPFRONT), Decimal(30), Decimal(0)) == []
