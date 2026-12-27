"""The audit log's hash chain: built at commit, verified in one query, broken by any tampering."""

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Final, LiteralString

import psycopg
import pytest
from alembic import command
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from testkit.databases import Database, fetch_all
from testkit.rls import sessions_on
from verve.core.clock import FrozenClock
from verve.core.context import (
    Channel,
    RequestContext,
    agent_context,
    mcp_context,
    system_context,
)
from verve.core.db import libpq_url, make_session_factory, sqlalchemy_url, transaction
from verve.core.ids import IdFactory
from verve.core.pagination import InvalidCursor
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit
from verve.modules.audit.models import AuditLog
from verve.modules.audit.schemas import AuditVerifyResult
from verve.ops.migrations import alembic_config

GENESIS: Final = bytes(32)
WRITERS: Final = 50
CHAIN: Final = (
    "SELECT seq, chain_seq, prev_hash, hash, audit.canonical(a) "
    "FROM audit.audit_log a ORDER BY chain_seq"
)
HR: Final = RequestContext(
    principal=Principal(uuid.uuid4(), uuid.uuid4(), Role.HR), channel=Channel.UI
)
# The revision before the audit log gained the access token's id.
BEFORE_TOKEN_ID: Final = "0036"
# Rows of every channel, written as the revision before the token's id wrote them.
EARLIER_ROWS: Final[tuple[LiteralString, ...]] = (
    "INSERT INTO audit.audit_log (at, actor_user_id, channel, action, entity_type, entity_id, "
    "before, after, request_id) VALUES (now(), gen_random_uuid(), 'ui', 'employee.updated', "
    "'employee', gen_random_uuid(), '{\"title\": \"A\"}', '{\"title\": \"B\"}', 'req-ui')",
    "INSERT INTO audit.audit_log (at, actor_user_id, channel, action, entity_type, entity_id, "
    "run_id) VALUES (now(), gen_random_uuid(), 'agent', 'leave.approved', 'leave_request', "
    "gen_random_uuid(), gen_random_uuid())",
    "INSERT INTO audit.audit_log (at, actor_user_id, channel, action, entity_type, after, "
    "request_id) VALUES (now(), gen_random_uuid(), 'mcp', 'leave.requested', 'leave_request', "
    "'{\"days\": 2}', 'req-mcp')",
    "INSERT INTO audit.audit_log (at, channel, action, entity_type) "
    "VALUES (now(), 'system', 'probe.written', 'probe')",
)


async def record_events(sessions: async_sessionmaker[AsyncSession], count: int) -> None:
    for number in range(count):
        async with transaction(sessions, HR) as session:
            await audit.record(
                session,
                action="employee.updated",
                entity_type="employee",
                entity_id=uuid.uuid4(),
                before={"title": f"Title {number}"},
                after={"title": f"Title {number + 1}", "password": "never stored"},
            )


async def record_then_fail(sessions: async_sessionmaker[AsyncSession], count: int) -> None:
    async with transaction(sessions, HR) as session:
        for _ in range(count):
            await audit.record(
                session, action="employee.updated", entity_type="employee", entity_id=None
            )
        raise LookupError("the change failed")


async def verify(sessions: async_sessionmaker[AsyncSession]) -> AuditVerifyResult:
    async with transaction(sessions, system_context("verify")) as session:
        return await audit.verify(session)


def as_owner(database: Database, *statements: LiteralString) -> None:
    with psycopg.connect(libpq_url(database.owner_url)) as conn:
        for statement in statements:
            conn.execute(statement)


def seq_at(database: Database, chain_seq: int) -> int:
    ((seq,),) = fetch_all(
        database.owner_url, "SELECT seq FROM audit.audit_log WHERE chain_seq = %s", (chain_seq,)
    )
    return int(seq)


@pytest.fixture
async def sessions(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with sessions_on(company.app_url) as factory:
        yield factory


async def test_every_committed_event_is_chained_in_commit_order(
    company: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await record_events(sessions, 4)

    rows = fetch_all(company.owner_url, CHAIN)
    assert [chain_seq for _, chain_seq, _, _, _ in rows] == [1, 2, 3, 4, 5]
    previous = GENESIS
    for _, _, prev_hash, hash_, canonical in rows:
        assert prev_hash == previous
        assert hash_ == hashlib.sha256(prev_hash + canonical.encode()).digest()
        previous = hash_
    result = await verify(sessions)
    assert (result.ok, result.checked, result.first_broken_seq, result.reason) == (
        True,
        5,
        None,
        None,
    )


async def test_secrets_never_reach_the_log(
    company: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await record_events(sessions, 1)

    ((after,),) = fetch_all(
        company.owner_url, "SELECT after FROM audit.audit_log ORDER BY seq DESC LIMIT 1"
    )
    assert after == {"title": "Title 1", "password": "[redacted]"}


@pytest.mark.parametrize(
    ("tampering", "broken_at", "reason"),
    [
        (
            ('UPDATE audit.audit_log SET after = \'{"title": "Edited"}\' WHERE chain_seq = 3',),
            3,
            "hash mismatch",
        ),
        (("DELETE FROM audit.audit_log WHERE chain_seq = 3",), 4, "missing event"),
        (
            (
                "UPDATE audit.audit_log SET chain_seq = 100 WHERE chain_seq = 3",
                "UPDATE audit.audit_log SET chain_seq = 3 WHERE chain_seq = 4",
                "UPDATE audit.audit_log SET chain_seq = 4 WHERE chain_seq = 100",
            ),
            4,
            "broken link",
        ),
        (
            # Re-hashing the edited row is not enough: the next row still names the old hash.
            (
                'UPDATE audit.audit_log SET after = \'{"title": "Edited"}\' WHERE chain_seq = 3',
                "UPDATE audit.audit_log a SET hash = sha256(a.prev_hash || "
                "convert_to(audit.canonical(a), 'UTF8')) WHERE chain_seq = 3",
            ),
            4,
            "broken link",
        ),
    ],
    ids=["edited", "deleted", "reordered", "edited-and-rehashed"],
)
async def test_tampering_is_reported_at_the_first_broken_event(
    company: Database,
    sessions: async_sessionmaker[AsyncSession],
    tampering: tuple[LiteralString, ...],
    broken_at: int,
    reason: str,
) -> None:
    await record_events(sessions, 4)
    # The row that ends up at the reported position, before anything moves.
    expected_seq = seq_at(company, broken_at)

    as_owner(company, *tampering)
    result = await verify(sessions)

    assert (result.ok, result.first_broken_seq, result.reason) == (False, expected_seq, reason)


async def test_an_event_written_around_the_chain_is_reported(
    company: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await record_events(sessions, 2)
    as_owner(
        company,
        "ALTER TABLE audit.audit_log DISABLE TRIGGER audit_chain",
        "INSERT INTO audit.audit_log (at, channel, action, entity_type) "
        "VALUES (now(), 'system', 'probe.unchained', 'probe')",
        "ALTER TABLE audit.audit_log ENABLE TRIGGER audit_chain",
    )
    ((unchained,),) = fetch_all(
        company.owner_url, "SELECT seq FROM audit.audit_log WHERE chain_seq IS NULL"
    )

    result = await verify(sessions)

    assert (result.ok, result.first_broken_seq, result.reason) == (
        False,
        unchained,
        "unchained event",
    )
    assert result.checked == 3


async def test_concurrent_writers_leave_one_unbroken_chain(company: Database) -> None:
    clock = FrozenClock(date(2026, 10, 26))
    # One connection per writer, so every commit races for the head of the chain.
    engine = create_async_engine(sqlalchemy_url(company.app_url), pool_size=WRITERS, max_overflow=0)
    sessions = make_session_factory(engine, clock=clock, ids=IdFactory(clock, None, "test"))
    all_inserted = asyncio.Barrier(WRITERS)

    async def write(number: int) -> None:
        async with transaction(sessions, system_context("writer")) as session:
            await audit.record(
                session,
                action="probe.written",
                entity_type="probe",
                entity_id=None,
                after={"writer": number},
            )
            await all_inserted.wait()

    try:
        await asyncio.gather(*(write(number) for number in range(WRITERS)))
        result = await verify(sessions)
    finally:
        await engine.dispose()

    rows = fetch_all(company.owner_url, CHAIN)
    assert [chain_seq for _, chain_seq, _, _, _ in rows] == list(range(1, WRITERS + 2))
    assert (result.ok, result.checked) == (True, WRITERS + 1)


async def test_rolled_back_events_leave_nothing_behind(
    company: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    with pytest.raises(LookupError):
        await record_then_fail(sessions, 3)
    await record_events(sessions, 1)

    ((count, highest),) = fetch_all(
        company.owner_url, "SELECT count(*), max(seq) FROM audit.audit_log"
    )
    result = await verify(sessions)

    assert count == 2
    # The rolled-back rows used up sequence numbers, which the chain does not care about.
    assert highest == 5
    assert (result.ok, result.checked) == (True, 2)


async def test_events_are_listed_newest_first_a_page_at_a_time(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await record_events(sessions, 4)

    async def names(_session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        return dict.fromkeys(ids, "Meera Iyer")

    async with transaction(sessions, system_context("list")) as session:
        first, cursor = await audit.event_page(session, [], cursor=None, limit=3, names=names)
        second, end = await audit.event_page(session, [], cursor=cursor, limit=3, names=names)
        mine, _ = await audit.event_page(
            session,
            audit.EventFilters(actor_user_id=HR.user_id, action="employee.updated").conditions(),
            cursor=None,
            limit=10,
            names=names,
        )
        with pytest.raises(InvalidCursor):
            await audit.event_page(session, [], cursor="not-a-cursor", limit=3, names=names)

    seqs = [event.seq for event in first + second]
    assert seqs == sorted(seqs, reverse=True)
    assert len(seqs) == 5
    assert end is None
    assert [event.action for event in second] == ["employee.updated", "seed.generated"]
    assert len(mine) == 4
    assert {event.actor.name for event in mine if event.actor} == {"Meera Iyer"}
    assert all(event.chain_seq is not None for event in first + second)


def test_audit_rows_are_mapped_without_returning() -> None:
    # Most roles may add audit rows but not read them back, so inserts never use RETURNING.
    assert AuditLog.__table__.implicit_returning is False


async def test_events_can_be_filtered_by_what_they_are_about(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    employee = uuid.uuid4()
    async with transaction(sessions, HR) as session:
        await audit.record(
            session, action="employee.transferred", entity_type="employee", entity_id=employee
        )
    await record_events(sessions, 2)

    async def no_names(_session: AsyncSession, _ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {}

    async with transaction(sessions, system_context("list")) as session:
        about_employee, _ = await audit.event_page(
            session,
            audit.EventFilters(entity_type="employee", entity_id=employee).conditions(),
            cursor=None,
            limit=10,
            names=no_names,
        )
        about_seed, _ = await audit.event_page(
            session,
            audit.EventFilters(entity_type="seed").conditions(),
            cursor=None,
            limit=10,
            names=no_names,
        )

    assert [event.action for event in about_employee] == ["employee.transferred"]
    # An actor without a known name shows their id.
    assert about_employee[0].actor is not None
    assert about_employee[0].actor.name == str(HR.user_id)
    assert [(event.action, event.actor) for event in about_seed] == [("seed.generated", None)]


async def test_a_change_without_a_request_context_is_never_recorded(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with sessions() as session:
        with pytest.raises(audit.AuditContextMissingError):
            await audit.record(
                session, action="employee.updated", entity_type="employee", entity_id=None
            )


async def test_the_assistants_changes_carry_their_run(
    company: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id, entity_id = uuid.uuid4(), uuid.uuid4()
    assert HR.principal is not None

    async with transaction(sessions, agent_context(HR.principal, run_id)) as session:
        await audit.record(
            session, action="leave.approved", entity_type="leave_request", entity_id=entity_id
        )
    async with transaction(sessions, HR) as session:
        await audit.record(
            session, action="leave.rejected", entity_type="leave_request", entity_id=entity_id
        )

    rows = fetch_all(
        company.owner_url,
        "SELECT action, channel, actor_user_id, run_id FROM audit.audit_log "
        "WHERE entity_id = %s ORDER BY seq",
        (entity_id,),
    )
    assert rows == [
        ("leave.approved", "agent", HR.user_id, run_id),
        ("leave.rejected", "ui", HR.user_id, None),
    ]


async def test_an_mcp_change_carries_its_token_and_the_hash_covers_it(
    company: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    token_id, entity_id = uuid.uuid4(), uuid.uuid4()
    assert HR.principal is not None
    over_mcp = mcp_context(HR.principal, token_id=token_id, request_id="req-1", client_ip=None)

    async with transaction(sessions, over_mcp) as session:
        await audit.record(
            session, action="leave.requested", entity_type="leave_request", entity_id=entity_id
        )
    async with transaction(sessions, HR) as session:
        await audit.record(
            session, action="leave.cancelled", entity_type="leave_request", entity_id=entity_id
        )

    rows = fetch_all(
        company.owner_url,
        "SELECT action, channel, token_id, audit.canonical(a) FROM audit.audit_log a "
        "WHERE entity_id = %s ORDER BY seq",
        (entity_id,),
    )
    assert [(action, channel, token) for action, channel, token, _ in rows] == [
        ("leave.requested", "mcp", token_id),
        ("leave.cancelled", "ui", None),
    ]
    (_, _, _, with_token), (_, _, _, without_token) = rows
    assert f'"token_id": "{token_id}"' in with_token
    assert "token_id" not in without_token
    result = await verify(sessions)
    assert (result.ok, result.checked) == (True, 3)

    as_owner(
        company,
        "UPDATE audit.audit_log SET token_id = gen_random_uuid() WHERE token_id IS NOT NULL",
    )
    tampered = await verify(sessions)
    assert (tampered.ok, tampered.reason) == (False, "hash mismatch")


def test_only_an_mcp_row_may_carry_a_token_id(company: Database) -> None:
    with pytest.raises(psycopg.errors.CheckViolation, match="ck_audit_log_token_id"):
        as_owner(
            company,
            "INSERT INTO audit.audit_log (at, channel, action, entity_type, token_id) "
            "VALUES (now(), 'ui', 'probe.written', 'probe', gen_random_uuid())",
        )


async def test_the_token_id_leaves_every_earlier_rows_text_and_hash_unchanged(
    company: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    config = alembic_config(company.owner_url)
    # Alembic runs its own event loop, so it runs beside this test's.
    await asyncio.to_thread(command.downgrade, config, BEFORE_TOKEN_ID)
    as_owner(company, *EARLIER_ROWS)
    before = fetch_all(company.owner_url, CHAIN)

    await asyncio.to_thread(command.upgrade, config, "head")

    assert fetch_all(company.owner_url, CHAIN) == before
    assert not any("token_id" in canonical for _, _, _, _, canonical in before)
    result = await verify(sessions)
    assert (result.ok, result.checked) == (True, len(before))


def test_going_back_before_the_token_id_is_refused_while_a_row_carries_one(
    company: Database,
) -> None:
    as_owner(
        company,
        "INSERT INTO audit.audit_log (at, channel, action, entity_type, token_id) "
        "VALUES (now(), 'mcp', 'probe.written', 'probe', gen_random_uuid())",
    )

    with pytest.raises(DBAPIError, match="carry a token id"):
        command.downgrade(alembic_config(company.owner_url), BEFORE_TOKEN_ID)
