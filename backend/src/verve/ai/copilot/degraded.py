"""Degraded mode: what the assistant does when it cannot reach a model.

The message is classified by keyword rules into an area of the app (`classify`): the router's
keyword table, split finer into the app's pages, with no model and no embedding. Knowledge
questions still get the top passages of a policy search (the search falls back to keywords when
embeddings are down); every other area gets one sentence and a link to the page where the asker
can do it themselves.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from types import MappingProxyType
from typing import Final

from verve.ai.tools.base import Specialist

PAUSED_TEMPLATE: Final = "Vera is paused right now. You can do this on the {area} page."
NUMBER_SLOT: Final = "<n>"
NUMBER_WORDS: Final = r"(?:\d{1,2}|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
PASSAGES_SENTENCE: Final = (
    "Vera is paused right now, so these passages from the company's policies are shown as found."
)


class Area(StrEnum):
    """The part of the app a message is about."""

    LEAVE = "leave"
    ATTENDANCE = "attendance"
    APPROVALS = "approvals"
    PAYSLIPS = "payslips"
    PEOPLE = "people"
    RECRUITING = "recruiting"
    PERFORMANCE = "performance"
    KNOWLEDGE = "knowledge"
    ANALYTICS = "analytics"


@dataclass(frozen=True, slots=True)
class DegradedLink:
    """A link the degraded answer offers.

    Attributes:
        label: The page's name.
        href: Its path.
    """

    label: str
    href: str


AREA_LINKS: Final[Mapping[Area, DegradedLink]] = MappingProxyType(
    {
        Area.LEAVE: DegradedLink("Leave", "/app/leave"),
        Area.ATTENDANCE: DegradedLink("Attendance", "/app/attendance"),
        Area.APPROVALS: DegradedLink("Approvals", "/app/approvals"),
        Area.PAYSLIPS: DegradedLink("Payslips", "/app/payslips"),
        Area.PEOPLE: DegradedLink("People", "/app/people"),
        Area.RECRUITING: DegradedLink("Recruiting", "/app/recruiting"),
        Area.PERFORMANCE: DegradedLink("Performance", "/app/performance"),
        Area.KNOWLEDGE: DegradedLink("Knowledge", "/app/knowledge"),
        Area.ANALYTICS: DegradedLink("Analytics", "/app/analytics"),
    }
)
# The router's keywords by area. A trailing `*` matches any ending, and `<n>` a number in
# figures or words up to twelve.
AREA_KEYWORDS: Final[tuple[tuple[Area, tuple[str, ...]], ...]] = (
    (
        Area.ANALYTICS,
        (
            "attrition",
            "headcount",
            "funnel",
            "hiring funnel",
            "utilisation",
            "utilization",
            "leave utilisation",
            "trend",
            "chart",
            "graph",
            "plot",
            "dashboard",
            "by department",
            "by location",
            "by month",
            "per month",
            "last <n> quarter",
            "last <n> month",
        ),
    ),
    (
        Area.LEAVE,
        (
            "leave",
            "time off",
            "day off",
            "days off",
            "casual",
            "sick",
            "earned",
            "balance",
            "holiday",
            "out",
            "away",
            "who is out",
            "who's out",
            "on leave",
        ),
    ),
    (Area.ATTENDANCE, ("attendance", "regularis*", "check-in", "check in")),
    (Area.APPROVALS, ("approve", "reject", "inbox", "approval")),
    (
        Area.PAYSLIPS,
        ("payslip", "salary", "pay", "tds", "tax", "pf", "esi", "ctc", "deduction", "net", "gross"),
    ),
    (
        Area.RECRUITING,
        ("candidate", "interview", "requisition", "opening", "pipeline", "hire", "hiring", "offer"),
    ),
    (
        Area.KNOWLEDGE,
        (
            "policy",
            "policies",
            "allowed",
            "rule",
            "handbook",
            "guideline",
            "on-call",
            "on call",
            "entitled",
            "carry forward",
            "can i",
        ),
    ),
    (Area.PERFORMANCE, ("goal", "review")),
    (
        Area.PEOPLE,
        (
            "who is",
            "reports to",
            "manager of",
            "team",
            "department",
            "title",
            "contact",
            "onboarding",
            "announcement",
        ),
    ),
)
# The area whose page answers for a specialist, when a checked answer cannot be given.
SPECIALIST_AREAS: Final[Mapping[Specialist, Area]] = MappingProxyType(
    {
        Specialist.TIME: Area.LEAVE,
        Specialist.PAYROLL: Area.PAYSLIPS,
        Specialist.RECRUITING: Area.RECRUITING,
        Specialist.KNOWLEDGE: Area.KNOWLEDGE,
        Specialist.PEOPLE: Area.PEOPLE,
        Specialist.ANALYTICS: Area.ANALYTICS,
    }
)


def classify(message: str) -> Area:
    """Return the area a message is about: its first keyword's (the longest at one place).

    A message with no keyword is a knowledge question.
    """
    text = message.lower()
    found = [
        (match.start(), -(match.end() - match.start()), area)
        for area, phrase in _phrases()
        for match in _pattern(phrase).finditer(text)
    ]
    return min(found)[2] if found else Area.KNOWLEDGE


def paused_sentence(area: Area) -> str:
    """Return the sentence that sends the asker to the area's page."""
    return PAUSED_TEMPLATE.format(area=AREA_LINKS[area].label)


def page_name(specialists: list[Specialist]) -> str:
    """Return the page that has the details of a question, as a sentence names it."""
    area = SPECIALIST_AREAS[specialists[0]] if specialists else Area.KNOWLEDGE
    return f"the {AREA_LINKS[area].label} page"


@cache
def _phrases() -> tuple[tuple[Area, str], ...]:
    return tuple((area, phrase) for area, phrases in AREA_KEYWORDS for phrase in phrases)


@cache
def _pattern(phrase: str) -> re.Pattern[str]:
    if phrase.endswith("*"):
        return re.compile(rf"\b{re.escape(phrase[:-1])}\w*")
    if NUMBER_SLOT in phrase:
        before, after = (re.escape(part.strip()) for part in phrase.split(NUMBER_SLOT))
        return re.compile(rf"\b{before}\s+{NUMBER_WORDS}\s+{after}(?:s|es)?\b")
    return re.compile(rf"\b{re.escape(phrase)}(?:s|es)?\b")
