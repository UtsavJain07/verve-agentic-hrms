"""Row-level security context: what each transaction tells Postgres about its user.

When a session's transaction begins, `apply_context` runs one statement that sets, for that
transaction only (`set_config(..., true)`; a savepoint inside it changes nothing):

- `app.user_id`, `app.employee_id` and `app.role` from the session's `RequestContext`,
- `app.break_glass`, which starts off,
- `statement_timeout`, so no query of a request runs away.

The policies (migration 0005) read these through small SQL helpers. A transaction without a
context sets empty strings, which the helpers read as NULL, so it sees no protected row and gets
no error. Settings are never made with a session-level `SET`: on a pooled connection that would
leak one user's identity into the next transaction.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Final

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

from verve.core.config import STATEMENT_TIMEOUT_MS
from verve.core.context import SYSTEM_ROLE, RequestContext

CONTEXT_KEY: Final = "context"
STATEMENT_TIMEOUT_KEY: Final = "statement_timeout_ms"
SYSTEM_DEPTH_KEY: Final = "system_role_depth"
BREAK_GLASS_ON: Final = "on"

_SET_CONTEXT: Final = text(
    "SELECT set_config('app.user_id', :user_id, true), "
    "set_config('app.employee_id', :employee_id, true), "
    "set_config('app.role', :role, true), "
    "set_config('app.break_glass', '', true), "
    "set_config('statement_timeout', :statement_timeout, true)"
)
_SET_ROLE: Final = text("SELECT set_config('app.role', :role, true)")
_SET_BREAK_GLASS: Final = text("SELECT set_config('app.break_glass', :value, true)")


def context_settings(context: RequestContext | None) -> dict[str, str]:
    """Return the `app.*` settings for `context`; empty strings, which deny, without one."""
    if context is None:
        return {"user_id": "", "employee_id": "", "role": ""}
    return {
        "user_id": "" if context.user_id is None else str(context.user_id),
        "employee_id": "" if context.employee_id is None else str(context.employee_id),
        "role": context.database_role,
    }


def apply_context(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    """`after_begin` listener: set the transaction's row-level security context.

    A savepoint (`begin_nested()`) fires the event too, but it is part of a transaction whose
    context is set already and may have moved on since (a `system_role` block, break-glass), so
    it is left alone; rolling a savepoint back restores the settings as they were.

    Args:
        session: The session whose transaction began. `session.info["context"]` holds the
            `RequestContext`, and `session.info["statement_timeout_ms"]` the timeout.
        transaction: The transaction that began; nothing is set for a savepoint.
        connection: The connection the transaction began on.
    """
    if transaction.nested:
        return
    context: RequestContext | None = session.info.get(CONTEXT_KEY)
    timeout_ms: int = session.info.get(STATEMENT_TIMEOUT_KEY, STATEMENT_TIMEOUT_MS)
    connection.execute(
        _SET_CONTEXT, {**context_settings(context), "statement_timeout": str(timeout_ms)}
    )


def session_context(session: AsyncSession) -> RequestContext | None:
    """Return the context the session's transactions act for."""
    context: RequestContext | None = session.info.get(CONTEXT_KEY)
    return context


async def enable_break_glass(session: AsyncSession) -> None:
    """Turn on `app.break_glass` until the transaction ends.

    Only an admin's audited break-glass read of compensation uses it; the compensation policy
    lets an admin see other people's pay only while it is on.
    """
    await session.execute(_SET_BREAK_GLASS, {"value": BREAK_GLASS_ON})


@asynccontextmanager
async def system_role(session: AsyncSession) -> AsyncIterator[None]:
    """Run a block of the current transaction with the database role `system`.

    A few steps of a user's request touch rows the user's own role may not, after the service
    has checked that the user may take that step: revoking another user's sessions when an
    admin deactivates them, or reading one's own audit timeline. The block keeps the user's id,
    so the audit log still names them. The previous role is restored when the block ends, also
    when it raises.

    Blocks nest: an inner block (a service that records an event, say, called from a job that
    already runs as the system) leaves the role alone, and only the outermost block restores it.

    Args:
        session: The session whose transaction runs the block.
    """
    depth: int = session.info.get(SYSTEM_DEPTH_KEY, 0)
    if depth:
        session.info[SYSTEM_DEPTH_KEY] = depth + 1
        try:
            yield
        finally:
            session.info[SYSTEM_DEPTH_KEY] = depth
        return
    # Changes made so far belong to the caller's role, so they are flushed before the switch.
    await session.flush()
    await session.execute(_SET_ROLE, {"role": SYSTEM_ROLE})
    session.info[SYSTEM_DEPTH_KEY] = 1
    try:
        yield
        await session.flush()
    except Exception:
        # A caller that handles the error and carries on in this transaction must not keep the
        # system role. A failed transaction cannot run the reset, but it rolls back anyway.
        session.info[SYSTEM_DEPTH_KEY] = 0
        with suppress(SQLAlchemyError):
            await _restore_role(session)
        raise
    session.info[SYSTEM_DEPTH_KEY] = 0
    await _restore_role(session)


async def _restore_role(session: AsyncSession) -> None:
    role = context_settings(session_context(session))["role"]
    await session.execute(_SET_ROLE, {"role": role})
