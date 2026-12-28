"""Row-level security and constraints of the quality tables, `ai.eval_runs` and `ai.eval_results`.

The seeded company is copied once for this module, with one loaded run and two of its results
added as the schema owner. Every statement runs in a transaction that is rolled back, and every
context takes turns on one pooled connection, so no context may leak into the next. HR, admins
and the system read both tables; only the system adds and deletes rows; nobody changes one.
"""

import json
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
from testkit.talent import one_connection
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.modules.identity.schemas import Persona

RUNS: Final = "ai.eval_runs"
RESULTS: Final = "ai.eval_results"
# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
RUN_ID: Final = uuid.uuid4()
# A run as SQL literals, column by column: every statement below starts from it.
GOOD_RUN: Final[Mapping[str, str]] = {
    "run_id": "'2026-12-20-rag-dev-replay-0123abcd'",
    "suite": "'rag'",
    "split": "'dev'",
    "mode": "'replay'",
    "fake_sourced": "true",
    "headline": "false",
    "complete": "true",
    "started_at": "'2026-12-20 09:30+00'",
    "finished_at": "'2026-12-20 09:33+00'",
    "items": "6",
    "trials": "1",
    "headline_metric": "'recall@5'",
    "metrics": "'[]'",
    "categories": "'[]'",
    "extra": "'{}'",
    "code_tree": f"'{'a' * 40}'",
    "code_commit": "NULL",
    "split_sha256": f"'{'b' * 64}'",
    "registry_status": "'draft'",
    "models": "'[]'",
    "judge": "NULL",
    "sources": "ARRAY['fake']",
    "anchor_date": "'2026-10-26'",
    "report_sha256": f"'{'c' * 64}'",
    "results_sha256": f"'{'d' * 64}'",
    "loaded_at": "'2026-12-25 10:00+00'",
}
GOOD_RESULT: Final[Mapping[str, str]] = {
    "item_id": "'rag-dev-099'",
    "trial": "0",
    "category": "'answerable'",
    "outcome": "'answered'",
    "passed": "true",
    "metrics": """'{"recall@5": 1.0, "cited": true}'""",
    "failure": "NULL",
}

# A headline run: live, on the frozen test split, graded by a judge.
HEADLINE_RUN: Final = {
    "run_id": "'2026-12-28-rag-test-live-0123abcd'",
    "split": "'test'",
    "mode": "'live'",
    "headline": "true",
    "fake_sourced": "false",
    "code_commit": f"'{'a' * 40}'",
    "registry_status": "'frozen'",
    "sources": "ARRAY['live']",
    "judge": "'"
    + json.dumps(
        {"model": "qwen/qwen3.8-27b", "prompt_sha256": "e" * 64, "calibration_run_id": None}
    )
    + "'",
}


def insert_run(row_id: str, **changes: str) -> str:
    """Return an INSERT of the good run with `changes`, its id given as SQL (`DEFAULT`, `:new`)."""
    values = {**GOOD_RUN, **changes}
    return (
        f"INSERT INTO ai.eval_runs (id, {', '.join(values)}) "  # noqa: S608 - names above
        f"VALUES ({row_id}, {', '.join(values.values())})"
    )


def insert_result(run: str, **changes: str) -> str:
    """Return an INSERT of the good result with `changes`, its run given as SQL."""
    values = {**GOOD_RESULT, **changes}
    return (
        f"INSERT INTO ai.eval_results (run_id, {', '.join(values)}) "  # noqa: S608 - names above
        f"VALUES ({run}, {', '.join(values.values())})"
    )


# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    # Only the system loads a report.
    "add a run": (
        insert_run(":new_run", run_id="'2026-12-21-rag-dev-replay-0badc0de'"),
        "DDDDDR",
    ),
    "add a result": (insert_result(":run"), "DDDDDR"),
    # A loaded report is replaced as a whole, never edited, not even by the system.
    "change a run": ("UPDATE ai.eval_runs SET complete = false WHERE id = :run", "DDDDDD"),
    "change a result": (
        "UPDATE ai.eval_results SET passed = false WHERE run_id = :run",
        "DDDDDD",
    ),
    # Replacing a report deletes its run first; only the system does.
    "delete a result": (
        "DELETE FROM ai.eval_results WHERE run_id = :run AND item_id = 'rag-dev-001'",
        "NNNNNR",
    ),
    "delete a run": ("DELETE FROM ai.eval_runs WHERE id = :run", "NNNNNR"),
}

# (changes to the good run, the constraint that refuses it)
RUN_REFUSALS: Final = {
    "a run id in another format": ({"run_id": "'latest'"}, "ck_eval_runs_run_id"),
    "an unknown suite": ({"suite": "'vibes'"}, "ck_eval_runs_suite"),
    "an unknown split": ({"split": "'train'"}, "ck_eval_runs_split"),
    "an unknown mode": ({"mode": "'guess'"}, "ck_eval_runs_mode"),
    "a headline run on the dev split": ({"headline": "true"}, "ck_eval_runs_headline"),
    "a headline run in replay": (
        {"headline": "true", "split": "'test'", "run_id": "'2026-12-20-rag-test-replay-0123abcd'"},
        "ck_eval_runs_headline",
    ),
    "a run that ends before it starts": (
        {"finished_at": "'2026-12-20 09:29+00'"},
        "ck_eval_runs_finished_at",
    ),
    "negative items": ({"items": "-1"}, "ck_eval_runs_items"),
    "no trials": ({"trials": "0"}, "ck_eval_runs_trials"),
    "six trials": ({"trials": "6"}, "ck_eval_runs_trials"),
    "a headline metric with spaces": (
        {"headline_metric": "'recall at 5'"},
        "ck_eval_runs_headline_metric",
    ),
    "metrics that are not a list": ({"metrics": "'{}'"}, "ck_eval_runs_metrics"),
    "categories that are not a list": ({"categories": "'{}'"}, "ck_eval_runs_categories"),
    "an extra block that is not an object": ({"extra": "'[]'"}, "ck_eval_runs_extra"),
    "a short code tree": ({"code_tree": "'abc123'"}, "ck_eval_runs_code_tree"),
    "a code commit in capitals": (
        {"code_commit": f"'{'A' * 40}'"},
        "ck_eval_runs_code_commit",
    ),
    "a split digest too short": ({"split_sha256": "'beef'"}, "ck_eval_runs_split_sha256"),
    "an unknown registry status": (
        {"registry_status": "'approved'"},
        "ck_eval_runs_registry_status",
    ),
    "models that are not a list": ({"models": "'{}'"}, "ck_eval_runs_models"),
    "a judge that is not an object": ({"judge": "'[]'"}, "ck_eval_runs_judge"),
    "an unknown source": ({"sources": "ARRAY['fake', 'oracle']"}, "ck_eval_runs_sources"),
    "a report digest too short": ({"report_sha256": "'beef'"}, "ck_eval_runs_report_sha256"),
    "a results digest too short": ({"results_sha256": "'beef'"}, "ck_eval_runs_results_sha256"),
}
RESULT_REFUSALS: Final = {
    "an item id in capitals": ({"item_id": "'RAG-DEV-001'"}, "ck_eval_results_item_id"),
    "a negative trial": ({"trial": "-1"}, "ck_eval_results_trial"),
    "a sixth trial": ({"trial": "5"}, "ck_eval_results_trial"),
    "an empty category": ({"category": "''"}, "ck_eval_results_category"),
    "a category too long": ({"category": f"'{'c' * 61}'"}, "ck_eval_results_category"),
    "an empty outcome": ({"outcome": "''"}, "ck_eval_results_outcome"),
    "an outcome too long": ({"outcome": f"'{'o' * 41}'"}, "ck_eval_results_outcome"),
    "metrics that are not an object": ({"metrics": "'[]'"}, "ck_eval_results_metrics"),
    "a failure in words": ({"failure": "'The answer was wrong'"}, "ck_eval_results_failure"),
    "a failure too long": (
        {"failure": f"'missing_fact:{'x' * 300}'"},
        "ck_eval_results_failure",
    ),
}


@dataclass(frozen=True, slots=True)
class Secured:
    """The module's copy of the seeded company, with one run and two of its results.

    Attributes:
        database: The copy.
        ids: The ids the statements name, by name.
    """

    database: Database
    ids: Mapping[str, Any]


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Secured]:
    """A copy of the seeded company with a loaded run and two of its results."""
    copy = copy_database(admin_url, roles, company_template.name)
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        conn.execute(insert_run("%(run)s"), {"run": RUN_ID})
        for item, passed in (("rag-dev-001", "true"), ("rag-dev-002", "false")):
            conn.execute(
                insert_result("%(run)s", item_id=f"'{item}'", passed=passed), {"run": RUN_ID}
            )
    yield Secured(copy, {"run": RUN_ID, "new_run": uuid.uuid4()})
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(secured: Secured) -> dict[str, RequestContext | None]:
    people = persona_principals(secured.database.owner_url)
    personas = {who: user_context(people[persona]) for who, persona in PERSONAS.items()}
    return {"nobody": None, "system": system_context("test")} | personas


@pytest.mark.parametrize(("table", "total"), [(RUNS, 1), (RESULTS, 2)])
async def test_hr_admins_and_the_system_read_every_row_and_nobody_else_any(
    secured: Secured, contexts: dict[str, RequestContext | None], table: str, total: int
) -> None:
    async with one_connection(secured.database.app_url) as sessions:
        seen = {who: await visible_rows(sessions, contexts[who], table) for who in WHO}

    assert seen == {
        "nobody": 0,
        "priya": 0,
        "arjun": 0,
        "meera": total,
        "kabir": total,
        "system": total,
    }


@pytest.mark.parametrize("change", list(WRITES))
async def test_only_the_system_adds_and_deletes_and_nobody_changes_a_row(
    secured: Secured, contexts: dict[str, RequestContext | None], change: str
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.database.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, secured.ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


async def test_deleting_a_run_deletes_its_results_with_it(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    count = text("SELECT count(*) FROM ai.eval_results WHERE run_id = :run")
    async with one_connection(secured.database.app_url) as sessions, sessions() as session:
        session.info[CONTEXT_KEY] = contexts["system"]
        try:
            before = (await session.execute(count, secured.ids)).scalar_one()
            await session.execute(text("DELETE FROM ai.eval_runs WHERE id = :run"), secured.ids)
            after = (await session.execute(count, secured.ids)).scalar_one()
        finally:
            await session.rollback()

    assert (before, after) == (2, 0)


@pytest.mark.parametrize("refusal", list(RUN_REFUSALS))
def test_a_run_that_breaks_a_rule_is_refused(secured: Secured, refusal: str) -> None:
    changes, constraint = RUN_REFUSALS[refusal]
    # A run id of its own, so the run id's uniqueness never answers first.
    statement = insert_run(
        "DEFAULT", **({"run_id": "'2026-12-22-rag-dev-replay-feedf00d'"} | changes)
    )
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.CheckViolation) as refused,
    ):
        conn.execute(statement)

    assert refused.value.diag.constraint_name == constraint


@pytest.mark.parametrize("refusal", list(RESULT_REFUSALS))
def test_a_result_that_breaks_a_rule_is_refused(secured: Secured, refusal: str) -> None:
    changes, constraint = RESULT_REFUSALS[refusal]
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.CheckViolation) as refused,
    ):
        conn.execute(insert_result("%(run)s", **changes), secured.ids)

    assert refused.value.diag.constraint_name == constraint


def test_the_good_rows_the_refusals_start_from_are_accepted(secured: Secured) -> None:
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        conn.execute(insert_run("DEFAULT", run_id="'2026-12-22-rag-dev-replay-feedf00d'"))
        conn.execute(insert_run("DEFAULT", **HEADLINE_RUN))
        conn.execute(insert_result("%(run)s", failure="'missing_fact:pf-3'"), secured.ids)
        conn.rollback()


def test_a_run_id_is_loaded_once_and_a_result_once_per_trial(secured: Secured) -> None:
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.UniqueViolation) as twice,
    ):
        conn.execute(insert_run("DEFAULT"))
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.UniqueViolation) as again,
    ):
        conn.execute(insert_result("%(run)s", item_id="'rag-dev-001'"), secured.ids)

    assert twice.value.diag.constraint_name == "uq_eval_runs_run_id"
    assert again.value.diag.constraint_name == "pk_eval_results"


def test_a_result_belongs_to_a_loaded_run(secured: Secured) -> None:
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.ForeignKeyViolation) as refused,
    ):
        conn.execute(insert_result("%(run)s"), {"run": uuid.uuid4()})

    assert refused.value.diag.constraint_name == "fk_eval_results_run_id_eval_runs"


@pytest.mark.parametrize("table", [RUNS, RESULTS])
def test_the_app_role_may_add_read_and_delete_but_never_update(
    secured: Secured, table: str
) -> None:
    (row,) = fetch_all(
        secured.database.admin_url,
        "SELECT has_table_privilege('verve_app', %s, 'INSERT'), "
        "has_table_privilege('verve_app', %s, 'SELECT'), "
        "has_table_privilege('verve_app', %s, 'DELETE'), "
        "has_table_privilege('verve_app', %s, 'UPDATE')",
        (table, table, table, table),
    )

    assert row == (True, True, True, False)


def test_every_policy_is_the_app_roles_and_none_rewrites(secured: Secured) -> None:
    policies = fetch_all(
        secured.database.admin_url,
        "SELECT tablename, cmd, roles::text[] FROM pg_policies "
        "WHERE schemaname = 'ai' AND tablename IN ('eval_runs', 'eval_results') ORDER BY 1, 2",
    )

    assert [(table, command) for table, command, _ in policies] == [
        ("eval_results", "DELETE"),
        ("eval_results", "INSERT"),
        ("eval_results", "SELECT"),
        ("eval_runs", "DELETE"),
        ("eval_runs", "INSERT"),
        ("eval_runs", "SELECT"),
    ]
    assert {tuple(roles) for _, _, roles in policies} == {("verve_app",)}
