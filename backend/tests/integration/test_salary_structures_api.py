"""Salary structures through the API: HR makes and edits them; one of them is the default.

The structures here are made by the tests themselves, under names the demo data does not use.
"""

from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest

from testkit.databases import Database, fetch_all
from verve.modules.identity.schemas import Persona

type SignIn = Callable[[Persona], dict[str, str]]

STRUCTURES: Final = "/api/v1/payroll/structures"
PROBLEM: Final = "urn:verve:problem:"


def structure(name: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "basic_pct": "0.4000", "hra_pct_of_basic": "0.5000"} | extra


async def create(
    api: httpx.AsyncClient, headers: dict[str, str], body: dict[str, Any]
) -> dict[str, Any]:
    response = await api.post(STRUCTURES, json=body, headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def edit(
    api: httpx.AsyncClient, headers: dict[str, str], current: dict[str, Any], **changes: Any
) -> httpx.Response:
    return await api.patch(
        f"{STRUCTURES}/{current['id']}",
        json=changes,
        headers=headers | {"If-Match": f'"{current["version"]}"'},
    )


async def listed(api: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    response = await api.get(STRUCTURES, headers=headers)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()
    return items


def defaults(owner_url: str) -> list[str]:
    rows = fetch_all(owner_url, "SELECT name FROM app.salary_structures WHERE is_default")
    return [name for (name,) in rows]


async def test_hr_creates_a_structure(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    response = await api.post(
        STRUCTURES,
        json=structure("Field staff", employer_pf_in_ctc=False),
        headers=as_(Persona.MEERA) | {"Idempotency-Key": "field-staff"},
    )
    replayed = await api.post(
        STRUCTURES,
        json=structure("Field staff", employer_pf_in_ctc=False),
        headers=as_(Persona.MEERA) | {"Idempotency-Key": "field-staff"},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert response.headers["etag"] == f'"{body["version"]}"'
    assert body["name"] == "Field staff"
    assert (body["basic_pct"], body["hra_pct_of_basic"]) == ("0.4000", "0.5000")
    assert (body["employer_pf_in_ctc"], body["is_default"], body["active"]) == (
        False,
        False,
        True,
    )
    assert replayed.json() == body
    ((action, after),) = fetch_all(
        company.owner_url,
        "SELECT action, after FROM audit.audit_log WHERE entity_id = %s",
        (body["id"],),
    )
    assert action == "salary_structure.created"
    assert after["name"] == "Field staff"


async def test_names_are_unique(api: httpx.AsyncClient, as_: SignIn) -> None:
    await create(api, as_(Persona.MEERA), structure("Sales"))

    again = await api.post(STRUCTURES, json=structure("Sales"), headers=as_(Persona.ROHAN))

    assert again.status_code == 409, again.text


@pytest.mark.parametrize(
    ("basic", "hra"),
    [("0.7000", "0.5000"), ("1.0000", "0.0000"), ("0.5000", "1.0000")],
)
async def test_basic_and_hra_leave_room_for_the_special_allowance(
    api: httpx.AsyncClient, as_: SignIn, basic: str, hra: str
) -> None:
    response = await api.post(
        STRUCTURES,
        json=structure("Too much basic", basic_pct=basic, hra_pct_of_basic=hra),
        headers=as_(Persona.MEERA),
    )

    assert response.status_code == 422, response.text
    assert response.json()["type"] == PROBLEM + "structure-invalid"


async def test_one_structure_is_the_default(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    first = await create(api, as_(Persona.MEERA), structure("Default one", is_default=True))
    second = await create(api, as_(Persona.MEERA), structure("Default two", is_default=True))
    first = next(
        item for item in await listed(api, as_(Persona.MEERA)) if item["id"] == first["id"]
    )

    back = await edit(api, as_(Persona.ROHAN), first, is_default=True)

    assert defaults(company.owner_url) == ["Default one"]
    assert back.status_code == 200, back.text
    items = await listed(api, as_(Persona.ROHAN))
    assert items[0]["id"] == first["id"]
    assert [item["is_default"] for item in items].count(True) == 1
    assert second["is_default"] is True


async def test_the_default_stays_the_default_and_active(
    api: httpx.AsyncClient, as_: SignIn
) -> None:
    default = await create(api, as_(Persona.MEERA), structure("The default", is_default=True))

    not_default = await edit(api, as_(Persona.MEERA), default, is_default=False)
    inactive = await edit(api, as_(Persona.MEERA), default, active=False)

    for response in (not_default, inactive):
        assert response.status_code == 422, response.text
        assert response.json()["type"] == PROBLEM + "structure-invalid"


async def test_an_edit_changes_only_what_was_sent_and_needs_the_version_read(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    created = await create(api, as_(Persona.MEERA), structure("Interns"))

    renamed = await edit(api, as_(Persona.MEERA), created, name="Interns 2026", active=False)
    stale = await edit(api, as_(Persona.MEERA), created, name="Interns again")
    missing = await api.patch(
        f"{STRUCTURES}/{created['id']}", json={"name": "No version"}, headers=as_(Persona.MEERA)
    )
    unchanged = await edit(api, as_(Persona.MEERA), renamed.json(), name="Interns 2026")

    assert renamed.status_code == 200, renamed.text
    body = renamed.json()
    assert (body["name"], body["active"], body["basic_pct"]) == ("Interns 2026", False, "0.4000")
    assert body["version"] == created["version"] + 1
    assert renamed.headers["etag"] == f'"{body["version"]}"'
    assert stale.status_code == 412
    assert missing.status_code == 428
    assert unchanged.status_code == 200
    assert unchanged.json()["version"] == body["version"]
    ((before, after),) = fetch_all(
        company.owner_url,
        "SELECT before, after FROM audit.audit_log WHERE entity_id = %s "
        "AND action = 'salary_structure.updated'",
        (created["id"],),
    )
    assert before == {"name": "Interns", "active": True}
    assert after == {"name": "Interns 2026", "active": False}


async def test_structures_are_hrs(api: httpx.AsyncClient, as_: SignIn) -> None:
    for persona in (Persona.PRIYA, Persona.ARJUN, Persona.KABIR):
        response = await api.get(STRUCTURES, headers=as_(persona))
        assert response.status_code == 403, persona
