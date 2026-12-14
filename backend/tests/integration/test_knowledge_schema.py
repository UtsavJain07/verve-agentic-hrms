"""The knowledge tables as migrated: the models mirror them, and their constraints and guards hold.

Each test writes a user, a file, a document, a version and a passage as the database owner in a
transaction that is rolled back, so the shared migrated database stays empty. The owner bypasses
row-level security (tested in `test_rls_knowledge.py`), but not the CHECKs or the triggers.
"""

import uuid
from collections.abc import Iterator
from typing import Any, Final

import psycopg
import pytest
from psycopg.errors import CheckViolation, UniqueViolation
from sqlalchemy import Column
from sqlalchemy.dialects import postgresql

from testkit.databases import Database, fetch_all
from verve.core.db import libpq_url
from verve.core.models import Base
from verve.modules.knowledge.models import DocumentChunkRow, DocumentRow, DocumentVersionRow

MODELS: Final = (DocumentRow, DocumentVersionRow, DocumentChunkRow)
# How Postgres's format_type() spells each type these models compile to.
POSTGRES_TYPES: Final = {
    "BOOLEAN": "boolean",
    "DATE": "date",
    "INTEGER": "integer",
    "JSONB": "jsonb",
    "SMALLINT": "smallint",
    "TEXT": "text",
    "TEXT[]": "text[]",
    "TIMESTAMP WITH TIME ZONE": "timestamp with time zone",
    "TSVECTOR": "tsvector",
    "UUID": "uuid",
    "UUID[]": "uuid[]",
    "VARCHAR": "text",
    "VECTOR(384)": "vector(384)",
}
COLUMNS: Final = (
    "SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull, "
    "a.attgenerated <> '' FROM pg_attribute a WHERE a.attrelid = %s::regclass "
    "AND a.attnum > 0 AND NOT a.attisdropped"
)
FINAL_ERROR: Final = "VR001"
IDS: Final = {
    name: uuid.uuid4() for name in ("user", "file", "document", "draft", "published", "chunk")
}
ROWS: Final = (
    "INSERT INTO app.users (id, email, role, is_active, created_at, updated_at, version) "
    "VALUES (%(user)s, 'probe.librarian@example.com', 'hr', true, now(), now(), 1)",
    "INSERT INTO app.files (id, sha256, content_type, size_bytes, data, filename, created_at) "
    "VALUES (%(file)s, sha256(decode('0102', 'hex')), 'text/plain', 2, decode('0102', 'hex'), "
    "'probe.txt', now())",
    "INSERT INTO app.documents (id, doc_key, title, category, listed, created_by, created_at, "
    "updated_at, version) VALUES (%(document)s, 'probe-policy', 'Probe policy', 'general', "
    "true, %(user)s, now(), now(), 1)",
    "INSERT INTO app.document_versions (id, document_id, number, title, status, effective_from, "
    "file_id, filename, content_type, size_bytes, pages, text, blocks, ingest_status, "
    "ingest_started_at, ingest_finished_at, chunk_count, uploaded_by, published_at, "
    "published_by, created_at, updated_at, version) VALUES "
    "(%(published)s, %(document)s, 1, 'Probe policy', 'published', '2026-04-01', %(file)s, "
    "'probe.txt', 'text/plain', 2, NULL, 'Probe text.', '[]', 'indexed', now(), now(), 1, "
    "%(user)s, now(), %(user)s, now(), now(), 1), "
    "(%(draft)s, %(document)s, 2, 'Probe policy', 'draft', '2026-11-01', %(file)s, "
    "'probe.txt', 'text/plain', 2, NULL, NULL, NULL, 'queued', NULL, NULL, 0, %(user)s, NULL, "
    "NULL, now(), now(), 1)",
    "INSERT INTO app.document_chunks (id, version_id, document_id, ordinal, char_start, "
    "char_end, header, content, token_count, published, created_at) VALUES "
    "(%(chunk)s, %(published)s, %(document)s, 0, 0, 11, 'Probe policy (v1)', 'Probe text.', "
    "8, true, now())",
)


@pytest.fixture
def conn(database: Database) -> Iterator[psycopg.Connection[Any]]:
    """A connection as the owner with the probe rows written, rolled back at the end."""
    with psycopg.connect(libpq_url(database.owner_url)) as connection:
        for statement in ROWS:
            connection.execute(statement, IDS)
        yield connection
        connection.rollback()


def postgres_type(column: Column[object]) -> str:
    return POSTGRES_TYPES[column.type.compile(dialect=postgresql.dialect())]


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__tablename__)
def test_the_model_mirrors_its_table(database: Database, model: type[Base]) -> None:
    table = model.__table__
    rows = fetch_all(database.admin_url, COLUMNS, (table.fullname,))
    in_database = {
        name: (type_name, nullable, generated) for name, type_name, nullable, generated in rows
    }

    assert set(in_database) == {column.name for column in table.columns}
    for column in table.columns:
        type_name, nullable, generated = in_database[column.name]
        assert type_name == postgres_type(column), column.name
        assert generated is (column.computed is not None), column.name
        if not generated:
            assert nullable is column.nullable, column.name


def test_the_keyword_vector_weighs_the_header_over_the_content(
    conn: psycopg.Connection[Any],
) -> None:
    row = conn.execute(
        "SELECT tsv::text FROM app.document_chunks WHERE id = %s", (IDS["chunk"],)
    ).fetchone()

    assert row is not None
    assert "'probe':1A,4B" in row[0]


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("title", "'Renamed policy'"),
        ("effective_from", "'2026-05-01'"),
        ("text", "'Other text.'"),
        ("blocks", "'[{}]'"),
        ("file_id", "gen_random_uuid()"),
    ],
)
def test_a_published_version_keeps_what_was_uploaded_and_read(
    conn: psycopg.Connection[Any], column: str, value: str
) -> None:
    with pytest.raises(psycopg.Error) as raised:
        conn.execute(
            f"UPDATE app.document_versions SET {column} = {value} WHERE id = %s",  # noqa: S608
            (IDS["published"],),
        )

    assert raised.value.sqlstate == FINAL_ERROR


@pytest.mark.parametrize("status", ["superseded", "archived"])
def test_a_published_version_moves_forward(conn: psycopg.Connection[Any], status: str) -> None:
    conn.execute(
        "UPDATE app.document_versions SET status = %s WHERE id = %s", (status, IDS["published"])
    )
    (row,) = conn.execute(
        "SELECT status FROM app.document_versions WHERE id = %s", (IDS["published"],)
    ).fetchall()

    assert row == (status,)


@pytest.mark.parametrize(
    ("version", "status"),
    [("published", "draft"), ("draft", "archived"), ("draft", "superseded")],
)
def test_a_version_never_moves_back_or_skips_publishing(
    conn: psycopg.Connection[Any], version: str, status: str
) -> None:
    with pytest.raises(psycopg.Error) as raised:
        conn.execute(
            "UPDATE app.document_versions SET status = %s WHERE id = %s", (status, IDS[version])
        )

    assert raised.value.sqlstate == FINAL_ERROR


def test_a_draft_takes_its_text_and_counts_while_it_is_read(
    conn: psycopg.Connection[Any],
) -> None:
    conn.execute(
        "UPDATE app.document_versions SET ingest_status = 'chunking', ingest_started_at = now(), "
        "text = 'Read.', blocks = '[]', pages = 1 WHERE id = %s",
        (IDS["draft"],),
    )
    (row,) = conn.execute(
        "SELECT ingest_status, text FROM app.document_versions WHERE id = %s", (IDS["draft"],)
    ).fetchall()

    assert row == ("chunking", "Read.")


def test_a_second_draft_is_refused(conn: psycopg.Connection[Any]) -> None:
    with pytest.raises(UniqueViolation):
        conn.execute(
            "INSERT INTO app.document_versions (document_id, number, title, status, "
            "effective_from, file_id, filename, content_type, size_bytes, ingest_status, "
            "uploaded_by, created_at, updated_at, version) VALUES (%(document)s, 3, "
            "'Probe policy', 'draft', '2026-12-01', %(file)s, 'probe.txt', 'text/plain', 2, "
            "'queued', %(user)s, now(), now(), 1)",
            IDS,
        )


def test_two_published_versions_never_take_effect_on_the_same_day(
    conn: psycopg.Connection[Any],
) -> None:
    conn.execute(
        "UPDATE app.document_versions SET ingest_status = 'indexed', ingest_started_at = now(), "
        "ingest_finished_at = now(), text = 'Read.', blocks = '[]', effective_from = '2026-04-01' "
        "WHERE id = %s",
        (IDS["draft"],),
    )

    with pytest.raises(UniqueViolation):
        conn.execute(
            "UPDATE app.document_versions SET status = 'published', published_at = now(), "
            "published_by = %(user)s WHERE id = %(draft)s",
            IDS,
        )


def test_only_an_indexed_version_is_published(conn: psycopg.Connection[Any]) -> None:
    with pytest.raises(CheckViolation):
        conn.execute(
            "UPDATE app.document_versions SET status = 'published', published_at = now(), "
            "published_by = %(user)s WHERE id = %(draft)s",
            IDS,
        )


@pytest.mark.parametrize(
    "change",
    ["content = 'Other text.'", "header = 'Other header'", "ordinal = 3", "char_end = 5"],
)
def test_a_passage_keeps_what_it_says(conn: psycopg.Connection[Any], change: str) -> None:
    with pytest.raises(psycopg.Error) as raised:
        conn.execute(
            f"UPDATE app.document_chunks SET {change} WHERE id = %s",  # noqa: S608
            (IDS["chunk"],),
        )

    assert raised.value.sqlstate == FINAL_ERROR


def test_a_passage_takes_a_vector_and_new_flags(conn: psycopg.Connection[Any]) -> None:
    vector = "[" + ",".join(["0.1"] * 384) + "]"
    conn.execute(
        "UPDATE app.document_chunks SET embedding = %s::vector, embedding_model = 'probe', "
        "published = false, acl_roles = '{manager}' WHERE id = %s",
        (vector, IDS["chunk"]),
    )
    (row,) = conn.execute(
        "SELECT embedding_model, published, acl_roles FROM app.document_chunks WHERE id = %s",
        (IDS["chunk"],),
    ).fetchall()

    assert row == ("probe", False, ["manager"])


@pytest.mark.parametrize(
    "change",
    [
        "archived_at = now()",
        "doc_key = 'Probe Policy'",
        "acl_roles = '{system}'",
        "acl_departments = ARRAY[NULL]::uuid[]",
    ],
)
def test_a_document_refuses_what_its_checks_forbid(
    conn: psycopg.Connection[Any], change: str
) -> None:
    with pytest.raises(CheckViolation):
        conn.execute(
            f"UPDATE app.documents SET {change} WHERE id = %s",  # noqa: S608
            (IDS["document"],),
        )


def test_discarding_a_draft_takes_its_passages_with_it(conn: psycopg.Connection[Any]) -> None:
    conn.execute("DELETE FROM app.document_versions WHERE id = %s", (IDS["published"],))
    (row,) = conn.execute(
        "SELECT count(*) FROM app.document_chunks WHERE version_id = %s", (IDS["published"],)
    ).fetchall()

    assert row == (0,)
