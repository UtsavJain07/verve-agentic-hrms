"""The demo company seed and the user commands, against real databases."""

import asyncio
import hashlib
import secrets
from collections.abc import Callable, Iterator
from datetime import date
from typing import Final

import psycopg
import pytest
from sqlalchemy.exc import DBAPIError
from typer.testing import CliRunner

from testkit.databases import (
    Database,
    Roles,
    create_database,
    drop_database,
    execute,
    fetch_all,
)
from testkit.rls import sessions_on
from verve import cli
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.core.security import PasswordHasher
from verve.modules.audit import service as audit
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.ops.migrations import run_migrations
from verve.seed.store import (
    SEEDED_TABLES,
    DatabaseNotEmptyError,
    SeedOutcome,
    SeedResult,
    seed_database,
)

ANCHOR: Final = date(2026, 10, 26)
SIZE: Final = 40
# Tables nobody fills until people sign in or retry requests.
FILLED_BY_USE: Final = {"app.refresh_tokens", "app.idempotency_keys"}
PRIYA: Final = PERSONA_EMAILS[Persona.PRIYA]
UNREACHABLE: Final = "postgresql://verve_owner:unused@127.0.0.1:1/verve"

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


def table_digests(database: Database) -> dict[str, tuple[int, str]]:
    """Each seeded table's row count and the SHA-256 of its rows in a stable order."""
    digests = {}
    with psycopg.connect(libpq_url(database.owner_url)) as conn:
        for table in SEEDED_TABLES:
            # The table names are the seed module's constants.
            query = f"SELECT to_jsonb(t)::text FROM {table} t ORDER BY 1"  # noqa: S608
            rows = [row for (row,) in conn.execute(query)]
            digests[table] = (len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest())
    return digests


def count(database: Database, query: str) -> int:
    with psycopg.connect(libpq_url(database.owner_url)) as conn:
        row = conn.execute(query).fetchone()
    assert row is not None
    return int(row[0])


async def seed_company(
    database: Database,
    seed: int = 7,
    *,
    size: int = SIZE,
    if_empty: bool = False,
    reset: bool = False,
) -> SeedResult:
    return await seed_database(
        database.owner_url, seed=seed, size=size, anchor=ANCHOR, if_empty=if_empty, reset=reset
    )


async def test_the_same_seed_and_anchor_give_identical_rows(migrated: Migrated) -> None:
    # Migrations run their own event loop, so they run in a thread here.
    first, second, other = [await asyncio.to_thread(migrated) for _ in range(3)]

    results = [
        await seed_company(first),
        await seed_company(second),
        await seed_company(other, seed=8),
    ]

    assert results == [SeedResult(SeedOutcome.SEEDED, SIZE)] * 3
    digests = table_digests(first)
    assert table_digests(second) == digests
    assert {table for table, (rows, _) in digests.items() if rows == 0} == FILLED_BY_USE
    different = table_digests(other)
    assert all(different[table] != digests[table] for table in set(digests) - FILLED_BY_USE)


async def test_if_empty_leaves_a_database_with_data_alone(company: Database) -> None:
    before = table_digests(company)

    result = await seed_company(company, if_empty=True)

    assert result == SeedResult(SeedOutcome.SKIPPED, 0)
    assert table_digests(company) == before


async def test_a_database_with_data_is_refused_without_a_flag(company: Database) -> None:
    before = table_digests(company)

    with pytest.raises(DatabaseNotEmptyError, match="--if-empty"):
        await seed_company(company)

    assert table_digests(company) == before


async def test_reset_replaces_people_sessions_and_the_audit_log(company: Database) -> None:
    execute(
        company.owner_url,
        "INSERT INTO app.refresh_tokens (user_id, family_id, token_hash, issued_at, expires_at) "
        "SELECT id, uuidv7(), sha256('probe'::bytea), now(), now() + interval '1 day' "
        "FROM app.users LIMIT 1",
    )

    result = await seed_company(company, seed=9, size=20, reset=True)

    assert result == SeedResult(SeedOutcome.SEEDED, 20)
    counts = {table: rows for table, (rows, _) in table_digests(company).items()}
    assert counts["app.employees"] == counts["app.users"] == 20
    assert counts["app.refresh_tokens"] == counts["app.idempotency_keys"] == 0
    assert fetch_all(
        company.owner_url, "SELECT seq, chain_seq, action, after FROM audit.audit_log"
    ) == [(1, 1, "seed.generated", {"seed": 9, "anchor_date": "2026-10-26", "people": 20})]


async def test_reset_refuses_to_empty_a_table_it_does_not_list(company: Database) -> None:
    # A newer table that refers to people must be added to the reset, never emptied in passing.
    execute(
        company.owner_url,
        "CREATE TABLE app.probe_notes (employee_id uuid NOT NULL REFERENCES app.employees (id))",
    )
    execute(
        company.owner_url,
        "INSERT INTO app.probe_notes (employee_id) SELECT id FROM app.employees LIMIT 1",
    )
    before = table_digests(company)

    with pytest.raises(DBAPIError, match="referenced in a foreign key constraint"):
        await seed_company(company, seed=9, size=20, reset=True)

    assert table_digests(company) == before
    assert count(company, "SELECT count(*) FROM app.probe_notes") == 1


async def test_concurrent_seeds_take_turns(migrated: Migrated) -> None:
    database = await asyncio.to_thread(migrated)

    results = await asyncio.gather(
        seed_company(database, if_empty=True), seed_company(database, seed=8, if_empty=True)
    )

    assert sorted(result.outcome for result in results) == [
        SeedOutcome.SEEDED,
        SeedOutcome.SKIPPED,
    ]
    assert count(database, "SELECT count(*) FROM app.employees") == SIZE


async def test_the_seed_is_one_audited_event_on_an_unbroken_chain(company: Database) -> None:
    events = fetch_all(
        company.owner_url,
        "SELECT action, channel, actor_user_id, entity_type, after FROM audit.audit_log",
    )
    async with (
        sessions_on(company.app_url) as sessions,
        transaction(sessions, system_context("verify")) as session,
    ):
        result = await audit.verify(session)

    assert events == [
        (
            "seed.generated",
            "system",
            None,
            "seed",
            {"seed": 42, "anchor_date": "2026-10-26", "people": 150},
        )
    ]
    assert (result.ok, result.checked) == (True, 1)


def test_seeded_users_have_no_password_and_leavers_cannot_sign_in(company: Database) -> None:
    users = fetch_all(
        company.owner_url,
        "SELECT e.status, u.is_active, count(*), count(u.password_hash) FROM app.users u "
        "JOIN app.employees e ON e.id = u.employee_id GROUP BY 1, 2 ORDER BY 1, 2",
    )

    assert [(status, active) for status, active, _, _ in users] == [
        ("active", True),
        ("exited", False),
        ("notice", True),
    ]
    assert all(with_password == 0 for _, _, _, with_password in users)
    assert sum(people for _, _, people, _ in users) == 150


def test_the_personas_have_their_roles_and_priya_reports_to_arjun(company: Database) -> None:
    rows = fetch_all(
        company.owner_url,
        "SELECT u.email::text, u.role, m.work_email::text FROM app.users u "
        "JOIN app.employees e ON e.id = u.employee_id "
        "LEFT JOIN app.employees m ON m.id = e.manager_id WHERE u.email = ANY(%s)",
        (list(PERSONA_EMAILS.values()),),
    )
    roles = {email: role for email, role, _ in rows}
    managers = {email: manager for email, _, manager in rows}

    assert roles == {
        PRIYA: "employee",
        PERSONA_EMAILS[Persona.ARJUN]: "manager",
        PERSONA_EMAILS[Persona.MEERA]: "hr",
        PERSONA_EMAILS[Persona.ROHAN]: "hr",
        PERSONA_EMAILS[Persona.KABIR]: "admin",
    }
    assert managers[PRIYA] == PERSONA_EMAILS[Persona.ARJUN]


async def test_a_size_out_of_range_is_refused_before_connecting() -> None:
    with pytest.raises(ValueError, match="size"):
        await seed_database(UNREACHABLE, seed=1, size=5, anchor=ANCHOR)


# The command line, as the compose `migrate` service runs it.


def run(database: Database, *args: str, password: str | None = None) -> tuple[int, str, str]:
    result = CliRunner().invoke(
        cli.app,
        list(args),
        input=password,
        env={"DATABASE_URL_DIRECT": database.owner_url, "VERVE_SEED_ANCHOR_DATE": "2026-10-26"},
    )
    return result.exit_code, result.stdout, result.stderr


def test_the_cli_seeds_once_and_then_skips(migrated: Migrated) -> None:
    database = migrated()

    seeded = run(database, "seed", "--size", "20")
    skipped = run(database, "seed", "--if-empty")
    refused = run(database, "seed")

    assert seeded[0] == 0, seeded
    assert "Seeded 20 people (seed 42, anchor date 2026-10-26)." in seeded[1]
    assert skipped[0] == 0, skipped
    assert "The database already has data; nothing was seeded." in skipped[1]
    assert refused[0] == 1
    assert "--reset" in refused[2]
    assert count(database, "SELECT count(*) FROM app.employees") == 20


def test_the_cli_sets_a_password_and_ends_the_users_sessions(migrated: Migrated) -> None:
    database = migrated()
    assert run(database, "seed", "--size", "20")[0] == 0
    execute(
        database.owner_url,
        "INSERT INTO app.refresh_tokens (user_id, family_id, token_hash, issued_at, expires_at) "
        "SELECT id, uuidv7(), sha256('probe'::bytea), now(), now() + interval '1 day' "
        "FROM app.users WHERE email = 'priya.nair@example.com'",
    )
    password = secrets.token_urlsafe(24)

    code, stdout, stderr = run(database, "users", "set-password", PRIYA, password=password)

    assert code == 0, stderr
    assert f"Password set for {PRIYA}; their sessions were ended." in stdout
    assert password not in stdout + stderr
    ((user_id, stored),) = fetch_all(
        database.owner_url,
        "SELECT id, password_hash FROM app.users WHERE email = %s",
        (PRIYA,),
    )
    assert PasswordHasher().verify_password(password, stored)[0]
    assert fetch_all(
        database.owner_url,
        "SELECT revoked_reason FROM app.refresh_tokens WHERE user_id = %s",
        (user_id,),
    ) == [("password_change",)]
    assert fetch_all(
        database.owner_url,
        "SELECT channel, actor_user_id, chain_seq IS NOT NULL FROM audit.audit_log "
        "WHERE action = 'user.password_set' AND entity_id = %s",
        (user_id,),
    ) == [("system", None, True)]


def test_the_cli_fails_for_an_unknown_email_and_changes_nothing(migrated: Migrated) -> None:
    database = migrated()
    assert run(database, "seed", "--size", "20")[0] == 0
    before = table_digests(database)

    code, _, stderr = run(
        database, "users", "set-password", "nobody@example.com", password=secrets.token_urlsafe(24)
    )

    assert code == 1
    assert "No user has the email nobody@example.com." in stderr
    assert table_digests(database) == before


def test_the_cli_refuses_a_short_password_before_connecting() -> None:
    result = CliRunner().invoke(
        cli.app,
        ["users", "set-password", PRIYA],
        input="too short",
        env={"DATABASE_URL_DIRECT": UNREACHABLE},
    )

    assert result.exit_code == 2
    assert "The password must be 15 to 128 characters long." in result.stderr
