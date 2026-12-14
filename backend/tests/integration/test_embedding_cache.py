"""The embedding cache in `ai.embedding_cache`: only the system sees it, and a row never changes.

The seeded company is copied once for this module and the schema owner caches two vectors.
Every statement runs in a transaction that is rolled back, and every context takes turns on one
pooled connection, so no context may leak into the next.
"""

import hashlib
import struct
from collections.abc import Iterator
from datetime import date
from typing import Any, Final

import psycopg
import pytest

from testkit import LogCapture
from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import CHANGED, REFUSED, UNCHANGED, persona_principals, user_context
from testkit.talent import attempt, one, one_connection, visible_rows
from verve.ai.llm.embedding_cache import DIMENSIONS, DatabaseEmbeddingCache, text_digest
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

MODEL: Final = "@cf/baai/bge-small-en-v1.5:cls"
TABLE: Final = "ai.embedding_cache"
# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "pune_employee", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,
    "arjun": Persona.ARJUN,
    "meera": Persona.MEERA,
    "kabir": Persona.KABIR,
}
# A vector as pgvector's text form, for the raw statements.
PROBE_VECTOR: Final = "[" + ",".join(["0.5"] + ["0"] * (DIMENSIONS - 1)) + "]"

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    "add a vector": (
        "INSERT INTO ai.embedding_cache (model, text_sha256, embedding, created_at) "
        "VALUES (:model, sha256('probe'::bytea), CAST(:vector AS vector), now())",
        "DDDDDDR",
    ),
    # A cached vector is never changed: another vector for a text is another model's.
    "change a vector": (
        "UPDATE ai.embedding_cache SET embedding = CAST(:vector AS vector) "
        "WHERE text_sha256 = sha256('seeded one'::bytea)",
        "DDDDDDD",
    ),
    "delete a vector": (
        "DELETE FROM ai.embedding_cache WHERE text_sha256 = sha256('seeded one'::bytea)",
        "NNNNNNR",
    ),
}


def vector(first: float, second: float = 0.0) -> list[float]:
    return [first, second] + [0.0] * (DIMENSIONS - 2)


def as_float32(value: float) -> float:
    rounded: float = struct.unpack("<f", struct.pack("<f", value))[0]
    return rounded


@pytest.fixture(scope="module")
def cached(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the seeded company with two cached vectors."""
    copy = copy_database(admin_url, roles, company_template.name)
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        for text in ("seeded one", "seeded two"):
            conn.execute(
                "INSERT INTO ai.embedding_cache (model, text_sha256, embedding, created_at) "
                "VALUES (%s, %s, %s::vector, now())",
                (MODEL, hashlib.sha256(text.encode()).digest(), PROBE_VECTOR),
            )
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(cached: Database) -> dict[str, RequestContext | None]:
    principals = persona_principals(cached.owner_url)
    user_id, employee_id = fetch_all(
        cached.owner_url,
        "SELECT u.id, u.employee_id FROM app.users u JOIN app.employees e "
        "ON e.id = u.employee_id JOIN app.locations l ON l.id = e.location_id "
        "WHERE u.role = 'employee' AND e.status = 'active' AND l.city = 'Pune' "
        "ORDER BY u.email LIMIT 1",
    )[0]
    pune_employee = Principal(user_id, employee_id, Role.EMPLOYEE)
    personas = {who: user_context(principals[persona]) for who, persona in PERSONAS.items()}
    return {
        "nobody": None,
        "pune_employee": user_context(pune_employee),
        "system": system_context("test"),
    } | personas


async def test_only_the_system_reads_the_cache(
    cached: Database, contexts: dict[str, RequestContext | None]
) -> None:
    async with one_connection(cached.app_url) as sessions:
        seen = {who: await visible_rows(sessions, contexts[who], TABLE) for who in WHO}

    assert seen == dict.fromkeys(WHO, 0) | {"system": 2}


@pytest.mark.parametrize("change", list(WRITES))
async def test_only_the_system_adds_and_deletes_and_nobody_changes_a_vector(
    cached: Database, contexts: dict[str, RequestContext | None], change: str
) -> None:
    statement, expected = WRITES[change]
    params: dict[str, Any] = {"model": MODEL, "vector": PROBE_VECTOR}
    async with one_connection(cached.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, params) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


def test_the_app_role_may_not_update_the_cache(cached: Database) -> None:
    privileges = fetch_all(
        cached.admin_url,
        "SELECT p, has_table_privilege('verve_app', %s, p) FROM unnest(%s::text[]) AS p ORDER BY p",
        (TABLE, ["DELETE", "INSERT", "SELECT", "UPDATE"]),
    )

    assert privileges == [("DELETE", True), ("INSERT", True), ("SELECT", True), ("UPDATE", False)]


def test_the_table_refuses_a_digest_or_model_of_the_wrong_length(cached: Database) -> None:
    insert = (
        "INSERT INTO ai.embedding_cache (model, text_sha256, embedding, created_at) "
        "VALUES (%s, %s, %s::vector, now())"
    )
    with psycopg.connect(libpq_url(cached.owner_url)) as conn:
        for model, digest in ((MODEL, b"short"), ("", bytes(32)), ("m" * 101, bytes(32))):
            with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                conn.execute(insert, (model, digest, PROBE_VECTOR))
        with pytest.raises(psycopg.errors.DataException), conn.transaction():
            conn.execute(insert, (MODEL, bytes(32), "[1,2,3]"))


async def test_the_cache_keeps_vectors_by_model_and_exact_text(cached: Database) -> None:
    model = "round-trip:cls"
    async with one_connection(cached.app_url) as sessions:
        cache = DatabaseEmbeddingCache(sessions)
        await cache.put(model, ["Sick leave?", "Pay day?"], [vector(0.1, -2.5), vector(3.0)])
        found = await cache.get(model, ["Pay day?", "sick leave?", "Sick leave?"])
        other_model = await cache.get(MODEL, ["Sick leave?"])

    assert found[0] == vector(3.0)
    assert found[1] is None
    assert found[2] is not None
    assert found[2][:2] == [as_float32(0.1), -2.5]
    assert other_model == [None]
    created = one(
        cached.owner_url,
        "SELECT created_at::date FROM ai.embedding_cache WHERE model = %s AND text_sha256 = %s",
        ("round-trip:cls", text_digest("Sick leave?")),
    )
    assert created == date(2026, 10, 26)


async def test_a_cached_vector_keeps_its_first_value(cached: Database) -> None:
    model = "first-wins:cls"
    async with one_connection(cached.app_url) as sessions:
        cache = DatabaseEmbeddingCache(sessions)
        await cache.put(model, ["a"], [vector(1.0)])
        await cache.put(model, ["a", "b"], [vector(9.0), vector(2.0)])
        found = await cache.get(model, ["a", "b", "a"])

    assert found == [vector(1.0), vector(2.0), vector(1.0)]
    assert await_count(cached, model) == 2


def await_count(database: Database, model: str) -> int:
    count: int = one(
        database.owner_url, "SELECT count(*) FROM ai.embedding_cache WHERE model = %s", (model,)
    )
    return count


async def test_a_cache_the_database_refuses_misses_and_skips_with_a_log_line(
    cached: Database, logs: LogCapture
) -> None:
    unreachable = "postgresql://verve_app:unused@127.0.0.1:1/none"
    async with one_connection(unreachable) as sessions:
        cache = DatabaseEmbeddingCache(sessions)
        found = await cache.get(MODEL, ["seeded one"])
        await cache.put(MODEL, ["new text"], [vector(1.0)])

    assert found == [None]
    (read,) = logs.events("embedding_cache_read_failed")
    (write,) = logs.events("embedding_cache_write_failed")
    assert (read["level"], read["model"], write["level"]) == ("warning", MODEL, "warning")
    assert "unused" not in logs.text
    assert await_count(cached, MODEL) == 2


async def test_an_empty_call_touches_nothing(cached: Database) -> None:
    async with one_connection(cached.app_url) as sessions:
        cache = DatabaseEmbeddingCache(sessions)
        assert await cache.get(MODEL, []) == []
        await cache.put(MODEL, [], [])
