"""Dates the assistant's prompts and its fake model agree on.

`calendar_block(today, holidays)` lists the next 14 days, each with its weekday and whether it is
a working day, a weekend or a holiday, as every specialist prompt shows them:
`Thu 29 Oct 2026 · working`, `Sat 31 Oct 2026 · weekend`, `Sun 1 Nov 2026 · holiday: <name>`.

`resolve_phrase(text, today)` finds the first date phrase in a text and returns the days it
means, by the rules the prompts state:

- "next Thursday", "on Thursday" and "Thursday" are the first Thursday after today; "this
  Thursday" is the first on or after today;
- a range of weekdays ("next Thu-Fri", "Thursday to Friday") starts on the first day so found and
  ends on the first of the second weekday on or after that start;
- "last Thursday" is the last Thursday before today;
- "next week" is Monday to Friday of the following week, "this week" Monday to Friday of this one,
  "last week" Monday to Friday of the one before;
- "today", "tomorrow", "the day after tomorrow" and "yesterday";
- explicit dates and ranges: "29 Oct", "29 October 2026", "Oct 29", "29-30 Oct", "29 Oct to
  2 Nov", "2026-10-29"; a date without a year is the first such date on or after today.

Short weekday names ("thu") count only after "next", "this", "last", "on" or "coming", or in a
range, so words such as "sat" and "sun" are not read as days. Any dash reads as a hyphen. From
Monday 26 October 2026, "next Thu-Fri" is Thursday 29 to Friday 30 October.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

CALENDAR_DAYS: Final = 14
# English names, whatever the process's locale.
WEEKDAYS: Final = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS: Final = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
WEEKEND: Final = frozenset({5, 6})
FRIDAY: Final = 4
DAYS_PER_WEEK: Final = 7

WEEKDAY_NUMBERS: Final[Mapping[str, int]] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tues": 1,
    "tue": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thurs": 3,
    "thur": 3,
    "thu": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}
FULL_WEEKDAYS: Final = frozenset(
    {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
)
MONTH_NUMBERS: Final[Mapping[str, int]] = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sept": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}
# The dashes people type between two days, from the hyphen to the minus sign.
DASHES: Final = re.compile("[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]")
# Longest names first, so "thursday" is not read as "thu" and "rsday".
_WD: Final = "|".join(sorted(WEEKDAY_NUMBERS, key=len, reverse=True))
_MON: Final = "|".join(sorted(MONTH_NUMBERS, key=len, reverse=True))
_DAY: Final = r"(?:3[01]|[12][0-9]|0?[1-9])(?:st|nd|rd|th)?"
_JOIN: Final = r"\s*(?:-|to|until|till|through|and)\s*"
_LEAD_WD: Final = rf"(?:(?:{_WD}),?\s+)?"
LABEL: Final = re.compile(r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (\d{1,2}) ([A-Z][a-z]{2}) (\d{4})$")


@dataclass(frozen=True, slots=True)
class DateRange:
    """The days from `start` to `end`, both included.

    Attributes:
        start: The first day.
        end: The last day.
    """

    start: date
    end: date


def day_label(day: date) -> str:
    """Return a date as the prompts write it, such as `Thu 29 Oct 2026`."""
    return f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]} {day.year}"


def parse_day_label(label: str) -> date | None:
    """Read a date written as `day_label` writes it; `None` for anything else."""
    found = LABEL.match(label.strip())
    if found is None or found.group(2) not in MONTHS:
        return None
    try:
        day = date(int(found.group(3)), MONTHS.index(found.group(2)) + 1, int(found.group(1)))
    except ValueError:
        return None
    return day if day_label(day) == label.strip() else None


def calendar_block(today: date, holidays: Mapping[date, str]) -> str:
    """Return the next 14 days from `today`, one line each.

    Args:
        today: The first day listed.
        holidays: The holidays of the asker's office, by date, with their names.

    Returns:
        The lines, joined by newlines.
    """
    lines = []
    for offset in range(CALENDAR_DAYS):
        day = today + timedelta(days=offset)
        if day in holidays:
            kind = f"holiday: {holidays[day]}"
        elif day.weekday() in WEEKEND:
            kind = "weekend"
        else:
            kind = "working"
        lines.append(f"{day_label(day)} · {kind}")
    return "\n".join(lines)


def resolve_phrase(phrase: str, today: date) -> DateRange | None:
    """Return the days the first date phrase of a text means; `None` when it has none.

    Args:
        phrase: The text, such as "apply casual leave next Thu-Fri".
        today: Business today, which relative phrases count from.

    Returns:
        The days, or `None` when the text names no date this module reads.
    """
    text = DASHES.sub("-", phrase.lower())
    found: list[tuple[int, int, DateRange]] = []
    for pattern, read in _READERS:
        for match in pattern.finditer(text):
            days = read(match, today)
            if days is not None and days.start <= days.end:
                found.append((match.start(), -(match.end() - match.start()), days))
    if not found:
        return None
    # The earliest phrase wins; at one place, the longest reading of it.
    return min(found, key=lambda item: (item[0], item[1]))[2]


# Readers: each turns one kind of phrase into days.


def _first_after(today: date, weekday: int, *, inclusive: bool) -> date:
    ahead = (weekday - today.weekday()) % DAYS_PER_WEEK
    if ahead == 0 and not inclusive:
        ahead = DAYS_PER_WEEK
    return today + timedelta(days=ahead)


def _on_or_after(start: date, weekday: int) -> date:
    return _first_after(start, weekday, inclusive=True)


def _last_before(today: date, weekday: int) -> date:
    behind = (today.weekday() - weekday) % DAYS_PER_WEEK
    return today - timedelta(days=behind or DAYS_PER_WEEK)


def _weekdays(match: re.Match[str], today: date) -> DateRange | None:
    prefix, first, second = match.group("prefix"), match.group("first"), match.group("second")
    if prefix is None and second is None and first not in FULL_WEEKDAYS:
        return None
    if prefix == "last":
        start = _last_before(today, WEEKDAY_NUMBERS[first])
    else:
        start = _first_after(today, WEEKDAY_NUMBERS[first], inclusive=prefix == "this")
    end = start if second is None else _on_or_after(start, WEEKDAY_NUMBERS[second])
    return DateRange(start, end)


def _week(match: re.Match[str], today: date) -> DateRange:
    monday = today - timedelta(days=today.weekday())
    if match.group("which") == "next":
        monday += timedelta(days=DAYS_PER_WEEK)
    elif match.group("which") == "last":
        monday -= timedelta(days=DAYS_PER_WEEK)
    return DateRange(monday, monday + timedelta(days=FRIDAY))


def _relative_day(match: re.Match[str], today: date) -> DateRange:
    words = match.group(0)
    if "after" in words:
        offset = 2
    elif "tomorrow" in words:
        offset = 1
    elif "yesterday" in words:
        offset = -1
    else:
        offset = 0
    day = today + timedelta(days=offset)
    return DateRange(day, day)


def _iso(match: re.Match[str], today: date) -> DateRange | None:
    del today
    start = _date(match.group("y1"), match.group("m1"), match.group("d1"))
    if match.group("y2") is None:
        return None if start is None else DateRange(start, start)
    end = _date(match.group("y2"), match.group("m2"), match.group("d2"))
    return None if start is None or end is None else DateRange(start, end)


def _day_month(match: re.Match[str], today: date) -> DateRange | None:
    """Read "29 Oct", "29-30 Oct", "29 Oct to 2 Nov 2026" and "Oct 29-30"."""
    groups = match.groupdict()
    end_month = MONTH_NUMBERS[groups["m2"]] if groups.get("m2") else None
    start_month = MONTH_NUMBERS[groups["m1"]] if groups.get("m1") else end_month
    if start_month is None:
        return None
    year = int(groups["y"]) if groups.get("y") else None
    start = _dated(today, start_month, _number(groups["d1"]), year)
    if start is None:
        return None
    if groups.get("d2") is None:
        return DateRange(start, start)
    end = _dated(start, end_month or start_month, _number(groups["d2"]), year)
    return None if end is None else DateRange(start, end)


def _number(day: str) -> int:
    return int(re.sub(r"[a-z]", "", day))


def _date(year: str, month: str, day: str) -> date | None:
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def _dated(earliest: date, month: int, day: int, year: int | None) -> date | None:
    """Return the date, in `year` when given, else the first such date on or after `earliest`."""
    try:
        if year is not None:
            return date(year, month, day)
        found = date(earliest.year, month, day)
        return found if found >= earliest else date(earliest.year + 1, month, day)
    except ValueError:
        return None


_Reader = Callable[[re.Match[str], date], DateRange | None]
_READERS: Final[tuple[tuple[re.Pattern[str], _Reader], ...]] = (
    (
        re.compile(
            r"\b(?P<y1>\d{4})-(?P<m1>\d{2})-(?P<d1>\d{2})"
            rf"(?:{_JOIN}(?P<y2>\d{{4}})-(?P<m2>\d{{2}})-(?P<d2>\d{{2}}))?\b"
        ),
        _iso,
    ),
    (
        re.compile(
            rf"\b{_LEAD_WD}(?P<d1>{_DAY})(?:\s+(?P<m1>{_MON}))?{_JOIN}{_LEAD_WD}"
            rf"(?P<d2>{_DAY})\s+(?P<m2>{_MON})(?:,?\s+(?P<y>\d{{4}}))?\b"
        ),
        _day_month,
    ),
    (
        re.compile(rf"\b{_LEAD_WD}(?P<d1>{_DAY})\s+(?P<m1>{_MON})(?:,?\s+(?P<y>\d{{4}}))?\b"),
        _day_month,
    ),
    (
        re.compile(
            rf"\b{_LEAD_WD}(?P<m1>{_MON})\s+(?P<d1>{_DAY})"
            rf"(?:{_JOIN}(?:(?P<m2>{_MON})\s+)?(?P<d2>{_DAY}))?(?:,?\s+(?P<y>\d{{4}}))?\b"
        ),
        _day_month,
    ),
    (
        re.compile(
            rf"\b(?:(?P<prefix>next|this|last|coming|on)\s+)?(?P<first>{_WD})"
            rf"(?:{_JOIN}(?P<second>{_WD}))?\b"
        ),
        _weekdays,
    ),
    (re.compile(r"\b(?P<which>next|this|last)\s+week\b"), _week),
    (
        re.compile(r"\b(?:the\s+)?day after tomorrow\b|\btomorrow\b|\btoday\b|\byesterday\b"),
        _relative_day,
    ),
)
