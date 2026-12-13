"""The careers form's checks: the summary of a job, the limits, the fields and the sandbox."""

import io
import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Final

import pytest
from fastapi import UploadFile
from hypothesis import given
from hypothesis import strategies as st

from testkit import SettingsMaker
from verve.core.config import Settings
from verve.core.context import Client
from verve.core.errors import ValidationFailed
from verve.core.ratelimit import Limit
from verve.modules.recruiting import careers
from verve.modules.recruiting.careers import (
    CareerApplication,
    SandboxEmail,
    is_reserved,
    summary_of,
)

JOB_ID: Final = uuid.UUID("01900000-0000-7000-8000-000000000001")
ELLIPSIS: Final = chr(0x2026)
CLIENT: Final = Client(ip="203.0.113.7", user_agent="tests", request_id="request-1")


def application(**fields: str | UploadFile | None) -> CareerApplication:
    """A complete application from the form, with some fields changed."""
    whole = CareerApplication(
        job_id=str(JOB_ID),
        first_name="Asha",
        last_name="Rao",
        email="Asha.Rao@Example.com",
        location="",
        cover_note="",
        consent="true",
        website="",
        resume=UploadFile(io.BytesIO(b"%PDF-1.7"), filename="resume.pdf"),
    )
    return replace(whole, **fields)  # type: ignore[arg-type]


def problems(exc: ValidationFailed) -> dict[str, str]:
    return {error.pointer: error.detail for error in exc.errors}


@pytest.fixture
def sandboxed(make_settings: SettingsMaker) -> Settings:
    return make_settings(careers_sandbox=True)


@pytest.mark.parametrize(
    ("description", "summary"),
    [
        ("We build payroll software.\n\nMore below.", "We build payroll software."),
        ("## About the role\n\nShip **real** features.", "Ship real features."),
        ("# Heading\nRight below it.\n\nNext.", "Right below it."),
        ("Read [our story](https://example.com/story) first.", "Read our story first."),
        ("Use `SQL` and <b>Python</b> ~~daily~~.", "Use SQL and Python daily."),
        ("Keep snake_case names, but drop _marks_.", "Keep snake_case names, but drop marks."),
        ("- First point\n- Second point", "First point Second point"),
        ("> A quote\n> over two lines", "A quote over two lines"),
        ("   \n\n  ", ""),
    ],
    ids=[
        "first-paragraph",
        "heading-skipped",
        "heading-line-skipped",
        "link-text",
        "code-and-html",
        "underscores",
        "list",
        "quote",
        "nothing",
    ],
)
def test_summary_of(description: str, summary: str) -> None:
    assert summary_of(description) == summary


def test_a_long_summary_is_cut_at_a_word() -> None:
    summary = summary_of("word " * 80)

    assert len(summary) <= 200
    assert summary.endswith(f"word{ELLIPSIS}")


@given(st.text(max_size=600))
def test_a_summary_is_short_plain_and_on_one_line(description: str) -> None:
    summary = summary_of(description)

    assert len(summary) <= 200
    assert "\n" not in summary
    assert summary == summary.strip()


@pytest.mark.parametrize(
    "email",
    [
        "asha@example.com",
        "asha@EXAMPLE.ORG",
        "asha@mail.example.net",
        "asha@company.example",
        "asha@qa.test",
    ],
)
def test_reserved_example_addresses(email: str) -> None:
    assert is_reserved(email)


@pytest.mark.parametrize(
    "email",
    ["asha@mail.invalid", "asha@notexample.com", "asha@example.com.attacker.io", "asha@test"],
)
def test_other_addresses_reach_real_people(email: str) -> None:
    assert not is_reserved(email)


def test_each_application_counts_against_the_ip_the_form_and_the_address() -> None:
    limits = careers._limits(CLIENT, application(job_id=f" {JOB_ID} ".upper()))

    assert limits == [
        Limit("careers:ip", "203.0.113.7", 10, timedelta(minutes=10)),
        Limit("careers:form", str(JOB_ID), 30, timedelta(minutes=10)),
        Limit("careers:email", "asha.rao@example.com", 3, timedelta(days=1)),
    ]


def test_an_empty_field_has_no_limit_of_its_own() -> None:
    limits = careers._limits(Client(None, None, None), application(job_id=" ", email=""))

    assert limits == [Limit("careers:ip", "unknown", 10, timedelta(minutes=10))]


def test_a_complete_application_passes(sandboxed: Settings) -> None:
    checked = careers._checked(
        application(location="  Pune ", cover_note="  Hello there.  "), sandboxed
    )

    assert checked.job_id == JOB_ID
    assert checked.candidate.email == "asha.rao@example.com"
    assert checked.candidate.location == "Pune"
    assert checked.cover_note == "Hello there."


def test_blank_optional_fields_are_left_out(sandboxed: Settings) -> None:
    checked = careers._checked(application(location="  ", cover_note=" \n "), sandboxed)

    assert checked.candidate.location is None
    assert checked.cover_note is None


def test_every_field_at_fault_is_named_at_once(sandboxed: Settings) -> None:
    sent = application(
        job_id="job-7",
        first_name=" ",
        last_name="x" * 101,
        email="not an address",
        location="y" * 81,
        cover_note="z" * 2001,
        consent="no",
        resume=None,
    )

    with pytest.raises(ValidationFailed) as raised:
        careers._checked(sent, sandboxed)

    assert type(raised.value) is ValidationFailed
    assert list(problems(raised.value)) == [
        "/body/job_id",
        "/body/first_name",
        "/body/last_name",
        "/body/email",
        "/body/location",
        "/body/cover_note",
        "/body/consent",
        "/body/resume",
    ]


@pytest.mark.parametrize("consent", ["true", "True", "on", "1", "yes"])
def test_consent_is_given_as_a_form_sends_it(sandboxed: Settings, consent: str) -> None:
    assert careers._checked(application(consent=consent), sandboxed).job_id == JOB_ID


@pytest.mark.parametrize("consent", ["", "false", "off", "maybe"])
def test_consent_is_required(sandboxed: Settings, consent: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        careers._checked(application(consent=consent), sandboxed)

    assert problems(raised.value) == {
        "/body/consent": "Agree that your application is kept and read."
    }


def test_the_sandbox_refuses_a_real_address(sandboxed: Settings) -> None:
    with pytest.raises(SandboxEmail) as raised:
        careers._checked(application(email="asha.rao@mail.invalid"), sandboxed)

    assert list(problems(raised.value)) == ["/body/email"]


def test_without_the_sandbox_any_address_is_taken(make_settings: SettingsMaker) -> None:
    settings = make_settings(careers_sandbox=False)

    checked = careers._checked(application(email="asha.rao@mail.invalid"), settings)

    assert checked.candidate.email == "asha.rao@mail.invalid"
