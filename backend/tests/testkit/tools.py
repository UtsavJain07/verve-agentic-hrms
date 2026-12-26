"""Helpers for tests of the assistant's tools: a tool context per persona, and a staged action.

`tool_sessions` opens the application's sessions on a company copy as `verve_app`, with the
frozen clock of the seeded company; `tool_context` is a run's tool context for one person;
`stage_action` writes a run and one of its proposals as the schema owner, decided as a test
needs, the way the approval step leaves them for `execute_action`.
"""

import random
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Final, LiteralString

import psycopg
from psycopg.types.json import Jsonb
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.ai import fake_gateway
from testkit.databases import fetch_all
from verve.ai.copilot.models import ActionStatus
from verve.ai.llm import Gateway
from verve.ai.tools.base import ProposedAction, ToolContext
from verve.core.agent_faults import NO_AGENT_FAULTS, AgentFaults
from verve.core.clock import FrozenClock
from verve.core.context import agent_context
from verve.core.db import libpq_url, make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.core.payroll_rules import load_payroll_rules
from verve.core.security import Principal, Role

# The frozen clock's day in every test of the seeded company: Monday 26 October 2026.
TODAY: Final = date(2026, 10, 26)
# A seeded employee of the Pune office, outside Engineering, who is no persona.
PUNE_EMPLOYEE: Final = (
    "SELECT u.id, u.employee_id FROM app.users u JOIN app.employees e ON e.id = u.employee_id "
    "JOIN app.locations l ON l.id = e.location_id JOIN app.departments d "
    "ON d.id = e.department_id WHERE u.role = 'employee' AND u.is_active AND l.city = 'Pune' "
    "AND d.code <> 'ENG' ORDER BY e.code LIMIT 1"
)
# The statuses a person decided, which carry who decided, where and when.
DECIDED: Final = frozenset(
    {ActionStatus.APPROVED, ActionStatus.REJECTED, ActionStatus.EXECUTED, ActionStatus.FAILED}
)
ADD_RUN: Final = (
    "WITH thread AS (INSERT INTO ai.agent_threads (id, user_id, title, created_at, updated_at, "
    "version) SELECT gen_random_uuid(), %(user_id)s, 'Tool tests', now(), now(), 1 "
    "WHERE NOT EXISTS (SELECT 1 FROM ai.agent_runs WHERE id = %(run_id)s) RETURNING id) "
    "INSERT INTO ai.agent_runs (id, thread_id, user_id, status, message, budget, queued_at, "
    "created_at, updated_at, version) SELECT %(run_id)s, thread.id, %(user_id)s, 'queued', "
    "'A test run', '{}'::jsonb, now(), now(), now(), 1 FROM thread"
)
ADD_ACTION: Final = (
    "INSERT INTO ai.agent_actions (id, run_id, user_id, employee_id, ordinal, task_id, tool, "
    "args, preview, preview_sha256, risk, summary, status, decided_via, decided_by, decided_at, "
    "action_ref, created_at, updated_at, version) VALUES (%(id)s, %(run_id)s, %(user_id)s, "
    "%(employee_id)s, %(ordinal)s, %(task_id)s, %(tool)s, %(args)s, %(preview)s, %(digest)s, "
    "%(risk)s, %(summary)s, %(status)s, %(via)s, %(decided_by)s, %(decided_at)s, %(ref)s, now(), "
    "now(), 1) RETURNING id"
)


def rows(url: str, query: LiteralString, params: Mapping[str, Any]) -> list[tuple[Any, ...]]:
    """Run one statement with named parameters on `url`, commit it, and return its rows."""
    with psycopg.connect(libpq_url(url)) as conn:
        cursor = conn.execute(query, params)
        return cursor.fetchall() if cursor.description else []


def pune_employee(owner_url: str) -> Principal:
    """Return the seeded Pune employee as a principal, read as the schema owner."""
    ((user_id, employee_id),) = fetch_all(owner_url, PUNE_EMPLOYEE)
    return Principal(user_id, employee_id, Role.EMPLOYEE)


@asynccontextmanager
async def tool_sessions(app_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Yield the application's sessions on `app_url`, on the seeded company's frozen clock."""
    clock = FrozenClock(TODAY)
    engine = make_engine(app_url)
    try:
        yield make_session_factory(engine, clock=clock, ids=IdFactory(clock, random.Random(5), "t"))
    finally:
        await engine.dispose()


def tool_context(
    sessions: async_sessionmaker[AsyncSession],
    principal: Principal,
    *,
    run_id: uuid.UUID | None = None,
    task_id: str = "t1",
    faults: AgentFaults = NO_AGENT_FAULTS,
    gateway: Gateway | None = None,
    today: date = TODAY,
) -> ToolContext:
    """Return a run's tool context for `principal`, on the agent channel, on `today`."""
    run = run_id or uuid.uuid4()
    clock = FrozenClock(today)
    return ToolContext(
        sessions=sessions,
        context=agent_context(principal, run),
        clock=clock,
        ids=IdFactory(clock, random.Random(9), "tools"),
        gateway=gateway or fake_gateway(),
        rules=load_payroll_rules(None),
        today=today,
        run_id=run,
        task_id=task_id,
        faults=faults,
    )


def stage_action(
    owner_url: str,
    ctx: ToolContext,
    proposal: ProposedAction,
    *,
    status: ActionStatus = ActionStatus.APPROVED,
    decider: Principal | None = None,
    ordinal: int | None = None,
) -> uuid.UUID:
    """Write the context's run (once) and a proposal of it, as the approval step leaves it.

    Args:
        owner_url: The company copy's owner URL; the rows are written past row-level security.
        ctx: The run's tool context: its run, and its asker as the run's user.
        proposal: The proposal, as the write tool returned it.
        status: Where the action stands; a decided one was decided in the chat.
        decider: Whose action it is and who decided it, when not the run's asker (a test of a
            proposal decided by someone other than the run's user).
        ordinal: Its number in the run, when a run holds several; the proposal's otherwise.

    Returns:
        The action's id.
    """
    asker = ctx.principal
    rows(owner_url, ADD_RUN, {"run_id": ctx.run_id, "user_id": asker.user_id})
    owner = decider or asker
    decided = status in DECIDED
    ((action_id,),) = rows(
        owner_url,
        ADD_ACTION,
        {
            "id": proposal.id,
            "run_id": ctx.run_id,
            "user_id": owner.user_id,
            "employee_id": owner.employee_id,
            "ordinal": ordinal or proposal.ordinal,
            "task_id": proposal.task_id,
            "tool": proposal.tool,
            "args": Jsonb(proposal.args),
            "preview": Jsonb(proposal.preview.model_dump(mode="json")),
            "digest": proposal.preview_sha256,
            "risk": proposal.risk.value,
            "summary": proposal.summary,
            "status": status.value,
            "via": "chat" if decided else None,
            "decided_by": owner.user_id if decided else None,
            "decided_at": ctx.clock.now() if decided else None,
            "ref": f"{ctx.run_id}:{proposal.id}",
        },
    )
    return uuid.UUID(str(action_id))
