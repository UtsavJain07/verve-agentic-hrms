"""Bank-account changes through the API: a person asks, HR decides, and only a masked number is
kept.

HR decides as a group, in the approvals inbox: never the person who asked, and never an admin.
An approval puts the new masked number on the person's private record, where payroll reads it.
"""

import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.databases import Database, fetch_all
from verve.core import idempotency
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona
from verve.modules.payroll.schemas import BankChangeCreate

type SignIn = Callable[[Persona], dict[str, str]]

API: Final = "/api/v1"
CHANGES: Final = f"{API}/me/bank-account-changes"
PROBLEM: Final = "urn:verve:problem:"
ACCOUNT: Final = "123456789012"
MASKED: Final = "XXXXXXXX9012"


async def ask(
    api: httpx.AsyncClient, headers: dict[str, str], account: str = ACCOUNT
) -> httpx.Response:
    return await api.post(
        CHANGES, json={"account_number": account, "reason": "New salary account"}, headers=headers
    )


def approval_of(owner_url: str, change_id: str) -> tuple[str, str]:
    ((approval_id, status),) = fetch_all(
        owner_url,
        "SELECT id, status FROM app.approvals WHERE subject_id = %s",
        (change_id,),
    )
    return str(approval_id), status


async def decide(
    api: httpx.AsyncClient, headers: dict[str, str], approval_id: str, decision: str
) -> httpx.Response:
    current = await api.get(f"{API}/approvals/{approval_id}", headers=headers)
    assert current.status_code == 200, current.text
    return await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": decision, "note": "Checked the cancelled cheque."},
        headers=headers | {"If-Match": current.headers["etag"]},
    )


def bank_on_record(owner_url: str, person: Principal) -> str | None:
    ((masked,),) = fetch_all(
        owner_url,
        "SELECT bank_masked FROM app.employee_private WHERE employee_id = %s",
        (person.employee_id,),
    )
    return str(masked) if masked is not None else None


def events_of(owner_url: str, change_id: str) -> dict[str, dict[str, Any]]:
    rows = fetch_all(
        owner_url,
        "SELECT topic, payload FROM app.domain_events WHERE aggregate_id = %s",
        (change_id,),
    )
    return dict(rows)


async def test_a_person_asks_for_another_account_and_hr_is_asked(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    company_app: FastAPI,
    people: dict[Persona, Principal],
) -> None:
    response = await ask(api, as_(Persona.PRIYA) | {"Idempotency-Key": "new-account"})
    replayed = await ask(api, as_(Persona.PRIYA) | {"Idempotency-Key": "new-account"})
    rohans_inbox = await api.get(
        f"{API}/approvals", params={"mine": "true", "status": "pending"}, headers=as_(Persona.ROHAN)
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert response.headers["etag"] == f'"{body["version"]}"'
    assert body["employee_id"] == str(people[Persona.PRIYA].employee_id)
    assert (body["account_masked"], body["status"]) == (MASKED, "pending")
    assert (body["decided_by"], body["decided_at"]) == (None, None)
    assert replayed.json() == body
    approval_id, status = approval_of(company.owner_url, body["id"])
    assert status == "pending"
    (waiting,) = [item for item in rohans_inbox.json()["items"] if item["id"] == approval_id]
    assert waiting["subject_type"] == "bank_change"
    assert waiting["bank_change"] == {
        "account_masked": MASKED,
        "reason": "New salary account",
        "status": "pending",
    }
    requested = events_of(company.owner_url, body["id"])["bank_change.requested"]
    assert (requested["employee_name"], requested["account_masked"]) == ("Priya Nair", MASKED)
    # Only the masked number is ever written.
    ((found,),) = fetch_all(
        company.owner_url,
        "SELECT (SELECT count(*) FROM app.bank_change_requests WHERE account_masked LIKE %s) "
        "+ (SELECT count(*) FROM app.domain_events WHERE payload::text LIKE %s) "
        "+ (SELECT count(*) FROM audit.audit_log WHERE after::text LIKE %s)",
        (f"%{ACCOUNT}%",) * 3,
    )
    assert found == 0
    # Nor can it be worked out from the Idempotency-Key's stored hash: a plain hash of a body
    # whose reason and last four digits are known falls to trying every middle digit.
    sent = BankChangeCreate(account_number=ACCOUNT, reason="New salary account")
    canonical = json.dumps(
        sent.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    unkeyed = hashlib.sha256(f"POST\n{CHANGES}\n".encode() + canonical).digest()
    keyed = idempotency.request_hash(
        idempotency.hash_key_for(company_app.state.jwt_secret), "POST", CHANGES, sent
    )
    stored = fetch_all(
        company.owner_url,
        "SELECT request_hash FROM app.idempotency_keys WHERE key = 'new-account'",
    )
    assert stored == [(keyed,)]
    assert keyed != unkeyed


@pytest.mark.parametrize("account", ["12345678", "1234567890123456789", "12345678901A"])
async def test_an_account_number_is_nine_to_eighteen_digits(
    api: httpx.AsyncClient, as_: SignIn, account: str
) -> None:
    response = await ask(api, as_(Persona.PRIYA), account)

    assert response.status_code == 422, response.text


async def test_one_request_waits_at_a_time(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    first = (await ask(api, as_(Persona.PRIYA))).json()

    second = await ask(api, as_(Persona.PRIYA), "998877665544")
    cancelled = await api.post(f"{CHANGES}/{first['id']}/cancel", headers=as_(Persona.PRIYA))
    third = await ask(api, as_(Persona.PRIYA), "998877665544")

    assert second.status_code == 409, second.text
    assert second.json()["type"] == PROBLEM + "bank-change-pending"
    assert cancelled.status_code == 200, cancelled.text
    assert third.status_code == 201, third.text
    assert approval_of(company.owner_url, first["id"])[1] == "cancelled"


async def test_people_list_and_cancel_only_their_own_requests(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    change = (await ask(api, as_(Persona.PRIYA))).json()

    mine = await api.get(CHANGES, headers=as_(Persona.PRIYA))
    theirs = await api.get(CHANGES, headers=as_(Persona.ARJUN))
    not_yours = await api.post(f"{CHANGES}/{change['id']}/cancel", headers=as_(Persona.ARJUN))
    cancelled = await api.post(f"{CHANGES}/{change['id']}/cancel", headers=as_(Persona.PRIYA))
    again = await api.post(f"{CHANGES}/{change['id']}/cancel", headers=as_(Persona.PRIYA))
    unknown = await api.post(f"{CHANGES}/{uuid.uuid4()}/cancel", headers=as_(Persona.PRIYA))

    assert [item["id"] for item in mine.json()] == [change["id"]]
    assert theirs.json() == []
    assert not_yours.status_code == 404
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["decided_at"] is not None
    assert cancelled.json()["decided_by"] is None
    assert again.status_code == 409
    assert unknown.status_code == 404
    ((action,),) = fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id = %s AND action LIKE 'bank_change.c%%'",
        (change["id"],),
    )
    assert action == "bank_change.cancelled"


async def test_an_approval_puts_the_new_account_on_record(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    priya = people[Persona.PRIYA]
    before = bank_on_record(company.owner_url, priya)
    change = (await ask(api, as_(Persona.PRIYA))).json()
    approval_id, _ = approval_of(company.owner_url, change["id"])

    response = await decide(api, as_(Persona.ROHAN), approval_id, "approve")
    mine = await api.get(CHANGES, headers=as_(Persona.PRIYA))

    assert response.status_code == 200, response.text
    assert bank_on_record(company.owner_url, priya) == MASKED
    (listed,) = mine.json()
    assert listed["status"] == "approved"
    assert listed["decided_by"]["name"] == "Rohan Kulkarni"
    ((old, new),) = fetch_all(
        company.owner_url,
        "SELECT before, after FROM audit.audit_log WHERE action = 'employee.bank_changed' "
        "AND entity_id = %s",
        (priya.employee_id,),
    )
    assert (old, new) == ({"bank_masked": before}, {"bank_masked": MASKED})
    decided = events_of(company.owner_url, change["id"])["bank_change.decided"]
    assert (decided["decision"], decided["employee_id"]) == ("approved", str(priya.employee_id))


async def test_a_rejection_changes_nothing(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    priya = people[Persona.PRIYA]
    before = bank_on_record(company.owner_url, priya)
    change = (await ask(api, as_(Persona.PRIYA))).json()
    approval_id, _ = approval_of(company.owner_url, change["id"])

    response = await decide(api, as_(Persona.MEERA), approval_id, "reject")

    assert response.status_code == 200, response.text
    assert bank_on_record(company.owner_url, priya) == before
    (listed,) = (await api.get(CHANGES, headers=as_(Persona.PRIYA))).json()
    assert listed["status"] == "rejected"
    decided = events_of(company.owner_url, change["id"])["bank_change.decided"]
    assert decided["decision"] == "rejected"


async def test_nobody_decides_their_own_change_and_only_hr_decides(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    change = (await ask(api, as_(Persona.MEERA))).json()
    approval_id, _ = approval_of(company.owner_url, change["id"])
    meeras_inbox = await api.get(
        f"{API}/approvals", params={"mine": "true", "status": "pending"}, headers=as_(Persona.MEERA)
    )

    refused = {
        persona: await decide(api, as_(persona), approval_id, "approve")
        for persona in (Persona.MEERA, Persona.KABIR)
    }
    # A manager does not even see someone else's request.
    unseen = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "approve", "note": None},
        headers=as_(Persona.ARJUN) | {"If-Match": '"1"'},
    )
    approved = await decide(api, as_(Persona.ROHAN), approval_id, "approve")

    assert approval_id not in [item["id"] for item in meeras_inbox.json()["items"]]
    for persona, response in refused.items():
        assert response.status_code == 403, (persona, response.text)
        assert response.json()["type"] == PROBLEM + "approval-not-yours"
    assert unseen.status_code == 404
    assert approved.status_code == 200, approved.text
    assert bank_on_record(company.owner_url, people[Persona.MEERA]) == MASKED


async def test_a_cancelled_request_is_no_longer_decided(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    priya = people[Persona.PRIYA]
    before = bank_on_record(company.owner_url, priya)
    change = (await ask(api, as_(Persona.PRIYA))).json()
    approval_id, _ = approval_of(company.owner_url, change["id"])
    read = await api.get(f"{API}/approvals/{approval_id}", headers=as_(Persona.ROHAN))
    await api.post(f"{CHANGES}/{change['id']}/cancel", headers=as_(Persona.PRIYA))

    late = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "approve", "note": None},
        headers=as_(Persona.ROHAN) | {"If-Match": read.headers["etag"]},
    )

    assert late.status_code == 409, late.text
    assert bank_on_record(company.owner_url, priya) == before
