"""The planned demo company: its shape, its people, the personas' seats and the history."""

import random
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest

from verve.core.security import Role
from verve.modules.org.models import EmployeeStatus, EmploymentType
from verve.modules.org.schemas import (
    Address,
    DepartmentCreate,
    EmergencyContact,
    EmployeeUpdate,
    LocationCreate,
)
from verve.seed import company as planner
from verve.seed.company import (
    BASE_CTC,
    DEFAULT_SEED,
    DEFAULT_SIZE,
    DEPARTMENTS,
    EXIT_REASONS,
    FOUNDED_DAYS_BEFORE_ANCHOR,
    HEAD_LEVEL,
    HEADQUARTERS,
    LOCATIONS,
    MAX_SIZE,
    MIN_SIZE,
    MIN_TENURE_BEFORE_EXIT,
    MINIMUM_HEADCOUNT,
    RELATIONSHIPS,
    STATES,
    TEAM_LEVEL,
    CompanyPlan,
    PersonPlan,
    headcounts,
    plan_company,
)
from verve.seed.personas import ARJUN, KABIR, MEERA, PERSONAS, PRIYA, ROHAN, PersonaProfile

ANCHOR = date(2026, 10, 26)
FOUNDED = ANCHOR - timedelta(days=FOUNDED_DAYS_BEFORE_ANCHOR)
PHONE = re.compile(r"\+91 55\d{3} \d{5}")
# (seed, size): the default company, the smallest, an odd size and the largest.
COMPANIES = [(DEFAULT_SEED, DEFAULT_SIZE), (1, MIN_SIZE), (3, 333), (4, MAX_SIZE)]


@pytest.fixture(scope="module", params=COMPANIES, ids=lambda case: f"seed{case[0]}-size{case[1]}")
def company(request: pytest.FixtureRequest) -> CompanyPlan:
    seed, size = request.param
    return plan_company(seed, size, ANCHOR)


@pytest.fixture(scope="module")
def default_company() -> CompanyPlan:
    return plan_company(DEFAULT_SEED, DEFAULT_SIZE, ANCHOR)


class ScriptedNames:
    """Hands out the given names in order, in place of the seeded name source."""

    def __init__(self, *names: tuple[str, str]) -> None:
        self._names = iter(names)

    def person(self) -> tuple[str, str]:
        return next(self._names)


def staff(count: int) -> list[PersonPlan]:
    return [
        PersonPlan(index, "ENG", "Software Engineer", "L3", Role.EMPLOYEE, None, TEAM_LEVEL)
        for index in range(count)
    ]


def indexed(plan: CompanyPlan) -> dict[int, PersonPlan]:
    return {person.index: person for person in plan.people}


def grade_number(grade: str) -> int:
    return int(grade.removeprefix("L"))


def persona(plan: CompanyPlan, profile: PersonaProfile) -> PersonPlan:
    (person,) = [person for person in plan.people if person.persona is profile]
    return person


def reports_of(plan: CompanyPlan, manager: PersonPlan) -> list[PersonPlan]:
    return [person for person in plan.people if person.manager == manager.index]


def test_the_same_seed_and_anchor_give_the_same_company() -> None:
    assert plan_company(7, 60, ANCHOR) == plan_company(7, 60, ANCHOR)


def test_another_seed_gives_another_company() -> None:
    first, second = plan_company(1, 60, ANCHOR), plan_company(2, 60, ANCHOR)

    assert [person.email for person in first.people] != [person.email for person in second.people]


@pytest.mark.parametrize(("seed", "size"), COMPANIES)
def test_the_company_has_the_requested_size(seed: int, size: int) -> None:
    plan = plan_company(seed, size, ANCHOR)

    assert len(plan.people) == size
    assert (plan.seed, plan.anchor) == (seed, ANCHOR)


@pytest.mark.parametrize("size", [-5, 0, MIN_SIZE - 1, MAX_SIZE + 1])
def test_sizes_out_of_range_are_refused(size: int) -> None:
    with pytest.raises(ValueError, match=f"size must be between {MIN_SIZE} and {MAX_SIZE}"):
        plan_company(DEFAULT_SEED, size, ANCHOR)


def test_headcounts_add_up_and_keep_every_minimum() -> None:
    codes = {spec.code for spec in DEPARTMENTS}

    for size in range(MIN_SIZE, MAX_SIZE + 1):
        counts = headcounts(size)
        assert set(counts) == codes
        assert sum(counts.values()) == size
        assert all(count >= MINIMUM_HEADCOUNT.get(code, 1) for code, count in counts.items())


def test_a_company_of_150_has_the_weights_as_headcounts() -> None:
    assert headcounts(150) == {spec.code: spec.weight for spec in DEPARTMENTS}


def test_large_companies_are_split_in_proportion() -> None:
    total = sum(spec.weight for spec in DEPARTMENTS)

    counts = headcounts(MAX_SIZE)

    for spec in DEPARTMENTS:
        assert abs(counts[spec.code] - MAX_SIZE * spec.weight / total) < 1


def test_departments_have_their_planned_headcounts(company: CompanyPlan) -> None:
    planned = headcounts(len(company.people))

    for spec in DEPARTMENTS:
        assert (
            sum(person.department == spec.code for person in company.people) == planned[spec.code]
        )


def test_one_person_leads_the_company(company: CompanyPlan) -> None:
    (ceo,) = [person for person in company.people if person.manager is None]

    assert (ceo.title, ceo.grade, ceo.level, ceo.join_date) == (
        "Chief Executive Officer",
        "L9",
        0,
        FOUNDED,
    )


def test_everyone_else_reports_to_someone_one_level_up(company: CompanyPlan) -> None:
    people = indexed(company)

    for person in company.people:
        if person.manager is not None:
            # Levels only grow down a reporting line, so the hierarchy has no cycles.
            assert people[person.manager].level == person.level - 1


def test_managers_come_before_their_reports(company: CompanyPlan) -> None:
    position = {person.index: number for number, person in enumerate(company.people)}

    for person in company.people:
        if person.manager is not None:
            assert position[person.manager] < position[person.index]


def test_managers_outrank_their_reports(company: CompanyPlan) -> None:
    people = indexed(company)

    for person in company.people:
        if person.manager is not None:
            assert grade_number(people[person.manager].grade) > grade_number(person.grade)


def test_each_department_has_one_head(company: CompanyPlan) -> None:
    heads = [person.department for person in company.people if person.level == HEAD_LEVEL]

    assert sorted(heads) == sorted(spec.code for spec in DEPARTMENTS)


def test_codes_are_numbered_in_plan_order(company: CompanyPlan) -> None:
    codes = [person.code for person in company.people]

    assert codes == [f"EMP-{number}" for number in range(1001, 1001 + len(codes))]


def test_emails_are_unique_and_fictional(company: CompanyPlan) -> None:
    emails = [person.email for person in company.people]
    personal = [person.private["personal_email"] for person in company.people]

    assert len(set(emails)) == len(emails)
    assert len(set(personal)) == len(personal)
    assert all(email.endswith("@example.com") for email in emails + personal)


def test_phone_numbers_cannot_reach_a_real_mobile(company: CompanyPlan) -> None:
    for person in company.people:
        assert PHONE.fullmatch(person.private["phone"])
        assert PHONE.fullmatch(person.private["emergency"]["phone"])


def test_nobody_else_has_a_personas_name(company: CompanyPlan) -> None:
    names = {(profile.first_name, profile.last_name) for profile in PERSONAS}

    named = [person for person in company.people if (person.first_name, person.last_name) in names]

    assert all(person.persona is not None for person in named)
    assert len(named) == len(PERSONAS)


@pytest.mark.parametrize("profile", PERSONAS, ids=lambda profile: profile.persona.value)
def test_personas_are_who_their_card_says(company: CompanyPlan, profile: PersonaProfile) -> None:
    person = persona(company, profile)

    assert (person.first_name, person.last_name, person.email) == (
        profile.first_name,
        profile.last_name,
        profile.email,
    )
    assert (person.title, person.grade, person.role) == (profile.title, profile.grade, profile.role)
    assert (person.department, person.city, person.skills) == (
        profile.department,
        profile.city,
        profile.skills,
    )
    assert person.join_date == ANCHOR - timedelta(days=profile.tenure_days)
    assert (person.status, person.exit_date) == (EmployeeStatus.ACTIVE, None)


def test_priya_reports_to_arjun_who_manages_a_team_two_levels_deep(company: CompanyPlan) -> None:
    people = indexed(company)
    priya, arjun = persona(company, PRIYA), persona(company, ARJUN)

    assert priya.manager == arjun.index
    assert arjun.level == TEAM_LEVEL
    head = people[arjun.manager] if arjun.manager is not None else None
    assert head is not None
    assert (head.department, head.level) == ("ENG", HEAD_LEVEL)
    (tech_lead,) = [person for person in reports_of(company, arjun) if person.title == "Tech Lead"]
    assert (tech_lead.grade, tech_lead.role) == ("L5", Role.MANAGER)
    juniors = reports_of(company, tech_lead)
    assert len(juniors) == 2
    assert all(grade_number(junior.grade) < grade_number(tech_lead.grade) for junior in juniors)


@pytest.mark.parametrize(
    ("profile", "department"), [(MEERA, "PPL"), (ROHAN, "PPL"), (KABIR, "OPS")]
)
def test_people_ops_and_the_admin_report_to_their_department_head(
    company: CompanyPlan, profile: PersonaProfile, department: str
) -> None:
    person = persona(company, profile)

    assert person.manager is not None
    head = indexed(company)[person.manager]
    assert (head.department, head.level, person.level) == (department, HEAD_LEVEL, TEAM_LEVEL)
    assert reports_of(company, person) == []


def test_priya_was_promoted_from_associate(default_company: CompanyPlan) -> None:
    priya = persona(default_company, PRIYA)

    assert (priya.previous_title, priya.previous_grade) == ("Associate Software Engineer", "L2")
    assert priya.promoted_on == ANCHOR - timedelta(days=300)
    assert [revision.reason for revision in priya.pay if revision.reason == "Promotion"] == [
        "Promotion"
    ]
    offer = priya.pay[0].annual_ctc
    assert (
        Decimal(BASE_CTC["L2"]) * Decimal("0.88")
        <= offer
        <= Decimal(BASE_CTC["L2"]) * Decimal("1.12")
    )


def test_roles_follow_the_org_chart(company: CompanyPlan) -> None:
    managers = {person.manager for person in company.people}

    assert [person.persona for person in company.people if person.role is Role.ADMIN] == [KABIR]
    for person in company.people:
        if person.department == "PPL":
            assert person.role is Role.HR
        elif person.index in managers or person.level <= HEAD_LEVEL:
            # A department head leads it even when the company is too small for a team.
            assert person.role is Role.MANAGER
        elif person.persona is None:
            assert person.role is Role.EMPLOYEE


def test_leaders_sit_at_headquarters_and_everyone_in_an_office(company: CompanyPlan) -> None:
    cities = {location.city for location in LOCATIONS}

    for person in company.people:
        assert person.city in cities
        if person.level <= HEAD_LEVEL:
            assert person.city == HEADQUARTERS


def test_history_leads_up_to_the_anchor(company: CompanyPlan) -> None:
    for person in company.people:
        assert FOUNDED <= person.join_date <= ANCHOR
        last_day = min(ANCHOR, person.exit_date or ANCHOR)
        assert all(revision.effective_from <= last_day for revision in person.pay)


def test_someone_joined_recently_someone_left_and_someone_is_leaving(
    default_company: CompanyPlan,
) -> None:
    people = default_company.people

    assert any(ANCHOR - person.join_date < timedelta(days=30) for person in people)
    assert any(person.status is EmployeeStatus.EXITED for person in people)
    assert any(person.status is EmployeeStatus.NOTICE for person in people)


def test_leavers_have_consistent_dates_and_reasons(company: CompanyPlan) -> None:
    for person in company.people:
        if person.status is EmployeeStatus.ACTIVE:
            assert (person.exit_date, person.exit_reason) == (None, None)
            continue
        assert person.exit_date is not None
        assert person.exit_reason in EXIT_REASONS
        assert person.exit_date - person.join_date >= MIN_TENURE_BEFORE_EXIT
        if person.status is EmployeeStatus.EXITED:
            assert person.exit_date < ANCHOR
        else:
            assert person.exit_date > ANCHOR


def test_nobody_reports_to_someone_who_has_left(company: CompanyPlan) -> None:
    leavers = {
        person.index for person in company.people if person.status is not EmployeeStatus.ACTIVE
    }

    assert all(person.manager not in leavers for person in company.people)


def test_interns_are_interns_and_leaders_are_full_time(company: CompanyPlan) -> None:
    managers = {person.manager for person in company.people}

    for person in company.people:
        assert ("Intern" in person.title) is (person.employment_type is EmploymentType.INTERN)
        if person.index in managers or person.persona is not None:
            assert person.employment_type is EmploymentType.FULL_TIME


def test_skills_come_from_the_department(company: CompanyPlan) -> None:
    skills = {spec.code: set(spec.skills) for spec in DEPARTMENTS}

    for person in company.people:
        if person.persona is None:
            assert 2 <= len(person.skills) <= 4
            assert len(set(person.skills)) == len(person.skills)
            assert set(person.skills) <= skills[person.department]


def test_promotions_are_one_grade_up_after_a_year(company: CompanyPlan) -> None:
    promoted = [person for person in company.people if person.promoted_on is not None]

    assert promoted
    for person in company.people:
        assert (person.promoted_on is None) is (person.previous_title is None)
        assert (person.promoted_on is None) is (person.previous_grade is None)
    for person in promoted:
        assert person.previous_grade is not None
        assert person.promoted_on is not None
        assert grade_number(person.previous_grade) == grade_number(person.grade) - 1
        assert person.join_date + timedelta(days=365) <= person.promoted_on
        assert person.promoted_on <= min(ANCHOR, person.exit_date or ANCHOR)
        raises = [revision for revision in person.pay if revision.reason == "Promotion"]
        assert [revision.effective_from for revision in raises] == [person.promoted_on]


def test_pay_starts_with_the_offer_and_only_goes_up(company: CompanyPlan) -> None:
    for person in company.people:
        first, *revisions = person.pay
        assert (first.effective_from, first.reason) == (person.join_date, "Joining offer")
        days = [revision.effective_from for revision in person.pay]
        assert days == sorted(set(days))
        amounts = [revision.annual_ctc for revision in person.pay]
        assert amounts == sorted(amounts)
        assert amounts[0] > 0
        for revision in revisions:
            if revision.reason == "Annual revision":
                assert (revision.effective_from.month, revision.effective_from.day) == (4, 1)


def test_pay_is_whole_thousands_of_rupees_with_paise(company: CompanyPlan) -> None:
    for person in company.people:
        for revision in person.pay:
            assert revision.annual_ctc % 1000 == 0
            assert revision.annual_ctc.as_tuple().exponent == -2


def test_a_promotion_on_the_first_of_april_replaces_that_years_revision() -> None:
    person = PersonPlan(0, "ENG", "Senior Software Engineer", "L4", Role.EMPLOYEE, 1, 3)
    person.join_date = date(2023, 1, 9)
    planner._promote(person, "Software Engineer", "L3", date(2025, 4, 1))

    pay = planner._pay_history(person, random.Random(1), ANCHOR)

    on_the_day = [revision for revision in pay if revision.effective_from == date(2025, 4, 1)]
    assert [revision.reason for revision in on_the_day] == ["Promotion"]
    assert on_the_day[0].annual_ctc >= Decimal(BASE_CTC["L4"])
    assert [revision.effective_from for revision in pay] == [
        date(2023, 1, 9),
        date(2024, 4, 1),
        date(2025, 4, 1),
        date(2026, 4, 1),
    ]


def test_people_were_adults_when_they_joined(company: CompanyPlan) -> None:
    for person in company.people:
        born = person.private["dob"]
        assert person.join_date - born >= timedelta(days=21 * 365)
        assert ANCHOR - born < timedelta(days=60 * 365)


def test_private_records_pass_the_api_validation(company: CompanyPlan) -> None:
    for person in company.people:
        private = person.private
        address = Address.model_validate(private["address"])
        assert (address.city, address.country) == (person.city, "India")
        assert address.state in STATES.values()
        contact = EmergencyContact.model_validate(private["emergency"])
        assert contact.relationship in RELATIONSHIPS
        assert re.fullmatch(r"X{8}\d{4}", private["bank_masked"])
        assert re.fullmatch(r"X{6}\d{3}[A-Z]", private["pan_masked"])


def test_public_records_pass_the_api_validation(company: CompanyPlan) -> None:
    for person in company.people:
        record = EmployeeUpdate.model_validate(
            {
                "first_name": person.first_name,
                "last_name": person.last_name,
                "title": person.title,
                "grade": person.grade,
                "skills": list(person.skills),
                "work_email": person.email,
            }
        )
        assert record.work_email == person.email


def test_departments_and_offices_pass_the_api_validation() -> None:
    for department in DEPARTMENTS:
        DepartmentCreate.model_validate(
            {"name": department.name, "code": department.code, "hue": department.hue}
        )
    for location in LOCATIONS:
        LocationCreate.model_validate(
            {
                "name": location.name,
                "city": location.city,
                "state_code": location.state_code,
                "timezone": location.timezone,
            }
        )
        assert location.state_code in STATES
    assert len({spec.code for spec in DEPARTMENTS}) == len(DEPARTMENTS)
    assert len({spec.hue for spec in DEPARTMENTS}) == len(DEPARTMENTS)
    assert set(MINIMUM_HEADCOUNT) <= {spec.code for spec in DEPARTMENTS}


def test_a_generated_name_never_copies_a_personas() -> None:
    (person,) = staff(1)

    planner._name_people([person], ScriptedNames(("Priya", "Nair"), ("Asha", "Rao")))

    assert (person.first_name, person.last_name, person.email) == (
        "Asha",
        "Rao",
        "asha.rao@example.com",
    )


def test_people_with_the_same_email_name_get_numbered_emails() -> None:
    people = staff(3)

    planner._name_people(
        people, ScriptedNames(("Asha", "Rao"), ("Asha", "Rao"), ("Priya", "N'air"))
    )

    assert [person.email for person in people] == [
        "asha.rao@example.com",
        "asha.rao2@example.com",
        # The persona keeps their address; a namesake gets the next one.
        "priya.nair2@example.com",
    ]
