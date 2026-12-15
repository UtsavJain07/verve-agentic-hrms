"""Degraded mode's keyword rules: the area of a message, its page, and the paused sentence."""

from typing import Final

import pytest

from verve.ai.copilot.degraded import (
    AREA_KEYWORDS,
    AREA_LINKS,
    SPECIALIST_AREAS,
    Area,
    classify,
    page_name,
    paused_sentence,
)
from verve.ai.llm.providers.fake_agent import ROUTE_KEYWORDS
from verve.ai.tools.base import Specialist

# The areas each specialist's keywords are split into.
AREAS_OF: Final = {
    Specialist.TIME: {Area.LEAVE, Area.ATTENDANCE, Area.APPROVALS},
    Specialist.PAYROLL: {Area.PAYSLIPS},
    Specialist.RECRUITING: {Area.RECRUITING},
    Specialist.KNOWLEDGE: {Area.KNOWLEDGE},
    Specialist.PEOPLE: {Area.PEOPLE, Area.PERFORMANCE},
}


@pytest.mark.parametrize(
    ("message", "area"),
    [
        ("Apply casual leave next Thu-Fri", Area.LEAVE),
        ("Who is out next week?", Area.LEAVE),
        ("Regularise my attendance for 7 October", Area.ATTENDANCE),
        ("Approve Priya's request", Area.APPROVALS),
        ("What was my net pay for September?", Area.PAYSLIPS),
        ("How many openings are there?", Area.RECRUITING),
        ("What does the travel policy say?", Area.KNOWLEDGE),
        ("Show me my goals", Area.PERFORMANCE),
        ("Who is my manager?", Area.PEOPLE),
        ("Tell me something", Area.KNOWLEDGE),
    ],
)
def test_a_message_is_classified_by_its_first_keyword(message: str, area: Area) -> None:
    assert classify(message) is area


def test_the_longest_keyword_at_one_place_wins() -> None:
    # "who is out" (leave) starts where "who is" (people) does, and is longer.
    assert classify("who is out on Friday") is Area.LEAVE


def test_the_areas_split_the_routers_keywords_exactly() -> None:
    by_area = {area: set(phrases) for area, phrases in AREA_KEYWORDS}
    for specialist, phrases in ROUTE_KEYWORDS:
        areas = AREAS_OF[Specialist(specialist)]

        assert set().union(*(by_area[area] for area in areas)) == set(phrases), specialist
        assert SPECIALIST_AREAS[Specialist(specialist)] in areas


def test_every_area_links_to_a_page_of_the_app() -> None:
    assert set(AREA_LINKS) == set(Area)
    assert all(link.href.startswith("/app/") for link in AREA_LINKS.values())


def test_the_paused_sentence_and_the_page_name_name_the_page() -> None:
    assert paused_sentence(Area.LEAVE) == (
        "Vera is paused right now. You can do this on the Leave page."
    )
    assert page_name([Specialist.PAYROLL, Specialist.TIME]) == "the Payslips page"
    assert page_name([]) == "the Knowledge page"
