"""Numbers in text, normalised so that a sentence's numbers can be compared with its sources'.

`normalise_number` reads one number as written: rupee signs and `Rs.`/`INR`, Indian and Western
digit grouping, lakh and crore, percentages, trailing zeros and a leading minus. `numbers_in`
finds every number of a text with its kind; digits inside dates and codes are parts of those, not
numbers of their own.

Values compare as decimals, so "4.50" equals "4.5" and "2 lakh" equals "200000". A number
written with a scale word and a fraction is rounded only as written: "1.23 lakh" is 123000, and
it stands for any value that rounds to it at the thousands it was written to, such as
"₹1,23,456.78"; "1.24 lakh" does not.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Final


class NumberKind(StrEnum):
    """What a number in a text is."""

    AMOUNT = "amount"
    PERCENT = "percent"
    COUNT = "count"
    DATE_PART = "date_part"
    CODE_PART = "code_part"


# The kinds an answer must take from its sources; dates and codes are checked whole.
CHECKED_KINDS: Final = frozenset({NumberKind.AMOUNT, NumberKind.PERCENT, NumberKind.COUNT})

LAKH: Final = Decimal(100_000)
CRORE: Final = Decimal(10_000_000)

_CURRENCY: Final = r"(?:\u20b9|(?i:rs)\.?|INR)"
# Indian grouping (1,23,456), then Western (123,456), then plain digits.
_WHOLE: Final = r"\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:,\d{3})+|\d+"
_MINUS: Final = r"[-\u2212]"
NUMBER: Final = re.compile(
    rf"""
    (?<![\w.,\u20b9])                         # not glued to a word, a point or a group
    (?P<minus>(?i:minus)\s+|{_MINUS}(?={_CURRENCY}|\d))?
    (?:(?P<currency>{_CURRENCY})\s?)?
    (?P<minus_after>{_MINUS})?
    (?P<whole>{_WHOLE})
    (?P<fraction>\.\d+)?
    (?!\d|,\d)
    (?:
        \s?(?P<percent>%|(?i:per\s?cent)\b)
      | \s?(?P<scale>(?i:lakhs?|lacs?|crores?|cr)\b|L\b)
    )?
    (?![\w%])
    """,
    re.VERBOSE,
)

_MONTH: Final = (
    r"(?i:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_DAY: Final = r"\d{1,2}(?:st|nd|rd|th)?"
_YEAR: Final = r"(?:,?\s+\d{4}\b)?"
# Dates and times, whose digits are date parts: "29 Oct 2026", "Oct 29", "October 2026",
# "29-30 Oct", "2026-10-29", "2026-10", "29/10/2026", "09:30".
DATE: Final = re.compile(
    "|".join(
        [
            rf"\b\d{{1,2}}\s*[-\u2013]\s*{_DAY}\s+{_MONTH}{_YEAR}",
            rf"\b{_DAY}\s+{_MONTH}{_YEAR}",
            rf"\b{_MONTH}\s+{_DAY}\b{_YEAR}",
            rf"\b{_MONTH}\s+\d{{4}}\b",
            r"\b\d{4}-\d{2}-\d{2}\b",
            r"\b\d{4}-(?:0[1-9]|1[0-2])\b(?!-)",
            r"\b\d{1,2}/\d{1,2}/\d{2,4}\b",
            r"\b\d{1,2}:\d{2}\b",
        ]
    )
)
# Codes, whose digits are code parts: letters, then digits, hyphens allowed ("LV-0042",
# "RG-EMP-0042-20261020", "FY2026-27", "H2", "COVID-19"); a rupee prefix is not a code.
CODE: Final = re.compile(
    r"(?<![\w-])(?!(?i:rs|inr)\.?\s?\d)"
    r"(?i:[a-z]+(?:-[a-z]+)*-?\d[a-z0-9]*(?:-[a-z0-9]+)*)"
)
# Citation markers and list numbers are neither numbers nor parts of anything.
MARKER: Final = re.compile(r"\[\d+(?:\s*,\s*\d+)*\]|^\s*\d{1,2}[.)](?=\s)", re.MULTILINE)
DIGITS: Final = re.compile(r"\d+")


@dataclass(frozen=True, slots=True)
class NumberMention:
    """A number found in a text.

    Attributes:
        value: The number, normalised.
        span: Where it is: `text[start:end]`.
        kind: What it is.
        step: For a number written with a scale word and a fraction ("1.23 lakh"), the place
            of its last written digit (1000); `None` for a number that stands only for itself.
    """

    value: Decimal
    span: tuple[int, int]
    kind: NumberKind
    step: Decimal | None = None

    def stands_for(self, value: Decimal) -> bool:
        """Whether the mention states `value`: exactly, or rounded to the place written."""
        if value == self.value:
            return True
        if self.step is None:
            return False
        rounded = (value / self.step).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        return rounded * self.step == self.value


def normalise_number(text: str) -> Decimal | None:
    """Return the number `text` states, normalised; `None` when it states none.

    The whole text must be one number as written: "₹1,23,456.78", "Rs. 123456.78", "2 lakh",
    "1.5 crore", "12.5%", "12.5 percent", "-₹500", "minus 4.50". A date or a code is not a number.
    """
    stripped = text.strip()
    found = NUMBER.fullmatch(stripped)
    if found is None or _protected_spans(stripped):
        return None
    return _value(found)


def number_kind(text: str) -> NumberKind | None:
    """Return the kind of the one number `text` states; `None` when it states none."""
    stripped = text.strip()
    found = NUMBER.fullmatch(stripped)
    if found is None or _protected_spans(stripped):
        return None
    return _kind(found)


def numbers_in(text: str) -> list[NumberMention]:
    """Return every number of `text`, in order, with its kind.

    Digits inside a date or a code come back as `date_part` or `code_part` mentions, one per run
    of digits; citation markers ("[2]") and list numbers ("1. ") are skipped.
    """
    protected = _protected_spans(text)
    skipped = [found.span() for found in MARKER.finditer(text)]
    mentions = [
        NumberMention(Decimal(int(digits.group())), _shifted(digits.span(), start), kind)
        for start, end, kind in protected
        for digits in DIGITS.finditer(text[start:end])
    ]
    for found in NUMBER.finditer(text):
        span = found.span()
        if _overlaps(span, protected) or _overlaps_any(span, skipped):
            continue
        value = _value(found)
        if value is not None:
            mentions.append(NumberMention(value, span, _kind(found), _step(found)))
    return sorted(mentions, key=lambda mention: mention.span)


def _protected_spans(text: str) -> list[tuple[int, int, NumberKind]]:
    """Return the spans of the text's dates and codes, which hold no number of their own."""
    dates = [(*found.span(), NumberKind.DATE_PART) for found in DATE.finditer(text)]
    codes = [
        (*found.span(), NumberKind.CODE_PART)
        for found in CODE.finditer(text)
        if not _overlaps(found.span(), dates)
    ]
    return dates + codes


def _value(found: re.Match[str]) -> Decimal | None:
    """Return the value of a number the pattern matched."""
    try:
        value = Decimal(found["whole"].replace(",", "") + (found["fraction"] or ""))
    except InvalidOperation:
        return None
    scale = (found["scale"] or "").lower()
    if scale.startswith("l"):
        value *= LAKH
    elif scale.startswith("cr"):
        value *= CRORE
    if found["minus"] or found["minus_after"]:
        value = -value
    return value


def _step(found: re.Match[str]) -> Decimal | None:
    """Return the place of the last written digit of a scaled number with a fraction."""
    scale = (found["scale"] or "").lower()
    if not scale or not found["fraction"]:
        return None
    unit = LAKH if scale.startswith("l") else CRORE
    return unit.scaleb(1 - len(found["fraction"]))


def _kind(found: re.Match[str]) -> NumberKind:
    """Return what a matched number is: a percentage, an amount, or a count."""
    if found["percent"]:
        return NumberKind.PERCENT
    if found["currency"] or found["scale"]:
        return NumberKind.AMOUNT
    return NumberKind.COUNT


def _shifted(span: tuple[int, int], by: int) -> tuple[int, int]:
    return span[0] + by, span[1] + by


def _overlaps(span: tuple[int, int], spans: list[tuple[int, int, NumberKind]]) -> bool:
    return any(span[0] < end and start < span[1] for start, end, _ in spans)


def _overlaps_any(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    return any(span[0] < end and start < span[1] for start, end in spans)
