"""Lays out the demo company in memory: offices, departments, people, pay and job history.

Azulejo Labs has eight departments and three offices. A CEO leads the department heads; each
department has managers with teams of individual contributors. The five personas sit in fixed
places: Priya reports to Arjun, who manages a team two levels deep; Meera and Rohan work in People
Ops; Kabir is the platform admin.

Everything is drawn from one seeded random generator, in a fixed order, so a seed and an anchor
date always give the same company. History (join dates, pay revisions, promotions, exits) is laid
out backwards from the anchor date.
"""

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final

from verve.core.security import Role
from verve.modules.org.models import EmployeeStatus, EmploymentType
from verve.seed.names import EMAIL_DOMAIN, NameSource, email_local_part
from verve.seed.personas import ARJUN, KABIR, MEERA, PERSONAS, PRIYA, ROHAN, PersonaProfile

MIN_SIZE: Final = 20
MAX_SIZE: Final = 1000
DEFAULT_SIZE: Final = 150
DEFAULT_SEED: Final = 42
FOUNDED_DAYS_BEFORE_ANCHOR: Final = 6 * 365
CURRENCY: Final = "INR"
FIRST_CODE_NUMBER: Final = 1001
# Levels below the CEO: department heads, then managers (or staff reporting to a head).
HEAD_LEVEL: Final = 1
TEAM_LEVEL: Final = 2
# Teams of about eight people per manager; departments with fewer staff report to the head.
TEAM_SIZE: Final = 8
MIN_STAFF_FOR_MANAGERS: Final = 4
# Arjun's team: Priya, a tech lead, and two people who report to the tech lead.
TEAM_WITH_TECH_LEAD: Final = 4
TECH_LEAD_TITLE: Final = "Tech Lead"
TECH_LEAD_GRADE: Final = "L5"
# Age when they joined, in years: old enough to work, and older for the leadership.
LEADER_AGE_AT_JOINING: Final = (34, 48)
STAFF_AGE_AT_JOINING: Final = (21, 40)
MIN_TENURE_BEFORE_EXIT: Final = timedelta(days=180)
# Leavers left 5 to 90 days before the anchor date, or leave 7 to 60 days after it.
DAYS_SINCE_EXIT: Final = (5, 90)
DAYS_UNTIL_EXIT: Final = (7, 60)
MIN_TENURE_FOR_PROMOTION: Final = timedelta(days=730)
MIN_TENURE_FOR_REVISION: Final = timedelta(days=180)
RECENT_JOINER_SHARE: Final = 0.03
EXIT_SHARE: Final = 0.02
NOTICE_SHARE: Final = 0.02
PROMOTION_SHARE: Final = 0.25

BASE_CTC: Final = {
    "L1": 450_000,
    "L2": 800_000,
    "L3": 1_300_000,
    "L4": 1_900_000,
    "L5": 2_700_000,
    "L6": 3_600_000,
    "L7": 4_800_000,
    "L8": 6_500_000,
    "L9": 12_000_000,
}
EXIT_REASONS: Final = (
    "Higher studies",
    "Relocation",
    "Career change",
    "Personal reasons",
    "A role elsewhere",
)
RELATIONSHIPS: Final = ("spouse", "parent", "sibling", "friend")
STATES: Final = {"KA": "Karnataka", "MH": "Maharashtra", "HR": "Haryana"}


@dataclass(frozen=True, slots=True)
class LocationSpec:
    """An office of the demo company.

    Attributes:
        name: Its name.
        city: Its city.
        state_code: Its state.
        timezone: Its time zone.
        weight: Its share of the people.
    """

    name: str
    city: str
    state_code: str
    timezone: str
    weight: int


@dataclass(frozen=True, slots=True)
class DepartmentSpec:
    """A department of the demo company.

    Attributes:
        code: Its code.
        name: Its name.
        hue: Its colour.
        weight: Its share of the people (its headcount when the company has 150).
        head_title: Its head's title.
        manager_title: Its managers' title.
        roles: Individual contributors' (title, grade, weight).
        skills: Skills its people have.
    """

    code: str
    name: str
    hue: int
    weight: int
    head_title: str
    manager_title: str
    roles: tuple[tuple[str, str, int], ...]
    skills: tuple[str, ...]


LOCATIONS: Final = (
    LocationSpec("Bengaluru HQ", "Bengaluru", "KA", "Asia/Kolkata", 55),
    LocationSpec("Pune Office", "Pune", "MH", "Asia/Kolkata", 25),
    LocationSpec("Gurugram Office", "Gurugram", "HR", "Asia/Kolkata", 20),
)
HEADQUARTERS: Final = LOCATIONS[0].city

DEPARTMENTS: Final = (
    DepartmentSpec(
        "ENG",
        "Engineering",
        3,
        48,
        "VP Engineering",
        "Engineering Manager",
        (
            ("Software Engineering Intern", "L1", 1),
            ("Associate Software Engineer", "L2", 3),
            ("Software Engineer", "L3", 8),
            ("Senior Software Engineer", "L4", 6),
            ("Staff Engineer", "L5", 2),
            ("QA Engineer", "L3", 2),
            ("Site Reliability Engineer", "L4", 2),
            ("Data Engineer", "L4", 2),
        ),
        (
            "Python",
            "TypeScript",
            "Go",
            "Kubernetes",
            "PostgreSQL",
            "React",
            "AWS",
            "Terraform",
            "Kafka",
            "GraphQL",
            "Java",
            "Docker",
            "Machine Learning",
        ),
    ),
    DepartmentSpec(
        "PRD",
        "Product",
        1,
        12,
        "Head of Product",
        "Group Product Manager",
        (
            ("Associate Product Manager", "L2", 2),
            ("Product Analyst", "L3", 2),
            ("Product Manager", "L4", 4),
            ("Senior Product Manager", "L5", 2),
        ),
        ("Roadmapping", "Analytics", "SQL", "User Research", "A/B Testing", "Prioritization"),
    ),
    DepartmentSpec(
        "DSN",
        "Design",
        4,
        10,
        "Head of Design",
        "Design Manager",
        (
            ("Design Intern", "L1", 1),
            ("Visual Designer", "L2", 2),
            ("Product Designer", "L3", 4),
            ("UX Researcher", "L3", 2),
            ("Senior Product Designer", "L4", 2),
        ),
        ("Figma", "Prototyping", "User Research", "Design Systems", "Accessibility"),
    ),
    DepartmentSpec(
        "SAL",
        "Sales",
        0,
        24,
        "VP Sales",
        "Sales Manager",
        (
            ("Sales Development Representative", "L2", 4),
            ("Account Executive", "L3", 5),
            ("Senior Account Executive", "L4", 3),
            ("Solutions Engineer", "L4", 2),
        ),
        ("Negotiation", "CRM", "Prospecting", "Enterprise Sales", "Forecasting"),
    ),
    DepartmentSpec(
        "CS",
        "Customer Success",
        2,
        18,
        "Head of Customer Success",
        "Support Manager",
        (
            ("Support Engineer", "L3", 4),
            ("Customer Success Manager", "L3", 4),
            ("Implementation Specialist", "L3", 2),
            ("Senior Support Engineer", "L4", 2),
        ),
        ("Onboarding", "Customer Training", "SQL", "Troubleshooting", "Account Management"),
    ),
    DepartmentSpec(
        "PPL",
        "People Ops",
        5,
        10,
        "Head of People",
        "People Operations Manager",
        (
            ("HR Generalist", "L3", 3),
            ("Talent Acquisition Specialist", "L3", 3),
            ("Payroll Specialist", "L3", 1),
            ("Learning and Development Specialist", "L3", 1),
        ),
        ("Recruiting", "Employee Relations", "Payroll", "Compliance", "Onboarding"),
    ),
    DepartmentSpec(
        "FIN",
        "Finance",
        6,
        10,
        "Head of Finance",
        "Finance Manager",
        (
            ("Accounts Payable Specialist", "L2", 2),
            ("Accountant", "L3", 3),
            ("Financial Analyst", "L3", 3),
            ("Senior Accountant", "L4", 1),
        ),
        ("Accounting", "Financial Modeling", "Tax", "Audit", "Spreadsheets"),
    ),
    DepartmentSpec(
        "OPS",
        "Operations",
        7,
        18,
        "Head of Operations",
        "Operations Manager",
        (
            ("Office Administrator", "L2", 2),
            ("Facilities Coordinator", "L2", 2),
            ("IT Support Engineer", "L3", 4),
            ("Procurement Specialist", "L3", 2),
        ),
        ("IT Support", "Procurement", "Vendor Management", "Facilities", "Networking"),
    ),
)
# Departments where personas sit need room for them.
MINIMUM_HEADCOUNT: Final = {"ENG": 7, "PPL": 3, "OPS": 3}


@dataclass(slots=True)
class PayRevision:
    """One planned pay revision.

    Attributes:
        effective_from: The first day it applies.
        annual_ctc: Annual cost to company.
        reason: Why the pay changed.
    """

    effective_from: date
    annual_ctc: Decimal
    reason: str


@dataclass(slots=True)
class PersonPlan:
    """One planned person; filled in step by step by `plan_company`.

    Attributes:
        index: Position in the plan, before ordering by level.
        department: Department code.
        title: Current title.
        grade: Current grade.
        role: Role of their user.
        manager: Index of their manager, if any.
        level: Levels below the CEO.
        persona: The persona they are, if any.
        first_name: First name.
        last_name: Last name.
        email: Work and sign-in email.
        code: Employee code.
        city: Office city.
        join_date: First working day.
        status: Active, on notice or exited.
        exit_date: Last working day, if known.
        exit_reason: Why they leave.
        employment_type: Full-time, part-time, fixed-term or internship.
        skills: Skills.
        promoted_on: When they were promoted to their current job, if they were.
        previous_title: Their title before the promotion.
        previous_grade: Their grade before the promotion.
        pay: Their pay history, oldest first.
        private: Their private record's values.
    """

    index: int
    department: str
    title: str
    grade: str
    role: Role
    manager: int | None
    level: int
    persona: PersonaProfile | None = None
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    code: str = ""
    city: str = HEADQUARTERS
    join_date: date = date.min
    status: EmployeeStatus = EmployeeStatus.ACTIVE
    exit_date: date | None = None
    exit_reason: str | None = None
    employment_type: EmploymentType = EmploymentType.FULL_TIME
    skills: tuple[str, ...] = ()
    promoted_on: date | None = None
    previous_title: str | None = None
    previous_grade: str | None = None
    pay: list[PayRevision] = field(default_factory=list)
    private: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CompanyPlan:
    """The whole demo company, ready to store.

    Attributes:
        seed: The seed it was generated from.
        anchor: The anchor date its history leads up to.
        people: Everyone, managers before their reports.
    """

    seed: int
    anchor: date
    people: tuple[PersonPlan, ...]


def plan_company(seed: int, size: int, anchor: date) -> CompanyPlan:
    """Lay out the demo company.

    Args:
        seed: The random seed.
        size: How many people, 20 to 1,000 (including the few who have left).
        anchor: The day the history leads up to: "today" for the seeded data.

    Returns:
        The plan.

    Raises:
        ValueError: If `size` is outside 20 to 1,000.
    """
    if not MIN_SIZE <= size <= MAX_SIZE:
        raise ValueError(f"size must be between {MIN_SIZE} and {MAX_SIZE}")
    rng = random.Random(seed)  # noqa: S311 - synthetic data, never secrets
    names = NameSource(seed)
    people = _org_chart(rng, headcounts(size))
    _place_personas(people)
    _name_people(people, names)
    _set_locations(people, rng)
    _set_join_dates(people, rng, anchor)
    _set_exits(people, rng, anchor)
    _set_employment_and_skills(people, rng)
    _set_promotions(people, rng, anchor)
    ordered = sorted(people, key=lambda person: (person.level, person.index))
    for number, person in enumerate(ordered, start=FIRST_CODE_NUMBER):
        person.code = f"EMP-{number}"
        person.pay = _pay_history(person, rng, anchor)
        person.private = _private_record(person, rng, names)
    return CompanyPlan(seed=seed, anchor=anchor, people=tuple(ordered))


def headcounts(size: int) -> dict[str, int]:
    """Split `size` people across the departments by weight, keeping each one's minimum."""
    total = sum(spec.weight for spec in DEPARTMENTS)
    exact = {spec.code: size * spec.weight / total for spec in DEPARTMENTS}
    counts = {
        code: max(int(value), MINIMUM_HEADCOUNT.get(code, 1)) for code, value in exact.items()
    }
    # Largest remainders get the people left over; the largest departments give back extras.
    by_remainder = sorted(exact, key=lambda code: (int(exact[code]) - exact[code], code))
    while sum(counts.values()) < size:
        for code in by_remainder:
            if sum(counts.values()) < size:
                counts[code] += 1
    while sum(counts.values()) > size:
        spare = max(counts, key=lambda code: (counts[code] - MINIMUM_HEADCOUNT.get(code, 1), code))
        counts[spare] -= 1
    return counts


def _org_chart(rng: random.Random, counts: dict[str, int]) -> list[PersonPlan]:
    people: list[PersonPlan] = []

    def add(spec: DepartmentSpec, title: str, grade: str, role: Role, manager: int | None) -> int:
        level = 0 if manager is None else people[manager].level + 1
        person = PersonPlan(len(people), spec.code, title, grade, role, manager, level)
        people.append(person)
        return person.index

    operations = _spec("OPS")
    ceo = add(operations, "Chief Executive Officer", "L9", Role.MANAGER, None)
    for spec in DEPARTMENTS:
        # People Ops staff manage people data, so all of them have the HR role.
        lead_role = Role.HR if spec.code == "PPL" else Role.MANAGER
        staff_role = Role.HR if spec.code == "PPL" else Role.EMPLOYEE
        head = add(spec, spec.head_title, "L8", lead_role, ceo)
        rest = counts[spec.code] - 1 - (1 if spec.code == "OPS" else 0)
        manager_count = max(1, rest // TEAM_SIZE) if rest >= MIN_STAFF_FOR_MANAGERS else 0
        managers = [
            add(spec, spec.manager_title, "L6", lead_role, head) for _ in range(manager_count)
        ]
        leads = managers or [head]
        titles = [role[:2] for role in spec.roles]
        weights = [role[2] for role in spec.roles]
        for slot in range(rest - manager_count):
            title, grade = rng.choices(titles, weights)[0]
            add(spec, title, grade, staff_role, leads[slot % len(leads)])
    return people


def _place_personas(people: list[PersonPlan]) -> None:
    """Put the personas in their seats (see the module docstring)."""
    arjun = _first(people, "ENG", level=TEAM_LEVEL)
    _become(arjun, ARJUN)
    team = [person for person in people if person.manager == arjun.index]
    _become(team[0], PRIYA)
    if len(team) >= TEAM_WITH_TECH_LEAD:
        lead = team[1]
        lead.title, lead.grade, lead.role = TECH_LEAD_TITLE, TECH_LEAD_GRADE, Role.MANAGER
        # Only people junior to the tech lead report to them.
        juniors = [p for p in team[2:] if _grade_number(p.grade) < _grade_number(lead.grade)]
        for report in juniors[: TEAM_WITH_TECH_LEAD - 2]:
            report.manager, report.level = lead.index, lead.level + 1
    people_ops_head = _first(people, "PPL", level=HEAD_LEVEL)
    people_ops_staff = _staff(people, "PPL")
    for person, profile in zip(people_ops_staff[-2:], (MEERA, ROHAN), strict=True):
        _become(person, profile)
        person.manager, person.level = people_ops_head.index, TEAM_LEVEL
    operations_head = _first(people, "OPS", level=HEAD_LEVEL)
    kabir = _staff(people, "OPS")[-1]
    _become(kabir, KABIR)
    kabir.manager, kabir.level = operations_head.index, TEAM_LEVEL


def _become(person: PersonPlan, profile: PersonaProfile) -> None:
    person.persona = profile
    person.title, person.grade, person.role = profile.title, profile.grade, profile.role


def _name_people(people: list[PersonPlan], names: NameSource) -> None:
    taken = {profile.email for profile in PERSONAS}
    persona_names = {(profile.first_name, profile.last_name) for profile in PERSONAS}
    for person in people:
        if person.persona is not None:
            person.first_name, person.last_name = (
                person.persona.first_name,
                person.persona.last_name,
            )
            person.email = person.persona.email
            continue
        first, last = names.person()
        while (first, last) in persona_names:
            first, last = names.person()
        person.first_name, person.last_name = first, last
        person.email = _unique_email(email_local_part(first, last), taken)


def _unique_email(local: str, taken: set[str]) -> str:
    candidate, number = f"{local}@{EMAIL_DOMAIN}", 1
    while candidate in taken:
        number += 1
        candidate = f"{local}{number}@{EMAIL_DOMAIN}"
    taken.add(candidate)
    return candidate


def _set_locations(people: list[PersonPlan], rng: random.Random) -> None:
    cities = [location.city for location in LOCATIONS]
    weights = [location.weight for location in LOCATIONS]
    for person in people:
        if person.persona is not None:
            person.city = person.persona.city
        elif person.level > HEAD_LEVEL:  # the CEO and the heads sit at headquarters
            person.city = rng.choices(cities, weights)[0]


def _set_join_dates(people: list[PersonPlan], rng: random.Random, anchor: date) -> None:
    founded = anchor - timedelta(days=FOUNDED_DAYS_BEFORE_ANCHOR)
    for person in sorted(people, key=lambda p: (p.level, p.index)):
        if person.manager is None:
            person.join_date = founded
        elif person.persona is not None:
            person.join_date = anchor - timedelta(days=person.persona.tenure_days)
        elif person.level == HEAD_LEVEL:
            person.join_date = founded + timedelta(days=rng.randint(0, 540))
        else:
            # A month after their manager; a manager who only just joined brings people today.
            earliest = min(people[person.manager].join_date + timedelta(days=30), anchor)
            span = max((anchor - earliest).days - 1, 0)
            person.join_date = earliest + timedelta(days=rng.randint(0, span))
    for person in _sample(_leaves(people), RECENT_JOINER_SHARE, rng):
        person.join_date = anchor - timedelta(days=rng.randint(0, 29))


def _set_exits(people: list[PersonPlan], rng: random.Random, anchor: date) -> None:
    # Even someone who left 90 days ago had the minimum tenure by their last day.
    tenure = MIN_TENURE_BEFORE_EXIT + timedelta(days=DAYS_SINCE_EXIT[1])
    candidates = [p for p in _leaves(people) if anchor - p.join_date >= tenure]
    leaving = _sample(candidates, EXIT_SHARE + NOTICE_SHARE, rng)
    for number, person in enumerate(leaving):
        person.exit_reason = rng.choice(EXIT_REASONS)
        if number % 2 == 0:
            person.status = EmployeeStatus.EXITED
            person.exit_date = anchor - timedelta(days=rng.randint(*DAYS_SINCE_EXIT))
        else:
            person.status = EmployeeStatus.NOTICE
            person.exit_date = anchor + timedelta(days=rng.randint(*DAYS_UNTIL_EXIT))


def _set_employment_and_skills(people: list[PersonPlan], rng: random.Random) -> None:
    contributors = {person.index for person in _leaves(people)}
    for person in people:
        spec = _spec(person.department)
        if person.persona is not None:
            person.skills = person.persona.skills
        else:
            person.skills = tuple(rng.sample(spec.skills, rng.randint(2, 4)))
        if "Intern" in person.title:
            person.employment_type = EmploymentType.INTERN
        elif person.index in contributors:
            person.employment_type = rng.choices(
                (EmploymentType.FULL_TIME, EmploymentType.CONTRACT, EmploymentType.PART_TIME),
                (93, 5, 2),
            )[0]


def _set_promotions(people: list[PersonPlan], rng: random.Random, anchor: date) -> None:
    priya = next(p for p in people if p.persona is PRIYA)
    _promote(priya, "Associate Software Engineer", "L2", anchor - timedelta(days=300))
    for person in _leaves(people):
        if anchor - person.join_date < MIN_TENURE_FOR_PROMOTION:
            continue
        previous = _role_below(person)
        if previous is not None and rng.random() < PROMOTION_SHARE:
            latest = min(anchor, person.exit_date or anchor) - timedelta(days=60)
            earliest = person.join_date + timedelta(days=365)
            span = max((latest - earliest).days, 0)
            _promote(person, *previous, earliest + timedelta(days=rng.randint(0, span)))


def _promote(person: PersonPlan, title: str, grade: str, on: date) -> None:
    person.previous_title, person.previous_grade, person.promoted_on = title, grade, on


def _grade_number(grade: str) -> int:
    """Return 3 for `L3`."""
    return int(grade[1:])


def _role_below(person: PersonPlan) -> tuple[str, str] | None:
    below = f"L{_grade_number(person.grade) - 1}"
    for title, grade, _ in _spec(person.department).roles:
        if grade == below and "Intern" not in title:
            return title, grade
    return None


def _pay_history(person: PersonPlan, rng: random.Random, anchor: date) -> list[PayRevision]:
    """Joining pay, a revision every April, and a raise with any promotion."""
    last_day = min(anchor, person.exit_date or anchor)
    ctc = _offer(person.previous_grade or person.grade, rng)
    revisions = [PayRevision(person.join_date, ctc, "Joining offer")]
    # Revisions happen every 1 April, from the first one after six months in the job; a
    # promotion on a 1 April takes the place of that year's revision.
    events = [
        (date(year, 4, 1), "Annual revision")
        for year in range(person.join_date.year, last_day.year + 1)
        if person.join_date + MIN_TENURE_FOR_REVISION <= date(year, 4, 1) <= last_day
        and date(year, 4, 1) != person.promoted_on
    ]
    if person.promoted_on is not None:
        events.append((person.promoted_on, "Promotion"))
    for day, reason in sorted(events):
        raise_range = (1.12, 1.20) if reason == "Promotion" else (1.04, 1.10)
        ctc = _round_ctc(ctc * Decimal(str(round(rng.uniform(*raise_range), 3))))
        if reason == "Promotion":
            ctc = max(ctc, _round_ctc(Decimal(BASE_CTC[person.grade])))
        revisions.append(PayRevision(day, ctc, reason))
    return revisions


def _offer(grade: str, rng: random.Random) -> Decimal:
    return _round_ctc(Decimal(BASE_CTC[grade]) * Decimal(str(round(rng.uniform(0.88, 1.12), 3))))


def _round_ctc(amount: Decimal) -> Decimal:
    """Round to the nearest thousand rupees, with paise, as pay letters do."""
    return (amount / 1000).quantize(Decimal(1)) * 1000 + Decimal("0.00")


def _private_record(person: PersonPlan, rng: random.Random, names: NameSource) -> dict[str, Any]:
    location = next(location for location in LOCATIONS if location.city == person.city)
    ages = LEADER_AGE_AT_JOINING if person.level <= HEAD_LEVEL else STAFF_AGE_AT_JOINING
    age_at_joining = rng.randint(*ages)
    return {
        "personal_email": person.email.replace("@", ".home@", 1),
        "phone": names.phone(),
        "dob": person.join_date - timedelta(days=age_at_joining * 365 + rng.randint(0, 364)),
        "address": {
            "line1": names.street(),
            "line2": None,
            "city": location.city,
            "state": STATES[location.state_code],
            "postal_code": names.postcode(),
            "country": "India",
        },
        "emergency": {
            "name": names.full_name(),
            "relationship": rng.choice(RELATIONSHIPS),
            "phone": names.phone(),
        },
        "bank_masked": "XXXXXXXX" + names.digits(4),
        "pan_masked": "XXXXXX" + names.digits(3) + names.letter(),
    }


def _spec(code: str) -> DepartmentSpec:
    return next(spec for spec in DEPARTMENTS if spec.code == code)


def _first(people: list[PersonPlan], department: str, *, level: int) -> PersonPlan:
    return next(p for p in people if p.department == department and p.level == level)


def _staff(people: list[PersonPlan], department: str) -> list[PersonPlan]:
    """People of a department below its head."""
    return [p for p in people if p.department == department and p.level > HEAD_LEVEL]


def _leaves(people: list[PersonPlan]) -> list[PersonPlan]:
    """People with no reports who are not personas: the safe ones to make join late or leave."""
    managers = {person.manager for person in people}
    return [
        p for p in people if p.index not in managers and p.persona is None and p.level > HEAD_LEVEL
    ]


def _sample(people: list[PersonPlan], share: float, rng: random.Random) -> list[PersonPlan]:
    count = min(len(people), max(1, round(len(people) * share)))
    return rng.sample(people, count)
