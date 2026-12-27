"""The demo company seed, the user commands and the reindex, against real databases."""

import asyncio
import hashlib
import random
import secrets
from collections.abc import Callable, Iterator
from datetime import date
from typing import Final

import psycopg
import pytest
from sqlalchemy.exc import DBAPIError
from typer.testing import CliRunner

from testkit.ai import fake_gateway
from testkit.cli import plain
from testkit.databases import (
    Database,
    Roles,
    copy_database,
    create_database,
    drop_database,
    execute,
    fetch_all,
)
from testkit.rls import sessions_on
from verve import cli
from verve.core.clock import FrozenClock
from verve.core.context import system_context
from verve.core.db import libpq_url, make_engine, make_session_factory, transaction
from verve.core.ids import IdFactory
from verve.core.security import PasswordHasher
from verve.modules.audit import service as audit
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.ops.migrations import run_migrations
from verve.seed.company import plan_company
from verve.seed.store import (
    SEED_STATEMENT_TIMEOUT_MS,
    SEEDED_TABLES,
    DatabaseNotEmptyError,
    SeedOutcome,
    SeedPart,
    SeedResult,
    seed_database,
    store_parts,
)

ANCHOR: Final = date(2026, 10, 26)
SIZE: Final = 40
ALL_PARTS: Final = tuple(SeedPart)
# The parts as the seed's audit event lists them.
ALL_PART_NAMES: Final = [part.value for part in SeedPart]
# The parts a company seeded by a version without payroll lacks.
AFTER_TIME_AND_LEAVE: Final = ALL_PARTS[ALL_PARTS.index(SeedPart.TIME_AND_LEAVE) + 1 :]
# Tables nobody fills until people sign in, retry requests, correct their attendance or get
# notified.
FILLED_BY_USE: Final = {
    "app.refresh_tokens",
    "app.idempotency_keys",
    "app.regularisations",
    "app.notifications",
    "app.notification_preferences",
    "app.email_outbox",
    "app.domain_events",
    "ai.llm_calls",
    "ai.rag_answers",
    # The assistant's conversations, runs, proposals and graph checkpoints.
    "ai.agent_threads",
    "ai.agent_runs",
    "ai.agent_messages",
    "ai.agent_events",
    "ai.agent_actions",
    "ai.agent_feedback",
    "langgraph.checkpoints",
    "langgraph.checkpoint_blobs",
    "langgraph.checkpoint_writes",
    # Screening: parsed resumes, guard checks, rubrics, screening runs and fairness audits.
    "app.resume_profiles",
    "app.resume_guard_checks",
    "app.job_rubrics",
    "app.screening_batches",
    "app.screenings",
    "app.screening_scores",
    "app.screening_evidence",
    "app.fairness_audits",
    "app.fairness_pairs",
    # Data questions and the charts people pin.
    "ai.analytics_queries",
    "app.analytics_pins",
    # Access tokens, the calls and changes made with them, and what the guardrails stopped.
    "app.personal_access_tokens",
    "ai.mcp_calls",
    "ai.mcp_actions",
    "ai.guardrail_events",
}
# Tables a small company may leave empty: its seeded payroll months need not raise an anomaly.
MAY_BE_EMPTY: Final = {"app.payroll_anomalies"}
# The tables of the parts that came after the company, time and leave.
LATER_PART_TABLES: Final = frozenset(
    {
        "app.salary_structures",
        "app.payroll_runs",
        "app.payroll_run_totals",
        "app.payroll_anomalies",
        "app.payslips",
        "app.payslip_lines",
        "app.bank_change_requests",
        "app.grades",
        "app.review_cycles",
        "app.goals",
        "app.key_results",
        "app.reviews",
        "app.ninebox_placements",
        "app.announcements",
        "app.announcement_reactions",
        "app.requisitions",
        "app.candidates",
        "app.applications",
        "app.application_moves",
        "app.files",
        "app.resumes",
        "app.interviews",
        "app.interview_panelists",
        "app.scorecards",
        "app.scorecard_ratings",
        "app.offer_templates",
        "app.offers",
        "app.checklist_templates",
        "app.checklist_template_tasks",
        "app.checklists",
        "app.checklist_tasks",
        "app.documents",
        "app.document_versions",
        "app.document_chunks",
    }
)
PRIYA: Final = PERSONA_EMAILS[Persona.PRIYA]
ARJUN: Final = PERSONA_EMAILS[Persona.ARJUN]
UNREACHABLE: Final = "postgresql://verve_owner:unused@127.0.0.1:1/verve"
TIME_AND_LEAVE_TABLES: Final = tuple(
    table
    for table in SEEDED_TABLES
    if table.split(".")[1]
    in {
        "approvals",
        "availability",
        "leave_requests",
        "leave_ledger",
        "leave_locks",
        "leave_types",
        "attendance",
        "holidays",
    }
)
# 10:00 in Kolkata on the anchor date: "now" for the seeded data.
ANCHOR_MORNING: Final = "2026-10-26 10:00+05:30"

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


async def store_only(database: Database, parts: tuple[SeedPart, ...], seed: int = 7) -> None:
    """Write only `parts` of the demo company, as a version that had no others did."""
    plan = plan_company(seed, SIZE, ANCHOR)
    engine = make_engine(database.owner_url)
    clock = FrozenClock(ANCHOR)
    # The same predictable ids as the seed, which exists to reproduce the same rows.
    ids = IdFactory(clock, random.Random(f"{seed}:seed"), "seed")
    sessions = make_session_factory(
        engine, clock=clock, ids=ids, statement_timeout_ms=SEED_STATEMENT_TIMEOUT_MS
    )
    try:
        async with transaction(sessions, system_context("seed")) as session:
            await store_parts(session, plan, parts, gateway=fake_gateway())
    finally:
        await engine.dispose()


async def seed_company(
    database: Database,
    seed: int = 7,
    *,
    size: int = SIZE,
    if_empty: bool = False,
    reset: bool = False,
) -> SeedResult:
    return await seed_database(
        database.owner_url,
        seed=seed,
        size=size,
        anchor=ANCHOR,
        gateway=fake_gateway(),
        if_empty=if_empty,
        reset=reset,
    )


async def test_the_same_seed_and_anchor_give_identical_rows(migrated: Migrated) -> None:
    # Migrations run their own event loop, so they run in a thread here.
    first, second, other = [await asyncio.to_thread(migrated) for _ in range(3)]

    results = [
        await seed_company(first),
        await seed_company(second),
        await seed_company(other, seed=8),
    ]

    assert results == [SeedResult(SeedOutcome.SEEDED, SIZE, ALL_PARTS)] * 3
    digests = table_digests(first)
    assert table_digests(second) == digests
    empty = {table for table, (rows, _) in digests.items() if rows == 0}
    assert FILLED_BY_USE <= empty <= FILLED_BY_USE | MAY_BE_EMPTY
    different = table_digests(other)
    assert all(different[table] != digests[table] for table in set(digests) - empty)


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

    assert result == SeedResult(SeedOutcome.SEEDED, 20, ALL_PARTS)
    counts = {table: rows for table, (rows, _) in table_digests(company).items()}
    assert counts["app.employees"] == counts["app.users"] == counts["app.leave_locks"] == 20
    assert counts["app.refresh_tokens"] == counts["app.idempotency_keys"] == 0
    assert fetch_all(
        company.owner_url, "SELECT seq, chain_seq, action, after FROM audit.audit_log"
    ) == [
        (
            1,
            1,
            "seed.generated",
            {
                "seed": 9,
                "anchor_date": "2026-10-26",
                "people": 20,
                "parts": ALL_PART_NAMES,
            },
        )
    ]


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
            {
                "seed": 42,
                "anchor_date": "2026-10-26",
                "people": 150,
                "parts": ALL_PART_NAMES,
            },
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


def test_arjuns_inbox_holds_three_requests_one_priyas_and_one_overdue(company: Database) -> None:
    inbox = fetch_all(
        company.owner_url,
        "SELECT e.work_email::text, r.start_date, r.end_date, r.status, "
        "a.due_at < %s::timestamptz FROM app.approvals a "
        "JOIN app.leave_requests r ON r.id = a.subject_id "
        "JOIN app.employees e ON e.id = a.requested_by "
        "JOIN app.employees m ON m.id = a.approver_id "
        "WHERE a.status = 'pending' AND m.work_email = %s ORDER BY a.created_at",
        (ANCHOR_MORNING, ARJUN),
    )

    assert len(inbox) == 3
    assert (PRIYA, date(2026, 11, 23), date(2026, 11, 24), "pending", False) in inbox
    assert [overdue for *_, overdue in inbox] == [True, False, False]


def test_seeded_leave_agrees_with_the_ledger_availability_and_attendance(
    company: Database,
) -> None:
    def scalar(query: str) -> object:
        ((value,),) = fetch_all(company.owner_url, query)
        return value

    # Each approved request has exactly one debit of its days, and nothing else refers to one.
    assert (
        scalar(
            "SELECT count(*) FROM app.leave_requests r LEFT JOIN app.leave_ledger l "
            "ON l.ref_id = r.id WHERE (r.status = 'approved') <> "
            "(l.entry_type IS NOT DISTINCT FROM 'consume' AND l.days = -r.days)"
        )
        == 0
    )
    # Waiting and approved requests are visible to colleagues, with their dates and status.
    assert (
        scalar(
            "SELECT count(*) FROM app.leave_requests r LEFT JOIN app.availability v "
            "ON v.request_id = r.id WHERE (r.status IN ('pending', 'approved')) <> "
            "(v.starts_on IS NOT DISTINCT FROM r.start_date AND v.ends_on = r.end_date "
            "AND v.status = r.status)"
        )
        == 0
    )
    # Every approved working day is an `on_leave` day (all seeded leave is whole days).
    assert scalar(
        "SELECT (SELECT sum(days) FROM app.leave_requests WHERE status = 'approved') "
        "= (SELECT count(*) FROM app.attendance WHERE status = 'on_leave')"
    )
    # Nobody's balance, less what their waiting requests reserve, is below zero.
    assert (
        scalar(
            "SELECT count(*) FROM (SELECT l.employee_id, l.leave_type_id, sum(l.days) AS balance "
            "FROM app.leave_ledger l JOIN app.leave_types t ON t.id = l.leave_type_id "
            "WHERE NOT t.allow_negative GROUP BY 1, 2) b WHERE b.balance < (SELECT "
            "coalesce(sum(days), 0) FROM app.leave_requests r WHERE r.status = 'pending' "
            "AND r.employee_id = b.employee_id AND r.leave_type_id = b.leave_type_id)"
        )
        == 0
    )
    # Nobody decided their own request, and every decision has its decider.
    assert (
        scalar(
            "SELECT count(*) FROM app.approvals a LEFT JOIN app.users u ON u.id = a.decided_by "
            "WHERE a.status IN ('approved', 'rejected') "
            "AND (u.id IS NULL OR u.employee_id = a.requested_by OR a.decided_at IS NULL)"
        )
        == 0
    )
    # The past is clocked in on weekdays only, before today.
    assert (
        scalar(
            "SELECT count(*) FROM app.attendance WHERE status <> 'on_leave' "
            "AND (work_date >= DATE '2026-10-26' OR extract(isodow FROM work_date) > 5)"
        )
        == 0
    )


def test_each_office_has_its_holidays_for_two_years(company: Database) -> None:
    rows = fetch_all(
        company.owner_url,
        "SELECT l.state_code, extract(year FROM h.date)::int, count(*), "
        "count(*) FILTER (WHERE h.optional), bool_or(h.name = 'Republic Day') "
        "FROM app.holidays h JOIN app.locations l ON l.id = h.location_id "
        "GROUP BY 1, 2 ORDER BY 1, 2",
    )

    assert {(state, year) for state, year, *_ in rows} == {
        (state, year) for state in ("HR", "KA", "MH") for year in (2026, 2027)
    }
    assert all(optional == 3 and republic for _, _, _, optional, republic in rows)
    assert all(total >= 10 for _, _, total, _, _ in rows)


async def test_if_empty_adds_time_and_leave_to_a_company_seeded_before_it(
    admin_url: str, roles: Roles, company_template: Database
) -> None:
    upgraded = [copy_database(admin_url, roles, company_template.name) for _ in range(2)]
    try:
        for database in upgraded:
            # A company seeded before time and leave existed. What refers to approvals (the
            # assistant's proposals, the jobs' rubrics and the screenings run against them) is
            # made by use, never seeded, so CASCADE empties only empty tables.
            execute(database.owner_url, f"TRUNCATE {', '.join(TIME_AND_LEAVE_TABLES)} CASCADE")
        before = table_digests(upgraded[0])

        results = [
            await seed_database(
                database.owner_url,
                seed=42,
                size=150,
                anchor=ANCHOR,
                gateway=fake_gateway(),
                if_empty=True,
            )
            for database in upgraded
        ]

        assert results == [SeedResult(SeedOutcome.SEEDED, 150, (SeedPart.TIME_AND_LEAVE,))] * 2
        after = table_digests(upgraded[0])
        assert after == table_digests(upgraded[1])
        changed = {table for table in after if after[table] != before[table]}
        assert changed == set(TIME_AND_LEAVE_TABLES) | {"audit.audit_log"}
        assert fetch_all(
            upgraded[0].owner_url,
            "SELECT after -> 'parts' FROM audit.audit_log ORDER BY seq",
        ) == [(ALL_PART_NAMES,), (["time-and-leave"],)]
        again = await seed_database(
            upgraded[0].owner_url,
            seed=42,
            size=150,
            anchor=ANCHOR,
            gateway=fake_gateway(),
            if_empty=True,
        )
        assert again == SeedResult(SeedOutcome.SKIPPED, 0)
    finally:
        for database in upgraded:
            drop_database(admin_url, database.name)


async def test_if_empty_adds_the_later_parts_to_a_company_seeded_before_them(
    migrated: Migrated,
) -> None:
    older, at_once = [await asyncio.to_thread(migrated) for _ in range(2)]
    # A company seeded by a version without payroll and the parts after it: only the parts there
    # were then.
    await store_only(older, (SeedPart.COMPANY, SeedPart.TIME_AND_LEAVE))
    before = table_digests(older)

    result = await seed_company(older, if_empty=True)
    await seed_company(at_once)

    assert result == SeedResult(SeedOutcome.SEEDED, SIZE, AFTER_TIME_AND_LEAVE)
    after = table_digests(older)
    # The new parts write as many rows as when the company is seeded at once (their ids and
    # times differ, because the seed's clock had been read less often by then) ...
    counts = {table: rows for table, (rows, _) in after.items() if table != "audit.audit_log"}
    assert counts == {
        table: rows
        for table, (rows, _) in table_digests(at_once).items()
        if table != "audit.audit_log"
    }
    # ... and leave the earlier parts alone, except the approvals they add (payroll runs, the
    # pending bank-account change and the job opening waiting for approval), the bank account
    # that change clears, and the two approved absences the assistant's part adds to Arjun's team
    # (their requests, approvals, availability, ledger and attendance rows).
    earlier = set(after) - LATER_PART_TABLES
    assert {table for table in earlier if after[table] != before[table]} == {
        "app.approvals",
        "app.attendance",
        "app.availability",
        "app.employee_private",
        "app.leave_ledger",
        "app.leave_requests",
        "audit.audit_log",
    }
    assert fetch_all(
        older.owner_url, "SELECT after -> 'parts' FROM audit.audit_log ORDER BY seq"
    ) == [(["company", "time-and-leave"],), ([part.value for part in AFTER_TIME_AND_LEAVE],)]
    assert await seed_company(older, if_empty=True) == SeedResult(SeedOutcome.SKIPPED, 0)


async def test_if_empty_never_adds_demo_data_to_people_the_seed_did_not_create(
    migrated: Migrated,
) -> None:
    database = await asyncio.to_thread(migrated)
    execute(
        database.owner_url,
        "INSERT INTO app.locations (id, name, city, state_code, timezone, created_at, "
        "updated_at, version) VALUES (uuidv7(), 'Head office', 'Pune', 'MH', 'Asia/Kolkata', "
        "now(), now(), 1)",
    )

    result = await seed_company(database, if_empty=True)

    assert result == SeedResult(SeedOutcome.SKIPPED, 0)
    assert count(database, "SELECT count(*) FROM app.leave_types") == 0


async def test_a_size_out_of_range_is_refused_before_connecting() -> None:
    with pytest.raises(ValueError, match="size"):
        await seed_database(UNREACHABLE, seed=1, size=5, anchor=ANCHOR, gateway=fake_gateway())


# The command line, as the compose `migrate` service runs it.


def run(database: Database, *args: str, password: str | None = None) -> tuple[int, str, str]:
    result = CliRunner().invoke(
        cli.app,
        list(args),
        input=password,
        env={"DATABASE_URL_DIRECT": database.owner_url, "VERVE_SEED_ANCHOR_DATE": "2026-10-26"},
    )
    return result.exit_code, plain(result.stdout), plain(result.stderr)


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


def test_the_cli_reindexes_the_policy_library_as_the_schema_owner(migrated: Migrated) -> None:
    database = migrated()

    code, stdout, stderr = run(database, "knowledge", "reindex")

    assert code == 0, stderr
    assert "Cleared 0 passage vectors of other models" in stdout
    assert database.owner_url not in stdout + stderr


def test_the_cli_refuses_a_short_password_before_connecting() -> None:
    result = CliRunner().invoke(
        cli.app,
        ["users", "set-password", PRIYA],
        input="too short",
        env={"DATABASE_URL_DIRECT": UNREACHABLE},
    )

    assert result.exit_code == 2
    assert "The password must be 15 to 128 characters long." in plain(result.stderr)
