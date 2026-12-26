"""A requisition's approval through the API: HR decides it in the inbox, never its asker.

Arjun, a manager, drafts a job opening for themselves and sends it to HR. Meera and Rohan are
HR; Kabir is the admin, who may not decide job openings. The frozen clock reads 10:00 in Kolkata
on Monday 26 October 2026.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx

from testkit.databases import Database, fetch_all
from testkit.recruiting import (
    API,
    RECRUITING,
    create_requisition,
    decide_requisition,
    requisition_body,
    requisition_step,
)
from testkit.rls import sessions_on
from verve.core.context import system_context
from verve.core.db import transaction
from verve.core.security import Principal
from verve.modules.approvals.service import remind_approvals
from verve.modules.events.models import DomainEvent
from verve.modules.identity.schemas import Persona
from verve.modules.notifications.messages import messages_for

type SignIn = Callable[[Persona], dict[str, str]]

PROBLEM: Final = "urn:verve:problem:"
NOW: Final = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
PENDING: Final = {"mine": "true", "status": "pending"}


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


async def sent_to_hr(
    api: httpx.AsyncClient,
    company: Database,
    asker: dict[str, str],
    hiring_manager: Principal,
) -> dict[str, Any]:
    """Draft a requisition as `asker` and send it to HR; return it as it is then."""
    draft = await create_requisition(
        api, asker, requisition_body(company.owner_url, employee(hiring_manager))
    )
    submitted = await requisition_step(api, asker, draft, "submit")
    assert submitted.status_code == 200, submitted.text
    found: dict[str, Any] = submitted.json()
    return found


async def waiting(api: httpx.AsyncClient, headers: dict[str, str]) -> list[str]:
    """Return the requisitions waiting for the caller's decision."""
    inbox = await api.get(f"{API}/approvals", params=PENDING, headers=headers)
    assert inbox.status_code == 200, inbox.text
    return [
        item["requisition"]["id"]
        for item in inbox.json()["items"]
        if item["subject_type"] == "requisition"
    ]


async def messages_of(company: Database, topic: str, subject: str) -> list[tuple[str, str]]:
    """Return who an event about `subject` reaches and the title they read."""
    ((event_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.domain_events WHERE topic = %s AND aggregate_id = %s",
        (topic, subject),
    )
    async with (
        sessions_on(company.app_url) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        event = await session.get(DomainEvent, event_id)
        assert event is not None
        return [
            (message.recipient.email, message.title)
            for message in await messages_for(session, event)
        ]


def hr_emails(company: Database, *, besides: uuid.UUID | None = None) -> list[str]:
    rows = fetch_all(
        company.owner_url,
        "SELECT email::text FROM app.users WHERE role = 'hr' AND is_active "
        "AND employee_id IS DISTINCT FROM %s ORDER BY id",
        (besides,),
    )
    return [email for (email,) in rows]


async def test_arjuns_requisition_waits_for_hr_and_never_for_arjun(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    requisition = await sent_to_hr(api, company, as_(Persona.ARJUN), people[Persona.ARJUN])

    assert (requisition["status"], requisition["allowed_actions"]) == (
        "pending_approval",
        ["withdraw"],
    )
    assert requisition["submitted_at"] is not None
    assert requisition["id"] in await waiting(api, as_(Persona.MEERA))
    assert requisition["id"] in await waiting(api, as_(Persona.ROHAN))
    assert requisition["id"] not in await waiting(api, as_(Persona.ARJUN))
    inbox = await api.get(f"{API}/approvals", params=PENDING, headers=as_(Persona.MEERA))
    (card,) = [item for item in inbox.json()["items"] if item["subject_id"] == requisition["id"]]
    assert card["requisition"] == {
        "id": requisition["id"],
        "title": "Probe engineer",
        "department": requisition["department"],
        "location": requisition["location"],
        "employment_type": "full_time",
        "openings": 2,
        "grade_from": None,
        "grade_to": None,
        "hiring_manager_name": "Arjun Mehta",
    }
    assert await messages_of(company, "requisition.requested", requisition["id"]) == [
        (email, "Arjun Mehta asks to open Probe engineer") for email in hr_emails(company)
    ]


async def test_an_admin_may_not_decide_a_job_opening(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    requisition = await sent_to_hr(api, company, as_(Persona.ARJUN), people[Persona.ARJUN])

    refused = await decide_requisition(api, as_(Persona.KABIR), requisition["id"])

    assert (refused.status_code, refused.json()["type"]) == (403, f"{PROBLEM}approval-not-yours")
    assert (
        refused.json()["detail"]
        == "Only HR decides payroll runs, bank-account changes, job openings and screening rubrics."
    )


async def test_hr_approval_opens_the_requisition(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    requisition = await sent_to_hr(api, company, as_(Persona.ARJUN), people[Persona.ARJUN])

    decided = await decide_requisition(api, as_(Persona.MEERA), requisition["id"])
    opened = await api.get(
        f"{RECRUITING}/requisitions/{requisition['id']}", headers=as_(Persona.ARJUN)
    )

    assert decided.status_code == 200, decided.text
    assert (decided.json()["status"], decided.json()["requisition"]["id"]) == (
        "approved",
        requisition["id"],
    )
    found = opened.json()
    assert (found["status"], found["submitted_at"]) == ("open", None)
    assert found["opened_at"] is not None
    assert found["allowed_actions"] == ["hold", "close"]
    assert fetch_all(
        company.owner_url,
        "SELECT action, actor_user_id FROM audit.audit_log WHERE entity_id = %s "
        "AND entity_type = 'requisition' ORDER BY at, action",
        (requisition["id"],),
    ) == [
        ("requisition.created", people[Persona.ARJUN].user_id),
        ("requisition.submitted", people[Persona.ARJUN].user_id),
        ("requisition.approved", people[Persona.MEERA].user_id),
    ]
    assert await messages_of(company, "requisition.decided", requisition["id"]) == [
        ("arjun.mehta@example.com", "Probe engineer is approved and open")
    ]


async def test_a_rejection_returns_it_to_draft_with_the_note(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    requisition = await sent_to_hr(api, company, as_(Persona.ARJUN), people[Persona.ARJUN])

    decided = await decide_requisition(
        api, as_(Persona.ROHAN), requisition["id"], "reject", "Hire one person first."
    )
    draft = await api.get(
        f"{RECRUITING}/requisitions/{requisition['id']}", headers=as_(Persona.ARJUN)
    )
    again = await requisition_step(api, as_(Persona.ARJUN), draft.json(), "submit")

    assert decided.status_code == 200, decided.text
    assert (decided.json()["status"], decided.json()["decision_note"]) == (
        "rejected",
        "Hire one person first.",
    )
    assert (draft.json()["status"], draft.json()["submitted_at"]) == ("draft", None)
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "pending_approval"


async def test_taking_it_back_cancels_the_approval(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    requisition = await sent_to_hr(api, company, as_(Persona.ARJUN), people[Persona.ARJUN])
    approvals = fetch_all(
        company.owner_url,
        "SELECT id, version FROM app.approvals WHERE subject_id = %s",
        (requisition["id"],),
    )

    taken = await requisition_step(api, as_(Persona.ARJUN), requisition, "withdraw")
    too_late = await api.post(
        f"{API}/approvals/{approvals[0][0]}/decide",
        json={"decision": "approve"},
        headers=as_(Persona.MEERA) | {"If-Match": f'"{approvals[0][1]}"'},
    )

    assert taken.status_code == 200, taken.text
    assert (taken.json()["status"], taken.json()["submitted_at"]) == ("draft", None)
    assert fetch_all(
        company.owner_url,
        "SELECT status FROM app.approvals WHERE subject_id = %s",
        (requisition["id"],),
    ) == [("cancelled",)]
    assert too_late.status_code in (409, 412)
    assert requisition["id"] not in await waiting(api, as_(Persona.MEERA))


async def test_meeras_own_requisition_is_decided_by_rohan(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    requisition = await sent_to_hr(api, company, as_(Persona.MEERA), people[Persona.ARJUN])

    own = await decide_requisition(api, as_(Persona.ROHAN), requisition["id"], "approve")
    meera_waiting = await waiting(api, as_(Persona.MEERA))

    assert own.status_code == 200, own.text
    assert requisition["id"] not in meera_waiting
    assert await messages_of(company, "requisition.requested", requisition["id"]) == [
        (email, "Meera Iyer asks to open Probe engineer")
        for email in hr_emails(company, besides=people[Persona.MEERA].employee_id)
    ]


async def test_meera_may_not_decide_what_meera_asked_for(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    requisition = await sent_to_hr(api, company, as_(Persona.MEERA), people[Persona.ARJUN])
    ((approval_id, version),) = fetch_all(
        company.owner_url,
        "SELECT id, version FROM app.approvals WHERE subject_id = %s",
        (requisition["id"],),
    )

    refused = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=as_(Persona.MEERA) | {"If-Match": f'"{version}"'},
    )

    assert (refused.status_code, refused.json()["detail"]) == (
        403,
        "Nobody decides their own request.",
    )


async def test_reminders_of_a_requisition_reach_hr(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    requisition = await sent_to_hr(api, company, as_(Persona.ARJUN), people[Persona.ARJUN])
    ((approval_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.approvals WHERE subject_id = %s",
        (requisition["id"],),
    )

    async with (
        sessions_on(company.app_url) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        await remind_approvals(session, NOW + timedelta(days=1, hours=1))

    reminded = await messages_of(company, "approval.reminder", str(approval_id))
    assert [email for email, _ in reminded] == hr_emails(company)
    assert {title for _, title in reminded} == {
        "Arjun Mehta's request is waiting for your decision"
    }
