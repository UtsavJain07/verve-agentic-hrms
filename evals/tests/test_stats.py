"""Estimates with 95% intervals: Wilson's for rates, a seeded bootstrap for means and F1."""

import pytest

from verve_eval.stats import (
    NOTHING,
    Confusion,
    Estimate,
    bootstrap,
    bootstrap_mean,
    f1_of,
    mean,
    wilson,
)


def test_wilson_matches_the_textbook_interval() -> None:
    estimate = wilson(8, 10)

    assert estimate.value == pytest.approx(0.8)
    assert estimate.low == pytest.approx(0.4902, abs=1e-4)
    assert estimate.high == pytest.approx(0.9433, abs=1e-4)
    assert estimate.n == 10


@pytest.mark.parametrize(("successes", "trials"), [(0, 5), (5, 5), (0, 1), (1, 1)])
def test_wilson_stays_inside_zero_and_one(successes: int, trials: int) -> None:
    estimate = wilson(successes, trials)

    assert estimate.low is not None
    assert estimate.high is not None
    assert estimate.value is not None
    assert 0.0 <= estimate.low <= estimate.value <= estimate.high <= 1.0


def test_no_trials_measure_nothing() -> None:
    assert wilson(0, 0) == NOTHING
    assert NOTHING.shown() == "n/a (n=0)"


@pytest.mark.parametrize(("successes", "trials"), [(-1, 3), (4, 3), (0, -1)])
def test_a_count_that_is_not_a_rate_is_refused(successes: int, trials: int) -> None:
    with pytest.raises(ValueError, match="is not a rate"):
        wilson(successes, trials)


def test_the_bootstrap_is_reproducible() -> None:
    values = [0.0, 1.0, 0.5, 0.25, 1.0, 0.0, 0.75, 1.0]

    first = bootstrap_mean(values)
    second = bootstrap_mean(values)

    assert first == second
    assert first.value == pytest.approx(0.5625)
    assert first.low is not None
    assert first.high is not None
    assert first.value is not None
    assert first.low < first.value < first.high
    assert first.n == 8


def test_another_seed_draws_other_samples() -> None:
    values = [(number * number % 17) / 17 for number in range(17)]

    assert bootstrap(values, mean, seed=7) != bootstrap(values, mean)


def test_a_constant_has_no_spread() -> None:
    assert bootstrap_mean([1.0, 1.0, 1.0]) == Estimate(value=1.0, low=1.0, high=1.0, n=3)


def test_an_undefined_statistic_measures_nothing() -> None:
    assert bootstrap([], mean) == Estimate(value=None, low=None, high=None, n=0)
    assert bootstrap([(False, False)], f1_of) == Estimate(value=None, low=None, high=None, n=1)


def test_the_confusion_counts_and_f1() -> None:
    pairs = [(True, True), (True, True), (True, False), (False, True), (False, False)]

    counts = Confusion.of(pairs)

    assert counts == Confusion(true_positive=2, false_positive=1, false_negative=1, true_negative=1)
    assert counts.f1 == pytest.approx(2 / 3)
    assert f1_of(pairs) == pytest.approx(2 / 3)
    assert f1_of([(False, False)]) is None


def test_estimates_are_rounded_and_shown() -> None:
    estimate = Estimate(value=0.81234, low=0.70111, high=0.88949, n=30)

    assert estimate.as_dict() == {"value": 0.8123, "low": 0.7011, "high": 0.8895, "n": 30}
    assert estimate.shown() == "0.812 [0.701, 0.889] (n=30)"
