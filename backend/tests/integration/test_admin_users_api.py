"""The admin's user list, role changes, deactivation and session revocation, through the API."""

import asyncio
import uuid
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import sign_in_as
from testkit.databases import Database, fetch_all
from testkit.locks import change_in_progress, until_waiting_or_done
from testkit.rls import persona_principals
from verve.core.permissions import permissions_for
from verve.core.security import Role
from verve.modules.identity import users
from verve.modules.identity.schemas import AdminUserUpdate, Persona

V: Final = "/api/v1"
USERS: Final = f"{V}/admin/users"
PRIYA: Final = "priya.nair@example.com"
ARJUN: Final = "arjun.mehta@example.com"
KABIR: Final = "kabir.shah@example.com"
NO_LONGER_ADMIN: Final = "You are no longer an active admin. Sign in again."


async def find_user(api: httpx.AsyncClient, admin: dict[str, str], email: str) -> dict[str, Any]:
    response = await api.get(USERS, headers=admin, params={"q": email})
    assert response.status_code == 200, response.text
    (user,) = [item for item in response.json()["items"] if item["email"] == email]
    return user


async def persona(api: httpx.AsyncClient, name: str) -> dict[str, Any]:
    response = await api.post(f"{V}/auth/persona", json={"persona": name})
    assert response.status_code == 200, response.text
    tokens: dict[str, Any] = response.json()
    return tokens


async def refresh(api: httpx.AsyncClient, tokens: dict[str, Any]) -> httpx.Response:
    return await api.post(f"{V}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})


async def patch_user(
    api: httpx.AsyncClient,
    admin: dict[str, str],
    user: dict[str, Any],
    body: dict[str, Any],
    version: int | None = None,
) -> httpx.Response:
    if_match = {"If-Match": f'"{user["version"] if version is None else version}"'}
    return await api.patch(f"{USERS}/{user['id']}", headers=admin | if_match, json=body)


def audit_rows(company: Database, action: str) -> list[tuple[Any, ...]]:
    return fetch_all(
        company.owner_url,
        "SELECT actor_user_id, entity_id, before, after FROM audit.audit_log "
        "WHERE action = %s ORDER BY seq",
        (action,),
    )


def problem_type(response: httpx.Response) -> str:
    return str(response.json()["type"]).removeprefix("urn:verve:problem:")


def active_admins(company: Database) -> list[str]:
    rows = fetch_all(
        company.owner_url,
        "SELECT email::text FROM app.users WHERE role = 'admin' AND is_active ORDER BY email",
    )
    return [email for (email,) in rows]


async def make_priya_an_admin(api: httpx.AsyncClient, kabir: dict[str, str]) -> None:
    priya = await find_user(api, kabir, PRIYA)
    response = await patch_user(api, kabir, priya, {"role": "admin"})
    assert response.status_code == 200, response.text


def revoked_reasons(company: Database, user_id: str) -> list[str | None]:
    rows = fetch_all(
        company.owner_url,
        "SELECT revoked_reason FROM app.refresh_tokens WHERE user_id = %s ORDER BY issued_at, id",
        (uuid.UUID(user_id),),
    )
    return [reason for (reason,) in rows]


@pytest.fixture
async def kabir(api: httpx.AsyncClient) -> dict[str, str]:
    return await sign_in_as(api, "kabir")


async def test_the_user_list_pages_through_every_user_once(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database
) -> None:
    emails: list[str] = []
    cursor = None
    pages = 0
    while True:
        params: dict[str, Any] = {"limit": 40} | ({"cursor": cursor} if cursor else {})
        response = await api.get(USERS, headers=kabir, params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        assert len(page["items"]) <= 40
        emails += [item["email"] for item in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break

    # The database's collation decides the order, as it does for every listing.
    expected = [
        email
        for (email,) in fetch_all(
            company.owner_url, "SELECT email FROM app.users ORDER BY lower(email::text), id"
        )
    ]
    assert emails == expected
    assert len(set(emails)) == len(emails)
    assert pages == -(-len(expected) // 40)


async def test_each_user_shows_their_employee_card_and_version(
    api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    user = await find_user(api, kabir, PRIYA)

    assert user["role"] == "employee"
    assert user["is_active"] is True
    assert user["employee"]["name"] == "Priya Nair"
    assert user["version"] >= 1
    # Kabir signed in a moment ago; Priya never has.
    assert (await find_user(api, kabir, KABIR))["last_login_at"].startswith("2026-10-26T04:30:00.")
    assert user["last_login_at"] is None


async def test_the_user_list_filters_by_role_and_text(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database
) -> None:
    hr = (await api.get(USERS, headers=kabir, params={"role": "hr", "limit": 100})).json()
    by_name = (await api.get(USERS, headers=kabir, params={"q": "Kabir Shah"})).json()
    wildcard = (await api.get(USERS, headers=kabir, params={"q": "%"})).json()

    ((hr_count,),) = fetch_all(
        company.owner_url, "SELECT count(*) FROM app.users WHERE role = 'hr'"
    )
    assert len(hr["items"]) == hr_count
    assert {item["role"] for item in hr["items"]} == {"hr"}
    assert [item["email"] for item in by_name["items"]] == [KABIR]
    # LIKE wildcards in the search text are matched literally.
    assert wildcard["items"] == []


async def test_a_new_hire_appears_in_the_user_list_without_a_password(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    department = (await api.get(f"{V}/departments", headers=hr)).json()[0]
    location = (await api.get(f"{V}/locations", headers=hr)).json()[0]
    hire = {
        "first_name": "Ishaan",
        "last_name": "Verma",
        "work_email": "ishaan.verma@example.com",
        "title": "Analyst",
        "grade": "L2",
        "department_id": department["id"],
        "location_id": location["id"],
        "employment_type": "full_time",
        "join_date": "2026-10-26",
    }
    created = await api.post(f"{V}/people", headers=hr, json=hire)
    assert created.status_code == 201, created.text

    user = await find_user(api, kabir, "ishaan.verma@example.com")

    assert (user["role"], user["is_active"], user["last_login_at"]) == ("employee", True, None)
    assert user["employee"]["id"] == created.json()["id"]
    ((password_hash,),) = fetch_all(
        company.owner_url,
        "SELECT password_hash FROM app.users WHERE id = %s",
        (uuid.UUID(user["id"]),),
    )
    assert password_hash is None
    ((_, entity, _, after),) = audit_rows(company, "user.created")
    assert str(entity) == user["id"]
    assert after == {
        "email": "ishaan.verma@example.com",
        "role": "employee",
        "employee_id": created.json()["id"],
    }


@pytest.mark.parametrize("cursor", ["garbage", "eyJsIjoicGVvcGxlIn0"])
async def test_a_bad_cursor_is_refused(
    api: httpx.AsyncClient, kabir: dict[str, str], cursor: str
) -> None:
    response = await api.get(USERS, headers=kabir, params={"cursor": cursor})

    assert response.status_code == 400
    assert response.json()["type"] == "urn:verve:problem:invalid-cursor"


async def test_a_cursor_of_another_listing_is_refused(
    api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    people = (await api.get(f"{V}/people", headers=kabir, params={"limit": 1})).json()

    response = await api.get(USERS, headers=kabir, params={"cursor": people["next_cursor"]})

    assert response.status_code == 400


async def test_changing_a_role_needs_the_current_version(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database
) -> None:
    user = await find_user(api, kabir, PRIYA)
    version = user["version"]

    missing = await api.patch(f"{USERS}/{user['id']}", headers=kabir, json={"role": "manager"})
    stale = await patch_user(api, kabir, user, {"role": "manager"}, version=version + 5)
    changed = await patch_user(api, kabir, user, {"role": "manager"})
    replayed = await patch_user(api, kabir, user, {"role": "hr"})

    assert missing.status_code == 428
    assert stale.status_code == 412
    assert changed.status_code == 200, changed.text
    assert changed.headers["ETag"] == f'"{version + 1}"'
    assert changed.json()["role"] == "manager"
    assert changed.json()["version"] == version + 1
    assert replayed.status_code == 412
    kabir_id = (await find_user(api, kabir, KABIR))["id"]
    ((actor, entity, before, after),) = audit_rows(company, "user.updated")
    assert (str(actor), str(entity)) == (kabir_id, user["id"])
    assert (before, after) == ({"role": "employee"}, {"role": "manager"})


async def test_a_new_role_takes_effect_at_the_next_refresh(
    api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    priya = await persona(api, "priya")
    user = await find_user(api, kabir, PRIYA)
    assert (await patch_user(api, kabir, user, {"role": "manager"})).status_code == 200

    before = await api.get(
        f"{V}/auth/me", headers={"Authorization": f"Bearer {priya['access_token']}"}
    )
    refreshed = (await refresh(api, priya)).json()
    after = await api.get(
        f"{V}/auth/me", headers={"Authorization": f"Bearer {refreshed['access_token']}"}
    )

    assert before.json()["role"] == "employee"
    assert after.json()["role"] == "manager"
    assert after.json()["permissions"] == sorted(permissions_for(Role.MANAGER))


@pytest.mark.parametrize("body", [{"role": "hr"}, {"is_active": False}])
async def test_admins_cannot_demote_or_deactivate_themselves(
    api: httpx.AsyncClient, kabir: dict[str, str], body: dict[str, Any]
) -> None:
    # A second admin takes the last-admin rule out of the way, so only this rule refuses.
    await make_priya_an_admin(api, kabir)
    me = await find_user(api, kabir, KABIR)

    response = await patch_user(api, kabir, me, body)

    assert (response.status_code, problem_type(response)) == (409, "conflict")
    after = await find_user(api, kabir, KABIR)
    assert (after["role"], after["is_active"], after["version"]) == ("admin", True, me["version"])


@pytest.mark.parametrize("body", [{"role": "hr"}, {"is_active": False}])
async def test_the_last_active_admin_stays_an_active_admin(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database, body: dict[str, Any]
) -> None:
    me = await find_user(api, kabir, KABIR)

    response = await patch_user(api, kabir, me, body)

    assert (response.status_code, problem_type(response)) == (409, "last-admin")
    assert response.json()["title"] == "Last admin"
    assert active_admins(company) == [KABIR]
    assert not audit_rows(company, "user.updated")


@pytest.mark.parametrize("body", [{"role": "employee"}, {"is_active": False}])
async def test_an_admin_who_lost_the_role_cannot_use_the_rest_of_their_token(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database, body: dict[str, Any]
) -> None:
    # Access tokens are checked without the database and live for 15 minutes, so Priya's still
    # says admin after the change. Changing users must not take its word for it.
    await make_priya_an_admin(api, kabir)
    priya = await sign_in_as(api, "priya")
    demoted = await patch_user(api, kabir, await find_user(api, kabir, PRIYA), body)
    assert demoted.status_code == 200, demoted.text
    arjun = await find_user(api, kabir, ARJUN)

    patched = await patch_user(api, priya, arjun, {"role": "admin"})
    revoked = await api.post(f"{USERS}/{arjun['id']}/revoke-sessions", headers=priya)

    for response in (patched, revoked):
        assert (response.status_code, problem_type(response)) == (403, "forbidden")
        assert response.json()["detail"] == NO_LONGER_ADMIN
    assert await find_user(api, kabir, ARJUN) == arjun
    assert active_admins(company) == [KABIR]
    assert not audit_rows(company, "user.sessions_revoked")


async def test_two_admins_demoting_each_other_at_once_leave_one_admin(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database, company_app: FastAPI
) -> None:
    # Each demotion is fine on its own; together they would leave nobody to manage users. While
    # Kabir's demotion of Priya is in progress, Priya's of Kabir must wait, then find Priya's
    # admin role gone.
    await make_priya_an_admin(api, kabir)
    priya = await sign_in_as(api, "priya")
    priya_user, kabir_user = await find_user(api, kabir, PRIYA), await find_user(api, kabir, KABIR)
    kabir_principal = persona_principals(company.owner_url)[Persona.KABIR]
    demotion = AdminUserUpdate(role=Role.EMPLOYEE)

    async with change_in_progress(company, Persona.KABIR, company_app.state.clock) as session:
        await users.update_user(
            session,
            kabir_principal,
            uuid.UUID(priya_user["id"]),
            demotion,
            frozenset({priya_user["version"]}),
        )
        counter = asyncio.create_task(patch_user(api, priya, kabir_user, {"role": "employee"}))
        await until_waiting_or_done(company, counter)
    response = await counter

    assert (response.status_code, problem_type(response)) == (403, "forbidden")
    assert active_admins(company) == [KABIR]


async def test_a_change_that_changes_nothing_is_accepted_and_not_audited(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database
) -> None:
    me = await find_user(api, kabir, KABIR)

    response = await patch_user(api, kabir, me, {"role": "admin", "is_active": True})

    assert response.status_code == 200, response.text
    assert response.json()["version"] == me["version"]
    assert not audit_rows(company, "user.updated")


async def test_deactivating_a_user_ends_all_their_sessions(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database
) -> None:
    sessions = [await persona(api, "priya") for _ in range(2)]
    user = await find_user(api, kabir, PRIYA)

    response = await patch_user(api, kabir, user, {"is_active": False})

    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False
    assert [(await refresh(api, tokens)).status_code for tokens in sessions] == [401, 401]
    assert revoked_reasons(company, user["id"]) == ["deactivated", "deactivated"]
    me = await api.get(
        f"{V}/auth/me", headers={"Authorization": f"Bearer {sessions[0]['access_token']}"}
    )
    assert me.status_code == 401
    assert (await api.post(f"{V}/auth/persona", json={"persona": "priya"})).status_code == 404
    ((_, _, before, after),) = audit_rows(company, "user.updated")
    assert (before, after) == ({"is_active": True}, {"is_active": False})


async def test_a_reactivated_user_can_sign_in_again(
    api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    user = await find_user(api, kabir, PRIYA)
    deactivated = (await patch_user(api, kabir, user, {"is_active": False})).json()

    response = await patch_user(api, kabir, deactivated, {"is_active": True})

    assert response.status_code == 200, response.text
    assert (await api.post(f"{V}/auth/persona", json={"persona": "priya"})).status_code == 200


async def test_revoking_sessions_ends_every_session_of_the_user(
    api: httpx.AsyncClient, kabir: dict[str, str], company: Database
) -> None:
    sessions = [await persona(api, "priya") for _ in range(2)]
    user = await find_user(api, kabir, PRIYA)

    response = await api.post(f"{USERS}/{user['id']}/revoke-sessions", headers=kabir)

    assert response.status_code == 204
    assert [(await refresh(api, tokens)).status_code for tokens in sessions] == [401, 401]
    assert revoked_reasons(company, user["id"]) == ["admin", "admin"]
    ((_, entity, _, after),) = audit_rows(company, "user.sessions_revoked")
    assert str(entity) == user["id"]
    assert after == {"revoked_tokens": 2}
    # The user may sign in again; only the sessions ended.
    assert (await api.post(f"{V}/auth/persona", json={"persona": "priya"})).status_code == 200


async def test_unknown_users_are_not_found(api: httpx.AsyncClient, kabir: dict[str, str]) -> None:
    unknown = str(uuid.uuid4())

    patched = await api.patch(
        f"{USERS}/{unknown}", headers=kabir | {"If-Match": '"1"'}, json={"role": "hr"}
    )
    revoked = await api.post(f"{USERS}/{unknown}/revoke-sessions", headers=kabir)

    assert (patched.status_code, revoked.status_code) == (404, 404)


@pytest.mark.parametrize("body", [{"role": None}, {"is_active": None}, {"role": "root"}])
async def test_invalid_changes_are_refused(
    api: httpx.AsyncClient, kabir: dict[str, str], body: dict[str, Any]
) -> None:
    user = await find_user(api, kabir, PRIYA)

    response = await patch_user(api, kabir, user, body)

    assert response.status_code == 422


@pytest.mark.parametrize("name", ["priya", "arjun", "meera", "rohan"])
async def test_only_admins_manage_users(api: httpx.AsyncClient, name: str) -> None:
    headers = await sign_in_as(api, name)
    some_user = f"{USERS}/{uuid.uuid4()}"

    listed = await api.get(USERS, headers=headers)
    patched = await api.patch(
        some_user, headers=headers | {"If-Match": '"1"'}, json={"role": "admin"}
    )
    revoked = await api.post(f"{some_user}/revoke-sessions", headers=headers)

    assert (listed.status_code, patched.status_code, revoked.status_code) == (403, 403, 403)
    assert listed.json()["detail"] == "Your role does not grant admin.users."


async def test_user_administration_needs_a_signed_in_admin(api: httpx.AsyncClient) -> None:
    listed = await api.get(USERS)
    revoked = await api.post(f"{USERS}/{uuid.uuid4()}/revoke-sessions")

    assert (listed.status_code, revoked.status_code) == (401, 401)
