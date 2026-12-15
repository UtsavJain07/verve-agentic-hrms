"""The count of who is out names them, so an answer built from that line says who."""

import datetime as dt

from verve.ai.tools.leave import NAMED_AT_MOST, Absences, named
from verve.ai.tools.shapes import AbsenceLine

DATES = "Mon 2 Nov to Fri 6 Nov 2026"


def absence(name: str, code: str, day: int = 2) -> AbsenceLine:
    return AbsenceLine(
        code=code,
        name=name,
        department="Engineering",
        first_day=dt.date(2026, 11, day),
        last_day=dt.date(2026, 11, day),
        half_day_start=False,
        half_day_end=False,
        status="approved",
    )


def test_the_count_names_each_person_once_in_list_order() -> None:
    lines = Absences(
        dates=DATES,
        department=None,
        absences=[
            absence("Kiran Rao", "EMP-1"),
            absence("Asha Iyer", "EMP-2"),
            absence("Kiran Rao", "EMP-1", 4),
        ],
    ).fact_lines()

    assert lines[0] == f"2 people are out {DATES}: Kiran Rao and Asha Iyer."
    assert len(lines) == 4


def test_one_person_is_named_alone_and_nobody_needs_no_names() -> None:
    one = Absences(dates=DATES, department="Finance", absences=[absence("Asha Iyer", "EMP-2")])
    nobody = Absences(dates=DATES, department=None, absences=[])

    assert one.fact_lines()[0] == f"1 person is out in Finance {DATES}: Asha Iyer."
    assert nobody.fact_lines() == [f"Nobody is out {DATES}."]


def test_two_people_with_one_name_are_both_named() -> None:
    assert named([absence("Kiran Rao", "EMP-1"), absence("Kiran Rao", "EMP-9")]) == (
        ": Kiran Rao and Kiran Rao"
    )


def test_past_the_limit_the_count_stands_alone() -> None:
    many = [absence(f"Person {n}", f"EMP-{n}") for n in range(NAMED_AT_MOST + 1)]

    assert named(many) == ""
    assert named(many[:NAMED_AT_MOST]).count(",") == NAMED_AT_MOST - 2
