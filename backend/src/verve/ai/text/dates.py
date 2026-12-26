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

For questions about the company's data, `period_block(today)` lists the periods the SQL prompt
offers: today, the last four complete calendar quarters with their dates, this and last financial
year (April to March) and the last 12 complete months. `resolve_period(text, today)` reads the
first period phrase of a question by the same rules: "last N quarters" are the N most recent
complete calendar quarters, "last N months" the N most recent complete months, "last quarter"
and "last month" one of them; "this quarter", "this month", "this financial year" and "this
year" are the whole period today falls in (a financial year runs April to March); "last
financial year" and "last year" the one before; "Q3 2026" that quarter and "September 2026" that
month. From Monday 26 October 2026, "the last two quarters" are 1 April to 30 September 2026.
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


# Periods for questions about the company's data.

QUARTERS_LISTED: Final = 4
MONTHS_LISTED: Final = 12
MONTHS_PER_QUARTER: Final = 3
MONTHS_PER_YEAR: Final = 12
# The financial year runs from April to March.
FINANCIAL_YEAR_START: Final = 4
# How many quarters or months a phrase may count back.
MAX_PERIODS: Final = 24
NUMBER_WORDS: Final[Mapping[str, int]] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
_COUNT: Final = rf"(?P<n>\d{{1,2}}|{'|'.join(NUMBER_WORDS)})"
_BACK: Final = r"(?:last|past|previous|prior)"


def month_start(day: date) -> date:
    """Return the first day of the month `day` is in."""
    return day.replace(day=1)


def add_months(day: date, months: int) -> date:
    """Return the first day of the month `months` after (or before) `day`'s."""
    index = day.year * MONTHS_PER_YEAR + day.month - 1 + months
    return date(index // MONTHS_PER_YEAR, index % MONTHS_PER_YEAR + 1, 1)


def whole_month(day: date) -> DateRange:
    """Return the calendar month `day` falls in, from its first day to its last."""
    start = month_start(day)
    return DateRange(start, add_months(start, 1) - timedelta(days=1))


def quarter_start(day: date) -> date:
    """Return the first day of the calendar quarter `day` is in."""
    return date(day.year, (day.month - 1) // MONTHS_PER_QUARTER * MONTHS_PER_QUARTER + 1, 1)


def quarter_label(start: date) -> str:
    """Return a quarter's name from its first day, such as `Q3 2026`."""
    return f"Q{(start.month - 1) // MONTHS_PER_QUARTER + 1} {start.year}"


def complete_quarters(today: date, count: int) -> list[DateRange]:
    """Return the `count` most recent complete calendar quarters before today, latest first."""
    current = quarter_start(today)
    return [
        DateRange(
            add_months(current, -MONTHS_PER_QUARTER * back),
            add_months(current, -MONTHS_PER_QUARTER * (back - 1)) - timedelta(days=1),
        )
        for back in range(1, count + 1)
    ]


def complete_months(today: date, count: int) -> DateRange:
    """Return the `count` most recent complete months before today's, as one range."""
    current = month_start(today)
    return DateRange(add_months(current, -count), current - timedelta(days=1))


def financial_year(today: date, *, back: int = 0) -> DateRange:
    """Return the financial year (April to March) today is in, or one `back` years before."""
    first_year = today.year if today.month >= FINANCIAL_YEAR_START else today.year - 1
    start = date(first_year - back, FINANCIAL_YEAR_START, 1)
    return DateRange(start, add_months(start, MONTHS_PER_YEAR) - timedelta(days=1))


def financial_year_label(year: DateRange) -> str:
    """Return a financial year's name, such as `FY2026-27`."""
    return f"FY{year.start.year}-{(year.start.year + 1) % 100:02d}"


def period_block(today: date) -> str:
    """Return the periods the SQL prompt offers, one a line, every date written out.

    Args:
        today: Business today.

    Returns:
        Today, the last four complete quarters (latest first), this and last financial year,
        the last 12 complete months and this month.
    """
    this_year, last_year = financial_year(today), financial_year(today, back=1)
    months = complete_months(today, MONTHS_LISTED)
    lines = [
        f"Today: {today.isoformat()} ({day_label(today)})",
        "Last complete quarters, latest first:",
        *(
            f"- {quarter_label(quarter.start)}: {_span(quarter)}"
            for quarter in complete_quarters(today, QUARTERS_LISTED)
        ),
        f"This financial year: {financial_year_label(this_year)}, {_span(this_year)}",
        f"Last financial year: {financial_year_label(last_year)}, {_span(last_year)}",
        f"Last {MONTHS_LISTED} complete months: {_span(months)}",
        f"This month: {_span(whole_month(today))}",
    ]
    return "\n".join(lines)


def resolve_period(phrase: str, today: date) -> DateRange | None:
    """Return the days the first period phrase of a question means; `None` when it has none.

    Args:
        phrase: The question, such as "attrition by department, last two quarters".
        today: Business today, which the periods count back from.

    Returns:
        The days, both ends included, or `None` when the question names no period.
    """
    text = DASHES.sub("-", phrase.lower())
    found: list[tuple[int, int, DateRange]] = []
    for pattern, read in _PERIOD_READERS:
        for match in pattern.finditer(text):
            days = read(match, today)
            if days is not None:
                found.append((match.start(), -(match.end() - match.start()), days))
    if not found:
        return None
    return min(found, key=lambda item: (item[0], item[1]))[2]


def _span(days: DateRange) -> str:
    return f"{days.start.isoformat()} to {days.end.isoformat()}"


def _count(match: re.Match[str]) -> int | None:
    word = match.group("n")
    count = NUMBER_WORDS[word] if word in NUMBER_WORDS else int(word)
    return count if 1 <= count <= MAX_PERIODS else None


def _quarters_back(match: re.Match[str], today: date) -> DateRange | None:
    count = _count(match) if match.groupdict().get("n") else 1
    if count is None:
        return None
    quarters = complete_quarters(today, count)
    return DateRange(quarters[-1].start, quarters[0].end)


def _months_back(match: re.Match[str], today: date) -> DateRange | None:
    count = _count(match) if match.groupdict().get("n") else 1
    return None if count is None else complete_months(today, count)


def _this_quarter(match: re.Match[str], today: date) -> DateRange:
    del match
    start = quarter_start(today)
    return DateRange(start, add_months(start, MONTHS_PER_QUARTER) - timedelta(days=1))


def _this_month(match: re.Match[str], today: date) -> DateRange:
    del match
    return whole_month(today)


def _financial(match: re.Match[str], today: date) -> DateRange:
    which = match.group("which") or match.group("short")
    return financial_year(today, back=0 if which in {"this", "current"} else 1)


def _calendar_year(match: re.Match[str], today: date) -> DateRange:
    year = today.year if match.group("which") in {"this", "current"} else today.year - 1
    return DateRange(date(year, 1, 1), date(year, MONTHS_PER_YEAR, 31))


def _named_quarter(match: re.Match[str], today: date) -> DateRange:
    del today
    start = date(int(match.group("year")), (int(match.group("q")) - 1) * MONTHS_PER_QUARTER + 1, 1)
    return DateRange(start, add_months(start, MONTHS_PER_QUARTER) - timedelta(days=1))


def _named_month(match: re.Match[str], today: date) -> DateRange:
    del today
    return whole_month(date(int(match.group("year")), MONTH_NUMBERS[match.group("name")], 1))


_PeriodReader = Callable[[re.Match[str], date], DateRange | None]
_PERIOD_READERS: Final[tuple[tuple[re.Pattern[str], _PeriodReader], ...]] = (
    (re.compile(rf"\b{_BACK}\s+{_COUNT}\s+quarters?\b"), _quarters_back),
    (re.compile(rf"\b{_BACK}\s+quarter\b"), _quarters_back),
    (re.compile(rf"\b{_BACK}\s+{_COUNT}\s+months?\b"), _months_back),
    (re.compile(rf"\b{_BACK}\s+month\b"), _months_back),
    (re.compile(r"\b(?:this|current)\s+quarter\b"), _this_quarter),
    (re.compile(r"\b(?:this|current)\s+month\b"), _this_month),
    (
        re.compile(
            r"\b(?P<which>this|current|last|previous)\s+(?:financial|fiscal)\s+year\b"
            r"|\b(?P<short>this|last)\s+fy\b"
        ),
        _financial,
    ),
    (re.compile(r"\b(?P<which>this|current|last|previous)\s+year\b"), _calendar_year),
    (re.compile(r"\bq(?P<q>[1-4])\s*(?P<year>\d{4})\b"), _named_quarter),
    (re.compile(rf"\b(?P<name>{_MON})\.?\s+(?P<year>\d{{4}})\b"), _named_month),
)
