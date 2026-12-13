"""The hire through the API: its preview, and what one hire creates.

The seeded company holds one accepted offer awaiting its hire; each test hires from a fresh copy.
"""

import uuid
from typing import Any, LiteralString

import httpx
import psycopg
import pytest

from testkit import sign_in_as
from testkit.databases import Database, fetch_all
from testkit.onboarding import hire
from verve.core.db import libpq_url

V1 = "/api/v1"
PROBLEM = "urn:verve:problem:"
AWAITING_HIRE: LiteralString = (
    "SELECT a.id FROM app.applications a JOIN app.offers o ON o.application_id = a.id "
    "WHERE o.status = 'accepted' AND a.employee_id IS NULL ORDER BY a.id LIMIT 1"
)


def value(company: Database, query: LiteralString, *params: Any) -> Any:
    ((found,),) = fetch_all(company.owner_url, query, params)
    return found


def problem_type(response: httpx.Response) -> str:
    return str(response.json()["type"]).removeprefix(PROBLEM)


@pytest.fixture
def application_id(company: Database) -> str:
    return str(value(company, AWAITING_HIRE))


def proposal(company: Database, application_id: str) -> str:
    """The work email the preview should propose: first.last at the hiring manager's domain."""
    return str(
        value(
            company,
            "SELECT lower(c.first_name) || '.' || lower(c.last_name) || '@' "
            "|| split_part(m.work_email, '@', 2) FROM app.applications a "
            "JOIN app.candidates c ON c.id = a.candidate_id "
            "JOIN app.requisitions r ON r.id = a.requisition_id "
            "JOIN app.employees m ON m.id = r.hiring_manager_id WHERE a.id = %s",
            application_id,
        )
    )


async def test_the_preview_shows_the_new_person_and_their_onboarding(
    api: httpx.AsyncClient, company: Database, application_id: str
) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.get(
        f"{V1}/recruiting/applications/{application_id}/hire-preview", headers=hr
    )

    assert response.status_code == 200, response.text
    preview = response.json()
    offer = fetch_all(
        company.owner_url,
        "SELECT title, start_date, annual_ctc FROM app.offers WHERE application_id = %s "
        "AND status = 'accepted'",
        (application_id,),
    )
    assert preview["work_email"] == proposal(company, application_id)
    assert [(preview["title"], preview["start_date"])] == [
        (title, start.isoformat()) for title, start, _ in offer
    ]
    assert preview["annual_ctc"] == f"{offer[0][2]}"
    assert "Everyone joining" in preview["onboarding_templates"]
    assert preview["onboarding_tasks"] >= len(preview["onboarding_templates"])


async def test_a_taken_work_email_is_numbered(
    api: httpx.AsyncClient, company: Database, application_id: str
) -> None:
    hr = await sign_in_as(api, "meera")
    taken = proposal(company, application_id)
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute(
            "UPDATE app.employees SET work_email = %s "
            "WHERE code = (SELECT max(code) FROM app.employees)",
            (taken,),
        )

    response = await api.get(
        f"{V1}/recruiting/applications/{application_id}/hire-preview", headers=hr
    )

    local, domain = taken.split("@")
    assert response.json()["work_email"] == f"{local}2@{domain}"


@pytest.mark.parametrize("persona", ["priya", "arjun", "kabir"])
async def test_only_hr_previews_and_hires(
    api: httpx.AsyncClient, application_id: str, persona: str
) -> None:
    headers = await sign_in_as(api, persona)
    base = f"{V1}/recruiting/applications/{application_id}"

    preview = await api.get(f"{base}/hire-preview", headers=headers)
    hired = await api.post(
        f"{base}/hire", headers=headers | {"If-Match": '"1"'}, json={"work_email": "a@b.example"}
    )

    assert (preview.status_code, problem_type(preview)) == (403, "forbidden")
    assert (hired.status_code, problem_type(hired)) == (403, "forbidden")


async def test_an_application_without_an_accepted_offer_cannot_be_hired(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    screening = value(
        company,
        "SELECT id FROM app.applications WHERE stage = 'screening' ORDER BY id LIMIT 1",
    )

    unknown = await api.get(f"{V1}/recruiting/applications/{uuid.uuid4()}/hire-preview", headers=hr)
    early = await api.get(f"{V1}/recruiting/applications/{screening}/hire-preview", headers=hr)

    assert (unknown.status_code, problem_type(unknown)) == (404, "not-found")
    assert (early.status_code, problem_type(early)) == (409, "offer-not-accepted")


async def test_a_hire_creates_the_person_their_pay_and_checklist_and_marks_the_application(
    api: httpx.AsyncClient, company: Database, application_id: str
) -> None:
    hr = await sign_in_as(api, "meera")
    hired_before = value(
        company,
        "SELECT r.hired_count FROM app.requisitions r JOIN app.applications a "
        "ON a.requisition_id = r.id WHERE a.id = %s",
        application_id,
    )

    response = await hire(api, hr, application_id)

    assert response.status_code == 201, response.text
    result = response.json()
    application = result["application"]
    assert (application["stage"], application["employee_id"]) == ("hired", result["employee_id"])
    assert response.headers["etag"] == f'"{application["version"]}"'
    assert result["employee_code"].startswith("EMP-")
    person = result["employee_id"]
    assert fetch_all(
        company.owner_url,
        "SELECT role, password_hash IS NULL FROM app.users WHERE employee_id = %s",
        (person,),
    ) == [("employee", True)]
    assert fetch_all(
        company.owner_url,
        "SELECT c.effective_from, c.annual_ctc, c.reason FROM app.compensations c "
        "WHERE c.employee_id = %s",
        (person,),
    ) == fetch_all(
        company.owner_url,
        "SELECT start_date, annual_ctc, 'Offer accepted' FROM app.offers "
        "WHERE application_id = %s AND status = 'accepted'",
        (application_id,),
    )
    assert value(
        company,
        "SELECT p.personal_email = c.email FROM app.employee_private p, app.applications a "
        "JOIN app.candidates c ON c.id = a.candidate_id WHERE p.employee_id = %s AND a.id = %s",
        person,
        application_id,
    )
    assert fetch_all(
        company.owner_url,
        "SELECT id::text, application_id::text, kind, status FROM app.checklists "
        "WHERE employee_id = %s",
        (person,),
    ) == [(result["checklist_id"], application_id, "onboarding", "active")]
    assert (
        value(
            company,
            "SELECT r.hired_count FROM app.requisitions r JOIN app.applications a "
            "ON a.requisition_id = r.id WHERE a.id = %s",
            application_id,
        )
        == hired_before + 1
    )
    actions = {
        action
        for (action,) in fetch_all(
            company.owner_url,
            "SELECT action FROM audit.audit_log WHERE entity_id = ANY(%s::uuid[])",
            ([person, application_id, result["checklist_id"]],),
        )
    }
    assert {"employee.created", "application.hired", "checklist.created"} <= actions
    assert (
        value(
            company,
            "SELECT count(*) FROM app.domain_events WHERE topic = 'application.hired' "
            "AND aggregate_id = %s",
            application_id,
        )
        == 1
    )


async def test_the_same_key_replays_the_hire_and_another_hire_is_refused(
    api: httpx.AsyncClient, company: Database, application_id: str
) -> None:
    hr = await sign_in_as(api, "meera")
    key = str(uuid.uuid4())

    first = await hire(api, hr, application_id, idempotency_key=key)
    replayed = await api.post(
        f"{V1}/recruiting/applications/{application_id}/hire",
        headers=hr | {"If-Match": first.headers["etag"], "Idempotency-Key": key},
        # The same body as the first request: the address the preview proposed.
        json={
            "work_email": value(
                company,
                "SELECT work_email FROM app.employees WHERE id = %s",
                first.json()["employee_id"],
            )
        },
    )
    again = await api.post(
        f"{V1}/recruiting/applications/{application_id}/hire",
        headers=hr | {"If-Match": first.headers["etag"], "Idempotency-Key": str(uuid.uuid4())},
        json={"work_email": "someone.else@example.com"},
    )

    assert first.status_code == 201, first.text
    assert (replayed.status_code, replayed.json()) == (201, first.json())
    assert replayed.headers["idempotent-replayed"] == "true"
    assert (again.status_code, problem_type(again)) == (409, "already-hired")
    assert (
        value(
            company,
            "SELECT count(*) FROM app.employees WHERE id = %s",
            first.json()["employee_id"],
        )
        == 1
    )


async def test_a_hire_needs_the_applications_current_version(
    api: httpx.AsyncClient, application_id: str
) -> None:
    hr = await sign_in_as(api, "meera")
    url = f"{V1}/recruiting/applications/{application_id}/hire"
    current = await api.get(f"{V1}/recruiting/applications/{application_id}", headers=hr)
    stale = int(current.headers["etag"].strip('"')) - 1

    missing = await api.post(url, headers=hr, json={"work_email": "new.person@example.com"})
    old = await api.post(
        url, headers=hr | {"If-Match": f'"{stale}"'}, json={"work_email": "new.person@example.com"}
    )

    assert (missing.status_code, problem_type(missing)) == (428, "precondition-required")
    assert (old.status_code, problem_type(old)) == (412, "precondition-failed")
