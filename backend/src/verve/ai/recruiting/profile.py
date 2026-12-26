"""A resume's structured profile: what the parse model returns, and the years code works out.

The model returns `ResumeProfileDraft`: contact details, a summary, skills, dated experience,
education and certifications, and never a total of years. `compute_total_years` works the total
out from the dated experience, so a model can neither invent nor misread it. The contact details
are personal data: they are stored apart from the profile and never reach a screening prompt.
"""

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# A month as the model writes it, `2024-07`; an end may also be `present`.
MONTH_PATTERN: Final = r"^\d{4}-(0[1-9]|1[0-2])$"
END_PATTERN: Final = r"^(\d{4}-(0[1-9]|1[0-2])|present)$"
PRESENT: Final = "present"
# Starts before this month are skipped as implausible.
EARLIEST_START: Final = dt.date(1960, 1, 1)
NO_DATED_EXPERIENCE: Final = "no dated experience"
MONTHS_A_YEAR: Final = 12
YEARS_PLACES: Final = Decimal("0.1")
MAX_EMAILS: Final = 3
MAX_PHONES: Final = 3
MAX_LINKS: Final = 5
MAX_SKILLS: Final = 40
MAX_ROLES: Final = 15
MAX_HIGHLIGHTS: Final = 6
MAX_SCHOOLS: Final = 6
MAX_CERTIFICATIONS: Final = 10

Skill = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Highlight = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Month = Annotated[str, StringConstraints(pattern=MONTH_PATTERN)]
EndMonth = Annotated[str, StringConstraints(pattern=END_PATTERN)]


class _Draft(BaseModel):
    # A model that answers with a field the schema does not have gets one repair, then fails.
    model_config = ConfigDict(extra="forbid")


class ResumeContact(_Draft):
    """How to reach the person: personal data, stored apart from the profile.

    Attributes:
        name: Their name as the resume writes it.
        emails: Up to three email addresses.
        phones: Up to three phone numbers.
        links: Up to five links, such as a portfolio.
        city: Where they live.
    """

    name: str | None = Field(default=None, max_length=120)
    emails: list[str] = Field(default_factory=list, max_length=MAX_EMAILS)
    phones: list[str] = Field(default_factory=list, max_length=MAX_PHONES)
    links: list[str] = Field(default_factory=list, max_length=MAX_LINKS)
    city: str | None = Field(default=None, max_length=80)


class ExperienceEntry(_Draft):
    """One role.

    Attributes:
        company: The employer.
        title: The role's title.
        start: The first month, `YYYY-MM`, when the resume gives it.
        end: The last month, `YYYY-MM`, or `present`, when the resume gives it.
        highlights: Up to six bullets, as written.
    """

    company: str = Field(max_length=120)
    title: str = Field(max_length=120)
    start: Month | None = None
    end: EndMonth | None = None
    highlights: list[Highlight] = Field(default_factory=list, max_length=MAX_HIGHLIGHTS)


class EducationEntry(_Draft):
    """One qualification.

    Attributes:
        institution: Where it was earned.
        degree: The degree, when the resume names it.
        end_year: The year it was completed, when given.
    """

    institution: str = Field(max_length=160)
    degree: str | None = None
    end_year: int | None = None


class ResumeProfile(_Draft):
    """What a resume says about the person's work, without their contact details.

    Attributes:
        summary: The resume's summary, at most 600 characters.
        skills: Up to forty skills.
        experience: Up to fifteen roles, as written.
        education: Up to six qualifications.
        certifications: Up to ten certifications.
    """

    summary: str = Field(default="", max_length=600)
    skills: list[Skill] = Field(default_factory=list, max_length=MAX_SKILLS)
    experience: list[ExperienceEntry] = Field(default_factory=list, max_length=MAX_ROLES)
    education: list[EducationEntry] = Field(default_factory=list, max_length=MAX_SCHOOLS)
    certifications: list[str] = Field(default_factory=list, max_length=MAX_CERTIFICATIONS)


class ResumeProfileDraft(ResumeProfile):
    """The parse model's answer: the profile and the contact details, and no total of years.

    Attributes:
        contact: How to reach the person.
    """

    contact: ResumeContact


@dataclass(frozen=True, slots=True)
class YearsResult:
    """The total experience code worked out from the dated roles.

    Attributes:
        total: Years, rounded half up to one decimal; `None` without a dated role.
        months: The months the merged roles cover.
        skipped: How many roles were left out: undated, unparsable, ending before they start,
            starting after today or before 1960.
        note: Why there is no total, such as "no dated experience".
    """

    total: Decimal | None
    months: int
    skipped: int
    note: str | None


def compute_total_years(experience: Sequence[ExperienceEntry], today: dt.date) -> YearsResult:
    """Return the years the dated roles cover, overlaps and adjacent roles merged.

    Args:
        experience: The roles, as parsed.
        today: The clock's date; `present` means its month.

    Returns:
        The total and how it was reached.
    """
    this_month = _month_index(today.year, today.month)
    spans: list[tuple[int, int]] = []
    skipped = 0
    for entry in experience:
        span = _span(entry, this_month)
        if span is None:
            skipped += 1
        else:
            spans.append(span)
    months = sum(end - start + 1 for start, end in _merged(spans))
    if not spans:
        return YearsResult(total=None, months=0, skipped=skipped, note=NO_DATED_EXPERIENCE)
    total = (Decimal(months) / MONTHS_A_YEAR).quantize(YEARS_PLACES, rounding=ROUND_HALF_UP)
    return YearsResult(total=total, months=months, skipped=skipped, note=None)


def _span(entry: ExperienceEntry, this_month: int) -> tuple[int, int] | None:
    """Return a role's first and last months as month numbers, or `None` to skip it.

    A role is skipped when it is undated, starts before 1960 or after this month, or ends
    before it starts; an end after this month counts as this month.
    """
    if entry.start is None or entry.end is None:
        return None
    start = _parse_month(entry.start)
    end = this_month if entry.end == PRESENT else _parse_month(entry.end)
    earliest = _month_index(EARLIEST_START.year, EARLIEST_START.month)
    if start < earliest or start > this_month or end < start:
        return None
    return start, min(end, this_month)


def _merged(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Return the spans' union: overlapping and back-to-back spans become one."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _parse_month(value: str) -> int:
    """Return the month number of `YYYY-MM` (the schema has checked the pattern)."""
    year, month = value.split("-")
    return _month_index(int(year), int(month))


def _month_index(year: int, month: int) -> int:
    """Return a month as a count of months, so that consecutive months differ by one."""
    return year * MONTHS_A_YEAR + month - 1
