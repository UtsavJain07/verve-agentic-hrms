"""The layout of a synthetic resume: the seed and the eval generator write it, the fake reads it.

A resume in this layout is plain lines: a marker line saying the resume is synthetic, the
person's name, a contact line (headline, city and email, with an optional phone, joined by
` | `), then the sections, each under its heading:

- `Summary`: a few sentences;
- `Experience`: each role as `<title> at <company>, <Mon YYYY> - <Mon YYYY>` (or `- Present`),
  followed by its bullets, each starting `- `;
- `Education`: each as `<degree>, <institution>, <YYYY>`;
- `Skills`: one line of skills separated by commas;
- `Certifications`: optional, one per line.

Lines are printable ASCII, so the dash between two months is a hyphen; a reader also accepts an
en or em dash there, as a person typing a resume might use. `read_resume` turns such a text back
into its parts, which is how the fake provider parses a resume.

The fake provider reads this module, so it imports nothing of the application except the text
helpers and the other leaf modules the gateway may read. It also holds the fake rubric's
vocabulary: the seed's skills and keywords of job titles, which a job description is searched
for; and the line the screening prompt gives each criterion of a rubric on, which the fake reads
back.
"""

import re
from dataclasses import dataclass, field
from typing import Final

SYNTHETIC_MARKER: Final = "SYNTHETIC RESUME. This person and their history are fictional."
SUMMARY: Final = "Summary"
EXPERIENCE: Final = "Experience"
EDUCATION: Final = "Education"
SKILLS: Final = "Skills"
CERTIFICATIONS: Final = "Certifications"
# The headings in the order a resume writes them; the last is optional.
SECTIONS: Final = (SUMMARY, EXPERIENCE, EDUCATION, SKILLS, CERTIFICATIONS)
PRESENT: Final = "Present"
BULLET: Final = "- "
CONTACT_SEPARATOR: Final = " | "
DATE_SEPARATOR: Final = " - "
SKILL_SEPARATOR: Final = ", "
MONTH_NAMES: Final = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
MONTHS_A_YEAR: Final = 12

# Skills a resume lists when the person's department has none of its own.
FALLBACK_SKILLS: Final = ("Writing", "Planning", "Spreadsheets")
# The seed's skills, department by department, each once, then the fallback ones.
SKILL_VOCABULARY: Final = (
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
    "Roadmapping",
    "Analytics",
    "SQL",
    "User Research",
    "A/B Testing",
    "Prioritization",
    "Figma",
    "Prototyping",
    "Design Systems",
    "Accessibility",
    "Negotiation",
    "CRM",
    "Prospecting",
    "Enterprise Sales",
    "Forecasting",
    "Onboarding",
    "Customer Training",
    "Troubleshooting",
    "Account Management",
    "Recruiting",
    "Employee Relations",
    "Payroll",
    "Compliance",
    "Accounting",
    "Financial Modeling",
    "Tax",
    "Audit",
    "Spreadsheets",
    "IT Support",
    "Procurement",
    "Vendor Management",
    "Facilities",
    "Networking",
    "Writing",
    "Planning",
)
# Words of job titles that name a kind of work, such as the "Backend" of Senior Backend Engineer.
TITLE_KEYWORDS: Final = (
    "Backend",
    "Frontend",
    "Full Stack",
    "Mobile",
    "Data",
    "Reliability",
    "Security",
    "Platform",
    "Infrastructure",
    "Designer",
    "Researcher",
    "Account Executive",
    "Customer Success",
    "Support",
    "Analyst",
)
# What the fake rubric looks for in a job description: the skills first, then the keywords.
RUBRIC_VOCABULARY: Final = SKILL_VOCABULARY + TITLE_KEYWORDS
# The schools the seed's resumes name, all invented. They live here, beside the layout, so blind
# screening can hide them without the application importing the seed.
INSTITUTES: Final = (
    "Granite Harbor University",
    "Ironbark Coast University",
    "Kingfisher Valley University",
    "Lotus Meadow Institute of Design",
    "Mistral Hills School of Business",
    "Seabright College of Engineering",
    "Silverfern College of Commerce",
    "Velvet Ridge Institute of Technology",
)

_MONTH: Final = r"(?:" + "|".join(MONTH_NAMES) + r")\s+\d{4}"
# `Backend Engineer at Cobaltwave Analytics, Mar 2021 - Present`.
ROLE_LINE: Final = re.compile(r"^(?P<title>.+?) at (?P<company>[^,]+), (?P<period>.+)$")
PERIOD: Final = re.compile(
    rf"^(?P<start>{_MONTH})\s*[-\u2013\u2014]\s*(?P<end>{_MONTH}|{PRESENT})$", re.IGNORECASE
)
MONTH_LABEL: Final = re.compile(r"^(?P<month>[A-Za-z]{3})\s+(?P<year>\d{4})$")
YEAR: Final = re.compile(r"^\d{4}$")
EMAIL: Final = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE: Final = re.compile(r"^\+?[\d][\d\s().-]{6,}\d$")
LINK: Final = re.compile(r"^(?:https?://|www\.)\S+$", re.IGNORECASE)


type Month = tuple[int, int]
"""A month as `(year, month)`, the month counted from 1."""


@dataclass(frozen=True, slots=True)
class LayoutRole:
    """One role of a resume's experience.

    Attributes:
        title: The role's title.
        company: The employer.
        start: The first month, when the line dates it.
        end: The last month; `None` for `Present` or an undated role.
        current: Whether the role runs to the present.
        bullets: Its bullets, without their `- `.
    """

    title: str
    company: str
    start: Month | None
    end: Month | None
    current: bool
    bullets: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LayoutSchool:
    """One line of a resume's education.

    Attributes:
        degree: The degree, when the line names one.
        institution: Where it was earned.
        year: The year it was completed, when given.
    """

    degree: str | None
    institution: str
    year: int | None


@dataclass(slots=True)
class LayoutResume:
    """What a resume in this layout says, part by part.

    Attributes:
        name: The person's name.
        headline: The job the contact line names.
        city: Where they live.
        emails: Their email addresses.
        phones: Their phone numbers.
        links: Their links.
        summary: The summary's lines, joined by spaces.
        roles: The roles, in the resume's order.
        schools: The education lines.
        skills: The skills.
        certifications: The certifications.
    """

    name: str | None = None
    headline: str | None = None
    city: str | None = None
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    summary: str = ""
    roles: list[LayoutRole] = field(default_factory=list)
    schools: list[LayoutSchool] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    certifications: list[str] = field(default_factory=list)


def month_label(month: Month) -> str:
    """Return a month as a resume writes it, such as `Mar 2021`."""
    year, number = month
    return f"{MONTH_NAMES[number - 1]} {year}"


def months_before(month: Month, count: int) -> Month:
    """Return the month `count` months before `month` (after it, for a negative count)."""
    year, number = month
    index = year * MONTHS_A_YEAR + (number - 1) - count
    return index // MONTHS_A_YEAR, index % MONTHS_A_YEAR + 1


def role_line(title: str, company: str, start: Month, end: Month | None) -> str:
    """Return a role's line; `end` is `None` for a role that runs to the present."""
    finish = PRESENT if end is None else month_label(end)
    return f"{title} at {company}, {month_label(start)}{DATE_SEPARATOR}{finish}"


def education_line(degree: str, institution: str, year: int | None) -> str:
    """Return an education line, such as `B.Tech in Computer Science, Seabright College, 2015`."""
    parts = [degree, institution] + ([str(year)] if year is not None else [])
    return SKILL_SEPARATOR.join(parts)


def contact_line(*parts: str | None) -> str:
    """Return the contact line: the given parts joined, the missing ones left out."""
    return CONTACT_SEPARATOR.join(part for part in parts if part)


def parse_month(label: str) -> Month | None:
    """Return the month a label such as `Mar 2021` names, or `None` if it names none."""
    match = MONTH_LABEL.match(label.strip())
    if match is None:
        return None
    names = [name.casefold() for name in MONTH_NAMES]
    month = match["month"].casefold()
    if month not in names:
        return None
    return int(match["year"]), names.index(month) + 1


def read_resume(text: str) -> LayoutResume:
    """Read a resume written in this layout back into its parts.

    Lines it cannot place are left out; a resume in another layout gives mostly empty parts.

    Args:
        text: The resume's text.

    Returns:
        Its parts.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0] == SYNTHETIC_MARKER:
        lines = lines[1:]
    resume = LayoutResume()
    heading = 0
    while heading < len(lines) and lines[heading] not in SECTIONS:
        heading += 1
    _read_header(resume, lines[:heading])
    section: str | None = None
    for line in lines[heading:]:
        if line in SECTIONS:
            section = line
            continue
        _read_line(resume, section, line)
    _place_headline(resume)
    return resume


def _read_header(resume: LayoutResume, lines: list[str]) -> None:
    """Read the name and the contact line."""
    if not lines:
        return
    resume.name = lines[0]
    others: list[str] = []
    for line in lines[1:]:
        for part in (piece.strip() for piece in re.split(r"\s+[|\u00b7]\s+", line)):
            if EMAIL.match(part):
                resume.emails.append(part)
            elif PHONE.match(part):
                resume.phones.append(part)
            elif LINK.match(part):
                resume.links.append(part)
            elif part:
                others.append(part)
    # Without a city the contact line has the headline alone; a long headline gives way to it.
    if len(others) >= 2:  # noqa: PLR2004 - headline and city
        resume.headline, resume.city = others[0], others[1]
    elif others:
        resume.headline = others[0]


def _read_line(resume: LayoutResume, section: str | None, line: str) -> None:
    """Read one line of a section."""
    if section == SUMMARY:
        resume.summary = f"{resume.summary} {line}".strip()
    elif section == EXPERIENCE:
        _read_experience(resume, line)
    elif section == EDUCATION:
        resume.schools.append(_school(line))
    elif section == SKILLS and not resume.skills:
        resume.skills = [skill.strip() for skill in line.split(",") if skill.strip()]
    elif section == CERTIFICATIONS:
        resume.certifications.append(line)


def _read_experience(resume: LayoutResume, line: str) -> None:
    """Read a role's line, or a bullet of the role before it."""
    if line.startswith(BULLET.strip()) and resume.roles:
        last = resume.roles[-1]
        bullet = line.removeprefix(BULLET.strip()).strip()
        resume.roles[-1] = LayoutRole(
            last.title, last.company, last.start, last.end, last.current, (*last.bullets, bullet)
        )
        return
    match = ROLE_LINE.match(line)
    if match is None:
        return
    title, company = match["title"].strip(), match["company"].strip()
    period = PERIOD.match(match["period"].strip())
    if period is None:
        # An undated role, such as one giving only how long it lasted.
        resume.roles.append(LayoutRole(title, company, None, None, current=False))
        return
    current = period["end"].casefold() == PRESENT.casefold()
    end = None if current else parse_month(period["end"])
    resume.roles.append(LayoutRole(title, company, parse_month(period["start"]), end, current))


def _school(line: str) -> LayoutSchool:
    """Read an education line: degree, institution and year, the year optional."""
    parts = [part.strip() for part in line.split(",") if part.strip()]
    year = int(parts.pop()) if len(parts) > 1 and YEAR.match(parts[-1]) else None
    if len(parts) == 1:
        return LayoutSchool(degree=None, institution=parts[0], year=year)
    return LayoutSchool(degree=parts[0], institution=", ".join(parts[1:]), year=year)


def _place_headline(resume: LayoutResume) -> None:
    """Tell the headline from the city when the contact line has only one of them.

    The summary's first sentence starts with the headline, so a part that it does not start with
    is the city.
    """
    if resume.city is None and resume.headline and not resume.summary.startswith(resume.headline):
        resume.headline, resume.city = None, resume.headline


# How the screening prompt lists a rubric, one criterion a line:
# `c1. Backend (weight 20, must-have): Evidence of Backend in recent work.`
MUST_HAVE: Final = "must-have"
CRITERION_LINE: Final = re.compile(
    r"^(?P<id>c[1-8])\. (?P<name>.+?) \(weight (?P<weight>\d{1,3})(?P<must>, must-have)?\): "
    r"(?P<description>.+)$"
)


@dataclass(frozen=True, slots=True)
class LayoutCriterion:
    """One criterion of a rubric as the screening prompt lists it.

    Attributes:
        id: Its id, `c1` to `c8`.
        name: Its name.
        weight: Its weight.
        must_have: Whether it is a must-have.
        description: What counts as evidence of it.
    """

    id: str
    name: str
    weight: int
    must_have: bool
    description: str


def criterion_line(criterion: LayoutCriterion) -> str:
    """Return a criterion's line; whitespace inside its name and description becomes one space."""
    name = " ".join(criterion.name.split())
    description = " ".join(criterion.description.split())
    weight = f"weight {criterion.weight}" + (f", {MUST_HAVE}" if criterion.must_have else "")
    return f"{criterion.id}. {name} ({weight}): {description}"


def read_criteria(text: str) -> list[LayoutCriterion]:
    """Read the criteria lines of a text back, in order; other lines are left out."""
    criteria: list[LayoutCriterion] = []
    for line in text.splitlines():
        match = CRITERION_LINE.match(line.strip())
        if match is None:
            continue
        criteria.append(
            LayoutCriterion(
                id=match["id"],
                name=match["name"],
                weight=int(match["weight"]),
                must_have=match["must"] is not None,
                description=match["description"],
            )
        )
    return criteria
