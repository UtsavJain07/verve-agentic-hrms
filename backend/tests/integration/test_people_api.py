"""The people endpoints on the seeded company: directory, profiles, hires, moves, exits, privacy."""

import asyncio
import secrets
import uuid
from datetime import date, timedelta
from typing import Any, LiteralString

import httpx
import pytest
from fastapi import FastAPI

from testkit import bearer, sign_in_as
from testkit.databases import Database, execute, fetch_all
from verve.core import idempotency
from verve.core.pagination import encode_cursor
from verve.core.security import PasswordHasher, Principal, Role
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.org import service as org_service
from verve.modules.org.schemas import EmployeeCreate
from verve.modules.org.tiles import tile_color

V1 = "/api/v1"
PROBLEM = "urn:verve:problem:"
PASSWORD = "correct horse battery staple"


def rows(company: Database, query: LiteralString, *params: Any) -> list[tuple[Any, ...]]:
    return fetch_all(company.owner_url, query, params)


def value(company: Database, query: LiteralString, *params: Any) -> Any:
    ((result,),) = rows(company, query, *params)
    return result


def persona_id(company: Database, persona: Persona) -> str:
    return str(
        value(
            company, "SELECT id FROM app.employees WHERE work_email = %s", PERSONA_EMAILS[persona]
        )
    )


def department_id(company: Database, code: str) -> str:
    return str(value(company, "SELECT id FROM app.departments WHERE code = %s", code))


def location_id(company: Database, city: str) -> str:
    return str(value(company, "SELECT id FROM app.locations WHERE city = %s", city))


def headers_of(app: FastAPI, company: Database, employee_id: str) -> dict[str, str]:
    """Sign in as anyone in the company, persona or not, with a token the app accepts."""
    user_id, role = rows(
        company, "SELECT id, role FROM app.users WHERE employee_id = %s", employee_id
    )[0]
    principal = Principal(user_id=user_id, employee_id=uuid.UUID(employee_id), role=Role(role))
    return bearer(app, principal)


def a_peer_of_priya(company: Database) -> str:
    """An employee who is neither Priya nor anyone above Priya in the reporting line."""
    priya = persona_id(company, Persona.PRIYA)
    return str(
        value(
            company,
            "SELECT e.id FROM app.employees e JOIN app.users u ON u.employee_id = e.id "
            "WHERE u.role = 'employee' AND e.status = 'active' AND e.id <> %s "
            "AND NOT EXISTS (SELECT 1 FROM app.reporting_closure c "
            "WHERE c.ancestor_id = e.id AND c.depth > 0) "
            "ORDER BY e.code LIMIT 1",
            priya,
        )
    )


def last_audit(company: Database, entity_id: str) -> tuple[Any, ...]:
    return rows(
        company,
        "SELECT action, before, after, actor_user_id FROM audit.audit_log "
        "WHERE entity_id = %s ORDER BY seq DESC LIMIT 1",
        entity_id,
    )[0]


def audit_count(company: Database, action: str) -> int:
    return int(value(company, "SELECT count(*) FROM audit.audit_log WHERE action = %s", action))


def user_id_of(company: Database, persona: Persona) -> uuid.UUID:
    user_id: uuid.UUID = value(
        company, "SELECT id FROM app.users WHERE email = %s", PERSONA_EMAILS[persona]
    )
    return user_id


async def every_card(
    api: httpx.AsyncClient, headers: dict[str, str], **params: Any
) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    cursor = None
    while True:
        page_params = params | ({"cursor": cursor} if cursor else {})
        response = await api.get(f"{V1}/people", headers=headers, params=page_params)
        assert response.status_code == 200, response.text
        cards += response.json()["items"]
        cursor = response.json()["next_cursor"]
        if cursor is None:
            return cards


def ids(cards: list[dict[str, Any]]) -> list[str]:
    return [card["id"] for card in cards]


def problem_type(response: httpx.Response) -> str:
    return str(response.json()["type"]).removeprefix(PROBLEM)


def user_of(company: Database, employee_id: str) -> tuple[Any, ...]:
    """The person's user: (id, email, is_active)."""
    return rows(
        company,
        "SELECT id, email::text, is_active FROM app.users WHERE employee_id = %s",
        employee_id,
    )[0]


def revoked_reasons(company: Database, user_id: uuid.UUID) -> list[str | None]:
    return [
        reason
        for (reason,) in rows(
            company,
            "SELECT revoked_reason FROM app.refresh_tokens WHERE user_id = %s ORDER BY issued_at",
            user_id,
        )
    ]


async def persona_session(api: httpx.AsyncClient, persona: str) -> dict[str, Any]:
    """Sign in as a persona; return the session's tokens."""
    response = await api.post(f"{V1}/auth/persona", json={"persona": persona})
    assert response.status_code == 200, response.text
    tokens: dict[str, Any] = response.json()
    return tokens


async def refresh(api: httpx.AsyncClient, tokens: dict[str, Any]) -> httpx.Response:
    return await api.post(f"{V1}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})


# The directory.


async def test_the_directory_lists_current_people_and_hides_leavers(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")

    cards = await every_card(api, headers, limit=100)

    current = "SELECT count(*) FROM app.employees WHERE status <> 'exited'"
    assert len(cards) == value(company, current)
    assert "exited" not in {card["status"] for card in cards}
    assert len(set(ids(cards))) == len(cards)


@pytest.mark.parametrize("status", ["active", "notice", "exited"])
async def test_the_status_filter_lists_only_that_status(
    api: httpx.AsyncClient, company: Database, status: str
) -> None:
    headers = await sign_in_as(api, "meera")

    cards = await every_card(api, headers, status=status, limit=100)

    expected = rows(company, "SELECT id::text FROM app.employees WHERE status = %s", status)
    assert sorted(ids(cards)) == sorted(row[0] for row in expected)
    assert cards, "the seed has people in every status"


async def test_department_location_and_manager_filters_combine(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")
    engineering, bengaluru = department_id(company, "ENG"), location_id(company, "Bengaluru")
    arjun = persona_id(company, Persona.ARJUN)

    by_department = await every_card(api, headers, department_id=engineering, limit=100)
    by_location = await every_card(api, headers, location_id=bengaluru, limit=100)
    reports = await every_card(api, headers, manager_id=arjun, department_id=engineering)

    def expected(query: LiteralString, *params: str) -> list[str]:
        return sorted(row[0] for row in rows(company, query, *params))

    current = "SELECT id::text FROM app.employees WHERE status <> 'exited' AND "
    assert sorted(ids(by_department)) == expected(current + "department_id = %s", engineering)
    assert sorted(ids(by_location)) == expected(current + "location_id = %s", bengaluru)
    assert sorted(ids(reports)) == expected(
        current + "manager_id = %s AND department_id = %s", arjun, engineering
    )
    assert persona_id(company, Persona.PRIYA) in ids(reports)


async def test_search_finds_people_by_name_code_email_title_and_skill(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")
    priya = await api.get(f"{V1}/people/{persona_id(company, Persona.PRIYA)}", headers=headers)
    card = priya.json()
    skill = next(skill for skill in card["skills"] if " " not in skill)

    async def search(text: str) -> list[dict[str, Any]]:
        return await every_card(api, headers, q=text, limit=100)

    assert card["id"] in ids(await search("IYA NA"))
    assert ids(await search(card["code"].lower())) == [card["id"]]
    assert card["id"] in ids(await search("priya.nair@exa"))
    by_title = await search("softw eng")
    assert card["id"] in ids(by_title)
    assert all("software" in found["title"].lower() for found in by_title)
    by_skill = await search(skill[:4])
    assert card["id"] in ids(by_skill)


@pytest.mark.parametrize("text", ["%", "_", "%%", "_%_", "\\"])
async def test_search_matches_wildcards_literally(api: httpx.AsyncClient, text: str) -> None:
    headers = await sign_in_as(api, "priya")

    response = await api.get(f"{V1}/people", headers=headers, params={"q": text})

    assert response.status_code == 200
    assert response.json()["items"] == []


@pytest.mark.parametrize(
    "text", ["a & b | !c", "(priya", "nair:*", "o'brien", "' or 1=1 --", "éè", "   "]
)
async def test_search_takes_any_text(api: httpx.AsyncClient, text: str) -> None:
    headers = await sign_in_as(api, "priya")

    response = await api.get(f"{V1}/people", headers=headers, params={"q": text})

    assert response.status_code == 200


async def test_text_the_database_cannot_hold_is_refused_not_a_crash(
    api: httpx.AsyncClient,
) -> None:
    headers = await sign_in_as(api, "priya")

    response = await api.get(f"{V1}/people", headers=headers, params={"q": "a\x00b"})

    assert response.status_code == 422
    assert response.json()["type"] == "urn:verve:problem:validation-failed"


async def test_blank_search_is_no_filter(api: httpx.AsyncClient) -> None:
    headers = await sign_in_as(api, "priya")

    blank = await api.get(f"{V1}/people", headers=headers, params={"q": "  "})
    everyone = await api.get(f"{V1}/people", headers=headers)

    assert blank.json() == everyone.json()


SORTED: dict[str, LiteralString] = {
    "name": "SELECT id::text FROM app.employees WHERE status <> 'exited' "
    "ORDER BY lower(first_name || ' ' || last_name), id",
    "code": "SELECT id::text FROM app.employees WHERE status <> 'exited' ORDER BY code, id",
    "join_date": "SELECT id::text FROM app.employees WHERE status <> 'exited' "
    "ORDER BY join_date, id",
}


@pytest.mark.parametrize("sort", list(SORTED))
async def test_every_sort_pages_through_everyone_once_in_order(
    api: httpx.AsyncClient, company: Database, sort: str
) -> None:
    headers = await sign_in_as(api, "priya")

    cards = await every_card(api, headers, sort=sort, limit=17)

    assert ids(cards) == [row[0] for row in rows(company, SORTED[sort])]


async def test_a_page_has_the_requested_size(api: httpx.AsyncClient) -> None:
    headers = await sign_in_as(api, "priya")

    default = await api.get(f"{V1}/people", headers=headers)
    small = await api.get(f"{V1}/people", headers=headers, params={"limit": 3})

    assert len(default.json()["items"]) == 25
    assert len(small.json()["items"]) == 3
    assert small.json()["next_cursor"]


@pytest.mark.parametrize(
    ("params", "status", "problem"),
    [
        ({"cursor": "not-a-cursor"}, 400, "invalid-cursor"),
        (
            {"cursor": encode_cursor("people:code", ["EMP-1001", str(uuid.uuid4())])},
            400,
            "invalid-cursor",
        ),
        ({"cursor": encode_cursor("people:name", [7, "x"])}, 400, "invalid-cursor"),
        (
            {"cursor": encode_cursor("people:name", ["priya\x00nair", str(uuid.uuid4())])},
            400,
            "invalid-cursor",
        ),
        ({"cursor": "x" * 513}, 422, "validation-failed"),
        ({"limit": 0}, 422, "validation-failed"),
        ({"limit": 101}, 422, "validation-failed"),
        ({"sort": "salary"}, 422, "validation-failed"),
        ({"status": "retired"}, 422, "validation-failed"),
        ({"q": "x" * 101}, 422, "validation-failed"),
        ({"department_id": "ENG"}, 422, "validation-failed"),
    ],
)
async def test_invalid_list_parameters_are_refused(
    api: httpx.AsyncClient, params: dict[str, Any], status: int, problem: str
) -> None:
    headers = await sign_in_as(api, "priya")

    response = await api.get(f"{V1}/people", headers=headers, params=params)

    assert response.status_code == status
    assert problem_type(response) == problem


# A profile.


async def test_a_profile_carries_its_version_as_an_etag(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")
    arjun = persona_id(company, Persona.ARJUN)

    response = await api.get(f"{V1}/people/{arjun}", headers=headers)

    body = response.json()
    assert response.status_code == 200
    assert response.headers["etag"] == f'"{body["version"]}"'
    assert body["direct_reports_count"] == value(
        company,
        "SELECT count(*) FROM app.employees WHERE manager_id = %s AND status <> 'exited'",
        arjun,
    )
    assert body["work_email"] == PERSONA_EMAILS[Persona.ARJUN]
    assert body["exit_date"] is None


async def test_an_unknown_profile_is_not_found(api: httpx.AsyncClient) -> None:
    headers = await sign_in_as(api, "priya")

    missing = await api.get(f"{V1}/people/{uuid.uuid4()}", headers=headers)
    malformed = await api.get(f"{V1}/people/EMP-1001", headers=headers)

    assert (missing.status_code, problem_type(missing)) == (404, "not-found")
    assert malformed.status_code == 422


# Corrections.


async def test_a_correction_needs_the_current_version(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    url = f"{V1}/people/{priya}"
    read = await api.get(url, headers=hr)
    change = {"title": "Software Engineer II"}

    missing = await api.patch(url, headers=hr, json=change)
    stale = await api.patch(url, headers=hr | {"If-Match": '"999"'}, json=change)
    updated = await api.patch(url, headers=hr | {"If-Match": read.headers["etag"]}, json=change)
    again = await api.patch(url, headers=hr | {"If-Match": read.headers["etag"]}, json=change)

    assert (missing.status_code, problem_type(missing)) == (428, "precondition-required")
    assert (stale.status_code, problem_type(stale)) == (412, "precondition-failed")
    assert updated.status_code == 200
    assert updated.json()["title"] == "Software Engineer II"
    assert updated.json()["version"] == read.json()["version"] + 1
    assert updated.headers["etag"] == f'"{updated.json()["version"]}"'
    assert (again.status_code, problem_type(again)) == (412, "precondition-failed")
    action, before, after, actor = last_audit(company, priya)
    assert (action, before, after) == (
        "employee.updated",
        {"title": read.json()["title"]},
        {"title": "Software Engineer II"},
    )
    assert actor == user_id_of(company, Persona.MEERA)


async def test_of_two_simultaneous_corrections_of_one_version_only_one_wins(
    api: httpx.AsyncClient, company: Database
) -> None:
    meera, rohan = await sign_in_as(api, "meera"), await sign_in_as(api, "rohan")
    url = f"{V1}/people/{persona_id(company, Persona.PRIYA)}"
    etag = {"If-Match": (await api.get(url, headers=meera)).headers["etag"]}

    first, second = await asyncio.gather(
        api.patch(url, headers=meera | etag, json={"title": "Title from Meera"}),
        api.patch(url, headers=rohan | etag, json={"title": "Title from Rohan"}),
    )

    assert sorted([first.status_code, second.status_code]) == [200, 412]
    winner = first if first.status_code == 200 else second
    assert (await api.get(url, headers=meera)).json()["title"] == winner.json()["title"]


async def test_a_correction_that_changes_nothing_keeps_the_version(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    url = f"{V1}/people/{persona_id(company, Persona.PRIYA)}"
    read = await api.get(url, headers=hr)
    events = audit_count(company, "employee.updated")

    response = await api.patch(
        url,
        headers=hr | {"If-Match": f"W/{read.headers['etag']}"},
        json={"title": read.json()["title"]},
    )

    assert response.status_code == 200
    assert response.json()["version"] == read.json()["version"]
    assert audit_count(company, "employee.updated") == events


async def test_null_clears_the_preferred_name_but_not_a_required_field(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    url = f"{V1}/people/{persona_id(company, Persona.PRIYA)}"
    etag = (await api.get(url, headers=hr)).headers["etag"]

    named = await api.patch(url, headers=hr | {"If-Match": etag}, json={"preferred_name": " Pri "})
    cleared = await api.patch(
        url, headers=hr | {"If-Match": named.headers["etag"]}, json={"preferred_name": None}
    )
    refused = await api.patch(
        url, headers=hr | {"If-Match": cleared.headers["etag"]}, json={"title": None}
    )

    assert named.json()["preferred_name"] == "Pri"
    assert cleared.json()["preferred_name"] is None
    assert (refused.status_code, problem_type(refused)) == (422, "validation-failed")


async def test_a_work_email_in_use_is_a_conflict(api: httpx.AsyncClient, company: Database) -> None:
    hr = await sign_in_as(api, "meera")
    url = f"{V1}/people/{persona_id(company, Persona.PRIYA)}"
    etag = (await api.get(url, headers=hr)).headers["etag"]

    response = await api.patch(
        url, headers=hr | {"If-Match": etag}, json={"work_email": "Arjun.Mehta@Example.com "}
    )

    assert (response.status_code, problem_type(response)) == (409, "conflict")


async def test_a_new_work_email_is_also_the_new_sign_in_email(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # The production hashing cost has its own unit test; here it would only slow things down.
    company_app.state.password_hasher = PasswordHasher(
        time_cost=1, memory_cost_kib=8, parallelism=1
    )
    priya_session = await persona_session(api, "priya")
    first_password = await api.post(
        f"{V1}/auth/password",
        headers={"Authorization": f"Bearer {priya_session['access_token']}"},
        json={"new_password": PASSWORD},
    )
    assert first_password.status_code == 204, first_password.text
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    url = f"{V1}/people/{priya}"
    etag = (await api.get(url, headers=hr)).headers["etag"]

    response = await api.patch(
        url, headers=hr | {"If-Match": etag}, json={"work_email": "priya.menon@example.com"}
    )

    assert response.status_code == 200, response.text
    user_id, email, _ = user_of(company, priya)
    assert email == "priya.menon@example.com"
    action, before, after, actor = last_audit(company, str(user_id))
    assert (action, before, after) == (
        "user.updated",
        {"email": "priya.nair@example.com"},
        {"email": "priya.menon@example.com"},
    )
    assert actor == user_id_of(company, Persona.MEERA)
    signed_in = await api.post(
        f"{V1}/auth/login", json={"email": "priya.menon@example.com", "password": PASSWORD}
    )
    old_email = await api.post(
        f"{V1}/auth/login", json={"email": "priya.nair@example.com", "password": PASSWORD}
    )
    assert (signed_in.status_code, old_email.status_code) == (200, 401)


async def test_a_work_email_another_user_signs_in_with_is_a_conflict(
    api: httpx.AsyncClient, company: Database
) -> None:
    # A user without an employee record, such as a shared inbox, holds an email no person has.
    execute(
        company.owner_url,
        "INSERT INTO app.users (email, role, is_active, created_at, updated_at, version) "
        "VALUES ('people.desk@example.com', 'employee', true, now(), now(), 1)",
    )
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    url = f"{V1}/people/{priya}"
    read = await api.get(url, headers=hr)

    response = await api.patch(
        url,
        headers=hr | {"If-Match": read.headers["etag"]},
        json={"work_email": "People.Desk@example.com"},
    )

    assert (response.status_code, problem_type(response)) == (409, "conflict")
    assert (await api.get(url, headers=hr)).json() == read.json()
    assert user_of(company, priya)[1] == PERSONA_EMAILS[Persona.PRIYA]
    assert audit_count(company, "employee.updated") == 0


async def test_a_new_work_email_of_someone_without_a_user_changes_only_their_record(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    created = await api.post(
        f"{V1}/people", headers=hr, json=hire(company, create_user=False, manager_id=None)
    )
    url = f"{V1}/people/{created.json()['id']}"

    response = await api.patch(
        url,
        headers=hr | {"If-Match": created.headers["etag"]},
        json={"work_email": "iv@example.com"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["work_email"] == "iv@example.com"
    assert audit_count(company, "user.updated") == 0


@pytest.mark.parametrize("persona", ["priya", "arjun"])
async def test_only_hr_and_admins_correct_profiles(
    api: httpx.AsyncClient, company: Database, persona: str
) -> None:
    headers = await sign_in_as(api, persona)
    url = f"{V1}/people/{persona_id(company, Persona.PRIYA)}"

    response = await api.patch(url, headers=headers | {"If-Match": '"1"'}, json={"title": "CTO"})

    assert (response.status_code, problem_type(response)) == (403, "forbidden")


async def test_correcting_an_unknown_person_is_not_found(api: httpx.AsyncClient) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.patch(
        f"{V1}/people/{uuid.uuid4()}", headers=hr | {"If-Match": '"1"'}, json={"title": "X"}
    )

    assert response.status_code == 404


# Hiring.


def hire(company: Database, **changes: Any) -> dict[str, Any]:
    return {
        "first_name": "Ishaan",
        "last_name": "Verma",
        "work_email": "ishaan.verma@example.com",
        "title": "Software Engineer",
        "grade": "L3",
        "department_id": department_id(company, "ENG"),
        "location_id": location_id(company, "Pune"),
        "manager_id": persona_id(company, Persona.ARJUN),
        "employment_type": "full_time",
        "join_date": "2026-11-02",
        "skills": ["Python", "Go"],
    } | changes


async def test_hiring_creates_the_record_its_history_and_a_user_without_a_password(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    highest = value(company, "SELECT max(substr(code, 5)::int) FROM app.employees")

    response = await api.post(f"{V1}/people", headers=hr, json=hire(company))

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["code"] == f"EMP-{highest + 1}"
    assert response.headers["etag"] == '"1"'
    assert (body["status"], body["direct_reports_count"], body["version"]) == ("active", 0, 1)
    assert body["manager"]["id"] == persona_id(company, Persona.ARJUN)
    assert body["tile_color"] == tile_color(body["department"]["hue"], body["code"])
    new_id = body["id"]
    assert rows(
        company,
        "SELECT email::text, role, password_hash IS NULL, is_active FROM app.users "
        "WHERE employee_id = %s",
        new_id,
    ) == [("ishaan.verma@example.com", "employee", True, True)]
    assert rows(
        company, "SELECT phone FROM app.employee_private WHERE employee_id = %s", new_id
    ) == [(None,)]
    assert rows(
        company, "SELECT reason, effective_from FROM app.job_history WHERE employee_id = %s", new_id
    ) == [("join", date(2026, 11, 2))]
    arjun = persona_id(company, Persona.ARJUN)
    assert (
        value(
            company,
            "SELECT depth FROM app.reporting_closure WHERE ancestor_id = %s AND descendant_id = %s",
            arjun,
            new_id,
        )
        == 1
    )
    assert last_audit(company, new_id)[0] == "employee.created"
    assert audit_count(company, "user.created") == 1


async def test_a_retried_hire_with_the_same_key_creates_once(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    key = {"Idempotency-Key": secrets.token_urlsafe(16)}

    first = await api.post(f"{V1}/people", headers=hr | key, json=hire(company))
    retry = await api.post(f"{V1}/people", headers=hr | key, json=hire(company))
    other = await api.post(
        f"{V1}/people", headers=hr | key, json=hire(company, title="Staff Engineer")
    )
    elsewhere = await api.post(
        f"{V1}/departments", headers=hr | key, json={"name": "QA", "code": "QA", "hue": 1}
    )

    assert first.status_code == 201
    assert retry.status_code == 201
    assert retry.json() == first.json()
    assert retry.headers["idempotent-replayed"] == "true"
    assert "idempotent-replayed" not in first.headers
    assert (other.status_code, problem_type(other)) == (422, "idempotency-key-reuse")
    assert (elsewhere.status_code, problem_type(elsewhere)) == (422, "idempotency-key-reuse")
    count = "SELECT count(*) FROM app.employees WHERE work_email = 'ishaan.verma@example.com'"
    assert value(company, count) == 1


async def test_concurrent_retries_with_the_same_key_create_once(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera") | {"Idempotency-Key": secrets.token_urlsafe(16)}

    responses = await asyncio.gather(
        *(api.post(f"{V1}/people", headers=hr, json=hire(company)) for _ in range(5))
    )

    assert [response.status_code for response in responses] == [201] * 5
    assert len({response.json()["id"] for response in responses}) == 1
    replayed = [response.headers.get("idempotent-replayed") for response in responses]
    assert replayed.count("true") == 4
    count = "SELECT count(*) FROM app.employees WHERE work_email = 'ishaan.verma@example.com'"
    assert value(company, count) == 1


async def test_a_key_whose_first_request_is_still_running_is_a_conflict(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    body = hire(company)
    claim = idempotency.request_hash(
        idempotency.hash_key_for(company_app.state.jwt_secret),
        "POST",
        f"{V1}/people",
        EmployeeCreate.model_validate(body),
    )
    # A claim without a stored response: the first request is still in its transaction.
    rows(
        company,
        "INSERT INTO app.idempotency_keys (user_id, key, method, path, request_hash, created_at) "
        "VALUES (%s, 'in-flight', 'POST', %s, %s, %s) RETURNING key",
        user_id_of(company, Persona.MEERA),
        f"{V1}/people",
        claim,
        company_app.state.clock.now(),
    )

    response = await api.post(
        f"{V1}/people", headers=hr | {"Idempotency-Key": "in-flight"}, json=body
    )

    assert (response.status_code, problem_type(response)) == (409, "conflict")


async def test_idempotency_keys_expire_after_a_day(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    first = await api.post(
        f"{V1}/people", headers=hr | {"Idempotency-Key": "daily"}, json=hire(company)
    )
    company_app.state.clock.advance(timedelta(hours=25))
    hr = await sign_in_as(api, "meera")

    reused = await api.post(
        f"{V1}/people",
        headers=hr | {"Idempotency-Key": "daily"},
        json=hire(company, work_email="next.day@example.com"),
    )

    assert (first.status_code, reused.status_code) == (201, 201)
    assert reused.json()["id"] != first.json()["id"]
    assert "idempotent-replayed" not in reused.headers


async def test_idempotency_keys_belong_to_their_user(
    api: httpx.AsyncClient, company: Database
) -> None:
    key = {"Idempotency-Key": "same-key"}
    meera = await sign_in_as(api, "meera")
    rohan = await sign_in_as(api, "rohan")

    first = await api.post(f"{V1}/people", headers=meera | key, json=hire(company))
    second = await api.post(
        f"{V1}/people",
        headers=rohan | key,
        json=hire(company, work_email="another.hire@example.com"),
    )

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["id"] != second.json()["id"]


async def test_a_failed_hire_releases_its_idempotency_key(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    key = {"Idempotency-Key": secrets.token_urlsafe(16)}
    taken = hire(company, work_email=PERSONA_EMAILS[Persona.ARJUN])

    failed = await api.post(f"{V1}/people", headers=hr | key, json=taken)
    retried = await api.post(f"{V1}/people", headers=hr | key, json=taken)

    assert (failed.status_code, retried.status_code) == (409, 409)
    assert "idempotent-replayed" not in retried.headers


@pytest.mark.parametrize("key", ["", "k" * 256])
async def test_idempotency_keys_have_1_to_255_characters(
    api: httpx.AsyncClient, company: Database, key: str
) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(
        f"{V1}/people", headers=hr | {"Idempotency-Key": key}, json=hire(company)
    )

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")


async def test_hiring_a_taken_work_email_is_a_conflict(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(
        f"{V1}/people", headers=hr, json=hire(company, work_email="PRIYA.NAIR@example.com")
    )

    assert (response.status_code, problem_type(response)) == (409, "conflict")


@pytest.mark.parametrize(
    ("field", "pointer"),
    [
        ("department_id", "/body/department_id"),
        ("location_id", "/body/location_id"),
        ("manager_id", "/body/manager_id"),
    ],
)
async def test_hiring_into_something_that_does_not_exist_is_refused(
    api: httpx.AsyncClient, company: Database, field: str, pointer: str
) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(
        f"{V1}/people", headers=hr, json=hire(company, **{field: str(uuid.uuid4())})
    )

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")
    assert [error["pointer"] for error in response.json()["errors"]] == [pointer]


async def test_only_admins_create_admins(api: httpx.AsyncClient, company: Database) -> None:
    hr = await sign_in_as(api, "meera")
    admin = await sign_in_as(api, "kabir")

    by_hr = await api.post(f"{V1}/people", headers=hr, json=hire(company, role="admin"))
    by_admin = await api.post(f"{V1}/people", headers=admin, json=hire(company, role="admin"))

    assert (by_hr.status_code, problem_type(by_hr)) == (403, "forbidden")
    assert by_admin.status_code == 201
    role = "SELECT role FROM app.users WHERE email = 'ishaan.verma@example.com'"
    assert value(company, role) == "admin"


async def test_a_hire_without_a_user(api: httpx.AsyncClient, company: Database) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(
        f"{V1}/people", headers=hr, json=hire(company, create_user=False, manager_id=None)
    )

    assert response.status_code == 201
    assert response.json()["manager"] is None
    users = "SELECT count(*) FROM app.users WHERE employee_id = %s"
    assert value(company, users, response.json()["id"]) == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"work_email": "not-an-email"},
        {"first_name": "  "},
        {"employment_type": "freelance"},
        {"skills": ["Python"] * 31},
        {"role": "superuser"},
    ],
)
async def test_invalid_hires_are_refused(
    api: httpx.AsyncClient, company: Database, changes: dict[str, Any]
) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(f"{V1}/people", headers=hr, json=hire(company, **changes))

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")


async def test_employees_and_managers_cannot_hire(
    api: httpx.AsyncClient, company: Database
) -> None:
    for persona in ("priya", "arjun"):
        headers = await sign_in_as(api, persona)
        response = await api.post(f"{V1}/people", headers=headers, json=hire(company))
        assert response.status_code == 403


# Transfers.


async def test_a_transfer_moves_someone_and_recolours_their_tile(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya, arjun = persona_id(company, Persona.PRIYA), persona_id(company, Persona.ARJUN)
    product = department_id(company, "PRD")
    product_head = str(
        value(company, "SELECT head_employee_id FROM app.departments WHERE id = %s", product)
    )
    before = (await api.get(f"{V1}/people/{priya}", headers=hr)).json()
    today = company_app.state.clock.today()
    move = {
        "effective_from": today.isoformat(),
        "department_id": product,
        "manager_id": product_head,
        "location_id": location_id(company, "Pune"),
        "title": "Product Analyst",
        "reason": "Moves to the product team",
    }

    response = await api.post(f"{V1}/people/{priya}/transfer", headers=hr, json=move)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["department"]["id"] == product
    assert body["manager"]["id"] == product_head
    assert body["location"]["city"] == "Pune"
    assert body["title"] == "Product Analyst"
    assert body["grade"] == before["grade"]
    assert body["tile_color"] == tile_color(body["department"]["hue"], body["code"])
    assert body["version"] == before["version"] + 1
    assert response.headers["etag"] == f'"{body["version"]}"'
    assert rows(
        company,
        "SELECT reason, effective_from, department_id::text, title FROM app.job_history "
        "WHERE employee_id = %s ORDER BY effective_from DESC, id DESC LIMIT 1",
        priya,
    ) == [("transfer", today, product, "Product Analyst")]
    action, old, new, _ = last_audit(company, priya)
    assert action == "employee.transferred"
    assert old["manager_id"] == arjun
    assert new["reason"] == "Moves to the product team"
    assert new["effective_from"] == today.isoformat()
    ancestors = "SELECT ancestor_id::text FROM app.reporting_closure WHERE descendant_id = %s"
    above = {row[0] for row in rows(company, ancestors, priya)}
    assert product_head in above
    assert arjun not in above


async def test_a_new_grade_is_a_promotion(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    promotion = {
        "effective_from": company_app.state.clock.today().isoformat(),
        "title": "Senior Software Engineer",
        "grade": "L4",
        "reason": "Annual promotion cycle",
    }

    response = await api.post(f"{V1}/people/{priya}/transfer", headers=hr, json=promotion)

    assert response.status_code == 200
    assert (response.json()["grade"], response.json()["title"]) == (
        "L4",
        "Senior Software Engineer",
    )
    assert last_audit(company, priya)[0] == "employee.promoted"
    reasons = "SELECT reason FROM app.job_history WHERE employee_id = %s AND reason = 'promotion'"
    assert len(rows(company, reasons, priya)) >= 1


async def test_transfers_cannot_be_dated_in_the_future_or_before_the_last_change(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    last_change: date = value(
        company, "SELECT max(effective_from) FROM app.job_history WHERE employee_id = %s", priya
    )
    tomorrow = company_app.state.clock.today() + timedelta(days=1)

    for effective_from in (tomorrow, last_change - timedelta(days=1)):
        response = await api.post(
            f"{V1}/people/{priya}/transfer",
            headers=hr,
            json={"effective_from": effective_from.isoformat(), "title": "X", "reason": "Test"},
        )
        assert (response.status_code, problem_type(response)) == (422, "validation-failed")
        assert response.json()["errors"][0]["pointer"] == "/body/effective_from"


async def test_someone_on_notice_can_move_to_a_new_manager_before_they_leave(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # Priya can only leave once nobody reports to Priya, including someone serving notice. The
    # exit dated later must not stop that move.
    hr = await sign_in_as(api, "meera")
    priya, arjun = persona_id(company, Persona.PRIYA), persona_id(company, Persona.ARJUN)
    today = company_app.state.clock.today()
    joined = today - timedelta(days=60)
    hired = await api.post(
        f"{V1}/people",
        headers=hr,
        json=hire(company, manager_id=priya, join_date=joined.isoformat()),
    )
    ishaan = hired.json()["id"]
    notice = await api.post(
        f"{V1}/people/{ishaan}/exit",
        headers=hr,
        json={"exit_date": (today + timedelta(days=30)).isoformat(), "reason": "Moving abroad"},
    )
    assert notice.json()["status"] == "notice"

    moved = await api.post(
        f"{V1}/people/{ishaan}/transfer",
        headers=hr,
        json={"effective_from": today.isoformat(), "manager_id": arjun, "reason": "Team change"},
    )
    left = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": today.isoformat(), "reason": "Resigned"},
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["manager"]["id"] == arjun
    assert left.status_code == 200, left.text


async def test_someone_who_has_not_started_cannot_be_transferred(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    today = company_app.state.clock.today()
    starts = today + timedelta(days=7)
    hired = await api.post(
        f"{V1}/people", headers=hr, json=hire(company, join_date=starts.isoformat())
    )

    response = await api.post(
        f"{V1}/people/{hired.json()['id']}/transfer",
        headers=hr,
        json={"effective_from": today.isoformat(), "title": "Data Engineer", "reason": "Typo"},
    )

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")
    (error,) = response.json()["errors"]
    assert error["pointer"] == "/body/effective_from"
    assert error["detail"] == (
        f"This person has not started yet: they join on {starts.isoformat()}. "
        "Correct their hire instead of transferring them."
    )


async def test_someone_leaving_cannot_take_on_new_reports(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # Someone on notice may leave only because nobody reports to them, so nobody new may start.
    hr = await sign_in_as(api, "meera")
    priya, peer = persona_id(company, Persona.PRIYA), a_peer_of_priya(company)
    today = company_app.state.clock.today()
    last_day = today + timedelta(days=30)
    notice = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": last_day.isoformat(), "reason": "Moving abroad"},
    )
    assert notice.status_code == 200, notice.text
    peer_manager = value(company, "SELECT manager_id FROM app.employees WHERE id = %s", peer)

    hired = await api.post(f"{V1}/people", headers=hr, json=hire(company, manager_id=priya))
    moved = await api.post(
        f"{V1}/people/{peer}/transfer",
        headers=hr,
        json={"effective_from": today.isoformat(), "manager_id": priya, "reason": "Team change"},
    )

    for response in (hired, moved):
        assert (response.status_code, problem_type(response)) == (422, "validation-failed")
        (error,) = response.json()["errors"]
        assert error["pointer"] == "/body/manager_id"
        assert f"last day {last_day.isoformat()}" in error["detail"]
    reports = "SELECT count(*) FROM app.employees WHERE manager_id = %s"
    assert value(company, reports, priya) == 0
    assert value(company, "SELECT manager_id FROM app.employees WHERE id = %s", peer) == (
        peer_manager
    )


async def test_a_transfer_that_changes_nothing_is_refused(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    same = {
        "effective_from": company_app.state.clock.today().isoformat(),
        "department_id": department_id(company, "ENG"),
        "manager_id": persona_id(company, Persona.ARJUN),
        "reason": "No change",
    }

    response = await api.post(f"{V1}/people/{priya}/transfer", headers=hr, json=same)

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")


@pytest.mark.parametrize("new_manager", [Persona.PRIYA, Persona.ARJUN])
async def test_a_manager_cannot_report_to_themselves_or_their_own_team(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI, new_manager: Persona
) -> None:
    hr = await sign_in_as(api, "meera")
    arjun = persona_id(company, Persona.ARJUN)
    move = {
        "effective_from": company_app.state.clock.today().isoformat(),
        "manager_id": persona_id(company, new_manager),
        "reason": "Reorganisation",
    }

    response = await api.post(f"{V1}/people/{arjun}/transfer", headers=hr, json=move)

    assert (response.status_code, problem_type(response)) == (422, "reporting-cycle")
    assert response.json()["errors"][0]["pointer"] == "/body/manager_id"


async def test_two_moves_that_together_make_a_cycle_cannot_both_succeed(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # Each move is fine on its own; run together, the second must be refused (by the service
    # check or, when both passed it, by the database's own check at the write).
    hr = await sign_in_as(api, "meera")
    priya, peer = persona_id(company, Persona.PRIYA), a_peer_of_priya(company)
    today = company_app.state.clock.today().isoformat()

    def move(person: str, manager: str) -> Any:
        body = {"effective_from": today, "manager_id": manager, "reason": "Reorganisation"}
        return api.post(f"{V1}/people/{person}/transfer", headers=hr, json=body)

    first, second = await asyncio.gather(move(priya, peer), move(peer, priya))

    statuses = sorted([first.status_code, second.status_code])
    assert statuses == [200, 422]
    refused = first if first.status_code == 422 else second
    assert problem_type(refused) == "reporting-cycle"
    cycle = rows(
        company,
        "SELECT 1 FROM app.reporting_closure a JOIN app.reporting_closure b "
        "ON a.ancestor_id = b.descendant_id AND a.descendant_id = b.ancestor_id "
        "WHERE a.depth > 0",
    )
    assert cycle == []


async def test_the_database_refuses_a_cycle_that_the_service_check_missed(
    api: httpx.AsyncClient,
    company: Database,
    company_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Moves of unrelated people can each pass the service check and together close a loop. The
    # database's check is then the last line, and its refusal must still read as a cycle.
    async def sees_no_team(*_: object) -> bool:
        return False

    monkeypatch.setattr(org_service, "in_subtree", sees_no_team)
    hr = await sign_in_as(api, "meera")
    arjun = persona_id(company, Persona.ARJUN)
    state = "SELECT manager_id, version FROM app.employees WHERE id = %s"
    before = rows(company, state, arjun)
    move = {
        "effective_from": company_app.state.clock.today().isoformat(),
        "manager_id": persona_id(company, Persona.PRIYA),
        "reason": "Reorganisation",
    }

    response = await api.post(f"{V1}/people/{arjun}/transfer", headers=hr, json=move)

    assert (response.status_code, problem_type(response)) == (422, "reporting-cycle")
    assert response.json()["detail"].startswith("Another change made this a reporting cycle")
    assert rows(company, state, arjun) == before


async def test_transfers_to_managers_or_teams_that_do_not_exist_are_refused(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    leaver = str(value(company, "SELECT id FROM app.employees WHERE status = 'exited' LIMIT 1"))
    today = company_app.state.clock.today().isoformat()

    for field, target in [
        ("manager_id", str(uuid.uuid4())),
        ("manager_id", leaver),
        ("department_id", str(uuid.uuid4())),
        ("location_id", str(uuid.uuid4())),
    ]:
        response = await api.post(
            f"{V1}/people/{priya}/transfer",
            headers=hr,
            json={"effective_from": today, field: target, "reason": "Reorganisation"},
        )
        assert response.status_code == 422, (field, response.text)
        assert response.json()["errors"][0]["pointer"] == f"/body/{field}"


async def test_people_who_have_left_cannot_be_transferred(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    leaver = str(value(company, "SELECT id FROM app.employees WHERE status = 'exited' LIMIT 1"))

    response = await api.post(
        f"{V1}/people/{leaver}/transfer",
        headers=hr,
        json={
            "effective_from": company_app.state.clock.today().isoformat(),
            "title": "Returner",
            "reason": "Rehire",
        },
    )

    assert (response.status_code, problem_type(response)) == (409, "conflict")


async def test_a_retried_transfer_with_the_same_key_moves_once(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera") | {"Idempotency-Key": secrets.token_urlsafe(8)}
    priya = persona_id(company, Persona.PRIYA)
    move = {
        "effective_from": company_app.state.clock.today().isoformat(),
        "location_id": location_id(company, "Gurugram"),
        "reason": "Relocation",
    }

    first = await api.post(f"{V1}/people/{priya}/transfer", headers=hr, json=move)
    retry = await api.post(f"{V1}/people/{priya}/transfer", headers=hr, json=move)

    assert (first.status_code, retry.status_code) == (200, 200)
    assert retry.json() == first.json()
    assert retry.headers["idempotent-replayed"] == "true"
    moves = "SELECT count(*) FROM app.job_history WHERE employee_id = %s AND reason = 'transfer'"
    assert value(company, moves, priya) == 1


async def test_a_transfer_of_an_unknown_person_is_not_found(
    api: httpx.AsyncClient, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(
        f"{V1}/people/{uuid.uuid4()}/transfer",
        headers=hr,
        json={
            "effective_from": company_app.state.clock.today().isoformat(),
            "title": "X",
            "reason": "Y",
        },
    )

    assert response.status_code == 404


# Exits.


async def test_a_future_exit_puts_someone_on_notice(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    last_day = company_app.state.clock.today() + timedelta(days=30)

    response = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": last_day.isoformat(), "reason": "Moving abroad"},
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["exit_date"]) == ("notice", last_day.isoformat())
    assert response.headers["etag"] == f'"{body["version"]}"'
    action, _, after, _ = last_audit(company, priya)
    assert action == "employee.exited"
    assert after == {
        "exit_date": last_day.isoformat(),
        "status": "notice",
        "reason": "Moving abroad",
    }
    assert rows(
        company,
        "SELECT effective_from FROM app.job_history WHERE employee_id = %s AND reason = 'exit'",
        priya,
    ) == [(last_day,)]
    again = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": last_day.isoformat(), "reason": "Moving abroad"},
    )
    assert (again.status_code, problem_type(again)) == (409, "conflict")


async def test_an_exit_dated_today_keeps_the_person_on_notice_through_the_day(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # A leaver works the whole last working day; the nightly exits job completes the exit after.
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    session = await persona_session(api, "priya")

    response = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": company_app.state.clock.today().isoformat(), "reason": "Resigned"},
    )

    assert response.json()["status"] == "notice"
    assert priya in ids(await every_card(api, hr, limit=100))
    assert user_of(company, priya)[2] is True
    assert (await refresh(api, session)).status_code == 200


async def test_an_exit_dated_before_today_takes_effect_at_once(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    yesterday = company_app.state.clock.today() - timedelta(days=1)

    response = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": yesterday.isoformat(), "reason": "Resigned"},
    )

    assert response.json()["status"] == "exited"
    assert priya not in ids(await every_card(api, hr, limit=100))
    assert priya in ids(await every_card(api, hr, status="exited"))


async def test_an_exit_that_takes_effect_ends_the_persons_sign_in(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    session = await persona_session(api, "priya")
    yesterday = company_app.state.clock.today() - timedelta(days=1)

    response = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": yesterday.isoformat(), "reason": "Resigned"},
    )

    assert response.status_code == 200, response.text
    user_id, _, is_active = user_of(company, priya)
    assert is_active is False
    assert revoked_reasons(company, user_id) == ["deactivated"]
    assert (await refresh(api, session)).status_code == 401
    assert (await api.post(f"{V1}/auth/persona", json={"persona": "priya"})).status_code == 404
    action, before, after, actor = last_audit(company, str(user_id))
    assert (action, before, after) == ("user.updated", {"is_active": True}, {"is_active": False})
    assert actor == user_id_of(company, Persona.MEERA)


async def test_someone_on_notice_keeps_signing_in_until_they_leave(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    session = await persona_session(api, "priya")
    last_day = company_app.state.clock.today() + timedelta(days=30)

    response = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": last_day.isoformat(), "reason": "Moving abroad"},
    )

    assert response.json()["status"] == "notice"
    assert user_of(company, priya)[2] is True
    assert (await refresh(api, session)).status_code == 200
    assert audit_count(company, "user.updated") == 0


async def test_an_exit_of_someone_without_a_user_changes_no_user(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    today = company_app.state.clock.today()
    joined = (today - timedelta(days=60)).isoformat()
    created = await api.post(
        f"{V1}/people",
        headers=hr,
        json=hire(company, create_user=False, manager_id=None, join_date=joined),
    )

    response = await api.post(
        f"{V1}/people/{created.json()['id']}/exit",
        headers=hr,
        json={"exit_date": (today - timedelta(days=1)).isoformat(), "reason": "Contract ended"},
    )

    assert response.json()["status"] == "exited"
    assert audit_count(company, "user.updated") == 0


async def test_the_last_active_admin_cannot_leave_until_there_is_another(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # An exit that takes effect deactivates the user, and somebody must still manage users.
    hr = await sign_in_as(api, "meera")
    kabir = persona_id(company, Persona.KABIR)
    yesterday = company_app.state.clock.today() - timedelta(days=1)
    leaving = {"exit_date": yesterday.isoformat(), "reason": "Resigned"}

    refused = await api.post(f"{V1}/people/{kabir}/exit", headers=hr, json=leaving)

    assert (refused.status_code, problem_type(refused)) == (409, "last-admin")
    assert value(company, "SELECT status FROM app.employees WHERE id = %s", kabir) == "active"
    assert user_of(company, kabir)[2] is True
    admin = await sign_in_as(api, "kabir")
    priya_user, version = rows(
        company, "SELECT id, version FROM app.users WHERE email = %s", PERSONA_EMAILS[Persona.PRIYA]
    )[0]
    promoted = await api.patch(
        f"{V1}/admin/users/{priya_user}",
        headers=admin | {"If-Match": f'"{version}"'},
        json={"role": "admin"},
    )
    assert promoted.status_code == 200, promoted.text

    accepted = await api.post(f"{V1}/people/{kabir}/exit", headers=hr, json=leaving)

    assert accepted.status_code == 200, accepted.text
    assert user_of(company, kabir)[2] is False


async def test_an_exit_cannot_be_dated_before_the_last_job_change(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    joined, last_change = rows(
        company,
        "SELECT e.join_date, max(h.effective_from) FROM app.employees e "
        "JOIN app.job_history h ON h.employee_id = e.id WHERE e.id = %s GROUP BY e.join_date",
        priya,
    )[0]
    assert joined < last_change

    refused = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": (last_change - timedelta(days=1)).isoformat(), "reason": "Typo"},
    )
    accepted = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": last_change.isoformat(), "reason": "Resigned"},
    )

    assert (refused.status_code, problem_type(refused)) == (422, "validation-failed")
    (error,) = refused.json()["errors"]
    assert error["pointer"] == "/body/exit_date"
    assert error["detail"] == (
        f"The exit date must be on or after {last_change.isoformat()}, the last job change."
    )
    assert accepted.status_code == 200, accepted.text


async def test_someone_with_direct_reports_cannot_leave(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    arjun = persona_id(company, Persona.ARJUN)

    response = await api.post(
        f"{V1}/people/{arjun}/exit",
        headers=hr,
        json={"exit_date": company_app.state.clock.today().isoformat(), "reason": "Resigned"},
    )

    assert (response.status_code, problem_type(response)) == (409, "has-direct-reports")
    assert "people still report to this person" in response.json()["detail"]
    status = "SELECT status FROM app.employees WHERE id = %s"
    assert value(company, status, arjun) == "active"


async def test_a_department_head_cannot_leave_until_the_department_has_a_new_head(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    created = await api.post(
        f"{V1}/departments",
        headers=hr,
        json={"name": "Developer Relations", "code": "DRL", "head_employee_id": priya, "hue": 2},
    )
    assert created.status_code == 201, created.text

    response = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": company_app.state.clock.today().isoformat(), "reason": "Resigned"},
    )

    assert (response.status_code, problem_type(response)) == (409, "heads-department")
    assert "Developer Relations" in response.json()["detail"]
    status = "SELECT status FROM app.employees WHERE id = %s"
    assert value(company, status, priya) == "active"


async def test_an_exit_before_joining_is_refused(api: httpx.AsyncClient, company: Database) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    joined: date = value(company, "SELECT join_date FROM app.employees WHERE id = %s", priya)

    response = await api.post(
        f"{V1}/people/{priya}/exit",
        headers=hr,
        json={"exit_date": (joined - timedelta(days=1)).isoformat(), "reason": "Typo"},
    )

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")
    assert response.json()["errors"][0]["pointer"] == "/body/exit_date"


async def test_an_exit_of_an_unknown_person_is_not_found(api: httpx.AsyncClient) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(
        f"{V1}/people/{uuid.uuid4()}/exit",
        headers=hr,
        json={"exit_date": "2026-10-26", "reason": "Resigned"},
    )

    assert response.status_code == 404


# Private records.


async def test_a_private_record_is_seen_by_the_person_their_managers_hr_and_admins(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    priya = persona_id(company, Persona.PRIYA)
    skip_level = str(
        value(
            company,
            "SELECT ancestor_id FROM app.reporting_closure WHERE descendant_id = %s AND depth = 2",
            priya,
        )
    )
    allowed = [await sign_in_as(api, p) for p in ("priya", "arjun", "meera", "rohan", "kabir")]
    allowed.append(headers_of(company_app, company, skip_level))
    refused = [headers_of(company_app, company, a_peer_of_priya(company))]

    for headers in allowed:
        response = await api.get(f"{V1}/people/{priya}/private", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["employee_id"] == priya
        assert response.headers["etag"] == f'"{response.json()["version"]}"'
    for headers in refused:
        response = await api.get(f"{V1}/people/{priya}/private", headers=headers)
        assert (response.status_code, problem_type(response)) == (403, "forbidden")


async def test_nobody_sees_the_private_record_of_someone_above_them(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")

    response = await api.get(
        f"{V1}/people/{persona_id(company, Persona.ARJUN)}/private", headers=headers
    )
    missing = await api.get(f"{V1}/people/{uuid.uuid4()}/private", headers=headers)

    assert response.status_code == 403
    assert missing.status_code == 404


async def test_people_change_their_own_contact_details_with_if_match(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")
    priya = persona_id(company, Persona.PRIYA)
    read = await api.get(f"{V1}/people/{priya}/private", headers=headers)
    address = {
        "line1": "12, Lake View Road",
        "line2": None,
        "city": "Bengaluru",
        "state": "Karnataka",
        "postal_code": "560001",
        "country": "India",
    }
    change = {"phone": "+91 55555 12345", "address": address}

    missing = await api.patch(f"{V1}/me/private", headers=headers, json=change)
    stale = await api.patch(f"{V1}/me/private", headers=headers | {"If-Match": '"99"'}, json=change)
    updated = await api.patch(
        f"{V1}/me/private", headers=headers | {"If-Match": read.headers["etag"]}, json=change
    )

    assert missing.status_code == 428
    assert stale.status_code == 412
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert (body["phone"], body["address"]) == ("+91 55555 12345", address)
    assert body["version"] == read.json()["version"] + 1
    assert body["emergency"] == read.json()["emergency"]
    action, before, after, actor = last_audit(company, priya)
    assert action == "employee_private.updated"
    assert set(before) == set(after) == {"phone", "address"}
    assert actor == user_id_of(company, Persona.PRIYA)
    cleared = await api.patch(
        f"{V1}/me/private",
        headers=headers | {"If-Match": updated.headers["etag"]},
        json={"phone": None},
    )
    assert cleared.json()["phone"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"phone": "call me"},
        {"address": {"line1": "Somewhere"}},
        {"emergency": {"name": "A", "relationship": "Friend", "phone": "12"}},
    ],
)
async def test_invalid_contact_details_are_refused(
    api: httpx.AsyncClient, change: dict[str, Any]
) -> None:
    headers = await sign_in_as(api, "priya")

    response = await api.patch(
        f"{V1}/me/private", headers=headers | {"If-Match": '"1"'}, json=change
    )

    assert response.status_code == 422


async def test_people_change_only_their_contact_details(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")
    priya = persona_id(company, Persona.PRIYA)
    read = await api.get(f"{V1}/people/{priya}/private", headers=headers)

    response = await api.patch(
        f"{V1}/me/private",
        headers=headers | {"If-Match": read.headers["etag"]},
        json={"personal_email": "someone.else@example.com", "bank_masked": "XXXX0000"},
    )

    assert response.status_code == 200
    assert response.json() == read.json()


async def test_a_user_without_an_employee_record_has_no_private_record(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # Users need not be employees (a service account, say): they see nobody's private record.
    headers = bearer(
        company_app, Principal(user_id=uuid.uuid4(), employee_id=None, role=Role.EMPLOYEE)
    )
    priya = persona_id(company, Persona.PRIYA)

    other = await api.get(f"{V1}/people/{priya}/private", headers=headers)
    own = await api.patch(f"{V1}/me/private", headers=headers | {"If-Match": '"1"'}, json={})

    assert other.status_code == 403
    assert (own.status_code, problem_type(own)) == (404, "not-found")


async def test_a_missing_private_record_is_not_found(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")
    priya = persona_id(company, Persona.PRIYA)
    rows(
        company,
        "DELETE FROM app.employee_private WHERE employee_id = %s RETURNING employee_id",
        priya,
    )

    read = await api.get(f"{V1}/people/{priya}/private", headers=headers)
    change = await api.patch(
        f"{V1}/me/private", headers=headers | {"If-Match": '"1"'}, json={"phone": None}
    )

    assert (read.status_code, change.status_code) == (404, 404)


# Pay.


async def test_pay_is_seen_by_the_person_and_hr(api: httpx.AsyncClient, company: Database) -> None:
    priya = persona_id(company, Persona.PRIYA)

    for persona in ("priya", "meera", "rohan"):
        headers = await sign_in_as(api, persona)
        response = await api.get(f"{V1}/people/{priya}/compensation", headers=headers)
        assert response.status_code == 200
        revisions = response.json()
        dates = [revision["effective_from"] for revision in revisions]
        assert dates == sorted(dates, reverse=True)
        assert len(revisions) == value(
            company, "SELECT count(*) FROM app.compensations WHERE employee_id = %s", priya
        )
        assert all(isinstance(revision["annual_ctc"], str) for revision in revisions)


async def test_managers_and_peers_never_see_pay(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    priya = persona_id(company, Persona.PRIYA)
    for headers in (
        await sign_in_as(api, "arjun"),
        headers_of(company_app, company, a_peer_of_priya(company)),
    ):
        response = await api.get(f"{V1}/people/{priya}/compensation", headers=headers)
        assert (response.status_code, problem_type(response)) == (403, "forbidden")


async def test_admins_read_other_peoples_pay_only_with_an_audited_reason(
    api: httpx.AsyncClient, company: Database
) -> None:
    admin = await sign_in_as(api, "kabir")
    priya = persona_id(company, Persona.PRIYA)
    url = f"{V1}/people/{priya}/compensation"
    reason = "Payroll incident 4711: checking the April revision"

    without = await api.get(url, headers=admin)
    too_short = await api.get(url, headers=admin, params={"break_glass_reason": "because"})
    too_long = await api.get(url, headers=admin, params={"break_glass_reason": "x" * 201})
    with_reason = await api.get(url, headers=admin, params={"break_glass_reason": reason})

    assert (without.status_code, problem_type(without)) == (403, "forbidden")
    assert "break_glass_reason" in without.json()["detail"]
    assert (too_short.status_code, too_long.status_code) == (422, 422)
    assert with_reason.status_code == 200
    assert with_reason.json()
    action, _, after, actor = last_audit(company, priya)
    assert (action, after) == ("compensation.break_glass_read", {"reason": reason})
    assert actor == user_id_of(company, Persona.KABIR)
    assert audit_count(company, "compensation.break_glass_read") == 1


@pytest.mark.parametrize("blank", [" " * 10, "\t\n" * 6, "   too short   "])
async def test_a_break_glass_reason_needs_ten_characters_of_real_text(
    api: httpx.AsyncClient, company: Database, blank: str
) -> None:
    admin = await sign_in_as(api, "kabir")
    url = f"{V1}/people/{persona_id(company, Persona.PRIYA)}/compensation"

    response = await api.get(url, headers=admin, params={"break_glass_reason": blank})

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")
    assert audit_count(company, "compensation.break_glass_read") == 0


async def test_a_break_glass_reason_is_audited_without_surrounding_spaces(
    api: httpx.AsyncClient, company: Database
) -> None:
    admin = await sign_in_as(api, "kabir")
    priya = persona_id(company, Persona.PRIYA)
    reason = "Payroll incident 4711: checking the April revision"

    response = await api.get(
        f"{V1}/people/{priya}/compensation",
        headers=admin,
        params={"break_glass_reason": f"  {reason}\n"},
    )

    assert response.status_code == 200
    assert last_audit(company, priya)[2] == {"reason": reason}


async def test_admins_read_their_own_pay_without_a_reason(
    api: httpx.AsyncClient, company: Database
) -> None:
    admin = await sign_in_as(api, "kabir")

    response = await api.get(
        f"{V1}/people/{persona_id(company, Persona.KABIR)}/compensation", headers=admin
    )

    assert response.status_code == 200
    assert response.json()
    assert audit_count(company, "compensation.break_glass_read") == 0


async def test_pay_of_an_unknown_person_is_not_found(api: httpx.AsyncClient) -> None:
    headers = await sign_in_as(api, "meera")

    response = await api.get(f"{V1}/people/{uuid.uuid4()}/compensation", headers=headers)

    assert response.status_code == 404


# Timelines.


async def test_a_timeline_shows_the_changes_about_a_person_newest_first(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # Signing in is audited too (about Priya's user), so everyone signs in before the changes.
    readers = [await sign_in_as(api, persona) for persona in ("priya", "meera", "kabir")]
    hr = readers[1]
    priya = persona_id(company, Persona.PRIYA)
    url = f"{V1}/people/{priya}"
    etag = (await api.get(url, headers=hr)).headers["etag"]
    retitled = await api.patch(url, headers=hr | {"If-Match": etag}, json={"title": "Engineer"})
    company_app.state.clock.advance(timedelta(minutes=5))
    await api.patch(url, headers=hr | {"If-Match": retitled.headers["etag"]}, json={"grade": "L4"})

    for headers in readers:
        first = await api.get(f"{url}/timeline", headers=headers, params={"limit": 1})
        second = await api.get(
            f"{url}/timeline",
            headers=headers,
            params={"limit": 1, "cursor": first.json()["next_cursor"]},
        )
        assert first.status_code == 200, first.text
        (newest,) = first.json()["items"]
        (older,) = second.json()["items"]
        assert (newest["action"], newest["after"]) == ("employee.updated", {"grade": "L4"})
        assert (older["action"], older["after"]) == ("employee.updated", {"title": "Engineer"})
        assert newest["actor"]["name"] == "Meera Iyer"
        assert newest["seq"] > older["seq"]


async def test_the_timeline_of_someone_without_a_user_shows_their_record(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    hired = await api.post(f"{V1}/people", headers=hr, json=hire(company, create_user=False))

    response = await api.get(f"{V1}/people/{hired.json()['id']}/timeline", headers=hr)

    assert [event["action"] for event in response.json()["items"]] == ["employee.created"]


async def test_managers_and_peers_do_not_see_a_timeline(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    priya = persona_id(company, Persona.PRIYA)
    for headers in (
        await sign_in_as(api, "arjun"),
        headers_of(company_app, company, a_peer_of_priya(company)),
    ):
        response = await api.get(f"{V1}/people/{priya}/timeline", headers=headers)
        assert response.status_code == 403


async def test_a_timeline_of_an_unknown_person_is_not_found(api: httpx.AsyncClient) -> None:
    headers = await sign_in_as(api, "meera")

    response = await api.get(f"{V1}/people/{uuid.uuid4()}/timeline", headers=headers)

    assert response.status_code == 404
