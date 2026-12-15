"""How tool results read: one way to write a date, an amount and a count, and their facts."""

from datetime import date
from decimal import Decimal
from typing import Final

import pytest

from verve.ai.guardrails.numbers import normalise_number
from verve.ai.tools.leave import leave_dates
from verve.ai.tools.render import (
    date_span,
    days,
    facts,
    human_date,
    joined,
    month_label,
    number,
    person,
    rupees,
)
from verve.ai.tools.time import status_word, worked
from verve.core.workdays import Half

RUPEE: Final = "\u20b9"
DASH: Final = "\u2013"


def test_dates_are_written_one_way() -> None:
    assert human_date(date(2026, 10, 29)) == "Thu 29 Oct 2026"
    assert date_span(date(2026, 10, 29), date(2026, 10, 29)) == "Thu 29 Oct 2026"
    assert date_span(date(2026, 10, 29), date(2026, 10, 30)) == f"Thu 29 Oct {DASH} Fri 30 Oct 2026"
    assert date_span(date(2026, 12, 31), date(2027, 1, 1)) == (
        f"Thu 31 Dec 2026 {DASH} Fri 1 Jan 2027"
    )
    assert month_label("2026-09") == "September 2026"


@pytest.mark.parametrize(
    ("amount", "written"),
    [
        (Decimal("123456.78"), f"{RUPEE}1,23,456.78"),
        (Decimal("123456.00"), f"{RUPEE}1,23,456"),
        (1234567, f"{RUPEE}12,34,567"),
        (999, f"{RUPEE}999"),
        (Decimal(-500), f"-{RUPEE}500"),
    ],
)
def test_amounts_are_rupees_with_indian_grouping(amount: Decimal | int, written: str) -> None:
    assert rupees(amount) == written
    # What a tool writes, the answer's checks read back as the same number.
    assert normalise_number(written) == Decimal(amount)


def test_numbers_and_days_drop_trailing_zeros() -> None:
    assert number(Decimal("2.00")) == "2"
    assert number(Decimal("1.50")) == "1.5"
    assert number(Decimal("-0.0")) == "0"
    assert days(1) == "1 day"
    assert days(Decimal("1.5")) == "1.5 days"
    assert days(Decimal("2.0")) == "2 days"


def test_lists_and_people() -> None:
    assert joined(["LV-0145", "", "LV-0153"]) == "LV-0145; LV-0153"
    assert joined([]) == "none"
    assert person("Priya Nair", "EMP-1028") == "Priya Nair (EMP-1028)"


def test_a_fact_carries_the_numbers_an_answer_must_source() -> None:
    (fact,) = facts([f"LV-0154: 2 days from 23 Nov 2026, {RUPEE}1,500 and 12.5% [1]"])

    assert fact.numbers == [Decimal(2), Decimal(1500), Decimal("12.5")]


@pytest.mark.parametrize(
    ("start_half", "end_half", "span"),
    [
        (Half.FIRST, Half.SECOND, f"Thu 29 Oct {DASH} Fri 30 Oct 2026"),
        (Half.SECOND, Half.SECOND, f"Thu 29 Oct {DASH} Fri 30 Oct 2026 (from the afternoon)"),
        (
            Half.SECOND,
            Half.FIRST,
            f"Thu 29 Oct {DASH} Fri 30 Oct 2026 (from the afternoon, until noon on the last day)",
        ),
    ],
)
def test_leave_dates_say_which_halves(start_half: Half, end_half: Half, span: str) -> None:
    written = leave_dates(date(2026, 10, 29), date(2026, 10, 30), start_half, end_half)

    assert written == span


def test_attendance_words() -> None:
    assert status_word(None) == "no record yet"
    assert worked(539) == "8 h 59 min"
    assert worked(480) == "8 h"
