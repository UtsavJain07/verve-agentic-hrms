"""Properties of the planned demo company over many seeds, sizes and anchor dates."""

from datetime import date, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from verve.modules.org.models import EmployeeStatus
from verve.seed.company import (
    FOUNDED_DAYS_BEFORE_ANCHOR,
    MAX_SIZE,
    MIN_SIZE,
    CompanyPlan,
    headcounts,
    plan_company,
)
from verve.seed.personas import PERSONAS

seeds = st.integers(min_value=0, max_value=2**32)
sizes = st.integers(min_value=MIN_SIZE, max_value=MAX_SIZE)
anchors = st.dates(min_value=date(2010, 1, 1), max_value=date(2060, 12, 31))
# Planning a large company takes tens of milliseconds; a few dozen examples are enough.
few = settings(max_examples=25, deadline=None)


def check_structure(plan: CompanyPlan) -> None:
    people = {person.index: person for person in plan.people}
    position = {person.index: number for number, person in enumerate(plan.people)}
    assert [person.manager for person in plan.people].count(None) == 1
    for person in plan.people:
        if person.manager is not None:
            manager = people[person.manager]
            assert manager.level == person.level - 1
            assert position[manager.index] < position[person.index]
            assert int(manager.grade[1:]) > int(person.grade[1:])
            assert manager.status is EmployeeStatus.ACTIVE


def check_people(plan: CompanyPlan) -> None:
    emails = [person.email for person in plan.people]
    assert len(set(emails)) == len(emails)
    assert len({person.code for person in plan.people}) == len(plan.people)
    assert sorted(person.persona.persona for person in plan.people if person.persona) == sorted(
        profile.persona for profile in PERSONAS
    )


def check_history(plan: CompanyPlan) -> None:
    founded = plan.anchor - timedelta(days=FOUNDED_DAYS_BEFORE_ANCHOR)
    for person in plan.people:
        assert founded <= person.join_date <= plan.anchor
        assert person.join_date - person.private["dob"] >= timedelta(days=21 * 365)
        last_day = min(plan.anchor, person.exit_date or plan.anchor)
        days = [revision.effective_from for revision in person.pay]
        assert days[0] == person.join_date
        assert days == sorted(set(days))
        assert days[-1] <= last_day
        amounts = [revision.annual_ctc for revision in person.pay]
        assert amounts == sorted(amounts)
        if person.exit_date is not None:
            assert (person.exit_date < plan.anchor) is (person.status is EmployeeStatus.EXITED)


@few
@given(seed=seeds, size=sizes, anchor=anchors)
def test_every_planned_company_is_consistent(seed: int, size: int, anchor: date) -> None:
    plan = plan_company(seed, size, anchor)

    assert len(plan.people) == size
    check_structure(plan)
    check_people(plan)
    check_history(plan)


@few
@given(seed=seeds, size=sizes)
def test_planning_is_repeatable(seed: int, size: int) -> None:
    anchor = date(2026, 10, 26)

    assert plan_company(seed, size, anchor) == plan_company(seed, size, anchor)


@given(size=sizes)
def test_headcounts_always_add_up(size: int) -> None:
    assert sum(headcounts(size).values()) == size
