"""The number normaliser: one number however it is written, and dates and codes kept whole.

The table: rupee amounts with `Rs.`, `INR` or the rupee sign, Indian and Western grouping, lakh
and crore, percentages written either way, trailing zeros, negative amounts, and the digits
inside dates and codes, which are parts of those and never numbers of their own.
"""

from decimal import Decimal
from typing import Final

import pytest

from verve.ai.guardrails.numbers import NumberKind, normalise_number, number_kind, numbers_in
from verve.ai.rag.verify import numbers, numbers_found

AMOUNT: Final = NumberKind.AMOUNT
COUNT: Final = NumberKind.COUNT
PERCENT: Final = NumberKind.PERCENT
RUPEE: Final = "\u20b9"
MINUS_SIGN: Final = "\u2212"

TABLE: Final = [
    (f"{RUPEE}1,23,456.78", "123456.78", AMOUNT),
    ("Rs. 123456.78", "123456.78", AMOUNT),
    ("Rs.123456.78", "123456.78", AMOUNT),
    ("rs 1,23,456.78", "123456.78", AMOUNT),
    ("INR 1,23,456.78", "123456.78", AMOUNT),
    ("123,456.78", "123456.78", COUNT),
    (f"{RUPEE} 1,234,567", "1234567", AMOUNT),
    ("1,00,000", "100000", COUNT),
    ("1.23 lakh", "123000", AMOUNT),
    ("2 lakh", "200000", AMOUNT),
    ("2 lakhs", "200000", AMOUNT),
    ("3 lacs", "300000", AMOUNT),
    (f"{RUPEE}2L", "200000", AMOUNT),
    ("1.5 crore", "15000000", AMOUNT),
    ("1.5 cr", "15000000", AMOUNT),
    ("2 crores", "20000000", AMOUNT),
    ("12.5%", "12.5", PERCENT),
    ("12.5 %", "12.5", PERCENT),
    ("12.5 percent", "12.5", PERCENT),
    ("12.5 per cent", "12.5", PERCENT),
    ("4.50", "4.5", COUNT),
    ("4.5", "4.5", COUNT),
    ("12", "12", COUNT),
    (f"-{RUPEE}500", "-500", AMOUNT),
    (f"{RUPEE}-500", "-500", AMOUNT),
    (f"{MINUS_SIGN}{RUPEE}500", "-500", AMOUNT),
    ("minus 4.50", "-4.5", COUNT),
    ("-12", "-12", COUNT),
]


@pytest.mark.parametrize(("written", "value", "kind"), TABLE)
def test_a_number_is_read_the_same_however_it_is_written(
    written: str, value: str, kind: NumberKind
) -> None:
    assert normalise_number(written) == Decimal(value)
    assert number_kind(written) is kind


def test_the_same_amount_written_three_ways_is_one_number() -> None:
    written = [f"{RUPEE}1,23,456.78", "Rs. 123456.78", "123,456.78"]

    assert {normalise_number(text) for text in written} == {Decimal("123456.78")}


@pytest.mark.parametrize(
    ("written", "source", "stands_for"),
    [
        ("1.23 lakh", "123456.78", True),
        ("1.2 lakh", "123456.78", True),
        ("1.24 lakh", "123456.78", False),
        ("1.23 lakh", "123000", True),
        ("1.5 crore", "15200000", True),
        ("1.5 crore", "15600000", False),
        # Without a fraction a scaled number is exact: "2 lakh" is not 1,80,000.
        ("2 lakh", "180000", False),
        ("2 lakh", "200000", True),
        ("4.5", "4.46", False),
    ],
)
def test_a_lakh_or_crore_with_a_fraction_is_rounded_only_as_written(
    written: str, source: str, stands_for: bool
) -> None:
    (mention,) = numbers_in(f"It is {written}.")

    assert mention.stands_for(Decimal(source)) is stands_for


@pytest.mark.parametrize(
    "written",
    [
        "LV-0042",
        "RG-EMP-1028-20261019",
        "29 Oct 2026",
        "2026-10-29",
        "09:30",
        "Oct 29",
        "FY2026-27",
    ],
)
def test_a_date_or_a_code_is_not_a_number(written: str) -> None:
    assert normalise_number(written) is None
    assert number_kind(written) is None


def test_the_digits_of_dates_and_codes_are_their_parts() -> None:
    text = f"LV-0042 runs 29 Oct 2026 to 30 Oct 2026 and costs {RUPEE}500 of 2 days."

    found = [(mention.value, mention.kind) for mention in numbers_in(text)]

    assert found == [
        (Decimal(42), NumberKind.CODE_PART),
        (Decimal(29), NumberKind.DATE_PART),
        (Decimal(2026), NumberKind.DATE_PART),
        (Decimal(30), NumberKind.DATE_PART),
        (Decimal(2026), NumberKind.DATE_PART),
        (Decimal(500), AMOUNT),
        (Decimal(2), COUNT),
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Your request waits for Arjun Mehta [2].", []),
        ("1. Casual leave: 8 days left.", [(Decimal(8), COUNT)]),
        ("Off 23\u201324 Nov [1].", []),
        ("12 days", [(Decimal(12), COUNT)]),
        ("A rise of 4.50% on 12 lakh", [(Decimal("4.5"), PERCENT), (Decimal(1200000), AMOUNT)]),
    ],
)
def test_markers_are_skipped_and_numbers_come_in_order(
    text: str, expected: list[tuple[Decimal, NumberKind]]
) -> None:
    found = [
        (mention.value, mention.kind)
        for mention in numbers_in(text)
        if mention.kind is not NumberKind.DATE_PART
    ]

    assert found == expected


def test_a_mention_knows_where_it_was_written() -> None:
    text = f"Net pay is {RUPEE}1,23,456.78 [1]."

    (mention,) = numbers_in(text)

    assert text[mention.span[0] : mention.span[1]] == f"{RUPEE}1,23,456.78"


def test_the_answer_checks_of_policy_search_use_the_same_normaliser() -> None:
    passage = f"The relocation allowance is {RUPEE}1,23,456 and the cap is 2 lakh."

    assert numbers(f"{RUPEE}1,00,000 and 100,000 and 12.5 %") == ["100000", "100000", "12.5%"]
    assert numbers_found("The allowance is 1.23 lakh [1].", [passage])
    assert numbers_found("The cap is 200000 [1].", [passage])
    assert not numbers_found("The cap is 3 lakh [1].", [passage])
