"""The audit screens: listing events with filters and pages, and verifying the hash chain."""

import uuid
from typing import Any, LiteralString

import httpx
import pytest

from testkit import sign_in_as
from testkit.databases import Database, fetch_all
from verve.core.pagination import encode_cursor
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona

V1 = "/api/v1"
EVENTS = f"{V1}/audit/events"


def rows(company: Database, query: LiteralString, *params: Any) -> list[tuple[Any, ...]]:
    return fetch_all(company.owner_url, query, params)


def user_id(company: Database, persona: Persona) -> str:
    query = "SELECT id::text FROM app.users WHERE email = %s"
    return str(rows(company, query, PERSONA_EMAILS[persona])[0][0])


def employee_id(company: Database, persona: Persona) -> str:
    query = "SELECT id::text FROM app.employees WHERE work_email = %s"
    return str(rows(company, query, PERSONA_EMAILS[persona])[0][0])


async def every_event(
    api: httpx.AsyncClient, headers: dict[str, str], **params: Any
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    cursor = None
    while True:
        page_params = params | ({"cursor": cursor} if cursor else {})
        response = await api.get(EVENTS, headers=headers, params=page_params)
        assert response.status_code == 200, response.text
        events += response.json()["items"]
        cursor = response.json()["next_cursor"]
        if cursor is None:
            return events


async def retitle_priya(api: httpx.AsyncClient, company: Database, title: str) -> httpx.Response:
    hr = await sign_in_as(api, "meera")
    url = f"{V1}/people/{employee_id(company, Persona.PRIYA)}"
    etag = (await api.get(url, headers=hr)).headers["etag"]
    response = await api.patch(url, headers=hr | {"If-Match": etag}, json={"title": title})
    assert response.status_code == 200
    return response


async def test_events_are_listed_newest_first_across_pages(
    api: httpx.AsyncClient, company: Database
) -> None:
    await retitle_priya(api, company, "Engineer")
    auditor = await sign_in_as(api, "kabir")

    events = await every_event(api, auditor, limit=3)

    seqs = [event["seq"] for event in events]
    assert seqs == sorted(seqs, reverse=True)
    assert len(set(seqs)) == len(seqs)
    assert seqs == [
        row[0] for row in rows(company, "SELECT seq FROM audit.audit_log ORDER BY seq DESC")
    ]
    assert events[-1]["action"] == "seed.generated"
    assert (events[-1]["actor"], events[-1]["channel"]) == (None, "system")


async def test_an_event_says_who_did_what_from_where(
    api: httpx.AsyncClient, company: Database
) -> None:
    change = await retitle_priya(api, company, "Engineer")
    auditor = await sign_in_as(api, "rohan")

    response = await api.get(EVENTS, headers=auditor, params={"action": "employee.updated"})

    (event,) = response.json()["items"]
    assert event["actor"] == {"user_id": user_id(company, Persona.MEERA), "name": "Meera Iyer"}
    assert (event["channel"], event["entity_type"]) == ("ui", "employee")
    assert event["entity_id"] == employee_id(company, Persona.PRIYA)
    assert event["after"] == {"title": "Engineer"}
    assert event["request_id"] == change.headers["x-request-id"]
    assert event["chain_seq"] is not None


@pytest.mark.parametrize(
    "filters",
    [
        {"action": "auth.login"},
        {"entity_type": "user"},
        {"actor_user_id": "meera"},
        {"entity_id": "priya"},
        {"entity_type": "employee", "action": "employee.updated"},
    ],
)
async def test_filters_narrow_the_events(
    api: httpx.AsyncClient, company: Database, filters: dict[str, str]
) -> None:
    await retitle_priya(api, company, "Engineer")
    auditor = await sign_in_as(api, "kabir")
    if "actor_user_id" in filters:
        filters["actor_user_id"] = user_id(company, Persona.MEERA)
    if "entity_id" in filters:
        filters["entity_id"] = employee_id(company, Persona.PRIYA)

    events = await every_event(api, auditor, **filters)

    assert events
    fields = {"actor_user_id": lambda event: event["actor"]["user_id"]}
    for name, wanted in filters.items():
        assert all(fields.get(name, lambda e, n=name: e[n])(event) == wanted for event in events)
    everything = await every_event(api, auditor, limit=100)
    assert len(events) < len(everything)


async def test_a_filter_that_matches_nothing_is_an_empty_page(api: httpx.AsyncClient) -> None:
    auditor = await sign_in_as(api, "kabir")

    response = await api.get(EVENTS, headers=auditor, params={"entity_id": str(uuid.uuid4())})

    assert response.json() == {"items": [], "next_cursor": None}


@pytest.mark.parametrize(
    ("cursor", "status"),
    [
        ("garbage", 400),
        (encode_cursor("people:name", ["x", str(uuid.uuid4())]), 400),
        (encode_cursor("audit:seq", ["7"]), 400),
        (encode_cursor("audit:seq", [2**64 - 1]), 400),
        (encode_cursor("audit:seq", [2**63 - 1]), 200),
        (encode_cursor("audit:seq", [-5]), 200),
    ],
)
async def test_cursors_are_checked(api: httpx.AsyncClient, cursor: str, status: int) -> None:
    auditor = await sign_in_as(api, "kabir")

    response = await api.get(EVENTS, headers=auditor, params={"cursor": cursor})

    assert response.status_code == status


@pytest.mark.parametrize("persona", ["meera", "rohan", "kabir"])
async def test_hr_and_admins_read_and_verify_the_audit_log(
    api: httpx.AsyncClient, company: Database, persona: str
) -> None:
    await retitle_priya(api, company, "Engineer")
    await retitle_priya(api, company, "Senior Engineer")
    headers = await sign_in_as(api, persona)

    events = await api.get(EVENTS, headers=headers)
    verified = await api.get(f"{V1}/audit/verify", headers=headers)

    assert events.status_code == 200
    assert verified.status_code == 200
    result = verified.json()
    total = rows(company, "SELECT count(*) FROM audit.audit_log")[0][0]
    assert result | {"verified_at": None} == {
        "ok": True,
        "checked": total,
        "first_broken_seq": None,
        "reason": None,
        "verified_at": None,
    }


@pytest.mark.parametrize("persona", ["priya", "arjun"])
async def test_employees_and_managers_cannot_read_the_audit_log(
    api: httpx.AsyncClient, persona: str
) -> None:
    headers = await sign_in_as(api, persona)

    events = await api.get(EVENTS, headers=headers)
    verified = await api.get(f"{V1}/audit/verify", headers=headers)

    assert (events.status_code, verified.status_code) == (403, 403)


@pytest.mark.parametrize("params", [{"limit": 0}, {"action": "x" * 101}, {"entity_id": "x"}])
async def test_invalid_audit_filters_are_refused(
    api: httpx.AsyncClient, params: dict[str, Any]
) -> None:
    auditor = await sign_in_as(api, "kabir")

    response = await api.get(EVENTS, headers=auditor, params=params)

    assert response.status_code == 422
