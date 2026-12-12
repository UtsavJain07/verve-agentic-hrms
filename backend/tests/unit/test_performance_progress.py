"""Progress of key results and goals: how far from start to target, rounded once to 0.1."""

from decimal import Decimal

import pytest

from verve.modules.performance.progress import goal_progress, key_result_progress


@pytest.mark.parametrize(
    ("start", "target", "current", "progress"),
    [
        ("0", "10", "5", "50.0"),
        ("0", "10", "0", "0.0"),
        ("0", "10", "10", "100.0"),
        # Past the target or behind the start, progress stays between 0 and 100.
        ("0", "10", "12", "100.0"),
        ("0", "10", "-3", "0.0"),
        # A target below the start: progress counts down.
        ("12", "7", "9.5", "50.0"),
        ("12", "7", "13", "0.0"),
        ("12", "7", "6", "100.0"),
        ("3.5", "4.5", "4.25", "75.0"),
        ("0", "3", "1", "33.3"),
        ("0", "3", "2", "66.7"),
        # Halves round up.
        ("0", "16", "1", "6.3"),
        ("0", "80", "1", "1.3"),
    ],
)
def test_a_key_results_progress_is_how_far_it_has_come_from_start_to_target(
    start: str, target: str, current: str, progress: str
) -> None:
    result = key_result_progress(Decimal(start), Decimal(target), Decimal(current))

    assert str(result) == progress


def test_a_goals_progress_is_the_mean_of_its_key_results_rounded_once() -> None:
    key_results = [
        (Decimal(0), Decimal(16), Decimal(1)),  # 6.25, shown as 6.3
        (Decimal(0), Decimal(10), Decimal(0)),  # 0.0
    ]

    # Rounding the key results first would give (6.3 + 0.0) / 2 = 3.15, shown as 3.2.
    assert str(goal_progress(key_results)) == "3.1"


def test_a_goal_without_key_results_has_made_no_progress() -> None:
    assert str(goal_progress([])) == "0.0"
