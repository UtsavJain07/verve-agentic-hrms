"""Row-level security of the policy library's three tables, by raw SQL as the application.

The seeded company is copied once for this module, with a document that has only a draft and
one with no version added. Every statement runs in a transaction that is rolled back, and every
context takes turns on one pooled connection, so no context may leak into the next. Contexts:
none, Priya (an employee in Engineering, Bengaluru), a seeded employee of the Pune office outside
Engineering, Arjun (a manager in Engineering), Meera (HR), Kabir (an admin) and the system.
"""

import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text

from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.databases import fetch_all as rows_of
from testkit.rls import attempt, persona_principals, user_context, visible_rows
from testkit.talent import one_connection
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "pune", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,
    "arjun": Persona.ARJUN,
    "meera": Persona.MEERA,
    "kabir": Persona.KABIR,
}
TABLES: Final = ("app.documents", "app.document_versions", "app.document_chunks")
EVERYONE: Final = frozenset(
    {
        "leave-policy",
        "attendance-policy",
        "remote-work-policy",
        "travel-expense-policy",
        "code-of-conduct",
        "posh-policy",
        "benefits-guide",
        "payroll-faq",
        "it-security-policy",
        "holiday-calendar",
        "onboarding-guide",
    }
)
RESTRICTED: Final = frozenset(
    {"on-call-policy", "manager-handbook", "compensation-guidelines", "pune-office-guide"}
)
ADDED: Final = frozenset({"probe-draft", "probe-bare"})
# The documents each context reads.
DOCUMENTS: Final = {
    "nobody": frozenset(),
    "priya": EVERYONE | {"on-call-policy"},
    "pune": EVERYONE | {"pune-office-guide"},
    "arjun": EVERYONE | {"on-call-policy", "manager-handbook"},
    "meera": EVERYONE | RESTRICTED | ADDED,
    "kabir": EVERYONE | RESTRICTED | ADDED,
    "system": EVERYONE | RESTRICTED | ADDED,
}
PUNE_EMPLOYEE: Final = (
    "SELECT u.id, u.employee_id FROM app.users u JOIN app.employees e ON e.id = u.employee_id "
    "JOIN app.locations l ON l.id = e.location_id JOIN app.departments d "
    "ON d.id = e.department_id WHERE u.role = 'employee' AND u.is_active AND l.city = 'Pune' "
    "AND d.code <> 'ENG' ORDER BY e.code LIMIT 1"
)
ADD_DOCUMENTS: Final = (
    "INSERT INTO app.documents (id, doc_key, title, category, created_by, created_at, "
    "updated_at, version) VALUES (%(probe_draft)s, 'probe-draft', 'Probe draft', 'general', "
    "%(meera_user)s, now(), now(), 1), (%(probe_bare)s, 'probe-bare', 'Probe bare', 'general', "
    "%(meera_user)s, now(), now(), 1)"
)
ADD_DRAFT: Final = (
    "INSERT INTO app.document_versions (id, document_id, number, title, status, effective_from, "
    "file_id, filename, content_type, size_bytes, ingest_status, uploaded_by, created_at, "
    "updated_at, version) SELECT %(draft)s, %(probe_draft)s, 1, 'Probe draft', 'draft', "
    "current_date, file_id, 'probe.md', content_type, size_bytes, 'queued', %(meera_user)s, "
    "now(), now(), 1 FROM app.document_versions WHERE id = %(leave_v2)s"
)
NEW_DOCUMENT: Final = (
    "INSERT INTO app.documents (doc_key, title, category, created_by, created_at, updated_at, "
    "version) VALUES ('probe-new', 'Probe new', 'general', :meera_user, now(), now(), 1)"
)
NEW_VERSION: Final = (
    "INSERT INTO app.document_versions (document_id, number, title, status, effective_from, "
    "file_id, filename, content_type, size_bytes, ingest_status, uploaded_by, created_at, "
    "updated_at, version) VALUES (:probe_bare, 1, 'Probe bare', 'draft', current_date, "
    ":leave_file, 'probe.md', 'text/markdown', 100, 'queued', :meera_user, now(), now(), 1)"
)
NEW_PASSAGE: Final = (
    "INSERT INTO app.document_chunks (version_id, document_id, ordinal, char_start, char_end, "
    "header, content, token_count, created_at) "
    "VALUES (:leave_v2, :leave, 999, 0, 1, 'Leave policy', 'S', 4, now())"
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    # HR, admins and the system manage documents; only the system removes one.
    "add a document": (NEW_DOCUMENT, "DDDDRRR"),
    "rename the leave policy": (
        "UPDATE app.documents SET title = 'Leave rules' WHERE id = :leave",
        "NNNNRRR",
    ),
    "remove a document without versions": (
        "DELETE FROM app.documents WHERE id = :probe_bare",
        "NNNNNNR",
    ),
    "add a version": (NEW_VERSION, "DDDDRRR"),
    "note a change on a draft": (
        "UPDATE app.document_versions SET change_note = 'Checked.' WHERE id = :draft",
        "NNNNRRR",
    ),
    "discard a draft": ("DELETE FROM app.document_versions WHERE id = :draft", "NNNNRRR"),
    # A published version is archived or superseded, never deleted.
    "delete a published version": (
        "DELETE FROM app.document_versions WHERE id = :leave_v2",
        "NNNNNNN",
    ),
    # Passages are the system's: the job writes them, the services rewrite their copies.
    "add a passage": (NEW_PASSAGE, "DDDDDDR"),
    "unpublish a passage": (
        "UPDATE app.document_chunks SET published = false WHERE id = :leave_passage",
        "NNNNNNR",
    ),
    "delete a passage": (
        "DELETE FROM app.document_chunks WHERE id = :leave_passage",
        "NNNNNNR",
    ),
}


@dataclass(frozen=True, slots=True)
class Secured:
    """The module's copy of the seeded company.

    Attributes:
        database: The copy.
        ids: The ids the statements name, by name.
        pune: The seeded employee of the Pune office.
    """

    database: Database
    ids: Mapping[str, Any]
    pune: Principal


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Secured]:
    """A copy of the seeded company with a draft-only document and a bare one added."""
    copy = copy_database(admin_url, roles, company_template.name)
    url = copy.owner_url
    ((leave, leave_v2, leave_file, passage),) = rows_of(
        url,
        "SELECT d.id, v.id, v.file_id, (SELECT c.id FROM app.document_chunks c "
        "WHERE c.version_id = v.id "
        "ORDER BY c.ordinal LIMIT 1) FROM app.documents d JOIN app.document_versions v "
        "ON v.document_id = d.id WHERE d.doc_key = 'leave-policy' AND v.number = 2",
    )
    ((pune_user, pune_employee),) = rows_of(url, PUNE_EMPLOYEE)
    ids = {
        "leave": leave,
        "leave_v2": leave_v2,
        "leave_file": leave_file,
        "leave_passage": passage,
        "probe_draft": uuid.uuid4(),
        "probe_bare": uuid.uuid4(),
        "draft": uuid.uuid4(),
        "meera_user": persona_principals(url)[Persona.MEERA].user_id,
    }
    with psycopg.connect(libpq_url(url)) as conn:
        conn.execute(ADD_DOCUMENTS, ids)
        conn.execute(ADD_DRAFT, ids)
    yield Secured(copy, ids, Principal(pune_user, pune_employee, Role.EMPLOYEE))
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(secured: Secured) -> dict[str, RequestContext | None]:
    people = persona_principals(secured.database.owner_url)
    personas = {who: user_context(people[persona]) for who, persona in PERSONAS.items()}
    return {
        "nobody": None,
        "system": system_context("test"),
        "pune": user_context(secured.pune),
    } | personas


async def read_as(
    secured: Secured, contexts: Mapping[str, RequestContext | None], query: str
) -> dict[str, list[tuple[Any, ...]]]:
    """Run one query in every context, each in a transaction rolled back, on one connection."""
    seen: dict[str, list[tuple[Any, ...]]] = {}
    async with one_connection(secured.database.app_url) as sessions:
        for who in WHO:
            async with sessions() as session:
                session.info[CONTEXT_KEY] = contexts[who]
                try:
                    seen[who] = [tuple(row) for row in await session.execute(text(query))]
                finally:
                    await session.rollback()
    return seen


async def test_each_context_reads_the_documents_meant_for_it(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    seen = await read_as(secured, contexts, "SELECT doc_key FROM app.documents")

    assert {who: {key for (key,) in rows} for who, rows in seen.items()} == DOCUMENTS


async def test_readers_see_only_the_published_versions_of_the_documents_they_read(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    seen = await read_as(
        secured,
        contexts,
        "SELECT d.doc_key, v.number FROM app.document_versions v "
        "LEFT JOIN app.documents d ON d.id = v.document_id",
    )
    every = {
        (key, number)
        for key, number in rows_of(
            secured.database.owner_url,
            "SELECT d.doc_key, v.number FROM app.document_versions v "
            "JOIN app.documents d ON d.id = v.document_id",
        )
    }
    published = {
        (key, number)
        for key, number in rows_of(
            secured.database.owner_url,
            "SELECT d.doc_key, v.number FROM app.document_versions v "
            "JOIN app.documents d ON d.id = v.document_id WHERE v.status = 'published'",
        )
    }

    for who in WHO:
        expected = (
            every
            if who in {"meera", "kabir", "system"}
            else {(key, number) for key, number in published if key in DOCUMENTS[who]}
        )
        assert set(seen[who]) == expected, who
    # The superseded first leave policy, and the scheduled second remote work policy.
    assert ("leave-policy", 1) not in set(seen["priya"])
    assert ("remote-work-policy", 2) in set(seen["priya"])


async def test_readers_see_only_the_published_passages_meant_for_them(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    seen = await read_as(
        secured,
        contexts,
        "SELECT document_id, count(*) FROM app.document_chunks GROUP BY document_id",
    )
    rows = rows_of(
        secured.database.owner_url,
        "SELECT d.id, d.doc_key, count(*), count(*) FILTER (WHERE c.published) "
        "FROM app.document_chunks c JOIN app.documents d ON d.id = c.document_id "
        "GROUP BY d.id, d.doc_key",
    )
    every = {document: total for document, _, total, _ in rows}

    for who in WHO:
        expected = (
            every
            if who in {"meera", "kabir", "system"}
            else {document: shown for document, key, _, shown in rows if key in DOCUMENTS[who]}
        )
        assert dict(seen[who]) == expected, who


async def test_one_select_per_table_runs_in_every_context(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    async with one_connection(secured.database.app_url) as sessions:
        counted = {
            (table, who): await visible_rows(sessions, contexts[who], table)
            for table in TABLES
            for who in WHO
        }

    assert all(counted[(table, "nobody")] == 0 for table in TABLES)
    assert all(
        counted[(table, "priya")] < counted[(table, "meera")] == counted[(table, "system")]
        for table in TABLES
    )


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_what_its_policy_allows(
    change: str, secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    statement, expected = WRITES[change]

    async with one_connection(secured.database.app_url) as sessions:
        outcomes = "".join(
            [await attempt(sessions, contexts[who], statement, secured.ids) for who in WHO]
        )

    assert outcomes == expected
