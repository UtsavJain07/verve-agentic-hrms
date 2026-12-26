"""Structured parsing: a strict profile without a total of years, which code works out instead.

The frozen clock reads October 2026, so a role "to present" ends in that month. Years are the
months the dated roles cover, overlaps and back-to-back roles merged, over 12, rounded half up
to one place.
"""

import datetime as dt
from decimal import Decimal
from typing import Any, Final

import pytest
from pydantic import ValidationError

from testkit.screening import EMAIL, FIRST_NAME, INSTITUTION, LAST_NAME, PHONE, RESUME, YEARS
from verve.ai.llm import Gateway
from verve.ai.llm.ledger import MemoryUsageSink
from verve.ai.llm.structured import strict_schema
from verve.ai.llm.types import BudgetClass, Purpose
from verve.ai.recruiting.parse import PARSE_PROMPT, PARSE_PROMPT_VERSION, parse_resume
from verve.ai.recruiting.profile import (
    NO_DATED_EXPERIENCE,
    ExperienceEntry,
    ResumeProfile,
    ResumeProfileDraft,
    compute_total_years,
)
from verve.core.config import RecordSource

TODAY: Final = dt.date(2026, 10, 26)


def role(start: str | None, end: str | None) -> ExperienceEntry:
    return ExperienceEntry(company="Cobaltwave Analytics", title="Engineer", start=start, end=end)


def test_the_parse_model_refuses_fields_it_does_not_know() -> None:
    with pytest.raises(ValidationError):
        ResumeProfileDraft.model_validate({"contact": {}, "total_years": 9.4})
    with pytest.raises(ValidationError):
        ResumeProfileDraft.model_validate({"contact": {"age": 30}})


def test_no_model_has_a_total_of_years() -> None:
    for model in (ResumeProfile, ResumeProfileDraft):
        assert "total_years" not in model.model_fields
        assert "total_years" not in str(model.model_json_schema())


def objects(node: Any) -> list[dict[str, Any]]:
    """Return every object schema in a JSON schema, nested ones and definitions included."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            found.append(node)
        for value in node.values():
            found.extend(objects(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(objects(value))
    return found


def test_the_schema_sent_to_the_model_allows_no_other_property() -> None:
    schema = strict_schema(ResumeProfileDraft)

    found = objects(schema)
    assert len(found) >= 4
    assert all(node["additionalProperties"] is False for node in found)
    assert "total_years" not in str(schema)


type Spans = list[tuple[str | None, str | None]]

# (roles as (start, end), the years, the roles skipped)
YEARS_TABLE: Final[dict[str, tuple[Spans, str, int]]] = {
    "one role": ([("2020-01", "2020-12")], "1.0", 0),
    "overlapping roles merge": ([("2020-01", "2020-12"), ("2020-07", "2021-06")], "1.5", 0),
    "back-to-back roles merge": ([("2019-01", "2019-12"), ("2020-01", "2020-06")], "1.5", 0),
    "a gap is not counted": ([("2019-01", "2019-06"), ("2020-01", "2020-06")], "1.0", 0),
    "present is the clock's month": ([("2026-01", "present")], "0.8", 0),
    "an end after today counts as today": ([("2026-01", "2027-05")], "0.8", 0),
    "an end before its start": ([("2020-01", "2020-12"), ("2021-06", "2021-01")], "1.0", 1),
    "a start after today": ([("2020-01", "2020-12"), ("2027-01", "present")], "1.0", 1),
    "a start before 1960": ([("2020-01", "2020-12"), ("1959-12", "1965-01")], "1.0", 1),
    "1960 itself counts": ([("1960-01", "1960-12")], "1.0", 0),
    "undated roles": (
        [("2020-01", "2020-12"), (None, "2021-01"), ("2021-01", None), (None, None)],
        "1.0",
        3,
    ),
    "a quarter year rounds half up": ([("2026-02", "2026-04")], "0.3", 0),
    "five months round down": ([("2025-10", "2026-02")], "0.4", 0),
}


@pytest.mark.parametrize("case", list(YEARS_TABLE))
def test_total_years_from_the_dated_roles(case: str) -> None:
    spans, years, skipped = YEARS_TABLE[case]

    result = compute_total_years([role(start, end) for start, end in spans], TODAY)

    assert (result.total, result.skipped, result.note) == (Decimal(years), skipped, None)


def test_no_dated_role_means_no_total_and_a_note() -> None:
    for roles in ([], [role(None, None)], [role("2027-01", "present")]):
        result = compute_total_years(roles, TODAY)

        assert (result.total, result.months, result.note) == (None, 0, NO_DATED_EXPERIENCE)


def test_months_count_both_ends() -> None:
    result = compute_total_years([role("2017-06", "2021-02"), role("2021-03", "present")], TODAY)

    assert (result.months, result.total) == (113, Decimal(YEARS))


async def test_the_fake_parses_the_sample_resume_with_contact_apart() -> None:
    gateway = Gateway.fake()

    outcome = await parse_resume(gateway, RESUME, today=TODAY, budget_class=BudgetClass.BACKGROUND)

    assert outcome.error_code is None
    assert outcome.contact is not None
    assert outcome.profile is not None
    assert outcome.contact.name == f"{FIRST_NAME} {LAST_NAME}"
    assert (outcome.contact.emails, outcome.contact.phones) == ([EMAIL], [PHONE])
    assert outcome.contact.city == "Pune"
    assert [(r.start, r.end) for r in outcome.profile.experience] == [
        ("2021-03", "present"),
        ("2017-06", "2021-02"),
    ]
    assert [school.institution for school in outcome.profile.education] == [INSTITUTION]
    assert "Python" in outcome.profile.skills
    assert outcome.years.total == Decimal(YEARS)
    # The profile holds nothing of the contact: no name, address or number.
    stored = outcome.profile.model_dump_json()
    for detail in (FIRST_NAME, LAST_NAME, EMAIL, PHONE):
        assert detail not in stored
    assert (outcome.call.prompt_id, outcome.call.prompt_version) == (
        PARSE_PROMPT,
        PARSE_PROMPT_VERSION,
    )
    assert outcome.call.source is RecordSource.FAKE


async def test_invalid_json_gets_one_repair_then_the_parse_fails() -> None:
    sink = MemoryUsageSink()
    gateway = Gateway.fake(
        scripts={Purpose.PARSE: ["not json at all", '{"contact": {}, "total_years": 9}']},
        sink=sink,
    )

    outcome = await parse_resume(gateway, RESUME, today=TODAY, budget_class=BudgetClass.BACKGROUND)

    assert (outcome.profile, outcome.contact) == (None, None)
    assert outcome.error_code == "StructuredOutputError"
    assert (outcome.years.total, outcome.years.note) == (None, NO_DATED_EXPERIENCE)
    assert [call.purpose for call in sink.calls] == [Purpose.PARSE, Purpose.PARSE]


async def test_a_repaired_answer_is_used() -> None:
    answer = (
        '{"contact": {"name": "Probe Person"}, "experience": [{"company": "Cobaltwave", '
        '"title": "Engineer", "start": "2024-11", "end": "present"}]}'
    )
    gateway = Gateway.fake(scripts={Purpose.PARSE: ["{", answer]})

    outcome = await parse_resume(gateway, RESUME, today=TODAY, budget_class=BudgetClass.BACKGROUND)

    assert outcome.error_code is None
    assert outcome.contact is not None
    assert outcome.contact.name == "Probe Person"
    assert outcome.years.total == Decimal("2.0")
