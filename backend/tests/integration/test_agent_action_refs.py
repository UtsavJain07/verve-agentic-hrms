"""The assistant's reference on the records it creates: exactly once, whatever runs twice.

A leave request or an attendance correction made by an approved action carries the action's
reference (`<run id>:<action id>`), unique across everyone's records. A second execution of the
same action, even after its own mark was lost, finds the record and rebuilds the result from it,
inserting nothing; the unique index refuses a second record with the same reference outright.
Row-level security on both tables is as before: whoever reads a row reads its reference, and
nobody else does.
"""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final, LiteralString

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.payroll import one_connection
from testkit.rls import persona_principals, user_context
from testkit.tools import pune_employee, rows, stage_action, tool_context, tool_sessions
from verve.ai.tools import ActionResult, ToolContext, call_tool
from verve.ai.tools.execute import execute_action
from verve.core.context import RequestContext, agent_context, system_context
from verve.core.db import libpq_url, transaction, violated_constraint
from verve.modules.identity.schemas import Persona
from verve.modules.leave import requests as leave_requests
from verve.modules.leave.schemas import LeaveApplication


@dataclass(frozen=True, slots=True)
class Creates:
    """What one creating tool writes to: its table's counts, and the arguments to propose."""

    everything: LiteralString
    by_ref: LiteralString
    args: dict[str, str]


CREATES: Final = {
    "request_leave": Creates(
        "SELECT count(*) FROM app.leave_requests",
        "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref = %s",
        {
            "leave_type": "CL",
            "start_date": "2026-10-29",
            "end_date": "2026-10-30",
            "reason": "Family function",
        },
    ),
    # Priya's 19 October has a clock-in and no clock-out.
    "request_regularisation": Creates(
        "SELECT count(*) FROM app.regularisations",
        "SELECT count(*) FROM app.regularisations WHERE agent_action_ref = %s",
        {"work_date": "2026-10-19", "check_in": "09:31", "check_out": "18:30"},
    ),
}
# The action's mark lost, as if the executor stopped between the record and the mark.
FORGET_MARK: Final = (
    "UPDATE ai.agent_actions SET status = 'approved', result = NULL, executed_at = NULL, "
    "error_code = NULL WHERE id = %(id)s"
)
CANCEL: Final = "UPDATE app.leave_requests SET status = 'cancelled' WHERE code = %(code)s"
BAD_REF: Final[dict[str, LiteralString]] = {
    "app.leave_requests": "UPDATE app.leave_requests SET agent_action_ref = 'not-a-reference' "
    "WHERE id = (SELECT id FROM app.leave_requests LIMIT 1)",
    "app.regularisations": "UPDATE app.regularisations SET agent_action_ref = 'not-a-reference' "
    "WHERE id = (SELECT id FROM app.regularisations LIMIT 1)",
}
MARK_REQUEST: Final = (
    "UPDATE app.leave_requests SET agent_action_ref = %(ref)s WHERE code = 'LV-0154'"
)
# The seed has no correction: add Priya's own, pending, for the day with no clock-out.
ADD_CORRECTION: Final = (
    "INSERT INTO app.regularisations (employee_id, work_date, requested, reason, status, "
    "agent_action_ref, created_at, updated_at, version) VALUES (%(employee)s, '2026-10-19', "
    """'{"check_in": "09:31", "check_out": "18:30"}', 'No clock-out', 'pending', %(ref)s, """
    "now(), now(), 1)"
)
# The copy has exactly one row with a reference in each table: Priya's.
READ_REFS: Final = {
    "app.leave_requests": "SELECT count(agent_action_ref) FROM app.leave_requests",
    "app.regularisations": "SELECT count(agent_action_ref) FROM app.regularisations",
}
# Who may read Priya's requests and corrections: Priya, their manager, HR, admins and the
# system. A colleague in another office, and a context with nobody, read neither.
READERS: Final = frozenset({"priya", "arjun", "meera", "kabir", "system"})


def new_ref() -> str:
    return f"{uuid.uuid4()}:{uuid.uuid4()}"


def total(company: Database, query: LiteralString, *params: Any) -> int:
    ((found,),) = fetch_all(company.owner_url, query, params)
    return int(found)


async def executed(company: Database, tool: str) -> tuple[ToolContext, uuid.UUID, ActionResult]:
    """Propose, approve and execute one action of Priya's; return its context, id and result."""
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        proposed = await call_tool(ctx, tool, CREATES[tool].args)
        assert proposed.proposal is not None, proposed.text
        action_id = stage_action(company.owner_url, ctx, proposed.proposal)
        result = await execute_action(ctx, action_id)
    return ctx, action_id, result


async def again(company: Database, ctx: ToolContext, action_id: uuid.UUID) -> ActionResult:
    """Execute the action a second time, in a fresh context of the same run."""
    async with tool_sessions(company.app_url) as sessions:
        rerun = tool_context(sessions, ctx.principal, run_id=ctx.run_id)
        return await execute_action(rerun, action_id)


@pytest.mark.parametrize("tool", sorted(CREATES))
async def test_a_second_execution_inserts_nothing_and_rebuilds_the_result(
    company: Database, tool: str
) -> None:
    creates = CREATES[tool]
    ctx, action_id, first = await executed(company, tool)
    before = total(company, creates.everything)
    rows(company.owner_url, FORGET_MARK, {"id": action_id})

    second = await again(company, ctx, action_id)

    assert first.ok
    assert second == first
    assert total(company, creates.by_ref, f"{ctx.run_id}:{action_id}") == 1
    assert total(company, creates.everything) == before


async def test_an_executed_action_answers_from_its_stored_result(company: Database) -> None:
    ctx, action_id, first = await executed(company, "request_leave")
    # The request changes meanwhile; the action already answered and answers the same.
    rows(company.owner_url, CANCEL, {"code": first.code})

    assert await again(company, ctx, action_id) == first


async def test_the_unique_index_refuses_a_second_record_with_the_same_reference(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    ((casual,),) = fetch_all(company.owner_url, "SELECT id FROM app.leave_types WHERE code = 'CL'")
    run_id = uuid.uuid4()
    ref = f"{run_id}:{uuid.uuid4()}"
    refused: list[str | None] = []
    async with tool_sessions(company.app_url) as sessions:
        for day in ("2026-10-29", "2026-11-02"):
            body = LeaveApplication.model_validate(
                {"leave_type_id": casual, "start_date": day, "end_date": day, "reason": "Trip"}
            )
            try:
                async with transaction(sessions, agent_context(priya, run_id)) as session:
                    await leave_requests.request_leave(session, priya, body, agent_action_ref=ref)
            except IntegrityError as error:
                refused.append(violated_constraint(error))

    assert refused == [leave_requests.AGENT_REF_INDEX]
    assert total(company, CREATES["request_leave"].by_ref, ref) == 1


@pytest.fixture(scope="module")
def referenced(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the company where one request and one correction of Priya's carry a reference."""
    copy = copy_database(admin_url, roles, company_template.name)
    priya = persona_principals(copy.owner_url)[Persona.PRIYA]
    rows(copy.owner_url, MARK_REQUEST, {"ref": new_ref()})
    rows(copy.owner_url, ADD_CORRECTION, {"employee": priya.employee_id, "ref": new_ref()})
    yield copy
    drop_database(admin_url, copy.name)


@pytest.mark.parametrize("table", sorted(BAD_REF))
def test_a_reference_names_a_run_and_an_action(referenced: Database, table: str) -> None:
    with (
        psycopg.connect(libpq_url(referenced.owner_url)) as conn,
        pytest.raises(psycopg.errors.CheckViolation),
    ):
        conn.execute(BAD_REF[table])


def contexts(database: Database) -> dict[str, RequestContext | None]:
    """The matrix's contexts: five people, the system, and nobody signed in."""
    people = persona_principals(database.owner_url)
    principals = {
        "priya": people[Persona.PRIYA],
        "pune": pune_employee(database.owner_url),
        "arjun": people[Persona.ARJUN],
        "meera": people[Persona.MEERA],
        "kabir": people[Persona.KABIR],
    }
    signed_in = {who: user_context(principal) for who, principal in principals.items()}
    return signed_in | {"system": system_context("test"), "nobody": None}


@pytest.mark.parametrize("table", sorted(READ_REFS))
async def test_the_reference_is_read_with_its_row_and_only_with_it(
    referenced: Database, table: str
) -> None:
    statement = text(READ_REFS[table])
    seen: dict[str, int] = {}
    async with one_connection(referenced.app_url) as sessions:
        for who, context in contexts(referenced).items():
            async with transaction(sessions, context) as session:
                seen[who] = int((await session.execute(statement)).scalar_one())

    assert len(seen) == 7
    assert seen == {who: int(who in READERS) for who in seen}
