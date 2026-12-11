"""Leave when several requests arrive at once: overlaps, double clicks and decisions that race.

Requests of one person take turns on their balance lock, so the service itself sees every
earlier request; the exclusion constraint on the half-day slots is the last line of defence,
tested here with raw SQL on two connections.
"""

import asyncio
import threading
import uuid
from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Any, Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg.errors import ExclusionViolation

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.people import act_as, leave_type_id
from verve.core.db import libpq_url
from verve.core.security import Principal
from verve.core.workdays import Half, slot
from verve.modules.identity.schemas import Persona

PARALLEL: Final = 20
NEXT_MONDAY: Final = date(2026, 11, 2)
NEXT_TUESDAY: Final = date(2026, 11, 3)
WAIT_SECONDS: Final = 5.0
INSERT_REQUEST: Final = (
    "INSERT INTO app.leave_requests (code, employee_id, leave_type_id, start_date, end_date, "
    "start_half, end_half, days, reason, status, created_at, updated_at, version) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'Raw insert', 'pending', now(), now(), 1)"
)


def application(type_id: uuid.UUID, start: date, end: date) -> dict[str, Any]:
    return {
        "leave_type_id": str(type_id),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "reason": "Family function",
    }


async def test_twenty_overlapping_requests_at_once_give_exactly_one_request(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    headers = bearer(company_app, people[Persona.PRIYA])
    earned = leave_type_id(company.owner_url, "EL")
    # Every request overlaps every other: each covers next Monday, some reach further.
    bodies = [
        application(earned, NEXT_MONDAY, date(2026, 11, 2 + index % 4)) for index in range(PARALLEL)
    ]

    responses = await asyncio.gather(
        *(api.post("/api/v1/leave/requests", json=body, headers=headers) for body in bodies)
    )

    statuses = Counter(response.status_code for response in responses)
    assert statuses == {201: 1, 409: PARALLEL - 1}
    assert {response.json()["type"] for response in responses if response.status_code == 409} == {
        "urn:verve:problem:leave-overlap"
    }
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.leave_requests WHERE employee_id = %s AND start_date = %s",
        (people[Persona.PRIYA].employee_id, NEXT_MONDAY),
    ) == [(1,)]


def insert_request(
    conn: psycopg.Connection[Any],
    principal: Principal,
    type_id: uuid.UUID,
    code: str,
    halves: tuple[str, str] = ("first", "second"),
) -> None:
    conn.execute(
        INSERT_REQUEST,
        (
            code,
            principal.employee_id,
            type_id,
            NEXT_TUESDAY,
            NEXT_TUESDAY,
            *halves,
            Decimal(1) if halves == ("first", "second") else Decimal("0.5"),
        ),
    )


def test_the_constraint_itself_refuses_the_second_of_two_overlapping_inserts(
    company: Database, people: dict[Persona, Principal]
) -> None:
    priya = people[Persona.PRIYA]
    casual = leave_type_id(company.owner_url, "CL")
    outcome: dict[str, BaseException | None] = {}

    def second_insert() -> None:
        with psycopg.connect(libpq_url(company.app_url)) as conn:
            act_as(conn, priya)
            try:
                insert_request(conn, priya, casual, "LV-9002")
                conn.commit()
                outcome["second"] = None
            except psycopg.Error as exc:
                outcome["second"] = exc

    with psycopg.connect(libpq_url(company.app_url)) as first:
        act_as(first, priya)
        insert_request(first, priya, casual, "LV-9001")
        # The second insert must wait for the first transaction, then fail when it commits.
        racer = threading.Thread(target=second_insert)
        racer.start()
        racer.join(timeout=0.5)
        assert racer.is_alive(), "the second insert did not wait for the first"
        first.commit()
    racer.join(timeout=WAIT_SECONDS)

    assert isinstance(outcome["second"], ExclusionViolation)
    assert outcome["second"].diag.constraint_name == "ex_leave_requests_overlap"
    assert fetch_all(
        company.owner_url,
        "SELECT code FROM app.leave_requests WHERE code LIKE 'LV-90%%' ORDER BY code",
    ) == [("LV-9001",)]


def test_a_first_half_and_a_second_half_on_one_date_both_fit(
    company: Database, people: dict[Persona, Principal]
) -> None:
    priya = people[Persona.PRIYA]
    casual = leave_type_id(company.owner_url, "CL")

    with psycopg.connect(libpq_url(company.app_url)) as conn:
        act_as(conn, priya)
        insert_request(conn, priya, casual, "LV-9101", ("first", "first"))
        insert_request(conn, priya, casual, "LV-9102", ("second", "second"))
        conn.commit()
        act_as(conn, priya)
        with pytest.raises(ExclusionViolation):
            insert_request(conn, priya, casual, "LV-9103", ("first", "second"))

    morning = slot(NEXT_TUESDAY, Half.FIRST)
    assert fetch_all(
        company.owner_url,
        "SELECT code, lower(slots), upper(slots) FROM app.leave_requests "
        "WHERE code LIKE 'LV-91%%' ORDER BY code",
    ) == [("LV-9101", morning, morning + 1), ("LV-9102", morning + 1, morning + 2)]


async def test_applying_twice_from_two_tabs_with_one_key_creates_one_request(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    headers = bearer(company_app, people[Persona.PRIYA]) | {"Idempotency-Key": "double-click"}
    body = application(leave_type_id(company.owner_url, "CL"), NEXT_MONDAY, NEXT_MONDAY)

    first, second = await asyncio.gather(
        api.post("/api/v1/leave/requests", json=body, headers=headers),
        api.post("/api/v1/leave/requests", json=body, headers=headers),
    )

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json() == second.json()
    assert "true" in {
        first.headers.get("idempotent-replayed"),
        second.headers.get("idempotent-replayed"),
    }


async def approval_of(api: httpx.AsyncClient, headers: dict[str, str], request: Any) -> Any:
    response = await api.get(f"/api/v1/approvals/{request['approval_id']}", headers=headers)
    assert response.status_code == 200, response.text
    return response


async def test_two_approvers_at_once_decide_a_request_once(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    priya, arjun, meera = (
        bearer(company_app, people[persona])
        for persona in (Persona.PRIYA, Persona.ARJUN, Persona.MEERA)
    )
    created = await api.post(
        "/api/v1/leave/requests",
        json=application(leave_type_id(company.owner_url, "CL"), NEXT_MONDAY, NEXT_TUESDAY),
        headers=priya,
    )
    etag = (await approval_of(api, arjun, created.json())).headers["etag"]
    path = f"/api/v1/approvals/{created.json()['approval_id']}/decide"

    decisions = await asyncio.gather(
        api.post(path, json={"decision": "approve"}, headers=arjun | {"If-Match": etag}),
        api.post(path, json={"decision": "reject"}, headers=meera | {"If-Match": etag}),
    )

    assert sorted(response.status_code for response in decisions) == [200, 409]
    (lost,) = [response for response in decisions if response.status_code == 409]
    assert lost.json()["type"] == "urn:verve:problem:approval-decided"
    request_id = uuid.UUID(created.json()["id"])
    ((status,),) = fetch_all(
        company.owner_url, "SELECT status FROM app.leave_requests WHERE id = %s", (request_id,)
    )
    debits = fetch_all(
        company.owner_url, "SELECT count(*) FROM app.leave_ledger WHERE ref_id = %s", (request_id,)
    )
    assert debits == [(1,)] if status == "approved" else [(0,)]


async def test_cancelling_while_the_manager_approves_keeps_the_balance_whole(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    priya, arjun = (
        bearer(company_app, people[persona]) for persona in (Persona.PRIYA, Persona.ARJUN)
    )
    created = await api.post(
        "/api/v1/leave/requests",
        json=application(leave_type_id(company.owner_url, "CL"), NEXT_MONDAY, NEXT_TUESDAY),
        headers=priya,
    )
    etag = (await approval_of(api, arjun, created.json())).headers["etag"]

    cancel, approve = await asyncio.gather(
        api.post(f"/api/v1/leave/requests/{created.json()['id']}/cancel", headers=priya),
        api.post(
            f"/api/v1/approvals/{created.json()['approval_id']}/decide",
            json={"decision": "approve"},
            headers=arjun | {"If-Match": etag},
        ),
    )

    # Either the cancel came first and the decision found nothing to approve, or the approval
    # came first and the cancel gave the approved days back. The request ends cancelled.
    assert cancel.status_code == 200, cancel.text
    assert approve.status_code in {200, 409}
    request_id = uuid.UUID(created.json()["id"])
    assert fetch_all(
        company.owner_url,
        "SELECT r.status, coalesce(sum(l.days), 0), count(v.request_id) "
        "FROM app.leave_requests r LEFT JOIN app.leave_ledger l ON l.ref_id = r.id "
        "LEFT JOIN app.availability v ON v.request_id = r.id WHERE r.id = %s GROUP BY r.status",
        (request_id,),
    ) == [("cancelled", Decimal(0), 0)]
    balance = await api.get("/api/v1/leave/balances", headers=priya)
    (casual,) = [item for item in balance.json()["items"] if item["code"] == "CL"]
    assert (Decimal(casual["balance"]), Decimal(casual["pending"])) == (Decimal(10), Decimal(2))
