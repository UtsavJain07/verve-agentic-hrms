"""Progress of key results and goals, worked out when read and never stored.

A key result's progress is how far its current value has moved from the start towards the
target, as a percentage clamped to 0-100: a target below the start counts down. A goal's progress
is the mean of its key results' progress, or 0 without any. Each is rounded once, to 0.1 and half
up: a goal's mean is taken of the unrounded values, so rounding never adds up.
"""

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

TENTH: Final = Decimal("0.1")
NONE: Final = Decimal(0)
ALL: Final = Decimal(100)


def exact_progress(start: Decimal, target: Decimal, current: Decimal) -> Decimal:
    """Return a key result's progress, 0 to 100, before rounding.

    Args:
        start: Where it started.
        target: Where it should get to.
        current: Where it is now.

    Returns:
        The share of the way from `start` to `target` that `current` has come, in percent.
    """
    if target == start:
        # The database never holds such a key result; reaching the target is all there is.
        return ALL if current == target else NONE
    share = (current - start) / (target - start)
    if share <= 0:
        return NONE
    if share >= 1:
        return ALL
    return share * ALL


def rounded(progress: Decimal) -> Decimal:
    """Return a progress rounded to 0.1, half up."""
    return progress.quantize(TENTH, rounding=ROUND_HALF_UP)


def key_result_progress(start: Decimal, target: Decimal, current: Decimal) -> Decimal:
    """Return a key result's progress, `0.0` to `100.0`."""
    return rounded(exact_progress(start, target, current))


def goal_progress(key_results: Iterable[tuple[Decimal, Decimal, Decimal]]) -> Decimal:
    """Return a goal's progress from its key results' `(start, target, current)` values.

    Returns:
        The mean of the key results' exact progress, rounded once; `0.0` without key results.
    """
    values = [exact_progress(*values) for values in key_results]
    if not values:
        return rounded(NONE)
    return rounded(sum(values, NONE) / len(values))
