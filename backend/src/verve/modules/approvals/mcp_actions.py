"""Changes proposed over MCP: their rows, and the inbox's side of deciding them.

An MCP client acting with a person's access token proposes a change by calling a write tool; the
change is stored here (`ai.mcp_actions`) and waits up to 15 minutes for that person's decision,
in the client's own confirmation form or, when the client cannot show one, in the person's
Approvals inbox (`ApprovalKind.AGENT_ACTION`, rule `requester`). `settle_mcp_action` records an
inbox decision on the change's row. Executing an approved change needs the MCP server, which this
module does not import: after the decision commits, the approvals router hands each approved
change to the `McpActionExecutor` on `app.state.mcp`.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Final, Protocol, runtime_checkable

from fastapi import Depends, Request
from sqlalchemy import ForeignKey, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.db import session_clock
from verve.core.errors import NotFound
from verve.core.models import Base, Entity, TextEnum
from verve.core.security import Principal
from verve.modules.approvals.errors import ApprovalDecided
from verve.modules.approvals.models import Approval
from verve.modules.audit import service as audit

NOT_YOURS: Final = "There is no such change."
DECIDED_ALREADY: Final = "This change was decided already."
# The payload key that tells the decision the change expired instead of being decided.
EXPIRED_KEY: Final = "expired"


class McpActionStatus(StrEnum):
    """Where a change proposed over MCP stands."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTED = "executed"
    FAILED = "failed"


class McpDecisionChannel(StrEnum):
    """Where a change's confirmation was asked for, or given: the client's form or the inbox."""

    ELICITATION = "elicitation"
    INBOX = "inbox"


# Statuses a change never leaves.
FINISHED: Final = frozenset(
    {
        McpActionStatus.EXECUTED,
        McpActionStatus.FAILED,
        McpActionStatus.REJECTED,
        McpActionStatus.EXPIRED,
    }
)


class McpActionRow(Entity, Base):
    """A change an MCP client proposed, its decision and its result (`ai.mcp_actions`).

    Attributes:
        token_id: The access token the client used.
        user_id: The token's person, the only one who decides it.
        employee_id: That person's employee record (its approval names it).
        call_id: The MCP call that proposed it (`ai.mcp_calls.id`).
        tool: The write tool.
        args: The arguments it was proposed with.
        args_sha256: Their digest, which a confirmation must match.
        preview: What it changes (`ActionPreview` as JSON), as last computed.
        preview_sha256: The preview's digest.
        risk: How much could go wrong: `low`, `medium` or `high`.
        summary: One line saying what it does.
        status: Where it stands.
        asked_via: Where its decision was asked for: the client's form, or the inbox.
        decided_via: Where its person decided it.
        decided_at: When.
        decision_note: Its person's note.
        approval_id: Its approval in the person's inbox, when asked there.
        expires_at: When it expires if nobody decides.
        action_ref: `<token_id>:<action_id>`, carried by the record it creates.
        result: How executing it ended (`ActionResult` as JSON).
        error_code: The problem's slug, when it failed.
        executed_at: When it was executed.
    """

    __tablename__ = "mcp_actions"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    token_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.personal_access_tokens.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    call_id: Mapped[uuid.UUID]
    tool: Mapped[str]
    args: Mapped[dict[str, Any]] = mapped_column(JSONB)
    args_sha256: Mapped[str]
    preview: Mapped[dict[str, Any]] = mapped_column(JSONB)
    preview_sha256: Mapped[str]
    risk: Mapped[str]
    summary: Mapped[str]
    status: Mapped[McpActionStatus] = mapped_column(TextEnum(McpActionStatus))
    asked_via: Mapped[McpDecisionChannel] = mapped_column(TextEnum(McpDecisionChannel))
    decided_via: Mapped[McpDecisionChannel | None] = mapped_column(TextEnum(McpDecisionChannel))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None]
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.approvals.id"))
    expires_at: Mapped[datetime]
    action_ref: Mapped[str]
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    error_code: Mapped[str | None]
    executed_at: Mapped[datetime | None]

    @property
    def current_args(self) -> dict[str, Any]:
        """The arguments it is executed with: those it was proposed with (MCP has no edits)."""
        return self.args


@runtime_checkable
class McpActionExecutor(Protocol):
    """What the MCP server checks before an inbox decision, and does once it has committed."""

    async def before_inbox_decision(
        self, principal: Principal, action_id: uuid.UUID, *, approved: bool
    ) -> None:
        """Check a change again before its person approves it in the inbox.

        It runs before the decision locks anything. A preview that changed since the change was
        asked for is stored, committed on its own, and the approval is refused.

        Raises:
            PreviewChanged: If the preview changed since it was shown.
        """

    async def after_inbox_decision(self, action_id: uuid.UUID, *, approved: bool) -> None:
        """Execute a change its person approved in the inbox; a rejection needs nothing more.

        It runs after the decision's transaction, in transactions of its own, and records a
        failure on the change rather than raising it.
        """


def get_mcp_executor(request: Request) -> McpActionExecutor | None:
    """FastAPI dependency returning the MCP executor, when the API has one."""
    executor = getattr(request.app.state, "mcp", None)
    return executor if isinstance(executor, McpActionExecutor) else None


McpActionExecutorDep = Annotated[McpActionExecutor | None, Depends(get_mcp_executor)]


async def lock_mcp_action(session: AsyncSession, action_id: uuid.UUID) -> McpActionRow | None:
    """Lock a change's row until the transaction ends, and return it as it is now.

    Every decision on a change locks its row before its approval: the inbox, the client's
    confirmation and the expiry job, so two of them racing on one change wait for each other.
    """
    found: McpActionRow | None = await session.scalar(
        select(McpActionRow)
        .where(McpActionRow.id == action_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return found


async def settle_mcp_action(
    session: AsyncSession,
    approval: Approval,
    *,
    approved: bool,
    note: str | None,
    principal: Principal,
) -> dict[str, Any]:
    """Record the person's inbox decision on a change proposed over MCP.

    The change's row is locked already (`lock_mcp_action`). A change past its deadline is expired
    on the spot, and the payload says so (`EXPIRED_KEY`): the approval then closes as expired
    instead of being decided. Otherwise the change becomes `approved` or `rejected`, decided in
    the inbox, and the decision is audited.

    Args:
        session: The person's session.
        approval: The change's approval, locked and pending.
        approved: Whether the person approved it.
        note: The person's note.
        principal: The person deciding.

    Returns:
        The decision's payload: the change, and whether it expired.

    Raises:
        NotFound: If the change is not the caller's.
        ApprovalDecided: If it is no longer waiting for a decision.
    """
    row = await lock_mcp_action(session, approval.subject_id)
    if row is None or row.user_id != principal.user_id:
        raise NotFound(NOT_YOURS)
    if row.status is not McpActionStatus.PROPOSED:
        raise ApprovalDecided(DECIDED_ALREADY)
    now = session_clock(session).now()
    if row.expires_at <= now:
        row.status = McpActionStatus.EXPIRED
        await session.flush()
        await audit.record(
            session,
            action="mcp_action.expired",
            entity_type="mcp_action",
            entity_id=row.id,
            before={"status": McpActionStatus.PROPOSED},
            after={"status": McpActionStatus.EXPIRED},
        )
        return {"action_id": row.id, EXPIRED_KEY: True}
    row.status = McpActionStatus.APPROVED if approved else McpActionStatus.REJECTED
    row.decided_via = McpDecisionChannel.INBOX
    row.decided_at = now
    row.decision_note = note
    await session.flush()
    # Each audit action is written as its own literal, so the audit vocabulary finds both.
    action = "mcp_action.rejected"
    if approved:
        action = "mcp_action.approved"
    await audit.record(
        session,
        action=action,
        entity_type="mcp_action",
        entity_id=row.id,
        before={"status": McpActionStatus.PROPOSED},
        after={"status": row.status, "decided_via": McpDecisionChannel.INBOX, "note": note},
    )
    return {"action_id": row.id, EXPIRED_KEY: False}
