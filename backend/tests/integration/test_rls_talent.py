"""Row-level security of performance and announcements, by raw SQL as the app role.

The seeded company is copied once for this module, with a draft cycle and Priya's and Arjun's
reactions to the pinned post added, so every policy has rows to decide on. Every statement runs
in a transaction that is rolled back, and every context takes turns on one pooled connection, so
no context may leak into the next.
"""

from collections.abc import Iterator
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import CHANGED, REFUSED, UNCHANGED, persona_principals, user_context
from testkit.talent import TalentRows, attempt, one_connection, talent_rows, visible_rows
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url, transaction
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below; `break_glass` is Kabir during an admin's
# audited break-glass read, which must not widen anything here.
WHO: Final = ("nobody", "priya", "arjun", "meera", "kabir", "break_glass", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee, reports to Arjun
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
    "break_glass": Persona.KABIR,
}

ALL: Final = "true"
NONE: Final = "false"
BELOW_ME: Final = (
    "EXISTS (SELECT 1 FROM app.reporting_closure rc WHERE rc.ancestor_id = %(employee)s "
    "AND rc.descendant_id = {column} AND rc.depth > 0)"
)
MINE_OR_BELOW: Final = f"employee_id = %(employee)s OR {BELOW_ME.format(column='employee_id')}"
NOT_MINE: Final = "employee_id IS DISTINCT FROM %(employee)s"
IN_MY_AUDIENCE: Final = (
    "author_id = %(user)s OR (status = 'published' AND (audience = 'everyone' OR EXISTS ("
    "SELECT 1 FROM app.employees e WHERE e.id = %(employee)s AND ("
    "(audience = 'departments' AND e.department_id = ANY (audience_ids)) "
    "OR (audience = 'locations' AND e.location_id = ANY (audience_ids))))))"
)
EVERYONE_SIGNED_IN: Final = {"nobody": NONE} | dict.fromkeys(WHO[1:], ALL)
PEOPLE_ADMINS_SEE_ALL: Final = dict.fromkeys(("meera", "kabir", "break_glass", "system"), ALL)
# Which rows each of WHO sees, as a condition the owner (who bypasses the policies) can count.
READS: Final = {
    "app.grades": EVERYONE_SIGNED_IN,
    "app.review_cycles": EVERYONE_SIGNED_IN,
    # Your own, your reporting subtree's, and HR's and admins' (who read but never write others').
    "app.goals": {"nobody": NONE, "priya": MINE_OR_BELOW, "arjun": MINE_OR_BELOW}
    | PEOPLE_ADMINS_SEE_ALL,
    "app.key_results": {
        "nobody": NONE,
        "priya": f"goal_id IN (SELECT id FROM app.goals WHERE {MINE_OR_BELOW})",  # noqa: S608
        "arjun": f"goal_id IN (SELECT id FROM app.goals WHERE {MINE_OR_BELOW})",  # noqa: S608
    }
    | PEOPLE_ADMINS_SEE_ALL,
    # The reviewer sees the reviews they write, even of someone who moved to another team.
    "app.reviews": {
        "nobody": NONE,
        "priya": f"reviewer_id = %(employee)s OR {MINE_OR_BELOW}",
        "arjun": f"reviewer_id = %(employee)s OR {MINE_OR_BELOW}",
    }
    | PEOPLE_ADMINS_SEE_ALL,
    # Calibration: nobody sees their own place on the 9-box.
    "app.ninebox_placements": {
        "nobody": NONE,
        "priya": f"{BELOW_ME.format(column='employee_id')} AND {NOT_MINE}",
        "arjun": f"{BELOW_ME.format(column='employee_id')} AND {NOT_MINE}",
        "meera": NOT_MINE,
        "kabir": NOT_MINE,
        "break_glass": NOT_MINE,
        "system": ALL,
    },
    # Published posts for your department, office or everyone, and your own; editors see all.
    "app.announcements": {"nobody": NONE, "priya": IN_MY_AUDIENCE, "arjun": IN_MY_AUDIENCE}
    | PEOPLE_ADMINS_SEE_ALL,
    # Who reacted is private: you see your own reactions; the system counts them.
    "app.announcement_reactions": {"nobody": NONE, "system": ALL}
    | dict.fromkeys(PERSONAS, "user_id = %(user)s"),
}

NEW_GOAL: Final = (
    "INSERT INTO app.goals (employee_id, title, status, created_by, created_at, updated_at, "
    "version) VALUES ({employee}, 'Probe goal', 'active', :meera_user, now(), now(), 1)"
)
NEW_PLACEMENT: Final = (
    "INSERT INTO app.ninebox_placements (cycle_id, employee_id, performance, potential, "
    "placed_by, created_at, updated_at, version) VALUES (:active_cycle, {employee}, 2, 2, "
    ":meera_user, now(), now(), 1)"
)
NEW_REACTION: Final = (
    "INSERT INTO app.announcement_reactions (announcement_id, user_id, kind, created_at) "
    "VALUES ({post}, :priya_user, 'bulb', now())"
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    "grades: add one": (
        "INSERT INTO app.grades (code, rank, name, created_at) VALUES ('L10', 10, 'Fellow', now())",
        "DDDRRRR",
    ),
    "grades: change one": ("UPDATE app.grades SET name = name WHERE code = 'L3'", "NNNRRRR"),
    "grades: delete one": ("DELETE FROM app.grades WHERE code = 'L3'", "DDDDDDD"),
    "cycles: add one": (
        "INSERT INTO app.review_cycles (name, kind, year, starts_on, ends_on, self_due, "
        "manager_due, status, created_at, updated_at, version) VALUES ('H2 2027', 'h2', 2027, "
        "'2027-07-01', '2027-12-31', '2027-12-01', '2027-12-15', 'draft', now(), now(), 1)",
        "DDDRDDR",
    ),
    "cycles: change one": (
        "UPDATE app.review_cycles SET version = version WHERE id = :active_cycle",
        "NNNRNNR",
    ),
    "cycles: delete one": ("DELETE FROM app.review_cycles WHERE id = :draft_cycle", "DDDDDDD"),
    # The owner, the managers above them, and HR; admins read other people's goals only.
    "goals: add one for Priya": (NEW_GOAL.format(employee=":priya_employee"), "DRRRDDR"),
    "goals: add one for Arjun": (NEW_GOAL.format(employee=":arjun_employee"), "DDRRDDR"),
    "goals: change one of Priya's": (
        "UPDATE app.goals SET version = version WHERE id = :priya_goal",
        "NRRRNNR",
    ),
    "goals: delete one": ("DELETE FROM app.goals WHERE id = :priya_goal", "DDDDDDD"),
    "key results: add one to a goal of Priya's": (
        "INSERT INTO app.key_results (goal_id, title, start_value, target_value, current_value, "
        "sort_order, created_at, updated_at, version) VALUES (:priya_goal, 'Probe result', 0, "
        "10, 0, 9, now(), now(), 1)",
        "DRRRDDR",
    ),
    "key results: change one of Priya's": (
        "UPDATE app.key_results SET version = version WHERE id = :priya_key_result",
        "NRRRNNR",
    ),
    "key results: delete one": (
        "DELETE FROM app.key_results WHERE id = :priya_key_result",
        "DDDDDDD",
    ),
    # Reviews move only through the services, in a system block.
    "reviews: add one": (
        "INSERT INTO app.reviews (cycle_id, employee_id, reviewer_id, status, created_at, "
        "updated_at, version) VALUES (:draft_cycle, :priya_employee, :arjun_employee, "
        "'self_pending', now(), now(), 1)",
        "DDDDDDR",
    ),
    "reviews: change Priya's": (
        "UPDATE app.reviews SET version = version WHERE id = :priya_review",
        "NNNNNNR",
    ),
    "reviews: delete one": ("DELETE FROM app.reviews WHERE id = :priya_review", "DDDDDDD"),
    # A manager places their subtree and HR anyone, never themselves; admins only look.
    "placements: place Priya": (NEW_PLACEMENT.format(employee=":priya_employee"), "DDRRDDR"),
    "placements: place Arjun": (NEW_PLACEMENT.format(employee=":arjun_employee"), "DDDRDDR"),
    "placements: move Priya": (
        "UPDATE app.ninebox_placements SET version = version WHERE cycle_id = :closed_cycle "
        "AND employee_id = :priya_employee",
        "NNRRNNR",
    ),
    "placements: delete one": (
        "DELETE FROM app.ninebox_placements WHERE cycle_id = :closed_cycle",
        "DDDDDDD",
    ),
    "posts: add one": (
        "INSERT INTO app.announcements (title, body_md, priority, audience, status, author_id, "
        "created_at, updated_at, version) VALUES ('Probe post', 'Probe', 'normal', 'everyone', "
        "'draft', :meera_user, now(), now(), 1)",
        "DDDRRRR",
    ),
    "posts: change the pinned one": (
        "UPDATE app.announcements SET version = version WHERE id = :pinned_post",
        "NNNRRRR",
    ),
    # Drafts are deleted by people who manage posts; a post that went out is archived.
    "posts: delete the draft": (
        "DELETE FROM app.announcements WHERE id = :draft_post",
        "NNNRRRN",
    ),
    "posts: delete the pinned one": (
        "DELETE FROM app.announcements WHERE id = :pinned_post",
        "NNNNNNN",
    ),
    "reactions: Priya reacts to the pinned post": (
        NEW_REACTION.format(post=":pinned_post"),
        "DRDDDDD",
    ),
    "reactions: Priya reacts to the draft": (NEW_REACTION.format(post=":draft_post"), "DDDDDDD"),
    "reactions: change one": (
        "UPDATE app.announcement_reactions SET created_at = now() WHERE user_id = :priya_user",
        "DDDDDDD",
    ),
    "reactions: take back Priya's": (
        "DELETE FROM app.announcement_reactions WHERE announcement_id = :pinned_post "
        "AND user_id = :priya_user",
        "NRNNNNN",
    ),
}


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the seeded company with a draft cycle and two known reactions."""
    copy = copy_database(admin_url, roles, company_template.name)
    people = persona_principals(copy.owner_url)
    pinned = talent_rows(copy.owner_url, people).pinned_post
    reacted = [people[Persona.PRIYA].user_id, people[Persona.ARJUN].user_id]
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        conn.execute(
            "INSERT INTO app.review_cycles (name, kind, year, starts_on, ends_on, self_due, "
            "manager_due, status, created_at, updated_at, version) VALUES ('H1 2027', 'h1', "
            "2027, '2027-01-01', '2027-06-30', '2027-06-01', '2027-06-15', 'draft', now(), "
            "now(), 1)"
        )
        conn.execute(
            "DELETE FROM app.announcement_reactions WHERE announcement_id = %s "
            "AND user_id = ANY(%s)",
            (pinned, reacted),
        )
        for user_id, kind in zip(reacted, ("heart", "clap"), strict=True):
            conn.execute(
                "INSERT INTO app.announcement_reactions (announcement_id, user_id, kind, "
                "created_at) VALUES (%s, %s, %s, now())",
                (pinned, user_id, kind),
            )
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def principals(secured: Database) -> dict[Persona, Principal]:
    return persona_principals(secured.owner_url)


@pytest.fixture(scope="module")
def rows(secured: Database, principals: dict[Persona, Principal]) -> TalentRows:
    return talent_rows(secured.owner_url, principals)


@pytest.fixture(scope="module")
def contexts(principals: dict[Persona, Principal]) -> dict[str, RequestContext | None]:
    personas = {who: user_context(principals[persona]) for who, persona in PERSONAS.items()}
    return {"nobody": None, "system": system_context("test")} | personas


@pytest.fixture(scope="module")
def ids(
    secured: Database, rows: TalentRows, principals: dict[Persona, Principal]
) -> dict[str, Any]:
    ((draft_cycle,),) = fetch_all(
        secured.owner_url, "SELECT id FROM app.review_cycles WHERE status = 'draft'"
    )
    return {
        "closed_cycle": rows.closed_cycle,
        "active_cycle": rows.active_cycle,
        "draft_cycle": draft_cycle,
        "priya_review": rows.priya_review,
        "priya_goal": rows.priya_goal,
        "priya_key_result": rows.priya_key_result,
        "pinned_post": rows.pinned_post,
        "draft_post": rows.draft_post,
        "priya_employee": principals[Persona.PRIYA].employee_id,
        "arjun_employee": principals[Persona.ARJUN].employee_id,
        "priya_user": principals[Persona.PRIYA].user_id,
        "meera_user": principals[Persona.MEERA].user_id,
    }


def expected_rows(owner_url: str, table: str, condition: str, principal: Principal | None) -> int:
    params = {
        "user": None if principal is None else principal.user_id,
        "employee": None if principal is None else principal.employee_id,
    }
    # The table and the condition are this module's constants.
    query = f"SELECT count(*) FROM {table} WHERE {condition}"  # noqa: S608
    with psycopg.connect(libpq_url(owner_url)) as conn:
        row = conn.execute(query, params).fetchone()
    assert row is not None
    return int(row[0])


def principal_of(context: RequestContext | None) -> Principal | None:
    return None if context is None else context.principal


@pytest.mark.parametrize("table", list(READS))
async def test_each_context_reads_exactly_the_talent_rows_its_policy_allows(
    secured: Database, contexts: dict[str, RequestContext | None], table: str
) -> None:
    async with one_connection(secured.app_url) as sessions:
        seen = {
            who: await visible_rows(
                sessions, contexts[who], table, break_glass=who == "break_glass"
            )
            for who in WHO
        }

    expected = {
        who: expected_rows(secured.owner_url, table, READS[table][who], principal_of(contexts[who]))
        for who in WHO
    }
    assert seen == expected
    # The module's rows make every policy matter: someone sees some rows, and nobody none.
    assert seen["system"] > 0
    assert seen["nobody"] == 0


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_the_talent_rows_its_policy_allows(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    ids: dict[str, Any],
    change: str,
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.app_url) as sessions:
        outcomes = [
            await attempt(sessions, contexts[who], statement, ids, break_glass=who == "break_glass")
            for who in WHO
        ]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


async def test_a_post_for_another_office_or_department_stays_hidden_from_priya(
    secured: Database, contexts: dict[str, RequestContext | None], rows: TalentRows
) -> None:
    posts = [rows.pinned_post, rows.department_post, rows.location_post, rows.draft_post]
    places = fetch_all(
        secured.owner_url,
        "SELECT d.code, l.name FROM app.employees e JOIN app.departments d "
        "ON d.id = e.department_id JOIN app.locations l ON l.id = e.location_id "
        "WHERE e.work_email = 'priya.nair@example.com'",
    )
    async with (
        one_connection(secured.app_url) as sessions,
        transaction(sessions, contexts["priya"]) as session,
    ):
        seen = set(
            await session.scalars(
                text("SELECT id FROM app.announcements WHERE id = ANY(:posts)"), {"posts": posts}
            )
        )

    ((department, office),) = places
    expected = {rows.pinned_post}
    expected |= {rows.department_post} if department == "ENG" else set()
    expected |= {rows.location_post} if office == "Pune Office" else set()
    assert seen == expected
