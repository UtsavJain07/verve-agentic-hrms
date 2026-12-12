"""The 9-box: who is on whose board, who may place whom, and the audit of every move."""

from typing import Any, Final

import httpx
from sqlalchemy import text

from testkit import sign_in_as
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals, sessions_on, user_context
from testkit.talent import TalentRows, one, talent_rows
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

PERFORMANCE: Final = "/api/v1/performance"
AUDIT: Final = "/api/v1/audit"
PROBLEM: Final = "urn:verve:problem:"
NOBODY: Final = "00000000-0000-7000-8000-000000000000"
# A manager's rating of 1-2 suggests performance 1, 3 suggests 2, and 4-5 suggest 3.
SUGGESTED: Final = {1: 1, 2: 1, 3: 2, 4: 3, 5: 3}


def seeded(company: Database) -> TalentRows:
    return talent_rows(company.owner_url, persona_principals(company.owner_url))


def below(company: Database, manager: object) -> set[str]:
    return {
        str(employee)
        for (employee,) in fetch_all(
            company.owner_url,
            "SELECT descendant_id FROM app.reporting_closure WHERE ancestor_id = %s AND depth > 0",
            (manager,),
        )
    }


def reviewed(company: Database, cycle: object) -> dict[str, int | None]:
    """Everyone reviewed in a cycle, with the manager's rating once the review is complete."""
    return {
        str(employee): rating
        for employee, rating in fetch_all(
            company.owner_url,
            "SELECT employee_id, manager_rating FROM app.reviews WHERE cycle_id = %s",
            (cycle,),
        )
    }


async def placement_events_about(company: Database, reader: Principal, employee_id: object) -> int:
    """Count, by raw SQL as the app's role, the 9-box events about someone that `reader` sees."""
    async with sessions_on(company.app_url) as sessions, sessions() as session:
        session.info[CONTEXT_KEY] = user_context(reader)
        query = text(
            "SELECT count(*) FROM audit.audit_log WHERE entity_type = 'ninebox_placement' "
            "AND coalesce(after ->> 'employee_id', before ->> 'employee_id') = :who"
        )
        seen: int = (await session.execute(query, {"who": str(employee_id)})).scalar_one()
        await session.rollback()
    return seen


def people_on(board: dict[str, Any]) -> list[str]:
    placed = [placement["employee"]["id"] for placement in board["placements"]]
    return placed + [candidate["employee"]["id"] for candidate in board["unplaced"]]


async def test_a_manager_sees_their_subtree_and_never_themselves(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = seeded(company)
    people = persona_principals(company.owner_url)
    arjun, priya = people[Persona.ARJUN].employee_id, people[Persona.PRIYA].employee_id
    headers = await sign_in_as(api, "arjun")

    closed = await api.get(
        f"{PERFORMANCE}/ninebox", headers=headers, params={"cycle": str(rows.closed_cycle)}
    )
    active = await api.get(
        f"{PERFORMANCE}/ninebox", headers=headers, params={"cycle": str(rows.active_cycle)}
    )

    assert closed.status_code == 200, closed.text
    assert active.status_code == 200, active.text
    team = below(company, arjun)
    assert set(people_on(closed.json())) == team & set(reviewed(company, rows.closed_cycle))
    assert set(people_on(active.json())) == team & set(reviewed(company, rows.active_cycle))
    assert str(priya) in people_on(active.json())
    assert str(arjun) not in people_on(closed.json()) + people_on(active.json())
    # Everyone below Arjun has a manager, so the closed cycle placed them all.
    assert closed.json()["unplaced"] == []
    assert all(placement["can_place"] for placement in closed.json()["placements"])
    # Nobody is placed in the open cycle yet, and no review in it is complete.
    assert active.json()["placements"] == []
    assert {candidate["suggested_performance"] for candidate in active.json()["unplaced"]} == {None}
    assert all(candidate["can_place"] for candidate in active.json()["unplaced"])


async def test_hr_sees_everyone_but_themselves_and_admins_place_only_below_them(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = seeded(company)
    people = persona_principals(company.owner_url)
    cycle = {"cycle": str(rows.closed_cycle)}

    by_hr = (
        await api.get(
            f"{PERFORMANCE}/ninebox", headers=await sign_in_as(api, "meera"), params=cycle
        )
    ).json()
    by_admin = (
        await api.get(
            f"{PERFORMANCE}/ninebox", headers=await sign_in_as(api, "kabir"), params=cycle
        )
    ).json()
    by_employee = await api.get(
        f"{PERFORMANCE}/ninebox", headers=await sign_in_as(api, "priya"), params=cycle
    )

    ratings = reviewed(company, rows.closed_cycle)
    meera, kabir = str(people[Persona.MEERA].employee_id), str(people[Persona.KABIR].employee_id)
    assert set(people_on(by_hr)) == set(ratings) - {meera}
    assert all(placement["can_place"] for placement in by_hr["placements"])
    # The person at the top has no manager, so nobody placed them; their review suggests where.
    (top,) = by_hr["unplaced"]
    assert top["employee"]["manager"] is None
    assert top["suggested_performance"] == SUGGESTED[ratings[top["employee"]["id"]]]
    assert top["can_place"] is True
    assert set(people_on(by_admin)) == set(ratings) - {kabir}
    placeable = {
        placement["employee"]["id"]
        for placement in by_admin["placements"]
        if placement["can_place"]
    }
    assert placeable == below(company, kabir) & set(people_on(by_admin))
    assert (by_employee.status_code, by_employee.json()["type"]) == (403, f"{PROBLEM}forbidden")


async def test_a_board_can_be_limited_to_a_department(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = seeded(company)
    engineering = one(company.owner_url, "SELECT id FROM app.departments WHERE code = 'ENG'")

    board = await api.get(
        f"{PERFORMANCE}/ninebox",
        headers=await sign_in_as(api, "meera"),
        params={"cycle": str(rows.closed_cycle), "department": str(engineering)},
    )

    departments = {
        placement["employee"]["department"]["id"] for placement in board.json()["placements"]
    }
    assert departments == {str(engineering)}
    assert board.json()["department_id"] == str(engineering)


async def test_placing_and_moving_someone_is_audited_and_a_move_needs_the_version_read(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = seeded(company)
    priya = persona_principals(company.owner_url)[Persona.PRIYA].employee_id
    arjun = await sign_in_as(api, "arjun")
    url = f"{PERFORMANCE}/ninebox/{rows.active_cycle}/{priya}"

    placed = await api.put(
        url, headers=arjun, json={"performance": 3, "potential": 2, "note": "Ready for more"}
    )
    unversioned = await api.put(url, headers=arjun, json={"performance": 2, "potential": 3})
    stale = await api.put(
        url, headers=arjun | {"If-Match": '"7"'}, json={"performance": 2, "potential": 3}
    )
    moved = await api.put(
        url,
        headers=arjun | {"If-Match": placed.headers["etag"]},
        json={"performance": 2, "potential": 3},
    )
    board = await api.get(
        f"{PERFORMANCE}/ninebox", headers=arjun, params={"cycle": str(rows.active_cycle)}
    )

    assert placed.status_code == 200, placed.text
    assert (placed.json()["performance"], placed.json()["potential"]) == (3, 2)
    assert placed.json()["can_place"] is True
    assert unversioned.status_code == 428
    assert stale.status_code == 412
    assert moved.status_code == 200, moved.text
    assert (moved.json()["performance"], moved.json()["potential"], moved.json()["note"]) == (
        2,
        3,
        "Ready for more",
    )
    assert moved.headers["etag"] == '"2"'
    assert [placement["employee"]["id"] for placement in board.json()["placements"]] == [str(priya)]
    audited = fetch_all(
        company.owner_url,
        "SELECT before, after FROM audit.audit_log WHERE action = 'ninebox.placed' ORDER BY seq",
    )
    assert audited[0][0] is None
    assert audited[0][1]["performance"] == 3
    assert audited[1] == (
        {"employee_id": str(priya), "performance": 3, "potential": 2},
        {"employee_id": str(priya), "performance": 2, "potential": 3},
    )


async def test_nobody_reads_their_own_placement_in_the_audit_log(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = seeded(company)
    people = persona_principals(company.owner_url)
    meera = people[Persona.MEERA].employee_id
    rohan, as_meera = await sign_in_as(api, "rohan"), await sign_in_as(api, "meera")

    placed = await api.put(
        f"{PERFORMANCE}/ninebox/{rows.active_cycle}/{meera}",
        headers=rohan,
        json={"performance": 1, "potential": 3, "note": "Strong instincts"},
    )
    moved = await api.put(
        f"{PERFORMANCE}/ninebox/{rows.active_cycle}/{meera}",
        headers=rohan | {"If-Match": placed.headers["etag"]},
        json={"performance": 2, "potential": 3},
    )
    search = {"action": "ninebox.placed", "limit": "100"}
    meeras_log = await api.get(f"{AUDIT}/events", headers=as_meera, params=search)
    rohans_log = await api.get(f"{AUDIT}/events", headers=rohan, params=search)
    chain = await api.get(f"{AUDIT}/verify", headers=as_meera)

    assert (placed.status_code, moved.status_code) == (200, 200), moved.text

    def about_meera(events: dict[str, Any]) -> int:
        return sum(
            (event["after"] or event["before"] or {}).get("employee_id") == str(meera)
            for event in events["items"]
        )

    assert about_meera(meeras_log.json()) == 0
    assert about_meera(rohans_log.json()) == 2
    assert await placement_events_about(company, people[Persona.MEERA], meera) == 0
    assert await placement_events_about(company, people[Persona.ROHAN], meera) == 2
    assert await placement_events_about(company, people[Persona.KABIR], meera) == 2
    # The tamper check still walks the whole chain, the two hidden events included.
    assert chain.status_code == 200, chain.text
    assert chain.json()["ok"] is True


async def test_nobody_places_themselves_or_anyone_outside_their_reach(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = seeded(company)
    people = persona_principals(company.owner_url)
    place = {"performance": 2, "potential": 2}

    def url(persona: Persona) -> str:
        return f"{PERFORMANCE}/ninebox/{rows.active_cycle}/{people[persona].employee_id}"

    attempts = [
        await api.put(url(Persona.ARJUN), headers=await sign_in_as(api, "arjun"), json=place),
        await api.put(url(Persona.MEERA), headers=await sign_in_as(api, "arjun"), json=place),
        await api.put(url(Persona.MEERA), headers=await sign_in_as(api, "meera"), json=place),
        await api.put(url(Persona.PRIYA), headers=await sign_in_as(api, "kabir"), json=place),
    ]
    by_employee = await api.put(
        url(Persona.ARJUN), headers=await sign_in_as(api, "priya"), json=place
    )
    with_a_version = await api.put(
        url(Persona.PRIYA), headers=await sign_in_as(api, "meera") | {"If-Match": '"1"'}, json=place
    )

    for refused in attempts:
        assert (refused.status_code, refused.json()["type"]) == (
            403,
            f"{PROBLEM}ninebox-out-of-scope",
        )
    assert (by_employee.status_code, by_employee.json()["type"]) == (403, f"{PROBLEM}forbidden")
    # Nothing to match yet: Priya is not on this board.
    assert with_a_version.status_code == 412


async def test_placing_needs_an_open_or_closed_cycle_and_someone_who_exists(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = seeded(company)
    priya = persona_principals(company.owner_url)[Persona.PRIYA].employee_id
    hr = await sign_in_as(api, "meera")
    draft = await api.post(
        f"{PERFORMANCE}/cycles",
        headers=hr,
        json={"kind": "h1", "year": 2027, "self_due": "2027-06-01", "manager_due": "2027-06-15"},
    )
    place = {"performance": 1, "potential": 3}

    in_a_draft = await api.put(
        f"{PERFORMANCE}/ninebox/{draft.json()['id']}/{priya}", headers=hr, json=place
    )
    in_no_cycle = await api.put(f"{PERFORMANCE}/ninebox/{NOBODY}/{priya}", headers=hr, json=place)
    nobody = await api.put(
        f"{PERFORMANCE}/ninebox/{rows.closed_cycle}/{NOBODY}", headers=hr, json=place
    )
    no_board = await api.get(f"{PERFORMANCE}/ninebox", headers=hr, params={"cycle": NOBODY})

    assert (in_a_draft.status_code, in_a_draft.json()["type"]) == (409, f"{PROBLEM}cycle-state")
    assert (in_no_cycle.status_code, nobody.status_code, no_board.status_code) == (404, 404, 404)
