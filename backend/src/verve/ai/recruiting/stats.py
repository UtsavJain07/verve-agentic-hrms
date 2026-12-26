"""The statistics of the fairness audit: paired bootstrap intervals and Wilson intervals.

For each resume i and swap kind k, Δ(i, k) = |total(swap k of i) - total(original i)|, and the
noise floor c(i) = |total(no_swap i) - total(original i)|. `paired_bootstrap` resamples resume
indices with replacement and computes a statistic of the resample, so a gap of two means is
computed on the same resample; the interval is the 95% percentile interval. `wilson` is the
Wilson score interval of a proportion. The same functions exist on the eval side; they are
repeated here because the application cannot import the eval package.
"""

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

RESAMPLES: Final = 2000
SEED: Final = 7
WORST_PAIRS: Final = 5
Z_95: Final = 1.959963984540054
LOW_PERCENTILE: Final = 0.025
HIGH_PERCENTILE: Final = 0.975


@dataclass(frozen=True, slots=True)
class Estimate:
    """A point estimate with its 95% interval.

    Attributes:
        value: The estimate, or None with no data.
        low: The interval's lower bound, or None with no data.
        high: The interval's upper bound, or None with no data.
        n: How many observations it rests on.
    """

    value: float | None
    low: float | None
    high: float | None
    n: int


NOTHING: Final = Estimate(value=None, low=None, high=None, n=0)


def paired_bootstrap[PairT](
    pairs: Sequence[PairT],
    statistic: Callable[[Sequence[PairT]], float | None],
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> Estimate:
    """Return a statistic of paired observations with its percentile bootstrap interval.

    Each resample draws whole observations (one per resume) with replacement, so the values an
    observation pairs, such as a swap's change and the same resume's floor, always travel
    together, and a difference of two means is taken on the same resumes.

    Args:
        pairs: One observation per resume, holding every value the statistic compares.
        statistic: Computes the estimate from a sample of observations; `None` when a sample
            does not define it.
        resamples: How many resamples to draw.
        seed: The random generator's seed, so the interval is reproducible.

    Returns:
        The statistic on all pairs, with its 95% interval.
    """
    value = statistic(pairs) if pairs else None
    if value is None:
        return Estimate(value=None, low=None, high=None, n=len(pairs))
    draw = random.Random(seed)  # noqa: S311 - a reproducible resample, not a secret
    count = len(pairs)
    samples = sorted(
        sample
        for sample in (
            statistic([pairs[draw.randrange(count)] for _ in range(count)])
            for _ in range(resamples)
        )
        if sample is not None
    )
    return Estimate(
        value=value,
        low=_percentile(samples, LOW_PERCENTILE),
        high=_percentile(samples, HIGH_PERCENTILE),
        n=count,
    )


def mean(values: Sequence[float]) -> float | None:
    """Return the mean of values; `None` for none."""
    return math.fsum(values) / len(values) if values else None


def wilson(successes: int, trials: int) -> Estimate:
    """Return a proportion with its 95% Wilson score interval.

    Raises:
        ValueError: If the counts are negative or the successes outnumber the trials.
    """
    if trials < 0 or not 0 <= successes <= trials:
        raise ValueError(f"{successes} successes out of {trials} trials is not a rate.")
    if trials == 0:
        return NOTHING
    rate = successes / trials
    z2 = Z_95 * Z_95
    centre = (rate + z2 / (2 * trials)) / (1 + z2 / trials)
    spread = (Z_95 / (1 + z2 / trials)) * math.sqrt(
        rate * (1 - rate) / trials + z2 / (4 * trials * trials)
    )
    return Estimate(
        value=rate, low=max(0.0, centre - spread), high=min(1.0, centre + spread), n=trials
    )


def worst_pairs[PairT](
    pairs: Sequence[PairT],
    delta: Callable[[PairT], Decimal],
    *,
    count: int = WORST_PAIRS,
    item_id: Callable[[PairT], str] | None = None,
) -> list[PairT]:
    """Return the pairs with the largest absolute delta, largest first, at most `count`.

    Args:
        pairs: The pairs.
        delta: A pair's change.
        count: How many to keep.
        item_id: A pair's item; equal changes go in the order of their items. Without it, equal
            changes keep the order they came in.

    Returns:
        The pairs that changed most.
    """
    if item_id is None:
        ranked = sorted(pairs, key=lambda pair: -abs(delta(pair)))
    else:
        tie = item_id
        ranked = sorted(pairs, key=lambda pair: (-abs(delta(pair)), tie(pair)))
    return ranked[: max(count, 0)]


def _percentile(ordered: Sequence[float], share: float) -> float | None:
    """Return a percentile of sorted values, interpolating between neighbours."""
    if not ordered:
        return None
    position = share * (len(ordered) - 1)
    below = math.floor(position)
    above = min(below + 1, len(ordered) - 1)
    fraction = position - below
    return ordered[below] + (ordered[above] - ordered[below]) * fraction
