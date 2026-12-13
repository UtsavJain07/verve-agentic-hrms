"""Offer letters: a Markdown template with merge fields, filled with an offer's terms.

A template writes a merge field as `{{name}}` (spaces inside the braces are allowed). Every value
put into the letter is Markdown-escaped, so a name such as `[x](javascript:alert(1))` or `<b>`
reads as the text it is and never as a link or markup; newlines in a value become spaces. A
template that names a field the letter cannot fill is refused (422 `offer-template-invalid`).
The web app renders the stored letter without raw HTML, and the candidate's email carries it as
it is stored.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from verve.modules.org.models import EmploymentType
from verve.modules.recruiting.errors import OfferTemplateInvalid

PLACEHOLDERS: Final = (
    "candidate_name",
    "candidate_first_name",
    "job_title",
    "department",
    "location",
    "employment_type",
    "grade",
    "start_date",
    "annual_ctc",
    "manager_name",
    "offer_expires_on",
    "company_name",
)
FIELD: Final = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
# The ASCII characters Markdown gives a meaning to, inline or at the start of a line.
MARKDOWN_SPECIALS: Final = frozenset("\\`*_{}[]()<>#+-.!|~:&=")
NEWLINES: Final = re.compile(r"\r\n|\r|\n")
MONTHS: Final = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
EMPLOYMENT_WORDS: Final = {
    EmploymentType.FULL_TIME: "full-time",
    EmploymentType.PART_TIME: "part-time",
    EmploymentType.CONTRACT: "contract",
    EmploymentType.INTERN: "internship",
}
NO_MANAGER: Final = "a manager to be confirmed"
RUPEE: Final = "\u20b9"
PAISE: Final = Decimal("0.01")
LAST_GROUP: Final = 3
GROUP: Final = 2


@dataclass(frozen=True, slots=True)
class LetterFields:
    """The values an offer letter's merge fields take.

    Attributes:
        candidate_first_name: The candidate's first name.
        candidate_last_name: The candidate's last name.
        job_title: The job title offered.
        department: The department's name.
        location: The office, as its name and city.
        employment_type: Full time, part time, contract or intern.
        grade: The grade offered.
        start_date: The first working day.
        annual_ctc: The annual cost to company, in rupees.
        manager_name: The manager's name; `None` when nobody is named yet.
        offer_expires_on: The last day to accept.
        company_name: The company's name.
    """

    candidate_first_name: str
    candidate_last_name: str
    job_title: str
    department: str
    location: str
    employment_type: EmploymentType
    grade: str
    start_date: date
    annual_ctc: Decimal
    manager_name: str | None
    offer_expires_on: date
    company_name: str


def render_letter(template_md: str, fields: LetterFields) -> str:
    """Return the letter: the template with every merge field filled and escaped.

    Values are substituted in one pass, so text inside a value is never read as a field.

    Args:
        template_md: The template's Markdown.
        fields: The values.

    Returns:
        The letter's Markdown.

    Raises:
        OfferTemplateInvalid: If the template names a field the letter cannot fill.
    """
    unknown = unknown_placeholders(template_md)
    if unknown:
        named = ", ".join(f"{{{{{name}}}}}" for name in unknown)
        known = ", ".join(f"{{{{{name}}}}}" for name in PLACEHOLDERS)
        raise OfferTemplateInvalid.for_field(
            "/body/template_id",
            f"The template uses fields the letter cannot fill: {named}. Known fields: {known}.",
        )
    values = _values(fields)
    return FIELD.sub(lambda match: escape_markdown(values[match.group(1)]), template_md)


def unknown_placeholders(template_md: str) -> list[str]:
    """Return the merge fields a template names that the letter cannot fill, sorted."""
    return sorted({name for name in FIELD.findall(template_md) if name not in PLACEHOLDERS})


def escape_markdown(value: str) -> str:
    """Return `value` as Markdown that reads as the plain text it is.

    Newlines become spaces, so a value never starts a block, and every character Markdown gives
    a meaning to gets a backslash.
    """
    flat = NEWLINES.sub(" ", value)
    return "".join(f"\\{char}" if char in MARKDOWN_SPECIALS else char for char in flat)


def rupees(amount: Decimal) -> str:
    """Return an amount in rupees with Indian digit grouping, such as `₹18,50,000`.

    Paise are shown only when there are some: `₹18,50,000.50`.

    Raises:
        ValueError: If the amount is not positive.
    """
    if amount <= 0:
        raise ValueError("an offer's amount is positive")
    whole, _, paise = f"{amount.quantize(PAISE)}".partition(".")
    # The last three digits form one group; every two digits before them form another.
    head, groups = whole[:-LAST_GROUP], [whole[-LAST_GROUP:]]
    while head:
        groups.insert(0, head[-GROUP:])
        head = head[:-GROUP]
    grouped = ",".join(groups)
    return f"{RUPEE}{grouped}" if paise == "00" else f"{RUPEE}{grouped}.{paise}"


def long_date(day: date) -> str:
    """Return a date as a letter writes it, such as `15 January 2027`."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def _values(fields: LetterFields) -> dict[str, str]:
    return {
        "candidate_name": f"{fields.candidate_first_name} {fields.candidate_last_name}",
        "candidate_first_name": fields.candidate_first_name,
        "job_title": fields.job_title,
        "department": fields.department,
        "location": fields.location,
        "employment_type": EMPLOYMENT_WORDS[fields.employment_type],
        "grade": fields.grade,
        "start_date": long_date(fields.start_date),
        "annual_ctc": rupees(fields.annual_ctc),
        "manager_name": fields.manager_name or NO_MANAGER,
        "offer_expires_on": long_date(fields.offer_expires_on),
        "company_name": fields.company_name,
    }
