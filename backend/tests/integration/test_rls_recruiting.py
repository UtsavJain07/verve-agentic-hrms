"""Row-level security of recruiting and offers, by raw SQL as the app role.

The seeded company is copied once for this module, with three jobs: job A, open, hired for by
Arjun; job B, open, and job C, a draft, both hired for by a second manager. Three candidates apply:
one to job A, one to job B, one to both. Arjun sits on an interview of job A next to a colleague
who submitted a scorecard; Priya sits on an interview of job B next to a colleague who submitted
one; and the second manager sits on another interview of job B with Rohan (HR), both seats open.
HR drafted an offer on job A from a template.

Every query runs in a transaction that is rolled back, and every context takes turns on one pooled
connection, so no context may leak into the next. Each context reads every table once, which also
fails on a cycle between policies. What a context sees is compared over this module's rows only,
so rows other seed parts add do not change the outcome. Each context also tries the writes every
table's policies and grants decide: changed, matched nothing, or refused.
"""

import uuid
from collections.abc import Iterator, Mapping
from typing import Any, Final, LiteralString

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.people import someone
from testkit.recruiting import (
    COMPETENCIES,
    add_application,
    add_candidate,
    add_interview,
    add_offer,
    add_offer_template,
    add_requisition,
    add_scorecard,
)
from testkit.rls import INSUFFICIENT_PRIVILEGE, persona_principals, sqlstate, user_context
from testkit.talent import attempt, one_connection, visible_rows
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY, system_role
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

# Who reads, in this order. `hm2` is the second hiring manager; Rohan is HR with an open seat.
WHO: Final = ("nobody", "priya", "arjun", "hm2", "meera", "rohan", "kabir", "system")
PEOPLE_ADMINS: Final = ("meera", "rohan", "kabir", "system")

JOBS: Final = frozenset({"job_a", "job_b", "job_c"})
CANDIDATES: Final = frozenset({"cand_a", "cand_b", "cand_ab"})
APPLICATIONS: Final = frozenset({"app_a", "app_b", "app_ab_a", "app_ab_b"})
INTERVIEWS: Final = frozenset({"iv_a", "iv_b", "iv_b_hm"})
SEATS: Final = frozenset(
    {"iv_a:arjun", "iv_a:p3", "iv_b:priya", "iv_b:p2", "iv_b_hm:hm2", "iv_b_hm:rohan"}
)
SCORECARDS: Final = frozenset({"sc_a", "sc_b"})
NOTHING: Final = frozenset[str]()


def everyone(seen: frozenset[str], **others: frozenset[str]) -> dict[str, frozenset[str]]:
    """Return what each of WHO sees: `seen` for HR, admins and the system, nothing without a
    context, and `others` for the rest."""
    return {"nobody": NOTHING} | dict.fromkeys(PEOPLE_ADMINS, seen) | others


APPLICATION_READS: Final = everyone(
    APPLICATIONS,
    priya=frozenset({"app_b"}),
    arjun=frozenset({"app_a", "app_ab_a"}),
    hm2=frozenset({"app_b", "app_ab_b"}),
)
SCORECARD_READS: Final = {
    "nobody": NOTHING,
    # Each holds an open seat on the application of the only scorecards they could see.
    "priya": NOTHING,
    "arjun": NOTHING,
    "hm2": NOTHING,
    "meera": SCORECARDS,
    "rohan": frozenset({"sc_a"}),
    "kabir": SCORECARDS,
    "system": SCORECARDS,
}
HR_ONLY: Final = {"meera", "rohan", "system"}
# What each of WHO sees of this module's rows, by name.
READS: Final = {
    # An approved job is readable by everyone signed in; a draft only by its hiring manager.
    "app.requisitions": everyone(
        JOBS,
        priya=frozenset({"job_a", "job_b"}),
        arjun=frozenset({"job_a", "job_b"}),
        hm2=JOBS,
    ),
    "app.applications": APPLICATION_READS,
    "app.candidates": everyone(
        CANDIDATES,
        priya=frozenset({"cand_b"}),
        arjun=frozenset({"cand_a", "cand_ab"}),
        hm2=frozenset({"cand_b", "cand_ab"}),
    ),
    # One move per application: named after it.
    "app.application_moves": APPLICATION_READS,
    "app.interviews": everyone(
        INTERVIEWS,
        priya=frozenset({"iv_b"}),
        arjun=frozenset({"iv_a"}),
        hm2=frozenset({"iv_b", "iv_b_hm"}),
    ),
    "app.interview_panelists": everyone(
        SEATS,
        priya=frozenset({"iv_b:priya"}),
        arjun=frozenset({"iv_a:arjun", "iv_a:p3"}),
        hm2=frozenset({"iv_b:priya", "iv_b:p2", "iv_b_hm:hm2", "iv_b_hm:rohan"}),
    ),
    "app.scorecards": SCORECARD_READS,
    # Ratings follow their scorecard: named after it.
    "app.scorecard_ratings": SCORECARD_READS,
    # Offers carry pay: HR's only.
    "app.offer_templates": {who: frozenset({"template"} if who in HR_ONLY else ()) for who in WHO},
    "app.offers": {who: frozenset({"offer"} if who in HR_ONLY else ()) for who in WHO},
}
# The keys of each table's rows, as the names above use them.
KEYS: Final[Mapping[str, LiteralString]] = {
    "app.requisitions": "SELECT id::text FROM app.requisitions",
    "app.applications": "SELECT id::text FROM app.applications",
    "app.candidates": "SELECT id::text FROM app.candidates",
    "app.application_moves": "SELECT application_id::text FROM app.application_moves",
    "app.interviews": "SELECT id::text FROM app.interviews",
    "app.interview_panelists": (
        "SELECT interview_id::text || ':' || employee_id::text FROM app.interview_panelists"
    ),
    "app.scorecards": "SELECT id::text FROM app.scorecards",
    "app.scorecard_ratings": "SELECT DISTINCT scorecard_id::text FROM app.scorecard_ratings",
    "app.offer_templates": "SELECT id::text FROM app.offer_templates",
    "app.offers": "SELECT id::text FROM app.offers",
}


# (statement, outcome for each of WHO): R it changed a row, N row-level security hid every row it
# matched, D privileges or a policy refused it. Parameters are this module's rows by name.
WRITES: Final[Mapping[str, tuple[str, str]]] = {
    "edit job A": (
        "UPDATE app.requisitions SET title = 'Changed title' WHERE id = :job_a",
        "NNRNRRRR",
    ),
    "delete draft job C": ("DELETE FROM app.requisitions WHERE id = :job_c", "NNNRRRRR"),
    "draft a job for Arjun": (
        "INSERT INTO app.requisitions (title, department_id, location_id, employment_type, "
        "openings, hired_count, hiring_manager_id, description_md, status, created_by, "
        "created_at, updated_at, version) SELECT 'Probe job', department_id, location_id, "
        "'full_time', 1, 0, id, 'A job.', 'draft', :meera_user, now(), now(), 1 "
        "FROM app.employees WHERE id = :arjun",
        # Without a context nobody reads employees, so nothing is even tried.
        "NDRDRRRR",
    ),
    "edit application B": (
        "UPDATE app.applications SET cover_note = 'Changed.' WHERE id = :app_b",
        "NNNRRRRR",
    ),
    "add an application": (
        "INSERT INTO app.applications (requisition_id, candidate_id, stage, stage_entered_at, "
        "source, applied_at, created_at, updated_at, version) VALUES (:job_b, :cand_a, "
        "'applied', now(), 'sourced', now(), now(), now(), 1)",
        "DDDDRRRR",
    ),
    "delete application B": ("DELETE FROM app.applications WHERE id = :app_b", "DDDDDDDD"),
    "edit candidate B": (
        "UPDATE app.candidates SET location = 'Pune' WHERE id = :cand_b",
        "NNNNRRRR",
    ),
    "delete candidate B": ("DELETE FROM app.candidates WHERE id = :cand_b", "DDDDDDDD"),
    "record a move of application A": (
        "INSERT INTO app.application_moves (application_id, requisition_id, from_stage, "
        "to_stage, moved_at) VALUES (:app_a, :job_a, 'interview', 'screening', now())",
        "DDRDRRRR",
    ),
    "change a move": (
        "UPDATE app.application_moves SET note = 'Changed.' WHERE application_id = :app_b",
        "DDDDDDDD",
    ),
    "edit interview B": (
        "UPDATE app.interviews SET meeting_link = meeting_link WHERE id = :iv_b",
        "NNNRRRRR",
    ),
    "delete interview B": ("DELETE FROM app.interviews WHERE id = :iv_b", "DDDDDDDD"),
    "seat Kabir on interview B": (
        "INSERT INTO app.interview_panelists (interview_id, employee_id, application_id, "
        "requisition_id, created_at) VALUES (:iv_b, :kabir, :app_b, :job_b, now())",
        "DDDRRRRR",
    ),
    "mark seats of interview B": (
        "UPDATE app.interview_panelists SET submitted_at = submitted_at WHERE interview_id = :iv_b",
        "NNNNNNNR",
    ),
    "unseat Rohan": (
        "DELETE FROM app.interview_panelists WHERE interview_id = :iv_b_hm "
        "AND employee_id = :rohan",
        "NNNRRRRR",
    ),
    "change a scorecard": (
        "UPDATE app.scorecards SET notes = 'Changed.' WHERE id = :sc_b",
        "DDDDDDDD",
    ),
    "delete a rating": (
        "DELETE FROM app.scorecard_ratings WHERE scorecard_id = :sc_b",
        "DDDDDDDD",
    ),
    "edit the offer": (
        "UPDATE app.offers SET expires_on = expires_on WHERE id = :offer",
        "NNNNRRNR",
    ),
    "delete the offer": ("DELETE FROM app.offers WHERE id = :offer", "DDDDDDDD"),
    "add a template": (
        "INSERT INTO app.offer_templates (name, body_md, active, created_at, updated_at, "
        "version) VALUES ('Probe template', 'Dear {{candidate_name}}.', true, now(), now(), 1)",
        "DDDDRRDR",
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
    """The people of this module, by the names WHO uses, and the two other panelists."""
    people = persona_principals(secured.owner_url)
    priya, arjun = people[Persona.PRIYA], people[Persona.ARJUN]
    hm2 = someone(secured.owner_url, "u.role = 'manager' AND e.id <> %s", (arjun.employee_id,))
    p2 = someone(secured.owner_url, "u.role = 'employee' AND e.id <> %s", (priya.employee_id,))
    p3 = someone(
        secured.owner_url,
        "u.role = 'employee' AND e.id <> %s AND e.id <> %s",
        (priya.employee_id, p2.employee_id),
    )
    return {
        "priya": priya,
        "arjun": arjun,
        "hm2": hm2,
        "meera": people[Persona.MEERA],
        "rohan": people[Persona.ROHAN],
        "kabir": people[Persona.KABIR],
        "p2": p2,
        "p3": p3,
    }


def employee(principals: Mapping[str, Principal], who: str) -> uuid.UUID:
    found = principals[who].employee_id
    assert found is not None
    return found


@pytest.fixture(scope="module")
def names(secured: Database, principals: dict[str, Principal]) -> dict[str, str]:
    """Write this module's rows as the schema owner; return their names by key."""
    meera_user = principals["meera"].user_id
    ids: dict[str, uuid.UUID] = {}
    with psycopg.connect(libpq_url(secured.owner_url)) as conn:
        for job, who, status in (
            ("job_a", "arjun", "open"),
            ("job_b", "hm2", "open"),
            ("job_c", "hm2", "draft"),
        ):
            ids[job] = add_requisition(
                conn,
                hiring_manager_id=employee(principals, who),
                created_by=meera_user,
                status=status,
            )
        for candidate, last_name in (("cand_a", "Alpha"), ("cand_b", "Bravo"), ("cand_ab", "Both")):
            ids[candidate] = add_candidate(conn, "Probe", last_name)
        for application, job, candidate, stage in (
            ("app_a", "job_a", "cand_a", "interview"),
            ("app_b", "job_b", "cand_b", "interview"),
            ("app_ab_a", "job_a", "cand_ab", "screening"),
            ("app_ab_b", "job_b", "cand_ab", "applied"),
        ):
            ids[application] = add_application(
                conn, requisition_id=ids[job], candidate_id=ids[candidate], stage=stage
            )
        panels = {"iv_a": ("arjun", "p3"), "iv_b": ("priya", "p2"), "iv_b_hm": ("hm2", "rohan")}
        for interview, application, kind in (
            ("iv_a", "app_a", "technical"),
            ("iv_b", "app_b", "technical"),
            ("iv_b_hm", "app_b", "hiring_manager"),
        ):
            ids[interview] = add_interview(
                conn,
                application_id=ids[application],
                panel=[employee(principals, who) for who in panels[interview]],
                scheduled_by=meera_user,
                kind=kind,
            )
        ids["sc_a"] = add_scorecard(
            conn, interview_id=ids["iv_a"], interviewer_id=employee(principals, "p3")
        )
        ids["sc_b"] = add_scorecard(
            conn, interview_id=ids["iv_b"], interviewer_id=employee(principals, "p2")
        )
        ids["template"] = add_offer_template(conn)
        ids["offer"] = add_offer(
            conn, application_id=ids["app_a"], template_id=ids["template"], created_by=meera_user
        )
    found = {str(key): name for name, key in ids.items()}
    for interview, panel in panels.items():
        for who in panel:
            found[f"{ids[interview]}:{employee(principals, who)}"] = f"{interview}:{who}"
    return found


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


@pytest.mark.parametrize("table", list(READS))
async def test_each_context_reads_exactly_the_recruiting_rows_its_policy_allows(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    names: dict[str, str],
    table: str,
) -> None:
    async with one_connection(secured.app_url) as sessions:
        seen = {who: await visible(sessions, contexts[who], table, names) for who in WHO}

    assert seen == READS[table]


async def test_without_a_context_no_recruiting_row_is_visible(
    secured: Database, names: dict[str, str]
) -> None:
    async with one_connection(secured.app_url) as sessions:
        counts = {table: await visible_rows(sessions, None, table) for table in READS}

    assert counts == dict.fromkeys(READS, 0)
    assert names


async def test_priya_sees_the_other_scorecards_of_the_application_once_priya_submits(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    principals: dict[str, Principal],
    names: dict[str, str],
) -> None:
    by_name = {name: key for key, name in names.items()}
    params = {
        "interview": by_name["iv_b"],
        "interviewer": employee(principals, "priya"),
        "application": by_name["app_b"],
        "requisition": by_name["job_b"],
    }
    async with one_connection(secured.app_url) as sessions, sessions() as session:
        session.info[CONTEXT_KEY] = contexts["priya"]
        try:
            before = await scorecards_seen(session, names)
            own = await submit_scorecard(session, params)
            after = await scorecards_seen(session, names | {str(own): "own"})
        finally:
            await session.rollback()

    assert before == NOTHING
    assert after == {"own", "sc_b"}


async def test_nobody_writes_a_scorecard_for_someone_else(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    principals: dict[str, Principal],
    names: dict[str, str],
) -> None:
    by_name = {name: key for key, name in names.items()}
    statement = (
        "INSERT INTO app.scorecards (interview_id, interviewer_id, application_id, "
        "requisition_id, recommendation, notes, submitted_at, created_at) VALUES "
        "(:interview, :interviewer, :application, :requisition, 'no', 'Not mine.', now(), now())"
    )
    params = {
        "interview": by_name["iv_b"],
        "interviewer": employee(principals, "p2"),
        "application": by_name["app_b"],
        "requisition": by_name["job_b"],
    }

    async with one_connection(secured.app_url) as sessions:
        refused = {
            who: await refuses(sessions, contexts[who], statement, params)
            for who in ("priya", "hm2", "meera", "system")
        }

    assert refused == dict.fromkeys(("priya", "hm2", "meera", "system"), True)


async def scorecards_seen(session: AsyncSession, names: Mapping[str, str]) -> frozenset[str]:
    keys = (await session.execute(text(KEYS["app.scorecards"]))).scalars().all()
    rated = (await session.execute(text(KEYS["app.scorecard_ratings"]))).scalars().all()
    # Ratings follow their scorecard.
    assert set(rated) == set(keys)
    return frozenset(names[key] for key in keys if key in names)


async def submit_scorecard(session: AsyncSession, params: dict[str, Any]) -> uuid.UUID:
    """Submit a scorecard as the panelist of the session's context, as the service will."""
    own: uuid.UUID = (
        await session.execute(
            text(
                "INSERT INTO app.scorecards (interview_id, interviewer_id, application_id, "
                "requisition_id, recommendation, notes, submitted_at, created_at) VALUES "
                "(:interview, :interviewer, :application, :requisition, 'strong_yes', "
                "'Strong design answers.', now(), now()) RETURNING id"
            ),
            params,
        )
    ).scalar_one()
    for competency in COMPETENCIES:
        await session.execute(
            text(
                "INSERT INTO app.scorecard_ratings (scorecard_id, competency, rating) "
                "VALUES (:scorecard, :competency, 4)"
            ),
            {"scorecard": own, "competency": competency},
        )
    # A panelist may not update the seats; the service marks theirs as the system.
    async with system_role(session):
        await session.execute(
            text(
                "UPDATE app.interview_panelists SET submitted_at = now() "
                "WHERE interview_id = :interview AND employee_id = :interviewer"
            ),
            params,
        )
    return own


async def refuses(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    statement: str,
    params: Mapping[str, Any],
) -> bool:
    """Return whether row-level security refuses the statement for `context`."""
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            await session.execute(text(statement), params)
        except DBAPIError as exc:
            return sqlstate(exc) == INSUFFICIENT_PRIVILEGE
        finally:
            await session.rollback()
    return False


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_the_recruiting_rows_its_policies_allow(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    principals: dict[str, Principal],
    names: dict[str, str],
    change: str,
) -> None:
    statement, expected = WRITES[change]
    params = {name: key for key, name in names.items() if ":" not in name} | {
        "arjun": employee(principals, "arjun"),
        "kabir": employee(principals, "kabir"),
        "rohan": employee(principals, "rohan"),
        "meera_user": principals["meera"].user_id,
    }
    async with one_connection(secured.app_url) as sessions:
        outcomes = "".join(
            [await attempt(sessions, contexts[who], statement, params) for who in WHO]
        )

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
