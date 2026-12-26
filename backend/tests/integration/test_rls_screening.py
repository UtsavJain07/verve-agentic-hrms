"""Row-level security of resume profiles, guard checks, rubrics and screenings, as the app role.

The seeded company is copied once for this module; the seed holds none of these rows, so every
row here is this module's. Job A is hired for by Arjun, jobs B and C by a second manager. One
candidate applies to job A and one to job B, each with a resume, its profile and its guard check;
Priya sits on an interview of application B, so they read that resume. Jobs A and B each have a
draft rubric and a finished batch with one screening, its score and its evidence; job C has
nothing yet. Every query runs in a transaction that is rolled back, and every context takes
turns on one pooled connection, so no context may leak into the next.
"""

import json
import uuid
from collections.abc import Iterator, Mapping
from typing import Final, LiteralString

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.people import someone
from testkit.recruiting import (
    Connection,
    add_application,
    add_candidate,
    add_interview,
    add_requisition,
    returning_id,
)
from testkit.rls import persona_principals, user_context
from testkit.screening import CRITERIA, add_resume
from testkit.talent import attempt, one_connection, visible_rows
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

WHO: Final = ("nobody", "priya", "arjun", "hm2", "meera", "rohan", "kabir", "system")
PEOPLE_ADMINS: Final = ("meera", "rohan", "kabir", "system")
NOTHING: Final = frozenset[str]()
BOTH: Final = ("a", "b")


def seen(prefix: str, *, priya: bool) -> dict[str, frozenset[str]]:
    """Return who sees which of the `prefix_a` and `prefix_b` rows.

    HR, the admin and the system see both; Arjun job A's, the second manager job B's; Priya
    job B's only where they read the resume; nobody without a context.
    """
    both = frozenset(f"{prefix}_{job}" for job in BOTH)
    return (
        {"nobody": NOTHING, "priya": frozenset({f"{prefix}_b"}) if priya else NOTHING}
        | {"arjun": frozenset({f"{prefix}_a"}), "hm2": frozenset({f"{prefix}_b"})}
        | dict.fromkeys(PEOPLE_ADMINS, both)
    )


READS: Final = {
    "app.resume_profiles": seen("profile", priya=True),
    "app.resume_guard_checks": seen("check", priya=True),
    "app.job_rubrics": seen("rubric", priya=False),
    "app.screening_batches": seen("batch", priya=False),
    "app.screenings": seen("screening", priya=False),
    # Scores and evidence follow their screening: named after it.
    "app.screening_scores": seen("screening", priya=False),
    "app.screening_evidence": seen("screening", priya=False),
}
KEYS: Final[Mapping[str, LiteralString]] = {
    "app.resume_profiles": "SELECT id::text FROM app.resume_profiles",
    "app.resume_guard_checks": "SELECT id::text FROM app.resume_guard_checks",
    "app.job_rubrics": "SELECT id::text FROM app.job_rubrics",
    "app.screening_batches": "SELECT id::text FROM app.screening_batches",
    "app.screenings": "SELECT id::text FROM app.screenings",
    "app.screening_scores": "SELECT DISTINCT screening_id::text FROM app.screening_scores",
    "app.screening_evidence": "SELECT DISTINCT screening_id::text FROM app.screening_evidence",
}
CRITERIA_JSON: Final = json.dumps([criterion.model_dump() for criterion in CRITERIA])

# (statement, outcome for each of WHO): R it changed a row, N row-level security hid every row it
# matched, D privileges or a policy refused it. Parameters are this module's rows by name.
WRITES: Final[Mapping[str, tuple[str, str]]] = {
    "note on profile B": (
        "UPDATE app.resume_profiles SET years_note = 'Changed.' WHERE id = :profile_b",
        "NNNNNNNR",
    ),
    "delete profile B": ("DELETE FROM app.resume_profiles WHERE id = :profile_b", "DDDDDDDD"),
    "parse resume B again": (
        "INSERT INTO app.resume_profiles (resume_id, resume_version, application_id, status, "
        "error_code, parsed_at, created_at, updated_at, version) VALUES (:resume_b, 2, "
        ":application_b, 'failed', 'StructuredOutputError', now(), now(), now(), 1)",
        "DDDDDDDR",
    ),
    "flag guard check B": (
        "UPDATE app.resume_guard_checks SET flagged = true WHERE id = :check_b",
        "NNNNNNNR",
    ),
    "delete guard check B": (
        "DELETE FROM app.resume_guard_checks WHERE id = :check_b",
        "DDDDDDDD",
    ),
    "edit rubric A": (
        "UPDATE app.job_rubrics SET criteria = criteria WHERE id = :rubric_a",
        "NNNNRRRR",
    ),
    "delete rubric A": ("DELETE FROM app.job_rubrics WHERE id = :rubric_a", "DDDDDDDD"),
    "write a rubric for job C": (
        "INSERT INTO app.job_rubrics (requisition_id, revision, status, criteria, drafted_by_ai, "
        "created_by, created_at, updated_at, version) VALUES (:job_c, 1, 'draft', "
        "CAST(:criteria AS jsonb), false, :meera_user, now(), now(), 1)",
        "DDDDRRRR",
    ),
    "progress of batch A": (
        "UPDATE app.screening_batches SET done = done WHERE id = :batch_a",
        "NNNNNNNR",
    ),
    "request a batch for job C": (
        "INSERT INTO app.screening_batches (requisition_id, rubric_id, requested_by, status, "
        "blind, application_ids, total, created_at, updated_at, version) VALUES (:job_c, "
        ":rubric_a, :meera_user, 'queued', false, ARRAY[CAST(:application_b AS uuid)], 1, "
        "now(), now(), 1)",
        "DDDDRRRD",
    ),
    "delete batch A": ("DELETE FROM app.screening_batches WHERE id = :batch_a", "DDDDDDDD"),
    "flag screening A": (
        "UPDATE app.screenings SET flags = flags WHERE id = :screening_a",
        "NNNNNNNR",
    ),
    "delete screening A": ("DELETE FROM app.screenings WHERE id = :screening_a", "DDDDDDDD"),
    "score screening B again": (
        "INSERT INTO app.screening_scores (screening_id, criterion_id, ordinal, name, weight, "
        "must_have, model_score, score, no_evidence, rationale) VALUES (:screening_b, 'c2', 2, "
        "'PostgreSQL', 30, false, 0, 0, true, 'No evidence')",
        "DDDDDDDR",
    ),
    "change a score": (
        "UPDATE app.screening_scores SET score = score WHERE screening_id = :screening_a",
        "DDDDDDDD",
    ),
    "delete evidence": (
        "DELETE FROM app.screening_evidence WHERE screening_id = :screening_a",
        "DDDDDDDD",
    ),
}


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the seeded company, for this module's rows."""
    copy = copy_database(admin_url, roles, company_template.name)
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def principals(secured: Database) -> dict[str, Principal]:
    """The people of this module, by the names WHO uses, and Priya's fellow panelist."""
    people = persona_principals(secured.owner_url)
    priya, arjun = people[Persona.PRIYA], people[Persona.ARJUN]
    hm2 = someone(secured.owner_url, "u.role = 'manager' AND e.id <> %s", (arjun.employee_id,))
    p2 = someone(secured.owner_url, "u.role = 'employee' AND e.id <> %s", (priya.employee_id,))
    return {
        "priya": priya,
        "arjun": arjun,
        "hm2": hm2,
        "meera": people[Persona.MEERA],
        "rohan": people[Persona.ROHAN],
        "kabir": people[Persona.KABIR],
        "p2": p2,
    }


def employee(principals: Mapping[str, Principal], who: str) -> uuid.UUID:
    found = principals[who].employee_id
    assert found is not None
    return found


def add_screening_rows(
    conn: Connection, job: uuid.UUID, application: uuid.UUID, resume: uuid.UUID, user: uuid.UUID
) -> dict[str, uuid.UUID]:
    """Add a job's profile, guard check, draft rubric, finished batch and one screening."""
    ids = {
        "profile": returning_id(
            conn,
            "INSERT INTO app.resume_profiles (resume_id, resume_version, application_id, status, "
            "profile, contact, total_years, parsed_at, created_at, updated_at, version) VALUES "
            "(%(resume)s, 1, %(application)s, 'parsed', '{}', '{}', 9.4, now(), now(), now(), 1) "
            "RETURNING id",
            {"resume": resume, "application": application},
        ),
        "check": returning_id(
            conn,
            "INSERT INTO app.resume_guard_checks (resume_id, resume_version, application_id, "
            "flagged, windows, windows_scored, source, threshold, checked_at, created_at, "
            "updated_at, version) VALUES (%(resume)s, 1, %(application)s, false, 1, 0, "
            "'heuristics', 0.5, now(), now(), now(), 1) RETURNING id",
            {"resume": resume, "application": application},
        ),
        "rubric": returning_id(
            conn,
            "INSERT INTO app.job_rubrics (requisition_id, revision, status, criteria, "
            "drafted_by_ai, created_by, created_at, updated_at, version) VALUES (%(job)s, 1, "
            "'draft', %(criteria)s::jsonb, false, %(user)s, now(), now(), 1) RETURNING id",
            {"job": job, "criteria": CRITERIA_JSON, "user": user},
        ),
    }
    ids["batch"] = returning_id(
        conn,
        "INSERT INTO app.screening_batches (requisition_id, rubric_id, requested_by, status, "
        "blind, application_ids, total, done, failed, started_at, finished_at, created_at, "
        "updated_at, version) VALUES (%(job)s, %(rubric)s, %(user)s, 'done', false, "
        "ARRAY[%(application)s]::uuid[], 1, 1, 0, now(), now(), now(), now(), 1) RETURNING id",
        {"job": job, "rubric": ids["rubric"], "user": user, "application": application},
    )
    ids["screening"] = returning_id(
        conn,
        "INSERT INTO app.screenings (batch_id, application_id, requisition_id, rubric_id, "
        "rubric_revision, resume_id, resume_version, status, blind, total, "
        "screened_text_sha256, prompt_id, prompt_version, screened_at, created_at, updated_at, "
        "version) VALUES (%(batch)s, %(application)s, %(job)s, %(rubric)s, 1, %(resume)s, 1, "
        "'done', false, 1.20, repeat('a', 64), 'recruiting.screen', 1, now(), now(), now(), 1) "
        "RETURNING id",
        {
            "batch": ids["batch"],
            "application": application,
            "job": job,
            "rubric": ids["rubric"],
            "resume": resume,
        },
    )
    conn.execute(
        "INSERT INTO app.screening_scores (screening_id, criterion_id, ordinal, name, weight, "
        "must_have, model_score, score, no_evidence, rationale) VALUES (%s, 'c1', 1, "
        "'Python services', 40, true, 3, 3, false, 'Found 1 passage about Python services.')",
        (ids["screening"],),
    )
    conn.execute(
        "INSERT INTO app.screening_evidence (screening_id, criterion_id, ordinal, quote, "
        "verified, match, similarity, span_start, span_end) VALUES (%s, 'c1', 1, "
        "'Built REST APIs in Python', true, 'exact', 1, 10, 35)",
        (ids["screening"],),
    )
    return ids


@pytest.fixture(scope="module")
def names(secured: Database, principals: dict[str, Principal]) -> dict[str, str]:
    """Write this module's rows as the schema owner; return their names by key."""
    meera_user = principals["meera"].user_id
    ids: dict[str, uuid.UUID] = {}
    with psycopg.connect(libpq_url(secured.owner_url)) as conn:
        for job, who in (("job_a", "arjun"), ("job_b", "hm2"), ("job_c", "hm2")):
            ids[job] = add_requisition(
                conn, hiring_manager_id=employee(principals, who), created_by=meera_user
            )
        for job in BOTH:
            candidate = add_candidate(conn, "Probe", f"Screened {job.upper()}")
            application = add_application(
                conn, requisition_id=ids[f"job_{job}"], candidate_id=candidate, stage="interview"
            )
            resume = add_resume(conn, application)
            ids |= {f"application_{job}": application, f"resume_{job}": resume}
            rows = add_screening_rows(conn, ids[f"job_{job}"], application, resume, meera_user)
            ids |= {f"{kind}_{job}": key for kind, key in rows.items()}
        add_interview(
            conn,
            application_id=ids["application_b"],
            panel=[employee(principals, "priya"), employee(principals, "p2")],
            scheduled_by=meera_user,
        )
    return {str(key): name for name, key in ids.items()}


@pytest.fixture(scope="module")
def contexts(principals: dict[str, Principal]) -> dict[str, RequestContext | None]:
    people = {who: user_context(principals[who]) for who in WHO if who in principals}
    return {"nobody": None, "system": system_context("test")} | people


async def visible(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    table: str,
    names: Mapping[str, str],
) -> frozenset[str]:
    """Return the names of this module's rows of `table` that `context` sees."""
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            keys = (await session.execute(text(KEYS[table]))).scalars().all()
        finally:
            await session.rollback()
    return frozenset(names[key] for key in keys if key in names)


def test_every_such_row_of_the_company_is_this_modules(
    secured: Database, names: dict[str, str]
) -> None:
    # The seed makes nothing a model would: what a context sees here is all of what there is.
    others = {
        table: {key for (key,) in fetch_all(secured.owner_url, KEYS[table])} - set(names)
        for table in KEYS
    }

    assert others == {table: set() for table in KEYS}


@pytest.mark.parametrize("table", list(READS))
async def test_each_context_reads_exactly_the_screening_rows_its_policy_allows(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    names: dict[str, str],
    table: str,
) -> None:
    async with one_connection(secured.app_url) as sessions:
        seen_by = {who: await visible(sessions, contexts[who], table, names) for who in WHO}

    assert seen_by == READS[table]


async def test_without_a_context_no_screening_row_is_visible(
    secured: Database, names: dict[str, str]
) -> None:
    async with one_connection(secured.app_url) as sessions:
        counts = {table: await visible_rows(sessions, None, table) for table in READS}

    assert counts == dict.fromkeys(READS, 0)
    assert names


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_the_screening_rows_its_policies_allow(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    principals: dict[str, Principal],
    names: dict[str, str],
    change: str,
) -> None:
    statement, expected = WRITES[change]
    params = {name: key for key, name in names.items()} | {
        "meera_user": principals["meera"].user_id,
        "criteria": CRITERIA_JSON,
    }
    async with one_connection(secured.app_url) as sessions:
        outcomes = "".join(
            [await attempt(sessions, contexts[who], statement, params) for who in WHO]
        )

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
