"""Why a job changed: a move up or down the grade ladder, or a transfer."""

import pytest

from verve.modules.org.grades import job_change_reason
from verve.modules.org.models import JobChange

LADDER = {"L1": 1, "L2": 2, "L3": 3}


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("L2", "L3", JobChange.PROMOTION),
        ("L1", "L3", JobChange.PROMOTION),
        ("L3", "L2", JobChange.DEMOTION),
        ("L2", "L2", JobChange.TRANSFER),
        # A grade written before the ladder existed has no rank to compare.
        ("Senior", "L3", JobChange.TRANSFER),
        ("L3", "Senior", JobChange.TRANSFER),
    ],
)
def test_a_move_between_ranked_grades_is_a_promotion_or_a_demotion(
    old: str, new: str, reason: JobChange
) -> None:
    assert job_change_reason(old, new, LADDER) is reason


def test_without_a_ladder_every_change_of_grade_is_a_transfer() -> None:
    assert job_change_reason("L1", "L3", {}) is JobChange.TRANSFER
