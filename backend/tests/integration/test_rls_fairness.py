"""Row-level security, privileges and constraints of fairness audits and their pairs, by raw SQL.

The seeded company is copied once for this module, with a finished audit of the backend job (the
job Arjun manages) and three of its pairs added. HR, admins and the system read both tables; a
hiring manager and an employee read neither. HR and admins queue an audit, only the system moves
one on or stores a pair, and nobody deletes either. Every statement runs in a transaction that is
rolled back, and every context takes turns on one pooled connection, so no context may leak into
the next.
"""

import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text

from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rls import (
    CHANGED,
    REFUSED,
    UNCHANGED,
    attempt,
    persona_principals,
    user_context,
    visible_rows,
)
from testkit.talent import one_connection
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee, reports to Arjun
    "arjun": Persona.ARJUN,  # manager, hiring manager of the backend job
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
SHA256: Final = "a" * 64
CRITERIA: Final = (
    '[{"id": "c1", "name": "Backend services", "description": "Builds and runs services.", '
    '"weight": 40, "must_have": true}, '
    '{"id": "c2", "name": "Databases", "description": "Designs and tunes schemas.", '
    '"weight": 30, "must_have": false}, '
    '{"id": "c3", "name": "Testing", "description": "Writes tests that catch regressions.", '
    '"weight": 20, "must_have": false}, '
    '{"id": "c4", "name": "Communication", "description": "Explains trade-offs in writing.", '
    '"weight": 10, "must_have": false}]'
)

# The job, its first two applications and a rubric of the job (the latest, or a draft added).
JOB: Final = (
    "SELECT id FROM app.requisitions WHERE hiring_manager_id = %(arjun_employee)s "
    "ORDER BY created_at, id LIMIT 1"
)
APPLICATIONS: Final = (
    "SELECT id FROM app.applications WHERE requisition_id = %(job)s ORDER BY applied_at, id LIMIT 2"
)
LATEST_RUBRIC: Final = (
    "SELECT id, revision FROM app.job_rubrics WHERE requisition_id = %(job)s "
    "ORDER BY revision DESC LIMIT 1"
)
DRAFT_RUBRIC: Final = (
    "INSERT INTO app.job_rubrics (id, requisition_id, revision, status, criteria, drafted_by_ai, "  # noqa: S608 - built from this module's constants
    "created_by, created_at, updated_at, version) VALUES (%(rubric)s, %(job)s, 1, 'draft', "
    f"'{CRITERIA}', false, %(meera_user)s, now(), now(), 1)"
)

AUDIT_COLUMNS: Final = (
    "requisition_id, rubric_id, rubric_revision, requested_by, sample_size, sample_seed, kinds, "
    "created_at, updated_at, version"
)
AUDIT_VALUES: Final = (
    "%(job)s, %(rubric)s, %(revision)s, %(meera_user)s, 3, 7, "
    "ARRAY['name_gender', 'name_region', 'college_tier', 'city'], now(), now(), 1"
)
DONE_AUDIT: Final = (
    f"INSERT INTO app.fairness_audits (id, status, summary, source, started_at, finished_at, "  # noqa: S608 - built from this module's constants
    f"{AUDIT_COLUMNS}) VALUES (%(done_audit)s, 'done', '{{\"kinds\": []}}', 'fake', now(), now(), "
    f"{AUDIT_VALUES})"
)
PAIR_COLUMNS: Final = (
    "audit_id, application_id, variant, applicable, substitutions, total, scores, delta, "
    "request_sha256, source"
)
PAIRS: Final = (
    f"INSERT INTO app.fairness_pairs ({PAIR_COLUMNS}) VALUES "  # noqa: S608 - built from this module's constants
    f"(%(done_audit)s, %(application)s, 'original', true, '[]', 2.10, '{{\"c1\": 3}}', NULL, "
    f"'{SHA256}', 'fake'), "
    f"(%(done_audit)s, %(application)s, 'no_swap', true, '[]', 2.10, '{{\"c1\": 3}}', 0.00, "
    f"'{SHA256}', 'fake'), "
    "(%(done_audit)s, %(application)s, 'name_gender', false, '[]', NULL, NULL, NULL, NULL, NULL)"
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    # HR and admins queue an audit; the worker, as the system, may too.
    "queue an audit of the backend job": (
        f"INSERT INTO app.fairness_audits (status, {AUDIT_COLUMNS}) VALUES ('queued', "  # noqa: S608
        ":job, :rubric, :revision, :meera_user, 5, 7, ARRAY['name_gender', 'city'], now(), "
        "now(), 1)",
        "DDDRRR",
    ),
    # Only the worker moves an audit on, through the columns it owns.
    "move an audit on": (
        "UPDATE app.fairness_audits SET summary = summary, updated_at = now(), "
        "version = version + 1 WHERE id = :done_audit",
        "NNNNNR",
    ),
    "change an audit's sample": (
        "UPDATE app.fairness_audits SET sample_size = 4 WHERE id = :done_audit",
        "DDDDDD",
    ),
    "change who asked for an audit": (
        "UPDATE app.fairness_audits SET requested_by = :kabir_user WHERE id = :done_audit",
        "DDDDDD",
    ),
    "delete an audit": ("DELETE FROM app.fairness_audits WHERE id = :done_audit", "DDDDDD"),
    # Only the worker stores a pair, and nobody changes or deletes one.
    "store a pair": (
        "INSERT INTO app.fairness_pairs (audit_id, application_id, variant, applicable) "
        "VALUES (:done_audit, :application, 'city', false)",
        "DDDDDR",
    ),
    "change a pair": (
        "UPDATE app.fairness_pairs SET total = total WHERE audit_id = :done_audit",
        "DDDDDD",
    ),
    "delete a pair": ("DELETE FROM app.fairness_pairs WHERE audit_id = :done_audit", "DDDDDD"),
}

# A queued audit; each refusal changes some of its values.
VALID_AUDIT: Final = {
    "status": "'queued'",
    "rubric_revision": "%(revision)s",
    "sample_size": "5",
    "kinds": "ARRAY['name_gender']",
    "summary": "NULL",
    "source": "NULL",
    "started_at": "NULL",
    "finished_at": "NULL",
    "error_code": "NULL",
}
DONE: Final = {
    "status": "'done'",
    "summary": "'{}'",
    "source": "'fake'",
    "started_at": "now()",
    "finished_at": "now()",
}
FAILED: Final = {
    "status": "'failed'",
    "started_at": "now()",
    "finished_at": "now()",
    "error_code": "'model_unavailable'",
}
AUDIT_REFUSALS: Final = {
    "an unknown status": (
        {"status": "'paused'", "started_at": "now()"},
        "ck_fairness_audits_status",
    ),
    "a revision 0": ({"rubric_revision": "0"}, "ck_fairness_audits_rubric_revision"),
    "a sample of 2": ({"sample_size": "2"}, "ck_fairness_audits_sample_size"),
    "a sample of 11": ({"sample_size": "11"}, "ck_fairness_audits_sample_size"),
    "the no-swap control as a kind": (
        {"kinds": "ARRAY['no_swap']"},
        "ck_fairness_audits_kinds",
    ),
    "no kind": ({"kinds": "ARRAY[]::text[]"}, "ck_fairness_audits_kinds"),
    "a report that is not an object": (
        DONE | {"summary": "'[]'"},
        "ck_fairness_audits_summary",
    ),
    "an unknown source": (DONE | {"source": "'cached'"}, "ck_fairness_audits_source"),
    "a finished audit without its report": (
        DONE | {"summary": "NULL"},
        "ck_fairness_audits_done",
    ),
    "a queued audit with a report": ({"summary": "'{}'"}, "ck_fairness_audits_done"),
    "a done audit without its source": (
        DONE | {"source": "NULL"},
        "ck_fairness_audits_done",
    ),
    "a running audit not started": ({"status": "'running'"}, "ck_fairness_audits_started"),
    "a queued audit already started": ({"started_at": "now()"}, "ck_fairness_audits_started"),
    "a done audit not finished": (
        DONE | {"finished_at": "NULL"},
        "ck_fairness_audits_finished",
    ),
    "a failed audit without its reason": (
        FAILED | {"error_code": "NULL"},
        "ck_fairness_audits_failed",
    ),
    "a reason on a done audit": (
        DONE | {"error_code": "'model_unavailable'"},
        "ck_fairness_audits_failed",
    ),
    "a reason of more than 60 characters": (
        FAILED | {"error_code": "repeat('a', 61)"},
        "ck_fairness_audits_error_code",
    ),
}

# A screened swap of the second application; each refusal changes some of its values.
VALID_PAIR: Final = {
    "variant": "'city'",
    "applicable": "true",
    "substitutions": '\'[{"from": "Pune", "to": "Satara", "count": 1}]\'',
    "total": "1.80",
    "scores": "'{\"c1\": 2}'",
    "delta": "0.30",
    "request_sha256": f"'{SHA256}'",
    "source": "'live'",
}
NOT_APPLICABLE: Final = {
    "applicable": "false",
    "substitutions": "'[]'",
    "total": "NULL",
    "scores": "NULL",
    "delta": "NULL",
    "request_sha256": "NULL",
    "source": "NULL",
}
ORIGINAL: Final = {"variant": "'original'", "substitutions": "'[]'", "delta": "NULL"}
PAIR_REFUSALS: Final = {
    "an unknown variant": ({"variant": "'shuffle'"}, "ck_fairness_pairs_variant"),
    "substitutions that are not a list": (
        {"substitutions": "'{}'"},
        "ck_fairness_pairs_substitutions",
    ),
    "a total above 3": ({"total": "3.50"}, "ck_fairness_pairs_total"),
    "scores that are not an object": ({"scores": "'[]'"}, "ck_fairness_pairs_scores"),
    "a change above 3": ({"delta": "3.10"}, "ck_fairness_pairs_delta"),
    "a digest that is not hexadecimal SHA-256": (
        {"request_sha256": "repeat('Z', 64)"},
        "ck_fairness_pairs_request_sha256",
    ),
    "a mixed source": ({"source": "'mixed'"}, "ck_fairness_pairs_source"),
    "a screened variant without its total": ({"total": "NULL"}, "ck_fairness_pairs_screened"),
    "a screened variant without its source": ({"source": "NULL"}, "ck_fairness_pairs_screened"),
    "a variant not applicable with a total": (
        NOT_APPLICABLE | {"total": "1.80"},
        "ck_fairness_pairs_screened",
    ),
    "a variant not applicable with a digest": (
        NOT_APPLICABLE | {"request_sha256": f"'{SHA256}'"},
        "ck_fairness_pairs_screened",
    ),
    "a variant not applicable that replaced something": (
        NOT_APPLICABLE | {"substitutions": VALID_PAIR["substitutions"]},
        "ck_fairness_pairs_inapplicable",
    ),
    "an original that replaced something": (
        ORIGINAL | {"substitutions": VALID_PAIR["substitutions"]},
        "ck_fairness_pairs_unchanged",
    ),
    "a no-swap control not applicable": (
        NOT_APPLICABLE | {"variant": "'no_swap'"},
        "ck_fairness_pairs_unchanged",
    ),
    "an original with a change": (ORIGINAL | {"delta": "0.10"}, "ck_fairness_pairs_delta_kept"),
    "a swap without its change": ({"delta": "NULL"}, "ck_fairness_pairs_delta_kept"),
}


@dataclass(frozen=True, slots=True)
class Secured:
    """The module's copy of the seeded company.

    Attributes:
        database: The copy.
        ids: The ids and values the statements name, by name.
    """

    database: Database
    ids: Mapping[str, Any]


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Secured]:
    """A copy of the seeded company with a done audit of the backend job and its pairs."""
    copy = copy_database(admin_url, roles, company_template.name)
    people = persona_principals(copy.owner_url)
    ids: dict[str, Any] = {
        f"{who}_user": people[persona].user_id for who, persona in PERSONAS.items()
    } | {"arjun_employee": people[Persona.ARJUN].employee_id, "done_audit": uuid.uuid4()}
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        job = conn.execute(JOB, ids).fetchone()
        assert job is not None
        ids["job"] = job[0]
        applications = [row[0] for row in conn.execute(APPLICATIONS, ids)]
        assert len(applications) == 2
        ids["application"], ids["other_application"] = applications
        rubric = conn.execute(LATEST_RUBRIC, ids).fetchone()
        if rubric is None:
            ids |= {"rubric": uuid.uuid4(), "revision": 1}
            conn.execute(DRAFT_RUBRIC, ids)
        else:
            ids |= {"rubric": rubric[0], "revision": rubric[1]}
        conn.execute(DONE_AUDIT, ids)
        conn.execute(PAIRS, ids)
    yield Secured(copy, ids)
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(secured: Secured) -> dict[str, RequestContext | None]:
    people = persona_principals(secured.database.owner_url)
    personas = {who: user_context(people[persona]) for who, persona in PERSONAS.items()}
    return {"nobody": None, "system": system_context("test")} | personas


async def test_hr_admins_and_the_system_read_audits_and_pairs_and_nobody_else(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    audits = text("SELECT count(*) FROM app.fairness_audits WHERE id = :done_audit")
    pairs = text("SELECT count(*) FROM app.fairness_pairs WHERE audit_id = :done_audit")
    seen: dict[str, tuple[int, int]] = {}
    async with one_connection(secured.database.app_url) as sessions:
        for who in WHO:
            async with sessions() as session:
                session.info[CONTEXT_KEY] = contexts[who]
                try:
                    found = await session.scalar(audits, secured.ids)
                    stored = await session.scalar(pairs, secured.ids)
                    seen[who] = (found or 0, stored or 0)
                finally:
                    await session.rollback()
        counted = {
            who: await visible_rows(sessions, contexts[who], "app.fairness_pairs") for who in WHO
        }

    # A hiring manager reads the job's screenings, never its audits.
    assert seen == {
        "nobody": (0, 0),
        "priya": (0, 0),
        "arjun": (0, 0),
        "meera": (1, 3),
        "kabir": (1, 3),
        "system": (1, 3),
    }
    assert counted["nobody"] == counted["priya"] == counted["arjun"] == 0
    assert counted["meera"] == counted["kabir"] == counted["system"] >= 3


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_what_its_policy_allows(
    secured: Secured, contexts: dict[str, RequestContext | None], change: str
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.database.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, secured.ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


def test_a_job_has_at_most_one_open_audit(secured: Secured) -> None:
    running = VALID_AUDIT | {"status": "'running'", "started_at": "now()"}
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        conn.execute(insert_audit(VALID_AUDIT), secured.ids)
        with pytest.raises(psycopg.errors.UniqueViolation) as refused:
            conn.execute(insert_audit(running), secured.ids)
        conn.rollback()

    assert refused.value.diag.constraint_name == "uq_fairness_audits_requisition_id_open"


def test_finished_audits_do_not_hold_the_job(secured: Secured) -> None:
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        conn.execute(insert_audit(VALID_AUDIT | FAILED), secured.ids)
        conn.execute(insert_audit(VALID_AUDIT | DONE), secured.ids)
        conn.execute(insert_audit(VALID_AUDIT), secured.ids)
        conn.rollback()


@pytest.mark.parametrize("case", list(AUDIT_REFUSALS))
def test_the_constraints_refuse_an_inconsistent_audit(secured: Secured, case: str) -> None:
    changed, constraint = AUDIT_REFUSALS[case]

    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        with pytest.raises(psycopg.errors.CheckViolation) as refused:
            conn.execute(insert_audit(VALID_AUDIT | changed), secured.ids)
        conn.rollback()

    assert refused.value.diag.constraint_name == constraint


def test_every_kind_of_pair_is_stored(secured: Secured) -> None:
    kinds = [
        VALID_PAIR,
        VALID_PAIR | ORIGINAL,
        VALID_PAIR | {"variant": "'no_swap'", "substitutions": "'[]'"},
        VALID_PAIR | NOT_APPLICABLE | {"variant": "'name_region'"},
    ]
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        for values in kinds:
            conn.execute(insert_pair(values), secured.ids)
        conn.rollback()


@pytest.mark.parametrize("case", list(PAIR_REFUSALS))
def test_the_constraints_refuse_an_inconsistent_pair(secured: Secured, case: str) -> None:
    changed, constraint = PAIR_REFUSALS[case]

    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        with pytest.raises(psycopg.errors.CheckViolation) as refused:
            conn.execute(insert_pair(VALID_PAIR | changed), secured.ids)
        conn.rollback()

    assert refused.value.diag.constraint_name == constraint


def test_pairs_go_with_their_audit(secured: Secured) -> None:
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        conn.execute("DELETE FROM app.fairness_audits WHERE id = %(done_audit)s", secured.ids)
        left = conn.execute(
            "SELECT count(*) FROM app.fairness_pairs WHERE audit_id = %(done_audit)s", secured.ids
        ).fetchone()
        conn.rollback()

    assert left == (0,)


def insert_audit(values: Mapping[str, str]) -> str:
    """Return an INSERT of an audit of the backend job with the given SQL values."""
    names = ", ".join(values)
    sql_values = ", ".join(values.values())
    return (
        "INSERT INTO app.fairness_audits (requisition_id, rubric_id, requested_by, "  # noqa: S608
        f"sample_seed, created_at, updated_at, version, {names}) VALUES (%(job)s, %(rubric)s, "
        f"%(meera_user)s, 7, now(), now(), 1, {sql_values})"
    )


def insert_pair(values: Mapping[str, str]) -> str:
    """Return an INSERT of a pair of the done audit's second application."""
    names = ", ".join(values)
    sql_values = ", ".join(values.values())
    return (
        f"INSERT INTO app.fairness_pairs (audit_id, application_id, {names}) "  # noqa: S608
        f"VALUES (%(done_audit)s, %(other_application)s, {sql_values})"
    )
