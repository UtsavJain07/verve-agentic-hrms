"""The vector index under row-level security: an iterative scan finds every passage it should.

An HNSW scan stops after `ef_search` passages, and row-level security filters them afterwards: when
the asker may read only 5% of the passages, a plain scan of 100 finds about 5 the asker may read,
and the question gets an answer from almost nothing. pgvector's iterative scan
(`hnsw.iterative_scan = relaxed_order`) keeps scanning until it has found the 30 asked for. This
test writes a version of 3,000 passages with only every twentieth marked published (the asker
reads those 5%), forces the vector index, and compares both scans.
"""

import random
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final

import psycopg
import pytest
from sqlalchemy import text

from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rag import published_version
from testkit.rls import persona_principals, user_context
from testkit.talent import one_connection
from verve.ai.rag.retrieval import (
    DEFAULT_CONFIG,
    VECTOR_SQL,
    RetrievalConfig,
    nearest_chunks,
    vector_literal,
)
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.modules.identity.schemas import Persona

PASSAGES: Final = 3000
VISIBLE_EVERY: Final = 20  # 5%
DIMENSIONS: Final = 384
MODEL: Final = "fake/hash-384-v1"
INDEX: Final = "ix_document_chunks_embedding"


@dataclass(frozen=True, slots=True)
class Crowded:
    """A company copy with a policy of 3,000 passages, 150 of them readable."""

    database: Database
    version_id: uuid.UUID
    query: list[float]


def unit_vector(rng: random.Random) -> list[float]:
    values = [rng.gauss(0.0, 1.0) for _ in range(DIMENSIONS)]
    norm = sum(value * value for value in values) ** 0.5
    return [value / norm for value in values]


@pytest.fixture(scope="module")
def crowded(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Crowded]:
    copy = copy_database(admin_url, roles, company_template.name)
    document_id, version_id = published_version(
        copy.owner_url,
        doc_key="crowded-policy",
        title="Crowded policy",
        effective_from=date(2026, 4, 1),
    )
    rng = random.Random(8)
    now = datetime(2026, 10, 1, tzinfo=UTC)
    rows = [
        (
            version_id,
            document_id,
            n,
            f"Crowded policy > Synthetic {n}",
            f"Synthetic passage {n}.",
            vector_literal(unit_vector(rng)),
            n % VISIBLE_EVERY == 0,
            now,
        )
        for n in range(PASSAGES)
    ]
    with psycopg.connect(libpq_url(copy.owner_url)) as conn, conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO app.document_chunks (version_id, document_id, ordinal, section_path, "
            "char_start, char_end, lead_chars, header, content, token_count, embedding, "
            "embedding_model, acl_roles, acl_departments, acl_locations, published, created_at) "
            "VALUES (%s, %s, %s, '{}', 0, 20, 0, %s, %s, 12, %s::vector, 'fake/hash-384-v1', "
            "'{}', '{}', '{}', %s, %s)",
            rows,
        )
        cursor.execute("ANALYZE app.document_chunks")
    yield Crowded(copy, version_id, unit_vector(rng))
    drop_database(admin_url, copy.name)


async def nearest(crowded: Crowded, *, iterative: bool) -> tuple[int, str]:
    """Return how many passages the employee's vector search finds, and the plan it used."""
    context = user_context(persona_principals(crowded.database.owner_url)[Persona.PRIYA])
    config = RetrievalConfig(iterative_scan=iterative)
    async with one_connection(crowded.database.app_url) as sessions, sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            # Forces the vector index: the version filter could otherwise read the passages
            # through the (version_id, ordinal) index and sort them all, an exact search that
            # never meets the problem. Only the vector index returns them in order unsorted.
            await session.execute(text("SELECT set_config('enable_sort', 'off', true)"))
            found = await nearest_chunks(
                session, crowded.query, [crowded.version_id], model=MODEL, config=config
            )
            plan = await session.execute(
                text(f"EXPLAIN {VECTOR_SQL.text}"),
                {
                    "q": vector_literal(crowded.query),
                    "versions": [crowded.version_id],
                    "model": MODEL,
                    "k": config.vector_k,
                },
            )
            explained = "\n".join(row[0] for row in plan)
        finally:
            await session.rollback()
    return len(found), explained


async def test_an_iterative_scan_finds_thirty_readable_passages_among_three_thousand(
    crowded: Crowded,
) -> None:
    found, plan = await nearest(crowded, iterative=True)

    assert INDEX in plan
    assert found == DEFAULT_CONFIG.vector_k


async def test_without_iterative_scans_row_level_security_leaves_fewer(crowded: Crowded) -> None:
    found, plan = await nearest(crowded, iterative=False)

    assert INDEX in plan
    assert found < DEFAULT_CONFIG.vector_k
