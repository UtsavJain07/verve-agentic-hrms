"""Row-level security and constraints of onboarding's tables, by raw SQL.

The seeded company is copied once for this module, with a template and three checklists added:
Priya's onboarding (a task of Priya's own, an HR task from the template, and a task for
Arjun, Priya's manager), the offboarding of someone in another manager's team, and Arjun's
completed onboarding. Every statement runs in a transaction that is rolled back, and every context
takes turns on one pooled connection, so no context may leak into the next.
"""

import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import (
    CHANGED,
    REFUSED,
    UNCHANGED,
    attempt,
    persona_principals,
    user_context,
    visible_rows,
)
from testkit.talent import one, one_connection
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below. `other_manager` manages a team that is
# neither above Priya nor below Arjun.
WHO: Final = ("nobody", "priya", "arjun", "other_manager", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee, reports to Arjun
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
PEOPLE: Final = ("priya", "arjun", "other_manager")

ALL: Final = "true"
NONE: Final = "false"
# The reporting closure lists everyone as their own descendant too, at depth 0.
MINE_OR_BELOW: Final = (
    "employee_id IN (SELECT descendant_id FROM app.reporting_closure "
    "WHERE ancestor_id = %(employee)s)"
)
PEOPLE_ADMINS_SEE_ALL: Final = dict.fromkeys(("meera", "kabir", "system"), ALL)
ONLY_PEOPLE_ADMINS: Final = {"nobody": NONE} | dict.fromkeys(PEOPLE, NONE) | PEOPLE_ADMINS_SEE_ALL
# Which rows each of WHO sees, as a condition the owner (who bypasses the policies) can count.
READS: Final = {
    "app.checklist_templates": ONLY_PEOPLE_ADMINS,
    "app.checklist_template_tasks": ONLY_PEOPLE_ADMINS,
    # Your own, those of everyone below you in the reporting line, and every one for HR and admins.
    "app.checklists": {"nobody": NONE}
    | dict.fromkeys(PEOPLE, MINE_OR_BELOW)
    | PEOPLE_ADMINS_SEE_ALL,
    # A task is seen with its checklist.
    "app.checklist_tasks": {"nobody": NONE}
    | dict.fromkeys(
        PEOPLE,
        f"checklist_id IN (SELECT id FROM app.checklists WHERE {MINE_OR_BELOW})",  # noqa: S608
    )
    | PEOPLE_ADMINS_SEE_ALL,
}

# The rows this module adds, and the ids its statements name them by.
ADDED: Final = {
    name: uuid.uuid4()
    for name in (
        "template",
        "template_task",
        "copied_template_task",
        "priya_checklist",
        "report_checklist",
        "arjun_checklist",
        "priya_task",
        "hr_task",
        "manager_task",
        "report_task",
        "arjun_task",
    )
}
ROWS: Final = (
    # The template takes a department no other template names, so its slot is free.
    "INSERT INTO app.checklist_templates (id, kind, name, department_id, employment_type, "
    "active, created_at, updated_at, version) VALUES (%(template)s, 'onboarding', "
    "'Probe onboarding', %(free_department)s, 'intern', true, now(), now(), 1)",
    "INSERT INTO app.checklist_template_tasks (id, template_id, title, owner_role, "
    "due_offset_days, sort_order, created_at, updated_at, version) VALUES "
    "(%(copied_template_task)s, %(template)s, 'Probe welcome call', 'hr', 0, 0, now(), now(), "
    "1), (%(template_task)s, %(template)s, 'Probe laptop', 'it', -1, 1, now(), now(), 1)",
    "INSERT INTO app.checklists (id, kind, employee_id, anchor_date, status, created_by, "
    "completed_at, created_at, updated_at, version) VALUES "
    "(%(priya_checklist)s, 'onboarding', %(priya_employee)s, '2026-10-26', 'active', "
    "%(meera_user)s, NULL, now(), now(), 1), "
    "(%(report_checklist)s, 'offboarding', %(report_employee)s, '2026-10-30', 'active', NULL, "
    "NULL, now(), now(), 1), "
    "(%(arjun_checklist)s, 'onboarding', %(arjun_employee)s, '2026-09-01', 'completed', NULL, "
    "now(), now(), now(), 1)",
    "INSERT INTO app.checklist_tasks (id, checklist_id, template_task_id, title, owner_role, "
    "assignee_id, due_on, action, status, done_by, done_at, note, sort_order, created_at, "
    "updated_at, version) VALUES "
    "(%(priya_task)s, %(priya_checklist)s, NULL, 'Probe read the handbook', 'employee', "
    "%(priya_employee)s, '2026-10-27', NULL, 'open', NULL, NULL, NULL, 0, now(), now(), 1), "
    "(%(hr_task)s, %(priya_checklist)s, %(copied_template_task)s, 'Probe welcome call', 'hr', "
    "NULL, '2026-10-26', NULL, 'open', NULL, NULL, NULL, 1, now(), now(), 1), "
    "(%(manager_task)s, %(priya_checklist)s, NULL, 'Probe first one-to-one', 'manager', "
    "%(arjun_employee)s, '2026-10-28', NULL, 'open', NULL, NULL, NULL, 2, now(), now(), 1), "
    "(%(report_task)s, %(report_checklist)s, NULL, 'Probe turn the sign-in off', 'it', NULL, "
    "'2026-10-31', 'revoke_access', 'open', NULL, NULL, NULL, 0, now(), now(), 1), "
    "(%(arjun_task)s, %(arjun_checklist)s, NULL, 'Probe welcome call', 'hr', NULL, "
    "'2026-09-01', NULL, 'done', %(meera_user)s, now(), NULL, 0, now(), now(), 1)",
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    "templates: add one": (
        "INSERT INTO app.checklist_templates (kind, name, department_id, employment_type, "
        "active, created_at, updated_at, version) VALUES ('offboarding', 'Probe offboarding', "
        ":free_department, 'intern', true, now(), now(), 1)",
        "DDDDRRR",
    ),
    "templates: rename one": (
        "UPDATE app.checklist_templates SET name = 'Probe renamed' WHERE id = :template",
        "NNNNRRR",
    ),
    # Templates are turned off, never deleted.
    "templates: delete one": (
        "DELETE FROM app.checklist_templates WHERE id = :template",
        "DDDDDDD",
    ),
    "template tasks: add one": (
        "INSERT INTO app.checklist_template_tasks (template_id, title, owner_role, "
        "due_offset_days, sort_order, created_at, updated_at, version) VALUES (:template, "
        "'Probe badge', 'hr', 0, 9, now(), now(), 1)",
        "DDDDRRR",
    ),
    "template tasks: change one": (
        "UPDATE app.checklist_template_tasks SET version = version WHERE id = :template_task",
        "NNNNRRR",
    ),
    "template tasks: remove one": (
        "DELETE FROM app.checklist_template_tasks WHERE id = :template_task",
        "NNNNRRR",
    ),
    # HR, admins and the system start checklists and keep their status.
    "checklists: start Priya's offboarding": (
        "INSERT INTO app.checklists (kind, employee_id, anchor_date, status, created_at, "
        "updated_at, version) VALUES ('offboarding', :priya_employee, '2026-12-31', 'active', "
        "now(), now(), 1)",
        "DDDDRRR",
    ),
    "checklists: change Priya's": (
        "UPDATE app.checklists SET version = version WHERE id = :priya_checklist",
        "NNNNRRR",
    ),
    # Checklists are kept for history, never deleted.
    "checklists: delete Priya's": (
        "DELETE FROM app.checklists WHERE id = :priya_checklist",
        "DDDDDDD",
    ),
    "tasks: add one to Priya's checklist": (
        "INSERT INTO app.checklist_tasks (checklist_id, title, owner_role, due_on, status, "
        "sort_order, created_at, updated_at, version) VALUES (:priya_checklist, 'Probe badge', "
        "'hr', '2026-10-30', 'open', 9, now(), now(), 1)",
        "DDDDRRR",
    ),
    # The assignee changes their own task; who acts for a group is the service's rule.
    "tasks: change Priya's own": (
        "UPDATE app.checklist_tasks SET version = version WHERE id = :priya_task",
        "NRNNRRR",
    ),
    "tasks: change the HR task of Priya's checklist": (
        "UPDATE app.checklist_tasks SET version = version WHERE id = :hr_task",
        "NNNNRRR",
    ),
    "tasks: change Arjun's task of Priya's checklist": (
        "UPDATE app.checklist_tasks SET version = version WHERE id = :manager_task",
        "NNRNRRR",
    ),
    # An assignee cannot hand their task to someone else.
    "tasks: give Priya's own to Arjun": (
        "UPDATE app.checklist_tasks SET assignee_id = :arjun_employee WHERE id = :priya_task",
        "NDNNRRR",
    ),
    "tasks: change the IT task of the other team's offboarding": (
        "UPDATE app.checklist_tasks SET version = version WHERE id = :report_task",
        "NNNNRRR",
    ),
    "tasks: delete Priya's own": (
        "DELETE FROM app.checklist_tasks WHERE id = :priya_task",
        "DDDDDDD",
    ),
}

# (statement as the owner, the constraint that refuses it)
REFUSALS: Final = {
    "a second template for every department and type": (
        "INSERT INTO app.checklist_templates (kind, name, active, created_at, updated_at, "
        "version) VALUES ('onboarding', 'Probe one', true, now(), now(), 1), "
        "('onboarding', 'Probe two', true, now(), now(), 1)",
        "uq_checklist_templates_kind_department_id_employment_type",
    ),
    "a template task revoking access for HR": (
        "INSERT INTO app.checklist_template_tasks (template_id, title, owner_role, "
        "due_offset_days, action, sort_order, created_at, updated_at, version) VALUES "
        "(%(template)s, 'Probe revoke', 'hr', 1, 'revoke_access', 9, now(), now(), 1)",
        "ck_checklist_template_tasks_action_owner_role",
    ),
    "a template task due more than 180 days after the anchor": (
        "INSERT INTO app.checklist_template_tasks (template_id, title, owner_role, "
        "due_offset_days, sort_order, created_at, updated_at, version) VALUES "
        "(%(template)s, 'Probe late', 'hr', 181, 9, now(), now(), 1)",
        "ck_checklist_template_tasks_due_offset_days",
    ),
    "a second active onboarding checklist for Priya": (
        "INSERT INTO app.checklists (kind, employee_id, anchor_date, status, created_at, "
        "updated_at, version) VALUES ('onboarding', %(priya_employee)s, '2026-11-02', "
        "'active', now(), now(), 1)",
        "uq_checklists_employee_id_kind_active",
    ),
    "a completed checklist without its completion time": (
        "INSERT INTO app.checklists (kind, employee_id, anchor_date, status, created_at, "
        "updated_at, version) VALUES ('offboarding', %(priya_employee)s, '2026-11-02', "
        "'completed', now(), now(), 1)",
        "ck_checklists_completed_at",
    ),
    "an offboarding checklist from an application": (
        "INSERT INTO app.checklists (kind, employee_id, anchor_date, status, application_id, "
        "created_at, updated_at, version) VALUES ('offboarding', %(priya_employee)s, "
        "'2026-11-02', 'active', %(template)s, now(), now(), 1)",
        "ck_checklists_application_id",
    ),
    "a task revoking access for the person": (
        "INSERT INTO app.checklist_tasks (checklist_id, title, owner_role, due_on, action, "
        "status, sort_order, created_at, updated_at, version) VALUES (%(priya_checklist)s, "
        "'Probe revoke', 'employee', '2026-10-30', 'revoke_access', 'open', 9, now(), now(), 1)",
        "ck_checklist_tasks_action_owner_role",
    ),
    "an open task with a completion time": (
        "INSERT INTO app.checklist_tasks (checklist_id, title, owner_role, due_on, status, "
        "done_at, sort_order, created_at, updated_at, version) VALUES (%(priya_checklist)s, "
        "'Probe open', 'hr', '2026-10-30', 'open', now(), 9, now(), now(), 1)",
        "ck_checklist_tasks_done_at",
    ),
    "a done task without a completion time": (
        "INSERT INTO app.checklist_tasks (checklist_id, title, owner_role, due_on, status, "
        "sort_order, created_at, updated_at, version) VALUES (%(priya_checklist)s, "
        "'Probe done', 'hr', '2026-10-30', 'done', 9, now(), now(), 1)",
        "ck_checklist_tasks_done_at",
    ),
    "an open task with someone who closed it": (
        "INSERT INTO app.checklist_tasks (checklist_id, title, owner_role, due_on, status, "
        "done_by, sort_order, created_at, updated_at, version) VALUES (%(priya_checklist)s, "
        "'Probe open', 'hr', '2026-10-30', 'open', %(meera_user)s, 9, now(), now(), 1)",
        "ck_checklist_tasks_done_by",
    ),
    "a skipped task without a note": (
        "INSERT INTO app.checklist_tasks (checklist_id, title, owner_role, due_on, status, "
        "done_at, sort_order, created_at, updated_at, version) VALUES (%(priya_checklist)s, "
        "'Probe skipped', 'hr', '2026-10-30', 'skipped', now(), 9, now(), now(), 1)",
        "ck_checklist_tasks_skip_note",
    ),
}


@dataclass(frozen=True, slots=True)
class Secured:
    """The module's copy of the seeded company.

    Attributes:
        database: The copy.
        ids: The ids the statements name, by name.
        other_manager: A manager whose team is neither above Priya nor below Arjun.
    """

    database: Database
    ids: Mapping[str, Any]
    other_manager: Principal


def other_team(owner_url: str, people: Mapping[Persona, Principal]) -> tuple[Principal, uuid.UUID]:
    """Return a manager outside Priya's and Arjun's reporting line, and one of their reports."""
    ((user_id, employee_id, report_id),) = fetch_all(
        owner_url,
        "SELECT u.id, u.employee_id, r.id FROM app.users u "
        "JOIN app.employees r ON r.manager_id = u.employee_id AND r.status = 'active' "
        "WHERE u.role = 'manager' AND NOT EXISTS (SELECT 1 FROM app.reporting_closure rc "
        "WHERE (rc.ancestor_id = u.employee_id AND rc.descendant_id = %s) "
        "OR (rc.ancestor_id = %s AND rc.descendant_id = u.employee_id)) "
        "ORDER BY u.email, r.code LIMIT 1",
        (people[Persona.PRIYA].employee_id, people[Persona.ARJUN].employee_id),
    )
    return Principal(user_id, employee_id, Role.MANAGER), report_id


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Secured]:
    """A copy of the seeded company with the rows of `ROWS` added."""
    copy = copy_database(admin_url, roles, company_template.name)
    people = persona_principals(copy.owner_url)
    other_manager, report = other_team(copy.owner_url, people)
    ids = ADDED | {
        "free_department": one(
            copy.owner_url,
            "SELECT id FROM app.departments d WHERE NOT EXISTS (SELECT 1 FROM "
            "app.checklist_templates t WHERE t.department_id = d.id) ORDER BY code LIMIT 1",
        ),
        "priya_employee": people[Persona.PRIYA].employee_id,
        "arjun_employee": people[Persona.ARJUN].employee_id,
        "report_employee": report,
        "meera_user": people[Persona.MEERA].user_id,
    }
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        for statement in ROWS:
            conn.execute(statement, ids)
    yield Secured(copy, ids, other_manager)
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(secured: Secured) -> dict[str, RequestContext | None]:
    people = persona_principals(secured.database.owner_url)
    personas = {who: user_context(people[persona]) for who, persona in PERSONAS.items()}
    return {
        "nobody": None,
        "other_manager": user_context(secured.other_manager),
        "system": system_context("test"),
    } | personas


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
async def test_each_context_reads_exactly_the_onboarding_rows_its_policy_allows(
    secured: Secured, contexts: dict[str, RequestContext | None], table: str
) -> None:
    database = secured.database
    async with one_connection(database.app_url) as sessions:
        seen = {who: await visible_rows(sessions, contexts[who], table) for who in WHO}

    expected = {
        who: expected_rows(
            database.owner_url, table, READS[table][who], principal_of(contexts[who])
        )
        for who in WHO
    }
    assert seen == expected
    # The module's rows make every policy matter: someone sees some rows, and nobody none.
    assert seen["system"] > 0
    assert seen["nobody"] == 0


async def test_a_checklist_is_seen_by_its_person_the_managers_above_hr_and_admins(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    added = {secured.ids[name]: name for name in ADDED if name.endswith("_checklist")}
    query = text("SELECT id FROM app.checklists WHERE id = ANY(:added)")
    seen: dict[str, set[str]] = {}
    async with one_connection(secured.database.app_url) as sessions:
        for who in WHO:
            async with sessions() as session:
                session.info[CONTEXT_KEY] = contexts[who]
                try:
                    rows = await session.scalars(query, {"added": list(added)})
                    seen[who] = {added[checklist_id] for checklist_id in rows}
                finally:
                    await session.rollback()

    everything = set(added.values())
    assert seen == {
        "nobody": set(),
        "priya": {"priya_checklist"},
        "arjun": {"priya_checklist", "arjun_checklist"},
        "other_manager": {"report_checklist"},
        "meera": everything,
        "kabir": everything,
        "system": everything,
    }


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_the_onboarding_rows_its_policy_allows(
    secured: Secured, contexts: dict[str, RequestContext | None], change: str
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.database.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, secured.ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


async def test_removing_a_template_task_leaves_the_checklists_copy_of_it(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    async with one_connection(secured.database.app_url) as sessions, sessions() as session:
        session.info[CONTEXT_KEY] = contexts["meera"]
        try:
            await session.execute(
                text("DELETE FROM app.checklist_template_tasks WHERE id = :copied_template_task"),
                secured.ids,
            )
            linked = await session.scalar(
                text("SELECT template_task_id FROM app.checklist_tasks WHERE id = :hr_task"),
                secured.ids,
            )
            title = await session.scalar(
                text("SELECT title FROM app.checklist_tasks WHERE id = :hr_task"), secured.ids
            )
        finally:
            await session.rollback()

    assert (linked, title) == (None, "Probe welcome call")


@pytest.mark.parametrize("refusal", list(REFUSALS))
def test_each_constraint_refuses_what_breaks_its_rule(secured: Secured, refusal: str) -> None:
    statement, constraint = REFUSALS[refusal]
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        with pytest.raises(psycopg.errors.IntegrityError) as refused:
            conn.execute(statement, secured.ids)
        conn.rollback()

    assert refused.value.diag.constraint_name == constraint
