"""`execute_action` refuses what nobody approved, and answers a finished action from its row.

The executor re-reads the action's row, locked, in its own transaction: an action still
proposed, rejected, expired or cancelled, one decided by someone other than the run's user, or
one run in another person's context, is refused before anything is written. The session here
answers only reads; any write would fail the test.
"""

import uuid
from contextlib import nullcontext
from typing import Any, Final, cast

import pytest
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql

from testkit.tools import tool_context
from verve.ai.copilot.models import ActionStatus, AgentActionRow
from verve.ai.tools import ActionResult, ToolContext
from verve.ai.tools.execute import ActionRefused, execute_action, stored_result
from verve.core.security import Principal, Role

ASKER: Final = Principal(uuid.uuid4(), uuid.uuid4(), Role.EMPLOYEE)
SOMEONE_ELSE: Final = Principal(uuid.uuid4(), uuid.uuid4(), Role.MANAGER)


class ReadOnlySession:
    """A session that answers the executor's reads in order, and has nothing to write with."""

    def __init__(self, *answers: Any) -> None:
        self.info: dict[str, Any] = {}
        self.statements: list[Any] = []
        self._answers = iter(answers)

    async def __aenter__(self) -> "ReadOnlySession":
        return self

    async def __aexit__(self, *problem: object) -> None:
        return None

    def begin(self) -> nullcontext[None]:
        return nullcontext()

    async def scalar(self, statement: Any) -> Any:
        self.statements.append(statement)
        return next(self._answers)


def context_on(session: ReadOnlySession, principal: Principal, run_id: uuid.UUID) -> ToolContext:
    return tool_context(cast(Any, lambda: session), principal, run_id=run_id)


def action(
    run_id: uuid.UUID,
    status: ActionStatus,
    *,
    decided_by: uuid.UUID | None = ASKER.user_id,
    error_code: str | None = None,
) -> AgentActionRow:
    """An action of the asker's in `run_id`, as its row reads."""
    action_id = uuid.uuid4()
    return AgentActionRow(
        id=action_id,
        run_id=run_id,
        user_id=ASKER.user_id,
        employee_id=ASKER.employee_id,
        tool="request_leave",
        status=status,
        action_ref=f"{run_id}:{action_id}",
        result=None,
        error_code=error_code,
        decided_by=decided_by,
    )


@pytest.fixture
def run_id() -> uuid.UUID:
    return uuid.uuid4()


def locked(statement: Select[Any]) -> bool:
    return "FOR UPDATE" in str(statement.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]


@pytest.mark.parametrize(
    "status",
    [ActionStatus.PROPOSED, ActionStatus.REJECTED, ActionStatus.EXPIRED, ActionStatus.CANCELLED],
)
async def test_an_action_that_is_not_approved_is_refused(
    run_id: uuid.UUID, status: ActionStatus
) -> None:
    row = action(run_id, status)
    session = ReadOnlySession(row)

    with pytest.raises(ActionRefused, match=f"is {status.value}, not approved"):
        await execute_action(context_on(session, ASKER, run_id), row.id)

    (statement,) = session.statements
    assert locked(statement)


async def test_an_action_decided_by_someone_else_is_refused(run_id: uuid.UUID) -> None:
    row = action(run_id, ActionStatus.APPROVED, decided_by=SOMEONE_ELSE.user_id)
    session = ReadOnlySession(row, ASKER.user_id)

    with pytest.raises(ActionRefused, match="run's own asker approves"):
        await execute_action(context_on(session, ASKER, run_id), row.id)


async def test_an_action_with_no_decider_is_refused(run_id: uuid.UUID) -> None:
    row = action(run_id, ActionStatus.APPROVED, decided_by=None)
    session = ReadOnlySession(row, ASKER.user_id)

    with pytest.raises(ActionRefused):
        await execute_action(context_on(session, ASKER, run_id), row.id)


async def test_an_action_runs_only_as_the_runs_asker(run_id: uuid.UUID) -> None:
    row = action(run_id, ActionStatus.APPROVED)
    session = ReadOnlySession(row, ASKER.user_id)

    with pytest.raises(ActionRefused, match="only in its own run"):
        await execute_action(context_on(session, SOMEONE_ELSE, run_id), row.id)


async def test_an_action_runs_only_in_its_own_run(run_id: uuid.UUID) -> None:
    row = action(run_id, ActionStatus.APPROVED)
    session = ReadOnlySession(row, ASKER.user_id)

    with pytest.raises(ActionRefused, match="only in its own run"):
        await execute_action(context_on(session, ASKER, uuid.uuid4()), row.id)


async def test_an_action_the_asker_cannot_see_is_refused(run_id: uuid.UUID) -> None:
    session = ReadOnlySession(None)

    with pytest.raises(ActionRefused, match="no such action"):
        await execute_action(context_on(session, ASKER, run_id), uuid.uuid4())


async def test_a_finished_action_answers_from_its_row_without_checking_again(
    run_id: uuid.UUID,
) -> None:
    row = action(run_id, ActionStatus.EXECUTED)
    stored = ActionResult(
        action_id=row.id, tool=row.tool, ok=True, code="LV-0155", status="pending"
    )
    row.result = stored.model_dump(mode="json")
    session = ReadOnlySession(row)

    assert await execute_action(context_on(session, ASKER, run_id), row.id) == stored
    assert len(session.statements) == 1


def test_a_failure_without_a_stored_result_is_rebuilt_from_its_code(run_id: uuid.UUID) -> None:
    row = action(run_id, ActionStatus.FAILED, error_code="leave-overlap")

    assert stored_result(row) == ActionResult(
        action_id=row.id, tool="request_leave", ok=False, error="leave-overlap"
    )
