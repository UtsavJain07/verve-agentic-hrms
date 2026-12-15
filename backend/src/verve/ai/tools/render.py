"""How tool results read: codes, human dates, rupees with Indian grouping, and their facts.

The model and the answer's checks read the same words, so a date is always written one way
("Thu 29 Oct 2026"), an amount one way ("₹1,23,456") and a count of days one way ("1.5 days").
Every number a line states becomes a fact's number, which the answer may then repeat.
"""

from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from typing import Final

from verve.ai.guardrails.numbers import CHECKED_KINDS, numbers_in
from verve.ai.tools.base import Fact

LIST_SEPARATOR: Final = "; "
DASH: Final = "\u2013"  # an en dash, as ranges are written
NONE_WORD: Final = "none"
_LAST_GROUP: Final = 3
_PAIR: Final = 2


def human_date(day: date) -> str:
    """Return a date as "Thu 29 Oct 2026"."""
    return f"{day:%a} {day.day} {day:%b %Y}"


def short_date(day: date) -> str:
    """Return a date without its year, as "Thu 29 Oct", for the first date of a range."""
    return f"{day:%a} {day.day} {day:%b}"


def date_span(start: date, end: date) -> str:
    """Return a range of dates, "Thu 29 Oct to Fri 30 Oct 2026" with an en dash, or one date."""
    if start == end:
        return human_date(start)
    first = short_date(start) if start.year == end.year else human_date(start)
    return f"{first} {DASH} {human_date(end)}"


def month_label(period: str) -> str:
    """Return a month such as `2026-09` as "September 2026"."""
    year, month = (int(part) for part in period.split("-"))
    return f"{date(year, month, 1):%B %Y}"


def number(value: Decimal | int) -> str:
    """Return a number without trailing zeros: 2.00 → "2", 1.50 → "1.5", -0.5 → "-0.5"."""
    text = format(Decimal(value).normalize(), "f")
    return "0" if text in {"-0", "0"} else text


def days(value: Decimal | int) -> str:
    """Return a count of days: "1 day", "1.5 days", "2 days"."""
    return f"{number(value)} {'day' if Decimal(value) == 1 else 'days'}"


def rupees(amount: Decimal | int) -> str:
    """Return an amount in rupees with Indian digit grouping: "₹1,23,456", "₹1,23,456.78"."""
    value = Decimal(amount).quantize(Decimal("0.01"))
    sign = "-" if value < 0 else ""
    whole, _, paise = format(abs(value), "f").partition(".")
    grouped = _indian_grouping(whole)
    return f"{sign}₹{grouped}" if paise in {"", "00"} else f"{sign}₹{grouped}.{paise}"


def _indian_grouping(digits: str) -> str:
    """Group digits the Indian way: the last three, then pairs (12,34,567)."""
    if len(digits) <= _LAST_GROUP:
        return digits
    head, groups = digits[:-_LAST_GROUP], [digits[-_LAST_GROUP:]]
    while head:
        groups.insert(0, head[-_PAIR:])
        head = head[:-_PAIR]
    return ",".join(groups)


def joined(items: Iterable[str], *, empty: str = NONE_WORD) -> str:
    """Return items separated by "; ", or `empty` when there are none."""
    parts = [item for item in items if item]
    return LIST_SEPARATOR.join(parts) if parts else empty


def person(name: str, code: str) -> str:
    """Return a person as "Priya Nair (EMP-1028)"."""
    return f"{name} ({code})"


def facts(lines: Sequence[str]) -> list[Fact]:
    """Return each line as a fact, with the amounts, percentages and counts it states."""
    return [Fact(text=line, numbers=numbers_of(line)) for line in lines]


def numbers_of(text: str) -> list[Decimal]:
    """Return the numbers a line states that an answer must take from somewhere."""
    return [mention.value for mention in numbers_in(text) if mention.kind in CHECKED_KINDS]
