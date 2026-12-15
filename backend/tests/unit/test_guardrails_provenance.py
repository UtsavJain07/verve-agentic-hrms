"""The numbers check: a sentence states only numbers its sources hold, or that need none.

The pool holds the numbers of the run's tool facts, passages and the asker's message; a sentence
with a number absent from all of them is withheld. The current year, and a small count that
equals the number of items the sentence itself lists, need no source.
"""

from decimal import Decimal
from typing import Final

import pytest

from verve.ai.guardrails.provenance import NumberPool, check_numbers, listed_items
from verve.ai.guardrails.verdicts import GuardCheck
from verve.ai.tools.render import facts

RUPEE: Final = "\u20b9"
TOOL_LINES: Final = [
    "Casual leave: 8 days available (10 days balance, 2 days pending).",
    f"Net pay for September 2026: {RUPEE}1,23,456.78; tax deducted 12.5% of gross.",
]


def pool_of(*texts: str, year: int | None = 2026) -> NumberPool:
    """A pool built the way a run builds it: from its facts' numbers and other texts."""
    pool = NumberPool(year=year)
    for fact in facts(TOOL_LINES):
        pool.add(fact.numbers)
    for text in texts:
        pool.add_text(text)
    return pool


@pytest.mark.parametrize(
    "sentence",
    [
        "You have 8 days of casual leave [1].",
        "Your balance is 10 days, with 2 days pending [1].",
        f"Your net pay was {RUPEE}1,23,456.78 [2].",
        "Your net pay was Rs. 123456.78 [2].",
        "Your net pay was about 1.23 lakh [2].",
        "Tax took 12.5 percent of gross [2].",
        "Your leave runs 29 Oct 2026 to 30 Oct 2026 [1].",
        "LV-0154 is still pending [1].",
        "In 2026 you have 8 days left [1].",
    ],
)
def test_a_sentence_whose_numbers_all_have_a_source_passes(sentence: str) -> None:
    assert check_numbers(sentence, pool_of()).ok


@pytest.mark.parametrize(
    ("sentence", "written"),
    [
        ("You have 9 days of casual leave [1].", "9"),
        (f"Your net pay was {RUPEE}1,24,000 [2].", f"{RUPEE}1,24,000"),
        ("Your net pay was about 1.24 lakh [2].", "1.24 lakh"),
        ("Tax took 13% of gross [2].", "13%"),
        ("In 2027 you will have 8 days [1].", "2027"),
        ("You may carry 30 days forward [1].", "30"),
    ],
)
def test_a_sentence_with_a_number_from_nowhere_is_withheld(sentence: str, written: str) -> None:
    verdict = check_numbers(sentence, pool_of())

    assert verdict.check is GuardCheck.NUMBERS
    assert not verdict.ok
    assert verdict.detail == f"{written} is not in the sources"


def test_the_askers_own_numbers_may_come_back() -> None:
    sentence = "Taking 3 days would leave you 5 days [1]."

    assert not check_numbers(sentence, pool_of()).ok
    assert check_numbers(sentence, pool_of("Can I take 3 days, leaving 5?")).ok


def test_a_small_count_of_the_items_the_sentence_lists_needs_no_source() -> None:
    pool = NumberPool()

    assert check_numbers("You have 2 approvals waiting: LV-0145 and LV-0153 [1].", pool).ok
    assert check_numbers("3 people are out: Asha, Ravi and Kiran [1].", pool).ok
    assert not check_numbers("You have 3 approvals waiting: LV-0145 and LV-0153 [1].", pool).ok
    assert not check_numbers("You have 2 approvals waiting [1].", pool).ok


def test_a_count_of_a_list_given_elsewhere_in_the_answer_is_noted_on_the_pool() -> None:
    pool = NumberPool()
    pool.note_list(4)

    assert check_numbers("You have 4 approvals waiting [1].", pool).ok
    assert not check_numbers("You have 5 approvals waiting [1].", pool).ok


def test_only_counts_up_to_ten_need_no_source() -> None:
    items = ", ".join(f"LV-00{n:02d}" for n in range(1, 12))
    pool = NumberPool()

    assert listed_items(f"11 requests: {items} [1].") == 11
    assert not check_numbers(f"11 requests: {items} [1].", pool).ok


def test_the_current_year_needs_no_source_but_only_as_a_count() -> None:
    pool = NumberPool(year=2026)

    assert check_numbers("The 2026 holiday list has it [1].", pool).ok
    assert not check_numbers(f"It costs {RUPEE}2026 [1].", pool).ok


@pytest.mark.parametrize(
    ("sentence", "items"),
    [
        ("Pending: LV-0145, LV-0153 and LV-0154 [1].", 3),
        ("Out on Friday: Asha; Ravi [2].", 2),
        ("Clock-in at 09:31, clock-out at 18:30 [1].", 0),
        ("Nothing is listed here.", 0),
        ("Waiting: LV-0145 [1].", 1),
    ],
)
def test_a_list_is_counted_after_its_colon(sentence: str, items: int) -> None:
    assert listed_items(sentence) == items


def test_numbers_compare_as_values() -> None:
    pool = NumberPool({Decimal("4.5"), Decimal(200000)})

    assert check_numbers("It is 4.50 days [1].", pool).ok
    assert check_numbers("The cap is 2 lakh [1].", pool).ok
    assert check_numbers(f"The cap is {RUPEE}2,00,000 [1].", pool).ok
