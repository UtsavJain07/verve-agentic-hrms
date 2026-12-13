"""Offer letters: every merge field filled, every value escaped, unknown fields refused."""

from datetime import date
from decimal import Decimal

import pytest

from verve.modules.org.models import EmploymentType
from verve.modules.recruiting.errors import OfferTemplateInvalid
from verve.modules.recruiting.letters import (
    PLACEHOLDERS,
    LetterFields,
    escape_markdown,
    long_date,
    render_letter,
    rupees,
    unknown_placeholders,
)


def fields(**changes: object) -> LetterFields:
    values: dict[str, object] = {
        "candidate_first_name": "Ada",
        "candidate_last_name": "Probe",
        "job_title": "Senior Backend Engineer",
        "department": "Engineering",
        "location": "Bengaluru office, Bengaluru",
        "employment_type": EmploymentType.FULL_TIME,
        "grade": "L4",
        "start_date": date(2027, 1, 15),
        "annual_ctc": Decimal("1850000.00"),
        "manager_name": "Arjun Mehta",
        "offer_expires_on": date(2026, 11, 30),
        "company_name": "Azulejo Labs",
    }
    return LetterFields(**(values | changes))  # type: ignore[arg-type]


def test_every_field_renders() -> None:
    template = " | ".join(f"{{{{{name}}}}}" for name in PLACEHOLDERS)

    letter = render_letter(template, fields())

    assert letter == (
        "Ada Probe | Ada | Senior Backend Engineer | Engineering | Bengaluru office, Bengaluru | "
        "full\\-time | L4 | 15 January 2027 | ₹18,50,000 | Arjun Mehta | 30 November 2026 | "
        "Azulejo Labs"
    )


def test_spaces_inside_the_braces_are_allowed() -> None:
    assert render_letter("Role: {{ job_title }}.", fields()) == "Role: Senior Backend Engineer."


def test_a_name_that_looks_like_a_link_or_html_reads_as_text() -> None:
    link = render_letter(
        "{{candidate_first_name}}", fields(candidate_first_name="[x](javascript:alert(1))")
    )
    html = render_letter("{{candidate_first_name}}", fields(candidate_first_name="<b>bold</b>"))

    assert link == "\\[x\\]\\(javascript\\:alert\\(1\\)\\)"
    assert html == "\\<b\\>bold\\</b\\>"


def test_a_newline_in_a_value_becomes_a_space() -> None:
    assert escape_markdown("Ada\nProbe\r\n# Heading") == "Ada Probe \\# Heading"


def test_a_value_is_never_read_as_a_field() -> None:
    letter = render_letter(
        "{{candidate_first_name}}", fields(candidate_first_name="{{company_name}}")
    )

    assert letter == "\\{\\{company\\_name\\}\\}"


def test_an_unknown_field_is_refused_by_name() -> None:
    with pytest.raises(OfferTemplateInvalid) as refused:
        render_letter("Dear {{candidate_name}}, your {{salary}} and {{bonus}}.", fields())

    assert (refused.value.status, refused.value.slug) == (422, "offer-template-invalid")
    assert "{{bonus}}, {{salary}}" in refused.value.detail
    assert unknown_placeholders("{{salary}} {{ salary }} {{job_title}}") == ["salary"]


def test_nobody_named_as_manager_reads_as_to_be_confirmed() -> None:
    assert render_letter("{{manager_name}}", fields(manager_name=None)) == (
        "a manager to be confirmed"
    )


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        ("1850000", "₹18,50,000"),
        ("100000", "₹1,00,000"),
        ("1000", "₹1,000"),
        ("999", "₹999"),
        ("12345678", "₹1,23,45,678"),
        ("1850000.50", "₹18,50,000.50"),
        ("1850000.00", "₹18,50,000"),
    ],
)
def test_amounts_use_indian_grouping(amount: str, text: str) -> None:
    assert rupees(Decimal(amount)) == text


def test_an_amount_is_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        rupees(Decimal(0))


def test_dates_read_as_a_letter_writes_them() -> None:
    assert long_date(date(2027, 1, 5)) == "5 January 2027"
    assert long_date(date(2026, 12, 31)) == "31 December 2026"
