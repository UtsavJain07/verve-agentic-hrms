"""The talent seed part.

The same seed and anchor give the same rows, the earlier parts' rows stay as they were, and the
seeded state is the one the demo and the talent tests start from, whatever the anchor.
"""

import asyncio
import hashlib
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from typing import Any, Final

import httpx
import pytest

from testkit import AppRunner, SettingsMaker, bearer
from testkit.ai import fake_gateway
from testkit.databases import (
    Database,
    Roles,
    copy_database,
    create_database,
    drop_database,
    execute,
    fetch_all,
)
from testkit.rls import persona_principals, sessions_on
from testkit.talent import TALENT_TABLES, one, talent_rows
from verve.core.config import AppProfile
from verve.core.context import system_context
from verve.core.db import transaction
from verve.main import create_app
from verve.modules.audit import service as audit
from verve.modules.identity.schemas import Persona
from verve.ops.migrations import run_migrations
from verve.seed.company import DEFAULT_SEED, MIN_SIZE
from verve.seed.store import SEEDED_TABLES, SeedOutcome, SeedPart, SeedResult, seed_database

ANCHOR: Final = date(2026, 10, 26)
SIZE: Final = 40
EARLIER_TABLES: Final = tuple(
    table for table in SEEDED_TABLES if table not in TALENT_TABLES and table != "audit.audit_log"
)
# The demo stack seeds with today as the anchor: this suite's anchor, one late in a half, the
# first week of H1, its last day and the first day of H2.
ANY_DAY: Final = (
    date(2026, 10, 26),
    date(2026, 12, 10),
    date(2027, 1, 4),
    date(2027, 6, 30),
    date(2027, 7, 1),
)
PERFORMANCE: Final = "/api/v1/performance"
ANNOUNCEMENTS: Final = "/api/v1/announcements"

type Migrated = Callable[[], Database]


@pytest.fixture
def migrated(admin_url: str, roles: Roles) -> Iterator[Migrated]:
    """Make fresh databases at the latest migration; they are dropped after the test."""
    created: list[Database] = []

    def make() -> Database:
        database = create_database(admin_url, roles)
        created.append(database)
        run_migrations(database.owner_url)
        return database

    yield make
    for database in created:
        drop_database(admin_url, database.name)


@pytest.fixture(scope="module")
def blank(admin_url: str, roles: Roles) -> Iterator[Database]:
    """A migrated database without rows, copied for each anchor."""
    template = create_database(admin_url, roles)
    run_migrations(template.owner_url)
    yield template
    drop_database(admin_url, template.name)


def digests(database: Database, tables: tuple[str, ...]) -> dict[str, tuple[int, str]]:
    """Each table's row count and the SHA-256 of its rows in a stable order."""
    result = {}
    for table in tables:
        # The table names are this module's constants.
        query = f"SELECT to_jsonb(t)::text FROM {table} t ORDER BY 1"  # noqa: S608
        rows = [row for (row,) in fetch_all(database.owner_url, query)]
        result[table] = (len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest())
    return result


async def test_the_same_seed_and_anchor_give_the_same_talent_rows(migrated: Migrated) -> None:
    # Migrations run their own event loop, so they run in a thread here.
    first, second, other = [await asyncio.to_thread(migrated) for _ in range(3)]

    for database, seed in ((first, 7), (second, 7), (other, 8)):
        await seed_database(
            database.owner_url, seed=seed, size=SIZE, anchor=ANCHOR, gateway=fake_gateway()
        )

    seeded = digests(first, TALENT_TABLES)
    assert digests(second, TALENT_TABLES) == seeded
    assert all(rows > 0 for rows, _ in seeded.values())
    different = digests(other, TALENT_TABLES)
    assert all(different[table] != seeded[table] for table in TALENT_TABLES)


async def test_talent_added_to_an_older_company_leaves_the_earlier_rows_as_they_were(
    admin_url: str, roles: Roles, company_template: Database
) -> None:
    database = copy_database(admin_url, roles, company_template.name)
    try:
        # A company seeded without talent: no talent rows, and a seed event naming every other
        # part.
        execute(database.owner_url, f"TRUNCATE {', '.join(TALENT_TABLES)}, audit.audit_log")
        async with (
            sessions_on(database.app_url) as sessions,
            transaction(sessions, system_context("seed")) as session,
        ):
            await audit.record(
                session,
                action="seed.generated",
                entity_type="seed",
                entity_id=None,
                after={
                    "seed": 42,
                    "anchor_date": "2026-10-26",
                    "people": 150,
                    "parts": [part.value for part in SeedPart if part is not SeedPart.TALENT],
                },
            )
        before = digests(database, EARLIER_TABLES)

        result = await seed_database(
            database.owner_url,
            seed=42,
            size=150,
            anchor=ANCHOR,
            gateway=fake_gateway(),
            if_empty=True,
        )

        assert result == SeedResult(SeedOutcome.SEEDED, 150, (SeedPart.TALENT,))
        assert digests(database, EARLIER_TABLES) == before
        assert all(rows > 0 for rows, _ in digests(database, TALENT_TABLES).values())
    finally:
        drop_database(admin_url, database.name)


def test_the_ladder_holds_every_seeded_grade(company: Database) -> None:
    ladder = fetch_all(company.owner_url, "SELECT code, rank FROM app.grades ORDER BY rank")
    off_ladder = fetch_all(
        company.owner_url,
        "SELECT DISTINCT grade FROM app.employees WHERE grade NOT IN (SELECT code FROM app.grades)",
    )

    assert ladder == [(f"L{rank}", rank) for rank in range(1, 10)]
    assert off_ladder == []


def test_the_closed_cycle_is_complete_and_calibrated(company: Database) -> None:
    rows = talent_rows(company.owner_url, persona_principals(company.owner_url))
    statuses = fetch_all(
        company.owner_url,
        "SELECT status, count(*) FROM app.reviews WHERE cycle_id = %s GROUP BY status",
        (rows.closed_cycle,),
    )
    ratings = fetch_all(
        company.owner_url,
        "SELECT DISTINCT manager_rating FROM app.reviews WHERE cycle_id = %s ORDER BY 1",
        (rows.closed_cycle,),
    )
    with_a_manager = one(
        company.owner_url,
        "SELECT count(*) FROM app.reviews WHERE cycle_id = %s AND reviewer_id IS NOT NULL",
        (rows.closed_cycle,),
    )
    placed = one(
        company.owner_url,
        "SELECT count(*) FROM app.ninebox_placements WHERE cycle_id = %s",
        (rows.closed_cycle,),
    )

    assert [status for status, _ in statuses] == ["completed"]
    assert ratings == [(rating,) for rating in range(1, 6)]
    assert placed == with_a_manager > 0


def test_the_active_cycle_waits_for_arjun_and_for_the_personas_self_reviews(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    rows = talent_rows(company.owner_url, people)
    arjun = people[Persona.ARJUN].employee_id
    reviews = fetch_all(
        company.owner_url,
        "SELECT employee_id, reviewer_id, status FROM app.reviews WHERE cycle_id = %s",
        (rows.active_cycle,),
    )
    by_person = {employee: (reviewer, status) for employee, reviewer, status in reviews}
    to_write = [
        employee
        for employee, (reviewer, status) in by_person.items()
        if reviewer == arjun and status == "manager_pending"
    ]
    submitted = sum(status == "manager_pending" for _, status in by_person.values())

    assert by_person[people[Persona.PRIYA].employee_id] == (arjun, "manager_pending")
    assert len(to_write) >= 2
    for persona in (Persona.ARJUN, Persona.MEERA, Persona.ROHAN, Persona.KABIR):
        assert by_person[people[persona].employee_id][1] == "self_pending"
    assert 0.2 < submitted / len(reviews) < 0.5
    assert all(status != "completed" for _, status in by_person.values())


def test_everyone_still_here_has_two_or_three_goals_of_two_or_three_key_results(
    company: Database,
) -> None:
    goals = fetch_all(
        company.owner_url,
        "SELECT e.status, count(g.id) FROM app.employees e "
        "LEFT JOIN app.goals g ON g.employee_id = e.id GROUP BY e.id, e.status",
    )
    key_results = fetch_all(
        company.owner_url,
        "SELECT DISTINCT count(*) FROM app.key_results GROUP BY goal_id ORDER BY 1",
    )

    assert {count for status, count in goals if status != "exited"} == {2, 3}
    assert {count for status, count in goals if status == "exited"} == {0}
    assert key_results == [(2,), (3,)]


def test_the_posts_have_one_pin_and_reactions_from_their_audiences_only(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    rows = talent_rows(company.owner_url, people)
    authors = fetch_all(company.owner_url, "SELECT DISTINCT author_id FROM app.announcements")
    statuses = dict(
        fetch_all(
            company.owner_url, "SELECT status, count(*) FROM app.announcements GROUP BY status"
        )
    )
    unseen = one(
        company.owner_url,
        "SELECT count(*) FROM app.announcement_reactions r "
        "JOIN app.announcements a ON a.id = r.announcement_id "
        "JOIN app.users u ON u.id = r.user_id JOIN app.employees e ON e.id = u.employee_id "
        "WHERE a.status <> 'published' "
        "OR (a.audience = 'departments' AND NOT e.department_id = ANY (a.audience_ids)) "
        "OR (a.audience = 'locations' AND NOT e.location_id = ANY (a.audience_ids))",
    )
    unnotified = one(
        company.owner_url,
        "SELECT count(*) FROM app.announcements WHERE status = 'published' "
        "AND (priority = 'important') <> (notified_at IS NOT NULL)",
    )

    assert {author for (author,) in authors} == {
        people[Persona.MEERA].user_id,
        people[Persona.KABIR].user_id,
    }
    assert 6 <= sum(statuses.values()) <= 8
    assert (statuses["scheduled"], statuses["draft"]) == (1, 1)
    assert rows.pinned_post not in {rows.department_post, rows.location_post}
    assert one(
        company.owner_url,
        "SELECT publish_at > '2026-10-26 10:00+05:30' FROM app.announcements WHERE id = %s",
        (rows.scheduled_post,),
    )
    assert one(company.owner_url, "SELECT count(*) FROM app.announcement_reactions") > 0
    assert (unseen, unnotified) == (0, 0)


def test_the_part_writes_no_events_and_no_audit_entries_but_the_seeds(company: Database) -> None:
    events = one(company.owner_url, "SELECT count(*) FROM app.domain_events")
    actions = fetch_all(company.owner_url, "SELECT DISTINCT action FROM audit.audit_log")

    assert (events, actions) == (0, [("seed.generated",)])


async def listed(
    api: httpx.AsyncClient, path: str, headers: dict[str, str], **params: object
) -> list[dict[str, Any]]:
    """The items of a page the API lists."""
    response = await api.get(path, params=params, headers=headers)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


@pytest.mark.parametrize("anchor", ANY_DAY, ids=str)
async def test_what_the_journeys_rely_on_holds_whatever_the_anchor(
    anchor: date,
    admin_url: str,
    roles: Roles,
    blank: Database,
    make_settings: SettingsMaker,
    run_app: AppRunner,
) -> None:
    database = copy_database(admin_url, roles, blank.name)
    try:
        # The smallest company the seed makes still has every persona.
        await seed_database(
            database.owner_url,
            seed=DEFAULT_SEED,
            size=MIN_SIZE,
            anchor=anchor,
            gateway=fake_gateway(),
        )
        people = persona_principals(database.owner_url)
        priya_id, arjun_id = (str(people[p].employee_id) for p in (Persona.PRIYA, Persona.ARJUN))
        app = create_app(
            make_settings(
                app_profile=AppProfile.TEST, app_anchor_date=anchor, database_url=database.app_url
            )
        )
        async with run_app(app) as api:
            priya, arjun, meera = (
                bearer(app, people[persona])
                for persona in (Persona.PRIYA, Persona.ARJUN, Persona.MEERA)
            )
            cycles = (await api.get(f"{PERFORMANCE}/cycles", headers=priya)).json()
            (active,) = [cycle for cycle in cycles if cycle["status"] == "active"]
            closed = max(
                (cycle for cycle in cycles if cycle["status"] == "closed"),
                key=lambda cycle: (cycle["year"], cycle["kind"]),
            )
            reviews = f"{PERFORMANCE}/cycles/{active['id']}/reviews"

            # Priya checks in on a key result of an open goal of the active cycle.
            goals = await listed(
                api, f"{PERFORMANCE}/goals", priya, scope="mine", cycle=active["id"], limit=100
            )
            open_goals = [
                goal
                for goal in goals
                if goal["status"] == "active" and goal["can_edit"] and goal["key_results"]
            ]
            assert open_goals, f"Priya has no open goal in {active['name']}"
            key_result = open_goals[0]["key_results"][0]
            checked_in = await api.patch(
                f"{PERFORMANCE}/key-results/{key_result['id']}",
                json={"current_value": str(Decimal(key_result["current_value"]) + 1)},
                headers=priya | {"If-Match": f'"{key_result["version"]}"'},
            )
            # Priya reacts to the feed's first post, one for everyone, and has a review to read.
            (post, *_) = await listed(api, ANNOUNCEMENTS, priya)
            reacted = await api.put(f"{ANNOUNCEMENTS}/{post['id']}/reactions/party", headers=priya)
            (priyas_review,) = await listed(api, reviews, priya, scope="mine")

            # Arjun moves a direct report on the 9-box of the newest closed cycle.
            board = await api.get(
                f"{PERFORMANCE}/ninebox", params={"cycle": closed["id"]}, headers=arjun
            )
            reports = [
                placement
                for placement in board.json()["placements"]
                if placement["can_place"]
                and (placement["employee"]["manager"] or {}).get("id") == arjun_id
            ]
            assert reports, f"none of Arjun's reports is on the 9-box of {closed['name']}"
            report = reports[0]
            moved = await api.put(
                f"{PERFORMANCE}/ninebox/{closed['id']}/{report['employee']['id']}",
                json={
                    "performance": 1 if report["performance"] > 1 else 2,
                    "potential": report["potential"],
                },
                headers=arjun | {"If-Match": f'"{report["version"]}"'},
            )
            # For the every-kind-of-event flow: Arjun's own review to write, then Priya's.
            (own,) = await listed(api, reviews, arjun, scope="mine")
            to_write = await listed(api, reviews, arjun, scope="to_write")

            # Meera writes a draft and deletes it.
            draft = await api.post(
                ANNOUNCEMENTS,
                json={"title": "Draft to delete", "body_md": "Deleted straight after it is saved."},
                headers=meera,
            )
            deleted = await api.delete(f"{ANNOUNCEMENTS}/{draft.json()['id']}", headers=meera)

        assert checked_in.status_code == 200, checked_in.text
        assert (post["status"], post["audience"]) == ("published", "everyone")
        assert reacted.status_code == 200, reacted.text
        assert moved.status_code == 200, moved.text
        assert (own["status"], own["can_submit_self"]) == ("self_pending", True)
        assert [
            (review["id"], review["reviewer"]["id"], review["can_submit_manager"])
            for review in to_write
            if review["employee"]["id"] == priya_id
        ] == [(priyas_review["id"], arjun_id, True)]
        assert priyas_review["status"] == "manager_pending"
        assert (draft.status_code, deleted.status_code) == (201, 204)
    finally:
        drop_database(admin_url, database.name)
