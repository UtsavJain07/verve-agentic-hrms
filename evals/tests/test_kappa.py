"""Cohen's kappa, plain and weighted, its bootstrap interval and the quote rule.

The tables are worked by hand in the comments: observed and chance agreement for plain kappa, and
the weighted sums of observed and expected disagreement for the weighted ones, with the categories
ordered incorrect < partial < correct.
"""

import math

import pytest

from verve_eval.stats import Estimate, cohen_kappa, kappa_estimate, quotable

LEVELS = ("incorrect", "partial", "correct")
YES_NO = ("no", "yes")


def pairs(*counts: tuple[str, str, int]) -> list[tuple[str, str]]:
    return [(first, second) for first, second, count in counts for _ in range(count)]


# A 2x2 table of 50 items: 20 both yes, 15 both no, 5 yes then no, 10 no then yes.
# Observed 35/50 = 0.7; chance 0.5 x 0.6 + 0.5 x 0.4 = 0.5; kappa (0.7 - 0.5) / 0.5 = 0.4.
TWO_BY_TWO = pairs(("yes", "yes", 20), ("yes", "no", 5), ("no", "yes", 10), ("no", "no", 15))
# Perfect: every item rated alike, in all three levels.
PERFECT = pairs(("correct", "correct", 4), ("partial", "partial", 3), ("incorrect", "incorrect", 3))
# Chance: each of the four cells holds 25; observed 0.5 equals chance 0.5.
CHANCE = pairs(("yes", "yes", 25), ("yes", "no", 25), ("no", "yes", 25), ("no", "no", 25))
# One disagreement in ten: first rater correct 5, partial 3, incorrect 2; second 4, 4, 2.
# Plain: observed 0.9, chance (5x4 + 3x4 + 2x2) / 100 = 0.36, kappa 0.54 / 0.64 = 0.84375.
# Linear: observed disagreement 0.5 (one pair one level apart); expected
# (0.5x2x4 + 1x2x4 + 0.5x3x2 + 0.5x3x4 + 1x5x2 + 0.5x5x4) / 10 = 41 / 10; kappa 1 - 0.5 / 4.1.
# Quadratic: observed 0.25; expected 29.5 / 10; kappa 1 - 0.25 / 2.95.
ONE_OFF = pairs(
    ("correct", "correct", 4),
    ("partial", "partial", 3),
    ("incorrect", "incorrect", 2),
    ("correct", "partial", 1),
)
# Every pair one level apart, two of each: marginals 2, 4, 2 for both raters.
# Plain: observed 0, chance 24 / 64 = 0.375, kappa -0.375 / 0.625 = -0.6.
# Linear: observed 8 x 0.5 = 4, expected 24 / 8 = 3, kappa 1 - 4 / 3.
# Quadratic: observed 8 x 0.25 = 2, expected 16 / 8 = 2, kappa 0.
ALL_OFF_BY_ONE = pairs(
    ("incorrect", "partial", 2),
    ("partial", "correct", 2),
    ("correct", "partial", 2),
    ("partial", "incorrect", 2),
)


def test_plain_kappa_of_the_textbook_two_by_two_table() -> None:
    assert cohen_kappa(TWO_BY_TWO, YES_NO) == pytest.approx(0.4)


@pytest.mark.parametrize("weights", ["none", "linear", "quadratic"])
def test_perfect_agreement_is_one(weights: str) -> None:
    assert cohen_kappa(PERFECT, LEVELS, weights=weights) == 1.0  # type: ignore[arg-type]


def test_identical_labels_give_one() -> None:
    labels = ["correct", "partial", "incorrect", "correct", "partial"]
    assert cohen_kappa([(label, label) for label in labels], LEVELS) == 1.0


def test_agreement_by_chance_alone_is_zero() -> None:
    assert cohen_kappa(CHANCE, YES_NO) == pytest.approx(0.0)


def test_one_disagreement_plain_linear_and_quadratic() -> None:
    assert cohen_kappa(ONE_OFF, LEVELS) == pytest.approx(0.84375)
    assert cohen_kappa(ONE_OFF, LEVELS, weights="linear") == pytest.approx(1 - 0.5 / 4.1)
    assert cohen_kappa(ONE_OFF, LEVELS, weights="quadratic") == pytest.approx(1 - 0.25 / 2.95)


def test_all_off_by_one_plain_linear_and_quadratic() -> None:
    assert cohen_kappa(ALL_OFF_BY_ONE, LEVELS) == pytest.approx(-0.6)
    assert cohen_kappa(ALL_OFF_BY_ONE, LEVELS, weights="linear") == pytest.approx(-1 / 3)
    assert cohen_kappa(ALL_OFF_BY_ONE, LEVELS, weights="quadratic") == pytest.approx(0.0)


def test_linear_weights_read_lower_than_quadratic_on_near_misses() -> None:
    linear = cohen_kappa(ONE_OFF, LEVELS, weights="linear")
    quadratic = cohen_kappa(ONE_OFF, LEVELS, weights="quadratic")
    assert linear is not None
    assert quadratic is not None
    assert linear < quadratic


def test_a_single_category_set_is_undefined_never_nan() -> None:
    same = [("correct", "correct")] * 6

    assert cohen_kappa(same, LEVELS) is None
    assert cohen_kappa(same, LEVELS, weights="linear") is None
    estimate = kappa_estimate(same, LEVELS)
    assert estimate.value is None
    assert estimate.low is None
    assert estimate.high is None
    assert estimate.n == 6


def test_no_pairs_or_one_category_is_undefined() -> None:
    assert cohen_kappa([], LEVELS) is None
    assert cohen_kappa([("yes", "yes")], ("yes",)) is None


def test_a_rating_outside_the_categories_is_refused() -> None:
    with pytest.raises(ValueError, match="not one of the categories"):
        cohen_kappa([("correct", "wrong")], LEVELS)


def test_a_repeated_category_is_refused() -> None:
    with pytest.raises(ValueError, match="listed twice"):
        cohen_kappa([("yes", "yes")], ("yes", "yes"))


def test_the_bootstrap_interval_is_reproducible_and_holds_the_estimate() -> None:
    first = kappa_estimate(ONE_OFF * 3, LEVELS, weights="linear")
    second = kappa_estimate(ONE_OFF * 3, LEVELS, weights="linear")

    assert first == second
    assert first.value is not None
    assert first.low is not None
    assert first.high is not None
    assert first.low <= first.value <= first.high
    assert first.n == 30
    assert not math.isnan(first.value)


def test_another_seed_draws_other_resamples() -> None:
    seeded = kappa_estimate(TWO_BY_TWO, YES_NO, seed=42)
    other = kappa_estimate(TWO_BY_TWO, YES_NO, seed=7)

    assert seeded.value == other.value
    assert (seeded.low, seeded.high) != (other.low, other.high)


def test_too_many_undefined_resamples_make_the_interval_undefined() -> None:
    # One disagreement in 40 items: most resamples miss it and rate every item alike.
    rare = [("yes", "yes")] * 39 + [("yes", "no")]

    estimate = kappa_estimate(rare, YES_NO)

    assert estimate.undefined > 50
    assert estimate.low is None
    assert estimate.high is None


@pytest.mark.parametrize(
    ("value", "low", "expected"),
    [(0.59, 0.45, False), (0.62, 0.39, False), (0.60, 0.40, True), (0.8, 0.7, True)],
)
def test_the_quote_rule(value: float, low: float, expected: bool) -> None:
    assert quotable(Estimate(value=value, low=low, high=0.9, n=80)) is expected


def test_an_undefined_kappa_is_never_quotable() -> None:
    assert not quotable(Estimate(value=None, low=None, high=None, n=0))
    assert not quotable(Estimate(value=0.9, low=None, high=None, n=80))
