"""Offers through the API: drafting with a letter, the steps to an answer, and one live offer.

Job A is open, Arjun hires for it, and its band runs over three grades of the ladder. Meera is
HR, the only role that sees offers; Kabir, the admin, and Arjun get 403. The frozen clock reads
10:00 in Kolkata on Monday 26 October 2026.
"""

import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import psycopg
import pytest

from testkit.databases import Database, fetch_all
from testkit.recruiting import (
    RECRUITING,
    add_application,
    add_candidate,
    add_requisition,
    if_match,
    offer_body,
    offer_step,
)
from testkit.rls import sessions_on
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.core.security import Principal
from verve.modules.events.models import DomainEvent
from verve.modules.identity.schemas import Persona
from verve.modules.notifications.messages import external_emails_for, messages_for

type SignIn = Callable[[Persona], dict[str, str]]

PROBLEM: Final = "urn:verve:problem:"
EVERY_FIELD: Final = (
    "Dear {{candidate_name}} ({{candidate_first_name}}),\n\n"
    "We offer you the {{employment_type}} role of {{job_title}} in {{department}}, "
    "{{location}}, at grade {{grade}}, from {{start_date}}, for {{annual_ctc}} a year. "
    "You report to {{manager_name}}. Answer by {{offer_expires_on}}.\n\n{{company_name}}"
)


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


@pytest.fixture
def ladder(company: Database) -> list[str]:
    return [
        code
        for (code,) in fetch_all(company.owner_url, "SELECT code FROM app.grades ORDER BY rank")
    ]


@pytest.fixture
def job_a(company: Database, people: dict[Persona, Principal], ladder: list[str]) -> uuid.UUID:
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        job = add_requisition(
            conn,
            hiring_manager_id=employee(people[Persona.ARJUN]),
            created_by=people[Persona.MEERA].user_id,
            title="Senior probe engineer",
        )
        conn.execute(
            "UPDATE app.requisitions SET grade_from = %s, grade_to = %s WHERE id = %s",
            (ladder[2], ladder[4], job),
        )
    return job


@pytest.fixture
def template(company: Database) -> str:
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        row = conn.execute(
            "INSERT INTO app.offer_templates (name, body_md, active, created_at, updated_at, "
            "version) VALUES ('Every field', %s, true, now(), now(), 1) RETURNING id",
            (EVERY_FIELD,),
        ).fetchone()
    assert row is not None
    return str(row[0])


def at_offer(
    company: Database, job: uuid.UUID, first_name: str = "Ada", last_name: str = "Offer"
) -> str:
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        candidate = add_candidate(conn, "Probe", f"{last_name}{uuid.uuid4().hex[:6]}")
        conn.execute(
            "UPDATE app.candidates SET first_name = %s, last_name = %s WHERE id = %s",
            (first_name, last_name, candidate),
        )
        return str(add_application(conn, requisition_id=job, candidate_id=candidate, stage="offer"))


async def draft(
    api: httpx.AsyncClient, headers: dict[str, str], application: str, template: str, **terms: Any
) -> httpx.Response:
    return await api.post(
        f"{RECRUITING}/offers", json=offer_body(application, template, **terms), headers=headers
    )


async def test_hr_drafts_an_offer_on_the_requisitions_terms_with_its_letter(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    template: str,
    ladder: list[str],
) -> None:
    application = at_offer(company, job_a)

    response = await draft(api, as_(Persona.MEERA), application, template)

    assert response.status_code == 201, response.text
    offer = response.json()
    assert response.headers["ETag"] == '"1"'
    assert (offer["status"], offer["title"], offer["grade"], offer["employment_type"]) == (
        "draft",
        "Senior probe engineer",
        ladder[2],
        "full_time",
    )
    assert (offer["manager"]["name"], offer["annual_ctc"], offer["currency"]) == (
        "Arjun Mehta",
        "1850000.00",
        "INR",
    )
    assert offer["candidate_name"] == "Ada Offer"
    assert offer["letter_md"].startswith("Dear Ada Offer (Ada),")
    assert "the full\\-time role of Senior probe engineer" in offer["letter_md"]
    assert "from 15 January 2027, for ₹18,50,000 a year" in offer["letter_md"]
    assert "You report to Arjun Mehta\\. Answer by 30 November 2026\\." not in offer["letter_md"]
    assert "You report to Arjun Mehta. Answer by 30 November 2026." in offer["letter_md"]
    assert offer["letter_md"].endswith("Azulejo Labs")
    audit = fetch_all(
        company.owner_url,
        "SELECT action, after FROM audit.audit_log WHERE entity_id = %s",
        (offer["id"],),
    )
    assert [action for action, _ in audit] == ["offer.created"]
    assert "annual_ctc" not in audit[0][1]


async def test_every_value_in_a_letter_is_escaped_and_unknown_fields_are_refused(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job_a: uuid.UUID, template: str
) -> None:
    application = at_offer(company, job_a, "[x](javascript:alert(1))", "<b>Bold</b>")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        row = conn.execute(
            "INSERT INTO app.offer_templates (name, body_md, active, created_at, updated_at, "
            "version) VALUES ('Unknown field', 'Dear {{candidate_name}}, {{salary}}.', true, "
            "now(), now(), 1) RETURNING id"
        ).fetchone()
    assert row is not None

    escaped = await draft(api, as_(Persona.MEERA), application, template)
    unknown = await draft(api, as_(Persona.MEERA), at_offer(company, job_a), str(row[0]))

    assert escaped.status_code == 201, escaped.text
    assert escaped.json()["letter_md"].startswith(
        "Dear \\[x\\]\\(javascript\\:alert\\(1\\)\\) \\<b\\>Bold\\</b\\> "
        "(\\[x\\]\\(javascript\\:alert\\(1\\)\\)),"
    )
    assert (unknown.status_code, unknown.json()["type"]) == (
        422,
        f"{PROBLEM}offer-template-invalid",
    )
    assert "{{salary}}" in unknown.json()["detail"]


@pytest.mark.parametrize(
    ("terms", "status", "problem"),
    [
        ({"grade": "Z9"}, 422, "unknown-grade"),
        ({"start_date": "2026-10-25"}, 422, "validation-failed"),
        ({"expires_on": "2027-02-01"}, 422, "validation-failed"),
        ({"expires_on": "2026-10-25"}, 422, "validation-failed"),
    ],
)
async def test_an_offers_terms_are_checked(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    template: str,
    terms: dict[str, str],
    status: int,
    problem: str,
) -> None:
    response = await draft(api, as_(Persona.MEERA), at_offer(company, job_a), template, **terms)

    assert (response.status_code, response.json()["type"]) == (status, f"{PROBLEM}{problem}")


async def test_the_grade_stays_inside_the_band(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    template: str,
    ladder: list[str],
) -> None:
    application = at_offer(company, job_a)

    below = await draft(api, as_(Persona.MEERA), application, template, grade=ladder[1])
    top = await draft(api, as_(Persona.MEERA), application, template, grade=ladder[4])

    assert (below.status_code, below.json()["type"]) == (422, f"{PROBLEM}grade-band-invalid")
    assert (top.status_code, top.json()["grade"]) == (201, ladder[4])


async def test_offers_are_made_at_offer_one_live_at_a_time_and_by_hr(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job_a: uuid.UUID, template: str
) -> None:
    application = at_offer(company, job_a)
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        early = add_application(
            conn,
            requisition_id=job_a,
            candidate_id=add_candidate(conn, "Early", "Applicant"),
            stage="interview",
        )

    first = await draft(api, as_(Persona.MEERA), application, template)
    second = await draft(api, as_(Persona.MEERA), application, template)
    too_early = await draft(api, as_(Persona.MEERA), str(early), template)
    by_admin = await draft(api, as_(Persona.KABIR), application, template)
    by_manager = await api.get(f"{RECRUITING}/offers", headers=as_(Persona.ARJUN))
    declined = await offer_step(
        api,
        as_(Persona.MEERA),
        (await offer_step(api, as_(Persona.MEERA), first.json(), "send")).json(),
        "decline",
        {"reason": "compensation", "note": "Another offer pays more."},
    )
    next_one = await draft(api, as_(Persona.MEERA), application, template)

    assert first.status_code == 201, first.text
    assert (second.status_code, second.json()["type"]) == (409, f"{PROBLEM}offer-exists")
    assert (too_early.status_code, too_early.json()["type"]) == (
        409,
        f"{PROBLEM}application-stage",
    )
    assert (by_admin.status_code, by_manager.status_code) == (403, 403)
    assert declined.status_code == 200, declined.text
    assert (declined.json()["decline_reason"], declined.json()["decline_note"]) == (
        "compensation",
        "Another offer pays more.",
    )
    assert next_one.status_code == 201, next_one.text
    ((after,),) = fetch_all(
        company.owner_url,
        "SELECT after FROM audit.audit_log WHERE entity_id = %s AND action = 'offer.declined'",
        (first.json()["id"],),
    )
    assert after == {"status": "declined", "reason": "compensation"}


async def test_a_draft_changes_until_it_is_sent_and_a_sent_letter_never_changes(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job_a: uuid.UUID, template: str
) -> None:
    offer = (await draft(api, as_(Persona.MEERA), at_offer(company, job_a), template)).json()

    raised = await api.patch(
        f"{RECRUITING}/offers/{offer['id']}",
        json={"annual_ctc": "1900000.00", "title": "Staff probe engineer"},
        headers=as_(Persona.MEERA) | if_match(1),
    )
    sent = await offer_step(api, as_(Persona.MEERA), raised.json(), "send")
    late = await api.patch(
        f"{RECRUITING}/offers/{offer['id']}",
        json={"annual_ctc": "2000000.00"},
        headers=as_(Persona.MEERA) | if_match(3),
    )
    sent_again = await offer_step(api, as_(Persona.MEERA), sent.json(), "send")

    assert raised.status_code == 200, raised.text
    assert "₹19,00,000" in raised.json()["letter_md"]
    assert "Staff probe engineer" in raised.json()["letter_md"]
    assert sent.status_code == 200, sent.text
    assert (sent.json()["status"], sent.json()["sent_by"]["name"]) == ("sent", "Meera Iyer")
    assert (late.status_code, late.json()["type"]) == (409, f"{PROBLEM}offer-state")
    assert (sent_again.status_code, sent_again.json()["type"]) == (409, f"{PROBLEM}offer-state")
    with (
        psycopg.connect(libpq_url(company.owner_url)) as conn,
        pytest.raises(psycopg.Error) as caught,
    ):
        conn.execute("UPDATE app.offers SET letter_md = 'Changed.' WHERE id = %s", (offer["id"],))
    assert caught.value.sqlstate == "VR001"
    ((updated,),) = fetch_all(
        company.owner_url,
        "SELECT after FROM audit.audit_log WHERE entity_id = %s AND action = 'offer.updated'",
        (offer["id"],),
    )
    assert updated == {"title": "Staff probe engineer", "pay_changed": True}


async def test_an_accepted_offer_is_withdrawn_until_the_hire_and_keeps_its_answer(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job_a: uuid.UUID, template: str
) -> None:
    application = at_offer(company, job_a)
    offer = (await draft(api, as_(Persona.MEERA), application, template)).json()
    sent = await offer_step(api, as_(Persona.MEERA), offer, "send")
    accepted = await offer_step(api, as_(Persona.MEERA), sent.json(), "accept")
    declined_late = await offer_step(
        api, as_(Persona.MEERA), accepted.json(), "decline", {"reason": "personal"}
    )

    withdrawn = await offer_step(
        api, as_(Persona.MEERA), accepted.json(), "withdraw", {"reason": "The role was cut."}
    )

    assert accepted.status_code == 200, accepted.text
    assert (declined_late.status_code, declined_late.json()["type"]) == (
        409,
        f"{PROBLEM}offer-state",
    )
    assert withdrawn.status_code == 200, withdrawn.text
    found = withdrawn.json()
    assert (found["status"], found["withdraw_reason"]) == ("withdrawn", "The role was cut.")
    assert found["decided_at"] == accepted.json()["decided_at"]
    assert found["decided_by"]["name"] == "Meera Iyer"


async def test_offer_events_tell_the_hiring_manager_and_send_the_letter(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    template: str,
    people: dict[Persona, Principal],
) -> None:
    offer = (await draft(api, as_(Persona.MEERA), at_offer(company, job_a), template)).json()
    sent = await offer_step(api, as_(Persona.MEERA), offer, "send")
    await offer_step(api, as_(Persona.MEERA), sent.json(), "accept")

    async def read(topic: str) -> tuple[list[Any], list[Any]]:
        ((event_id,),) = fetch_all(
            company.owner_url,
            "SELECT id FROM app.domain_events WHERE topic = %s AND aggregate_id = %s",
            (topic, offer["id"]),
        )
        async with (
            sessions_on(company.app_url) as sessions,
            transaction(sessions, system_context("test")) as session,
        ):
            event = await session.get(DomainEvent, event_id)
            assert event is not None
            return list(await messages_for(session, event)), list(
                await external_emails_for(session, event)
            )

    sent_messages, (letter,) = await read("offer.sent")
    decided_messages, no_email = await read("offer.decided")

    assert [(m.recipient.email, m.title) for m in sent_messages] == [
        ("arjun.mehta@example.com", "The offer to Ada Offer for Senior probe engineer was sent")
    ]
    assert "₹" not in sent_messages[0].body
    assert letter.subject == "Your offer from Azulejo Labs"
    assert letter.body.startswith(sent.json()["letter_md"])
    hr = {
        email
        for (email,) in fetch_all(
            company.owner_url,
            "SELECT email::text FROM app.users WHERE role = 'hr' AND is_active "
            "AND employee_id <> %s",
            (people[Persona.MEERA].employee_id,),
        )
    }
    assert {m.recipient.email for m in decided_messages} == {"arjun.mehta@example.com"} | hr
    assert {m.title for m in decided_messages} == {
        "Ada Offer accepted the offer for Senior probe engineer"
    }
    assert no_email == []


async def test_hr_lists_the_templates_and_the_offers(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job_a: uuid.UUID, template: str
) -> None:
    application = at_offer(company, job_a)
    offer = (await draft(api, as_(Persona.MEERA), application, template)).json()

    templates = await api.get(f"{RECRUITING}/offer-templates", headers=as_(Persona.MEERA))
    listed = await api.get(
        f"{RECRUITING}/offers", params={"application_id": application}, headers=as_(Persona.MEERA)
    )
    sent_only = await api.get(
        f"{RECRUITING}/offers", params={"status": "sent"}, headers=as_(Persona.MEERA)
    )
    read = await api.get(f"{RECRUITING}/offers/{offer['id']}", headers=as_(Persona.MEERA))

    assert template in [item["id"] for item in templates.json()]
    assert [item["id"] for item in listed.json()["items"]] == [offer["id"]]
    assert offer["id"] not in [item["id"] for item in sent_only.json()["items"]]
    assert (read.status_code, read.headers["ETag"]) == (200, '"1"')


async def test_offer_requests_that_name_nothing_real_are_refused(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job_a: uuid.UUID, template: str
) -> None:
    nobody = "01900000-0000-7000-8000-000000000009"
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        row = conn.execute(
            "INSERT INTO app.offer_templates (name, employment_type, body_md, active, "
            "created_at, updated_at, version) VALUES ('Internship letter', 'intern', "
            "'Dear {{candidate_name}}.', true, now(), now(), 1) RETURNING id"
        ).fetchone()
    assert row is not None

    missing_offer = await api.get(f"{RECRUITING}/offers/{nobody}", headers=as_(Persona.MEERA))
    missing_application = await draft(api, as_(Persona.MEERA), nobody, template)
    wrong_template = await draft(api, as_(Persona.MEERA), at_offer(company, job_a), str(row[0]))

    assert missing_offer.status_code == 404
    assert (
        missing_application.status_code,
        missing_application.json()["errors"][0]["pointer"],
    ) == (
        422,
        "/body/application_id",
    )
    assert (wrong_template.status_code, wrong_template.json()["detail"]) == (
        422,
        "The template is for intern offers.",
    )


async def test_an_expired_draft_is_not_sent(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job_a: uuid.UUID, template: str
) -> None:
    offer = (await draft(api, as_(Persona.MEERA), at_offer(company, job_a), template)).json()
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute(
            "UPDATE app.offers SET expires_on = '2026-10-20' WHERE id = %s", (offer["id"],)
        )

    # A raw update leaves the version as it was.
    sent = await offer_step(api, as_(Persona.MEERA), offer, "send")

    assert (sent.status_code, sent.json()["type"]) == (409, f"{PROBLEM}offer-state")
