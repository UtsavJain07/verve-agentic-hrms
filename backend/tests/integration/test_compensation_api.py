"""Pay revisions through the API: HR records a new annual CTC from a date, on a structure.

The frozen clock reads Monday 26 October 2026, so a revision may start on 1 September 2026 at
the earliest. Priya joined about two years before that.
"""

import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest

from testkit.databases import Database, fetch_all
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

type SignIn = Callable[[Persona], dict[str, str]]

API: Final = "/api/v1"
PROBLEM: Final = "urn:verve:problem:"


def revision(effective_from: str, **extra: Any) -> dict[str, Any]:
    return {
        "effective_from": effective_from,
        "annual_ctc": "1850000.00",
        "reason": "Annual revision",
    } | extra


async def new_structure(
    api: httpx.AsyncClient, headers: dict[str, str], name: str, **extra: Any
) -> dict[str, Any]:
    response = await api.post(
        f"{API}/payroll/structures",
        json={"name": name, "basic_pct": "0.5000", "hra_pct_of_basic": "0.4000"} | extra,
        headers=headers,
    )
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def pay_path(person: Principal) -> str:
    return f"{API}/people/{person.employee_id}/compensation"


async def test_hr_records_a_pay_revision_on_a_structure(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    priya = people[Persona.PRIYA]
    engineers = await new_structure(api, as_(Persona.MEERA), "Engineering")

    response = await api.post(
        pay_path(priya),
        json=revision("2026-11-01", structure_id=engineers["id"]),
        headers=as_(Persona.MEERA) | {"Idempotency-Key": "priya-raise"},
    )
    replayed = await api.post(
        pay_path(priya),
        json=revision("2026-11-01", structure_id=engineers["id"]),
        headers=as_(Persona.MEERA) | {"Idempotency-Key": "priya-raise"},
    )
    history = await api.get(pay_path(priya), headers=as_(Persona.MEERA))

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["effective_from"] == "2026-11-01"
    assert body["annual_ctc"] == "1850000.00"
    assert body["structure"] == {"id": engineers["id"], "name": "Engineering"}
    assert replayed.json() == body
    assert history.status_code == 200, history.text
    (listed,) = [item for item in history.json() if item["id"] == body["id"]]
    assert listed["structure"] == {"id": engineers["id"], "name": "Engineering"}
    # Admins read the audit log, so it never holds the amount.
    ((after,),) = fetch_all(
        company.owner_url,
        "SELECT after FROM audit.audit_log WHERE action = 'compensation.created' "
        "AND entity_id = %s",
        (priya.employee_id,),
    )
    assert "annual_ctc" not in after
    assert after["structure_id"] == engineers["id"]


async def test_without_a_structure_the_default_applies(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal]
) -> None:
    response = await api.post(
        pay_path(people[Persona.ARJUN]), json=revision("2026-09-01"), headers=as_(Persona.ROHAN)
    )

    assert response.status_code == 201, response.text
    assert response.json()["structure"] is None


@pytest.mark.parametrize("effective_from", ["2026-08-31", "2020-01-01"])
async def test_a_revision_starts_in_the_previous_month_at_the_earliest(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal], effective_from: str
) -> None:
    response = await api.post(
        pay_path(people[Persona.PRIYA]),
        json=revision(effective_from),
        headers=as_(Persona.MEERA),
    )

    assert response.status_code == 422, response.text
    assert response.json()["type"] == PROBLEM + "compensation-date"


async def test_a_revision_never_starts_before_the_join_date(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    ((newcomer, joined),) = fetch_all(
        company.owner_url,
        "SELECT id, join_date FROM app.employees WHERE join_date > '2026-09-01' "
        "AND exit_date IS NULL ORDER BY join_date LIMIT 1",
    )

    response = await api.post(
        f"{API}/people/{newcomer}/compensation",
        json=revision("2026-09-01"),
        headers=as_(Persona.MEERA),
    )

    assert response.status_code == 422, response.text
    assert response.json()["type"] == PROBLEM + "compensation-date"
    assert joined.isoformat() > "2026-09-01"


async def test_one_revision_a_day(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal]
) -> None:
    first = await api.post(
        pay_path(people[Persona.PRIYA]), json=revision("2026-10-01"), headers=as_(Persona.MEERA)
    )
    again = await api.post(
        pay_path(people[Persona.PRIYA]),
        json=revision("2026-10-01", annual_ctc="1900000.00"),
        headers=as_(Persona.MEERA),
    )

    assert first.status_code == 201, first.text
    assert again.status_code == 409, again.text


async def test_the_structure_must_exist_and_be_active(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal]
) -> None:
    retired = await new_structure(api, as_(Persona.MEERA), "Retired")
    response = await api.patch(
        f"{API}/payroll/structures/{retired['id']}",
        json={"active": False},
        headers=as_(Persona.MEERA) | {"If-Match": f'"{retired["version"]}"'},
    )
    assert response.status_code == 200, response.text

    for structure_id in (retired["id"], str(uuid.uuid4())):
        refused = await api.post(
            pay_path(people[Persona.PRIYA]),
            json=revision("2026-10-01", structure_id=structure_id),
            headers=as_(Persona.MEERA),
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["errors"][0]["pointer"] == "/body/structure_id"


async def test_only_hr_records_pay(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal]
) -> None:
    for persona in (Persona.PRIYA, Persona.ARJUN, Persona.KABIR):
        response = await api.post(
            pay_path(people[Persona.PRIYA]), json=revision("2026-10-01"), headers=as_(persona)
        )
        assert response.status_code == 403, persona
    unknown = await api.post(
        f"{API}/people/{uuid.uuid4()}/compensation",
        json=revision("2026-10-01"),
        headers=as_(Persona.MEERA),
    )
    assert unknown.status_code == 404
