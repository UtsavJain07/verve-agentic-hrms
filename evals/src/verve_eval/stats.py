"""Estimates with 95% intervals: Wilson's for rates, the bootstrap for means and F1.

A rate (successes out of trials) gets Wilson's score interval, which stays inside [0, 1] and
behaves with few trials. A mean, or an F1 over items, gets a percentile bootstrap interval: 1,000
resamples of the items with replacement, drawn from a generator seeded with 42, so the same
outcomes always give the same interval.
"""

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

Z_95: Final = 1.959963984540054
RESAMPLES: Final = 1_000
SEED: Final = 42
LOW_PERCENTILE: Final = 0.025
HIGH_PERCENTILE: Final = 0.975


@dataclass(frozen=True, slots=True)
class Estimate:
    """A measured value and its 95% interval; all `None` when nothing was measured.

    Attributes:
        value: The value.
        low: The interval's lower end.
        high: The interval's upper end.
        n: How many trials or items it is measured on.
    """

    value: float | None
    low: float | None
    high: float | None
    n: int

    def as_dict(self) -> dict[str, float | int | None]:
        """Return the estimate as JSON values, rounded to four places."""
        return {
            "value": _rounded(self.value),
            "low": _rounded(self.low),
            "high": _rounded(self.high),
            "n": self.n,
        }

    def shown(self) -> str:
        """Return the estimate as a report shows it, such as `0.812 [0.701, 0.889] (n=30)`."""
        if self.value is None or self.low is None or self.high is None:
            return f"n/a (n={self.n})"
        return f"{self.value:.3f} [{self.low:.3f}, {self.high:.3f}] (n={self.n})"


NOTHING: Final = Estimate(value=None, low=None, high=None, n=0)


def wilson(successes: int, trials: int) -> Estimate:
    """Return a rate with Wilson's 95% score interval.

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


def bootstrap[ItemT](
    items: Sequence[ItemT],
    statistic: Callable[[Sequence[ItemT]], float | None],
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> Estimate:
    """Return a statistic of items with its 95% percentile bootstrap interval.

    Args:
        items: The items, such as one outcome per eval item.
        statistic: The statistic of a sample; `None` when a sample does not define it (such as
            F1 of a sample without a positive).
        resamples: How many samples to draw.
        seed: The seed of the generator that draws them.

    Returns:
        The statistic of all items, and the 2.5th and 97.5th percentiles of its resamples.
    """
    value = statistic(items) if items else None
    if value is None:
        return Estimate(value=None, low=None, high=None, n=len(items))
    draw = random.Random(seed)  # noqa: S311 - a reproducible resample, not a secret
    samples = sorted(
        sample
        for sample in (
            statistic([items[draw.randrange(len(items))] for _ in items]) for _ in range(resamples)
        )
        if sample is not None
    )
    return Estimate(
        value=value,
        low=_percentile(samples, LOW_PERCENTILE),
        high=_percentile(samples, HIGH_PERCENTILE),
        n=len(items),
    )


def mean(values: Sequence[float]) -> float | None:
    """Return the mean of values; `None` for none."""
    return math.fsum(values) / len(values) if values else None


def bootstrap_mean(values: Sequence[float]) -> Estimate:
    """Return the mean of values with its bootstrap interval."""
    return bootstrap(values, mean)


@dataclass(frozen=True, slots=True)
class Confusion:
    """Predictions of a yes-or-no outcome against the truth.

    Attributes:
        true_positive: Predicted yes, and it was.
        false_positive: Predicted yes, and it was not.
        false_negative: Predicted no, and it was yes.
        true_negative: Predicted no, and it was not.
    """

    true_positive: int
    false_positive: int
    false_negative: int
    true_negative: int

    @classmethod
    def of(cls, pairs: Sequence[tuple[bool, bool]]) -> "Confusion":
        """Count `(predicted, actual)` pairs."""
        return cls(
            true_positive=sum(predicted and actual for predicted, actual in pairs),
            false_positive=sum(predicted and not actual for predicted, actual in pairs),
            false_negative=sum(not predicted and actual for predicted, actual in pairs),
            true_negative=sum(not predicted and not actual for predicted, actual in pairs),
        )

    @property
    def f1(self) -> float | None:
        """F1 of the positive class; `None` when there is no positive, predicted or actual."""
        positives = 2 * self.true_positive + self.false_positive + self.false_negative
        return 2 * self.true_positive / positives if positives else None


def f1_of(pairs: Sequence[tuple[bool, bool]]) -> float | None:
    """Return F1 of `(predicted, actual)` pairs."""
    return Confusion.of(pairs).f1


def _percentile(ordered: Sequence[float], share: float) -> float | None:
    """Return a percentile of sorted values, interpolating between neighbours."""
    if not ordered:
        return None
    position = share * (len(ordered) - 1)
    below = math.floor(position)
    above = min(below + 1, len(ordered) - 1)
    fraction = position - below
    return ordered[below] + (ordered[above] - ordered[below]) * fraction


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 4)
