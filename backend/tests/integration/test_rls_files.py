"""Row-level security of stored files and resumes, by raw SQL as the app role.

The seeded company is copied once for this module, and the schema owner adds two open jobs:
job A, whose hiring manager is Arjun, and job B, whose hiring manager is another manager. Job A
has an application Priya interviews for and one without a panel; job B has one application. Each
of the three has a resume, two of them sharing one stored file, and a fourth application of job A
has none yet. One more file belongs to no record. Every statement runs in a transaction that is
rolled back, and every context takes turns on one pooled connection, so no context may leak into
the next.
"""

import hashlib
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import CHANGED, REFUSED, UNCHANGED, new_id, persona_principals, user_context
from testkit.talent import attempt, one, one_connection, visible_rows
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url, transaction
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "arjun", "other_manager", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee, on the panel of one application of job A
    "arjun": Persona.ARJUN,  # manager, hiring manager of job A
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
PEOPLE_ADMINS: Final = ("meera", "kabir", "system")

ALL: Final = "true"
NONE: Final = "false"
# A resume is seen by whoever sees its application: the hiring manager of the job, and the
# panelists of the application.
OF_MY_APPLICATIONS: Final = (
    "application_id IN (SELECT a.id FROM app.applications a JOIN app.requisitions r "
    "ON r.id = a.requisition_id WHERE r.hiring_manager_id = %(employee)s) "
    "OR application_id IN (SELECT p.application_id FROM app.interview_panelists p "
    "WHERE p.employee_id = %(employee)s)"
)
# Which rows each of WHO sees, as a condition the owner (who bypasses the policies) can count.
READS: Final = {
    # Files are read only through the record that owns them, as the system.
    "app.files": dict.fromkeys(WHO, NONE) | {"system": ALL},
    "app.resumes": {"nobody": NONE}
    | dict.fromkeys(("priya", "arjun", "other_manager"), OF_MY_APPLICATIONS)
    | dict.fromkeys(PEOPLE_ADMINS, ALL),
}

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    "files: add one": (
        "INSERT INTO app.files (sha256, content_type, size_bytes, data, filename, created_at) "
        "VALUES (sha256(decode('0101', 'hex')), 'text/plain', 2, decode('0101', 'hex'), "
        "'probe.txt', now())",
        "DDDDDDR",
    ),
    # A stored file never changes: other bytes are another file.
    "files: rename one": (
        "UPDATE app.files SET filename = 'renamed.pdf' WHERE id = :orphan_file",
        "DDDDDDD",
    ),
    "files: delete the one no record points to": (
        "DELETE FROM app.files WHERE id = :orphan_file",
        "NNNNNNR",
    ),
    # HR and admins attach resumes; the careers form and the extraction job do it as the system.
    "resumes: add one": (
        "INSERT INTO app.resumes (application_id, file_id, filename, content_type, size_bytes, "
        "parse_status, created_at, updated_at, version) VALUES (:bare_application, "
        ":orphan_file, 'resume.pdf', 'application/pdf', :orphan_size, 'pending', now(), now(), 1)",
        "DDDDRRR",
    ),
    "resumes: replace the one Priya interviews for": (
        "UPDATE app.resumes SET version = version + 1 WHERE application_id = :seat_application",
        "NNNNRRR",
    ),
    "resumes: replace the one of job B": (
        "UPDATE app.resumes SET version = version + 1 WHERE application_id = :job_b_application",
        "NNNNRRR",
    ),
    # A resume is replaced, never deleted.
    "resumes: delete one": (
        "DELETE FROM app.resumes WHERE application_id = :seat_application",
        "DDDDDDD",
    ),
}


@dataclass(frozen=True, slots=True)
class FileRows:
    """Ids of the rows this module adds.

    Attributes:
        other_manager: The hiring manager of job B.
        seat_application: The application of job A that Priya interviews for.
        unpaneled_application: The application of job A without a panel.
        bare_application: The application of job A without a resume.
        job_b_application: The application of job B.
        shared_file: The file both other resumes share.
        orphan_file: The file no record points to.
        orphan_size: Its size.
    """

    other_manager: Principal
    seat_application: uuid.UUID
    unpaneled_application: uuid.UUID
    bare_application: uuid.UUID
    job_b_application: uuid.UUID
    shared_file: uuid.UUID
    orphan_file: uuid.UUID
    orphan_size: int


def other_manager(owner_url: str, arjun: Principal) -> Principal:
    """Return an active manager other than Arjun, to hire for job B."""
    ((user_id, employee_id),) = fetch_all(
        owner_url,
        "SELECT u.id, u.employee_id FROM app.users u JOIN app.employees e "
        "ON e.id = u.employee_id WHERE u.role = 'manager' AND e.status = 'active' "
        "AND e.id <> %s ORDER BY u.email LIMIT 1",
        (arjun.employee_id,),
    )
    return Principal(user_id, employee_id, Role.MANAGER)


def employee_of(principal: Principal) -> uuid.UUID:
    """Return the employee record of a person who must have one."""
    assert principal.employee_id is not None
    return principal.employee_id


def add_job(
    conn: psycopg.Connection, hiring_manager: uuid.UUID, created_by: uuid.UUID
) -> uuid.UUID:
    """Add an open job in the hiring manager's own department and office."""
    job = new_id()
    conn.execute(
        "INSERT INTO app.requisitions (id, title, department_id, location_id, employment_type, "
        "openings, hiring_manager_id, description_md, status, opened_at, created_by, "
        "created_at, updated_at, version) SELECT %s, 'Probe Engineer', e.department_id, "
        "e.location_id, 'full_time', 1, e.id, 'A job for the tests.', 'open', now(), %s, "
        "now(), now(), 1 FROM app.employees e WHERE e.id = %s",
        (job, created_by, hiring_manager),
    )
    return job


def add_application(conn: psycopg.Connection, job: uuid.UUID, name: str, stage: str) -> uuid.UUID:
    """Add a fictional candidate and their application to `job`, at `stage`."""
    candidate, application = new_id(), new_id()
    conn.execute(
        "INSERT INTO app.candidates (id, first_name, last_name, email, created_at, updated_at, "
        "version) VALUES (%s, %s, 'Probe', %s, now(), now(), 1)",
        (candidate, name, f"{name.lower()}.probe@mail.example.com"),
    )
    conn.execute(
        "INSERT INTO app.applications (id, requisition_id, candidate_id, stage, "
        "stage_entered_at, source, applied_at, created_at, updated_at, version) "
        "VALUES (%s, %s, %s, %s, now(), 'sourced', now(), now(), now(), 1)",
        (application, job, candidate, stage),
    )
    return application


def add_seat(
    conn: psycopg.Connection,
    application: uuid.UUID,
    job: uuid.UUID,
    panelist: uuid.UUID,
    scheduled_by: uuid.UUID,
) -> None:
    """Schedule a video interview of the application, with `panelist` on its panel."""
    interview = new_id()
    conn.execute(
        "INSERT INTO app.interviews (id, application_id, requisition_id, kind, starts_at, "
        "ends_at, mode, meeting_link, panel_ids, status, scheduled_by, created_at, updated_at, "
        "version) VALUES (%s, %s, %s, 'technical', now() + interval '1 day', "
        "now() + interval '25 hours', 'video', 'https://meet.example.com/probe', "
        "ARRAY[%s]::uuid[], 'scheduled', %s, now(), now(), 1)",
        (interview, application, job, panelist, scheduled_by),
    )
    conn.execute(
        "INSERT INTO app.interview_panelists (interview_id, employee_id, application_id, "
        "requisition_id, created_at) VALUES (%s, %s, %s, %s, now())",
        (interview, panelist, application, job),
    )


def add_file(conn: psycopg.Connection, data: bytes) -> uuid.UUID:
    """Store `data` as a PDF file and return its id."""
    file_id = new_id()
    conn.execute(
        "INSERT INTO app.files (id, sha256, content_type, size_bytes, data, filename, "
        "created_at) VALUES (%s, %s, 'application/pdf', %s, %s, 'resume.pdf', now())",
        (file_id, hashlib.sha256(data).digest(), len(data), data),
    )
    return file_id


def add_resume(
    conn: psycopg.Connection, application: uuid.UUID, file_id: uuid.UUID, size: int
) -> None:
    """Attach the file to the application as its resume, its text still to be read."""
    conn.execute(
        "INSERT INTO app.resumes (application_id, file_id, filename, content_type, size_bytes, "
        "parse_status, created_at, updated_at, version) VALUES (%s, %s, 'resume.pdf', "
        "'application/pdf', %s, 'pending', now(), now(), 1)",
        (application, file_id, size),
    )


def pdf_bytes(label: str) -> bytes:
    """Bytes shaped like a small PDF: only the table's checks look at them here."""
    return f"%PDF-1.7\n% {label}\n%%EOF\n".encode()


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the seeded company with this module's jobs, applications, files and resumes."""
    copy = copy_database(admin_url, roles, company_template.name)
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def principals(secured: Database) -> dict[Persona, Principal]:
    return persona_principals(secured.owner_url)


@pytest.fixture(scope="module")
def rows(secured: Database, principals: dict[Persona, Principal]) -> FileRows:
    arjun, priya, meera = (principals[p] for p in (Persona.ARJUN, Persona.PRIYA, Persona.MEERA))
    hiring_b = other_manager(secured.owner_url, arjun)
    seat_data, shared_data, orphan_data = (pdf_bytes(label) for label in ("seat", "shared", "x"))
    with psycopg.connect(libpq_url(secured.owner_url)) as conn:
        job_a = add_job(conn, employee_of(arjun), meera.user_id)
        job_b = add_job(conn, employee_of(hiring_b), meera.user_id)
        seat = add_application(conn, job_a, "Casey", "interview")
        unpaneled = add_application(conn, job_a, "Devon", "screening")
        bare = add_application(conn, job_a, "Emery", "applied")
        job_b_application = add_application(conn, job_b, "Robin", "screening")
        add_seat(conn, seat, job_a, employee_of(priya), meera.user_id)
        seat_file, shared_file = add_file(conn, seat_data), add_file(conn, shared_data)
        orphan_file = add_file(conn, orphan_data)
        add_resume(conn, seat, seat_file, len(seat_data))
        add_resume(conn, unpaneled, shared_file, len(shared_data))
        add_resume(conn, job_b_application, shared_file, len(shared_data))
    return FileRows(
        other_manager=hiring_b,
        seat_application=seat,
        unpaneled_application=unpaneled,
        bare_application=bare,
        job_b_application=job_b_application,
        shared_file=shared_file,
        orphan_file=orphan_file,
        orphan_size=len(orphan_data),
    )


@pytest.fixture(scope="module")
def contexts(
    principals: dict[Persona, Principal], rows: FileRows
) -> dict[str, RequestContext | None]:
    personas = {who: user_context(principals[persona]) for who, persona in PERSONAS.items()}
    return {
        "nobody": None,
        "other_manager": user_context(rows.other_manager),
        "system": system_context("test"),
    } | personas


@pytest.fixture(scope="module")
def ids(rows: FileRows) -> dict[str, Any]:
    return {
        "seat_application": rows.seat_application,
        "bare_application": rows.bare_application,
        "job_b_application": rows.job_b_application,
        "orphan_file": rows.orphan_file,
        "orphan_size": rows.orphan_size,
    }


def expected_rows(owner_url: str, table: str, condition: str, principal: Principal | None) -> int:
    params = {"employee": None if principal is None else principal.employee_id}
    # The table and the condition are this module's constants.
    query = f"SELECT count(*) FROM {table} WHERE {condition}"  # noqa: S608
    with psycopg.connect(libpq_url(owner_url)) as conn:
        row = conn.execute(query, params).fetchone()
    assert row is not None
    return int(row[0])


def principal_of(context: RequestContext | None) -> Principal | None:
    return None if context is None else context.principal


@pytest.mark.parametrize("table", list(READS))
async def test_each_context_reads_exactly_the_rows_its_policy_allows(
    secured: Database, contexts: dict[str, RequestContext | None], table: str
) -> None:
    async with one_connection(secured.app_url) as sessions:
        seen = {who: await visible_rows(sessions, contexts[who], table) for who in WHO}

    expected = {
        who: expected_rows(secured.owner_url, table, READS[table][who], principal_of(contexts[who]))
        for who in WHO
    }
    assert seen == expected
    # The module's rows make every policy matter: someone sees some rows, and nobody none.
    assert seen["system"] > 0
    assert seen["nobody"] == 0


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_the_rows_its_policy_allows(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    ids: dict[str, Any],
    change: str,
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


async def test_each_person_reads_the_resumes_of_the_applications_they_may_see_and_no_other(
    secured: Database, contexts: dict[str, RequestContext | None], rows: FileRows
) -> None:
    applications = [
        rows.seat_application,
        rows.unpaneled_application,
        rows.job_b_application,
    ]
    query = text("SELECT application_id FROM app.resumes WHERE application_id = ANY(:ids)")
    seen = {}
    async with one_connection(secured.app_url) as sessions:
        for who in WHO:
            async with transaction(sessions, contexts[who]) as session:
                seen[who] = set(await session.scalars(query, {"ids": applications}))

    assert seen == {
        "nobody": set(),
        # Priya sits on one panel of job A, so Priya reads that resume and nothing else.
        "priya": {rows.seat_application},
        # Arjun hires for job A only; job B's candidates stay hidden.
        "arjun": {rows.seat_application, rows.unpaneled_application},
        "other_manager": {rows.job_b_application},
        "meera": set(applications),
        "kabir": set(applications),
        "system": set(applications),
    }


async def test_a_file_a_resume_points_to_cannot_be_deleted_even_by_the_system(
    secured: Database, rows: FileRows
) -> None:
    async with one_connection(secured.app_url) as sessions:
        with pytest.raises(IntegrityError):
            await attempt(
                sessions,
                system_context("test"),
                "DELETE FROM app.files WHERE id = :file",
                {"file": rows.shared_file},
            )


def test_the_app_role_never_updates_a_file_nor_deletes_a_resume(secured: Database) -> None:
    privileges = fetch_all(
        secured.admin_url,
        "SELECT t, p, has_table_privilege('verve_app', t, p) FROM unnest(%s::text[]) AS t, "
        "unnest(%s::text[]) AS p ORDER BY t, p",
        (["app.files", "app.resumes"], ["DELETE", "INSERT", "SELECT", "UPDATE"]),
    )

    assert {(table, privilege) for table, privilege, granted in privileges if not granted} == {
        ("app.files", "UPDATE"),
        ("app.resumes", "DELETE"),
    }


def test_file_bytes_are_kept_out_of_line_and_uncompressed(secured: Database) -> None:
    storage = one(
        secured.owner_url,
        "SELECT attstorage FROM pg_attribute WHERE attrelid = 'app.files'::regclass "
        "AND attname = 'data'",
    )

    assert storage == "e"
