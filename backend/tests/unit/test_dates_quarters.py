"""Periods for questions about the company's data: the calendar block and the phrases it reads."""

import itertools
from datetime import date
from typing import Final

import pytest

from verve.ai.text.dates import (
    DateRange,
    complete_months,
    complete_quarters,
    financial_year,
    financial_year_label,
    period_block,
    quarter_label,
    resolve_period,
    whole_month,
)

TODAY: Final = date(2026, 10, 26)


def days(start: str, end: str) -> DateRange:
    return DateRange(date.fromisoformat(start), date.fromisoformat(end))


def test_the_calendar_block_writes_every_period_out() -> None:
    assert period_block(TODAY) == (
        "Today: 2026-10-26 (Mon 26 Oct 2026)\n"
        "Last complete quarters, latest first:\n"
        "- Q3 2026: 2026-07-01 to 2026-09-30\n"
        "- Q2 2026: 2026-04-01 to 2026-06-30\n"
        "- Q1 2026: 2026-01-01 to 2026-03-31\n"
        "- Q4 2025: 2025-10-01 to 2025-12-31\n"
        "This financial year: FY2026-27, 2026-04-01 to 2027-03-31\n"
        "Last financial year: FY2025-26, 2025-04-01 to 2026-03-31\n"
        "Last 12 complete months: 2025-10-01 to 2026-09-30\n"
        "This month: 2026-10-01 to 2026-10-31"
    )


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("Attrition by department, last two quarters", days("2026-04-01", "2026-09-30")),
        ("leavers over the past 3 quarters", days("2026-01-01", "2026-09-30")),
        ("headcount last quarter", days("2026-07-01", "2026-09-30")),
        ("previous quarter", days("2026-07-01", "2026-09-30")),
        ("joiners in the last 6 months", days("2026-04-01", "2026-09-30")),
        ("last twelve months", days("2025-10-01", "2026-09-30")),
        ("absences last month", days("2026-09-01", "2026-09-30")),
        ("leave this month", days("2026-10-01", "2026-10-31")),
        ("current quarter", days("2026-10-01", "2026-12-31")),
        ("this financial year", days("2026-04-01", "2027-03-31")),
        ("last fiscal year", days("2025-04-01", "2026-03-31")),
        ("cost this FY", days("2026-04-01", "2027-03-31")),
        ("last fy", days("2025-04-01", "2026-03-31")),
        ("hires this year", days("2026-01-01", "2026-12-31")),
        ("hires last year", days("2025-01-01", "2025-12-31")),
        ("attrition in Q1 2026", days("2026-01-01", "2026-03-31")),
        ("WFH days by department in September 2026", days("2026-09-01", "2026-09-30")),
        ("leave in sept 2026", days("2026-09-01", "2026-09-30")),
        ("payroll for Feb 2028", days("2028-02-01", "2028-02-29")),
    ],
)
def test_a_period_phrase_resolves_to_its_days(phrase: str, expected: DateRange) -> None:
    assert resolve_period(phrase, TODAY) == expected


@pytest.mark.parametrize(
    "phrase",
    [
        "Headcount by department",
        "last 30 quarters",
        "last 0 months",
        "May I see the leave by type?",
        "the quarterly report",
    ],
)
def test_a_question_without_a_period_has_none(phrase: str) -> None:
    assert resolve_period(phrase, TODAY) is None


def test_the_first_period_of_a_question_wins() -> None:
    assert resolve_period("last quarter compared with this year", TODAY) == days(
        "2026-07-01", "2026-09-30"
    )


def test_a_longer_phrase_wins_at_the_same_place() -> None:
    assert resolve_period("last financial year", TODAY) == days("2025-04-01", "2026-03-31")


@pytest.mark.parametrize(
    ("today", "latest"),
    [
        (date(2026, 10, 1), "Q3 2026"),
        (date(2026, 9, 30), "Q2 2026"),
        (date(2026, 1, 15), "Q4 2025"),
        (date(2026, 12, 31), "Q3 2026"),
    ],
)
def test_the_latest_complete_quarter_ended_before_today(today: date, latest: str) -> None:
    quarters = complete_quarters(today, 4)

    assert quarter_label(quarters[0].start) == latest
    assert all(later.start > earlier.end for later, earlier in itertools.pairwise(quarters))


def test_complete_months_end_before_this_month() -> None:
    assert complete_months(date(2026, 3, 5), 3) == days("2025-12-01", "2026-02-28")


@pytest.mark.parametrize(
    ("today", "label", "start"),
    [
        (date(2026, 10, 26), "FY2026-27", "2026-04-01"),
        (date(2027, 2, 10), "FY2026-27", "2026-04-01"),
        (date(2027, 4, 1), "FY2027-28", "2027-04-01"),
        (date(2099, 5, 1), "FY2099-00", "2099-04-01"),
    ],
)
def test_the_financial_year_runs_april_to_march(today: date, label: str, start: str) -> None:
    year = financial_year(today)

    assert financial_year_label(year) == label
    assert year.start == date.fromisoformat(start)
    assert (year.end.month, year.end.day) == (3, 31)


def test_a_whole_month_knows_leap_years() -> None:
    assert whole_month(date(2028, 2, 14)) == days("2028-02-01", "2028-02-29")
