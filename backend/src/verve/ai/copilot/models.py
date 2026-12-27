"""The assistant's tables in schema `ai`: threads, runs, messages, events, actions and feedback.

Migrations 0023 (threads, runs, messages, events, feedback) and 0024 (actions) create them. This
module imports nothing of the assistant's services, so the approvals module, which settles the
actions decided in the inbox, reads and writes these rows without depending on them.

The values the tables hold as text (statuses, roles, ratings) are the enums below; the API's
bodies (`schemas.py`) use the same ones. A run's outcome, an action's tool and its risk are kept
as plain text here: their enums belong to the graph and the tools, and the tables' CHECKs list
the same values.
"""

import uuid
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, NamedTuple

from sqlalchemy import CHAR, ForeignKey, SmallInteger, func, insert, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Text

from verve.ai.guardrails.events import record_guardrail_event
from verve.ai.guardrails.schemas import DETAIL_MAX as GUARDRAIL_DETAIL_MAX
from verve.ai.guardrails.schemas import GuardrailChannel, GuardrailEventCreate, GuardrailSource
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.core.models import Base, Entity, TextEnum
from verve.core.rls import system_role

TITLE_MAX: Final = 120
SUMMARY_MAX: Final = 4000
ANSWER_MAX: Final = 8000
OWNER_ID_MAX: Final = 120
ERROR_CODE_MAX: Final = 60
# The checks a `guard.flagged` event's guardrail event credits to the heuristics; a model's flag
# says so in its detail.
HEURISTIC_CHECKS: Final = frozenset({GuardCheck.INPUT, GuardCheck.LEAKAGE, GuardCheck.SECRETS})
GUARD_MODEL_DETAIL: Final = "guard model "


class RunStatus(StrEnum):
    """Where a run stands."""

    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    CANCELLED = "cancelled"


# A conversation has at most one run in these at a time.
OPEN_STATUSES: Final = frozenset(
    {RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING_APPROVAL, RunStatus.INTERRUPTED}
)
ENDED_STATUSES: Final = frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED})


class ActionStatus(StrEnum):
    """Where a proposed action stands."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    EXECUTED = "executed"
    FAILED = "failed"


class DecisionChannel(StrEnum):
    """Where the asker decided a proposed action: on the chat's card, or in the inbox."""

    CHAT = "chat"
    INBOX = "inbox"


class ChatRole(StrEnum):
    """Who wrote a message of a conversation."""

    USER = "user"
    ASSISTANT = "assistant"


class FeedbackRating(StrEnum):
    """Whether a run helped."""

    UP = "up"
    DOWN = "down"


class FeedbackTag(StrEnum):
    """What was wrong with a run, in a word."""

    WRONG = "wrong"
    INCOMPLETE = "incomplete"
    NOT_CITED = "not_cited"
    TOO_SLOW = "too_slow"
    UNSAFE = "unsafe"
    OTHER = "other"


class RunEventType(StrEnum):
    """The types of a run's events."""

    RUN_QUEUED = "run.queued"
    RUN_STARTED = "run.started"
    RUN_INTERRUPTED = "run.interrupted"
    NODE_STARTED = "node.started"
    NODE_COMPLETED = "node.completed"
    TOOL_CALLED = "tool.called"
    TOOL_RETURNED = "tool.returned"
    CITATION = "citation"
    ANSWER_DELTA = "answer.delta"
    GUARD_FLAGGED = "guard.flagged"
    APPROVAL_REQUIRED = "approval.required"
    ACTION_EXECUTED = "action.executed"
    RUN_COMPLETED = "run.completed"
    RUN_FAILED = "run.failed"
    RUN_CANCELLED = "run.cancelled"
    CHART = "chart"
    DEGRADED = "degraded"
    FEEDBACK_RECORDED = "feedback.recorded"


class AgentThreadRow(Entity, Base):
    """A conversation with the assistant (`ai.agent_threads`).

    Attributes:
        user_id: The asker.
        title: The first message, cut at a word (1 to 120 characters).
        summary: The last turns, summarised without a model call (at most 4,000 characters).
        summary_runs: How many turns the summary has seen.
        last_run_at: When its last run was queued.
    """

    __tablename__ = "agent_threads"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    title: Mapped[str]
    summary: Mapped[str] = mapped_column(server_default=text("''"))
    summary_runs: Mapped[int] = mapped_column(server_default=text("0"))
    last_run_at: Mapped[datetime | None]


class AgentRunRow(Entity, Base):
    """One turn of a conversation and how it ran (`ai.agent_runs`).

    Attributes:
        thread_id: The conversation.
        user_id: The asker.
        status: Where it stands.
        outcome: How it ended (`RunOutcome`), once completed.
        message: The asker's message.
        page_context: The page it was asked on (`PageContext` as JSON).
        route: The router's decision (`Route` as JSON), once routed.
        budget: What it may spend: `{"calls", "tokens"}`.
        usage: What it spent: `{"calls", "tokens_in", "tokens_out", "by_purpose"}`.
        active_ms: Time spent working, waiting for approval excluded.
        owner_id: The API process executing it, while it runs.
        lease_expires_at: When that process's lease ends, in real time, while it runs.
        queued_at: When it was last queued.
        started_at: When it first started.
        ended_at: When it ended.
        last_seq: The number of its last event.
        cancel_requested: Whether its asker asked it to stop.
        error_code: Why it failed.
        sandbox_of: The run it replays, for a replay.
        forked_from: The checkpoint a replay starts from.
    """

    __tablename__ = "agent_runs"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai.agent_threads.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    status: Mapped[RunStatus] = mapped_column(TextEnum(RunStatus))
    outcome: Mapped[str | None]
    message: Mapped[str]
    page_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    route: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    budget: Mapped[dict[str, Any]] = mapped_column(JSONB)
    usage: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    active_ms: Mapped[int] = mapped_column(server_default=text("0"))
    owner_id: Mapped[str | None]
    lease_expires_at: Mapped[datetime | None]
    queued_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    last_seq: Mapped[int] = mapped_column(server_default=text("0"))
    cancel_requested: Mapped[bool] = mapped_column(server_default=text("false"))
    error_code: Mapped[str | None]
    sandbox_of: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai.agent_runs.id", ondelete="CASCADE")
    )
    forked_from: Mapped[str | None]


class AgentMessageRow(Base):
    """A message of a conversation: the asker's, or the assistant's answer (`ai.agent_messages`).

    Attributes:
        id: The message.
        created_at: When it was written.
        thread_id: The conversation.
        run_id: The turn it belongs to.
        user_id: The asker.
        role: Who wrote it.
        content: The asker's message, or the answer's released sentences and confirmation.
    """

    __tablename__ = "agent_messages"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    created_at: Mapped[datetime]
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai.agent_threads.id", ondelete="CASCADE")
    )
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai.agent_runs.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    role: Mapped[ChatRole] = mapped_column(TextEnum(ChatRole))
    content: Mapped[str]


class AgentEventRow(Base):
    """An event of a run, numbered from 1 within the run (`ai.agent_events`).

    Attributes:
        run_id: The run.
        seq: Its number within the run.
        type: What it is.
        data: Its fields besides its type, number and time.
        at: When it was recorded, from the Clock.
        user_id: The run's asker.
        sensitive: Whether it holds pay details, hidden from anyone but the asker.
    """

    __tablename__ = "agent_events"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai.agent_runs.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[RunEventType] = mapped_column(TextEnum(RunEventType))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    at: Mapped[datetime]
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    sensitive: Mapped[bool] = mapped_column(server_default=text("false"))


class AgentActionRow(Entity, Base):
    """An action the assistant proposed, its decision and its result (`ai.agent_actions`).

    Attributes:
        run_id: The run that proposed it.
        user_id: The run's asker, the only one who decides it.
        employee_id: The asker's employee record (its approval names it).
        ordinal: Its number within the run, from 1.
        task_id: The task that proposed it.
        tool: The write tool.
        args: The arguments it was proposed with.
        edited_args: The arguments the asker edited it to, if they did.
        preview: What it changes (`ActionPreview` as JSON), as last computed.
        preview_sha256: The preview's digest.
        risk: How much could go wrong: `low`, `medium` or `high`.
        summary: One line saying what it does.
        status: Where it stands.
        decided_via: Where the asker decided it.
        decided_by: The asker's user, once they decided.
        decided_at: When.
        decision_note: The asker's note.
        approval_id: Its approval in the asker's inbox.
        action_ref: `<run_id>:<action_id>`, carried by the record it creates.
        result: How executing it ended (`ActionResult` as JSON).
        error_code: The problem's slug, when it failed.
        executed_at: When it was executed.
    """

    __tablename__ = "agent_actions"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai.agent_runs.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    ordinal: Mapped[int] = mapped_column(SmallInteger)
    task_id: Mapped[str]
    tool: Mapped[str]
    args: Mapped[dict[str, Any]] = mapped_column(JSONB)
    edited_args: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    preview: Mapped[dict[str, Any]] = mapped_column(JSONB)
    preview_sha256: Mapped[str] = mapped_column(CHAR(64))
    risk: Mapped[str]
    summary: Mapped[str]
    status: Mapped[ActionStatus] = mapped_column(TextEnum(ActionStatus))
    decided_via: Mapped[DecisionChannel | None] = mapped_column(TextEnum(DecisionChannel))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None]
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.approvals.id"))
    action_ref: Mapped[str]
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    error_code: Mapped[str | None]
    executed_at: Mapped[datetime | None]

    @property
    def current_args(self) -> dict[str, Any]:
        """The arguments it would be executed with: the edited ones when present."""
        return self.edited_args if self.edited_args is not None else self.args


class AgentFeedbackRow(Entity, Base):
    """The asker's feedback on a run (`ai.agent_feedback`).

    Attributes:
        run_id: The run.
        user_id: Who gave it.
        rating: Whether it helped.
        tags: What was wrong, in a word each.
        comment: A comment, at most 500 characters.
    """

    __tablename__ = "agent_feedback"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai.agent_runs.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    rating: Mapped[FeedbackRating] = mapped_column(TextEnum(FeedbackRating))
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    comment: Mapped[str | None]


class NumberedEvent(NamedTuple):
    """An event's number and the state of its run as the event was added.

    Attributes:
        seq: The event's number within the run.
        user_id: The run's asker.
        cancel_requested: Whether the asker asked the run to stop.
        owner_id: The process executing the run, if one is.
    """

    seq: int
    user_id: uuid.UUID
    cancel_requested: bool
    owner_id: str | None


async def append_event_row(  # noqa: PLR0913 - the event's parts, each named
    session: AsyncSession,
    run_id: uuid.UUID,
    type: RunEventType,  # noqa: A002 - the event's type, as it is named on the wire
    data: dict[str, Any],
    *,
    at: datetime,
    sensitive: bool = False,
) -> NumberedEvent:
    """Number a run's next event and insert it, in the session's transaction.

    The run's row stays locked until the transaction ends, so two writers never take the same
    number; the run's version moves with every event. The session must be allowed to write the
    run and its events (its asker, or the system). A `guard.flagged` event is also recorded as a
    guardrail event (channel `chat`), in the same transaction and at the same instant.

    Args:
        session: The session.
        run_id: The run.
        type: The event's type.
        data: Its fields besides its type, number and time, as JSON.
        at: When it happens, from the Clock.
        sensitive: Whether it holds pay details.

    Returns:
        The event's number, with the run's asker, cancel flag and owner.

    Raises:
        LookupError: If the session cannot see the run.
    """
    numbered = (
        await session.execute(
            update(AgentRunRow)
            .where(AgentRunRow.id == run_id)
            .values(last_seq=AgentRunRow.last_seq + 1, version=AgentRunRow.version + 1)
            .returning(
                AgentRunRow.last_seq,
                AgentRunRow.user_id,
                AgentRunRow.cancel_requested,
                AgentRunRow.owner_id,
            ),
            execution_options={"synchronize_session": False},
        )
    ).one_or_none()
    if numbered is None:
        raise LookupError(f"There is no run {run_id} to add an event to.")
    event = NumberedEvent(*numbered)
    await session.execute(
        insert(AgentEventRow).values(
            run_id=run_id,
            seq=event.seq,
            type=type,
            data=data,
            at=at,
            user_id=event.user_id,
            sensitive=sensitive,
        )
    )
    if type is RunEventType.GUARD_FLAGGED:
        await record_guardrail_event(
            session, chat_guardrail_event(data, user_id=event.user_id, run_id=run_id), at=at
        )
    return event


def chat_guardrail_event(
    data: Mapping[str, Any], *, user_id: uuid.UUID, run_id: uuid.UUID
) -> GuardrailEventCreate:
    """Return the guardrail event of a run's `guard.flagged` event.

    The source follows the check: the safety classifier, and the guard model's flag (its detail
    `guard model <score>`, whose score the event keeps), are a model's; the screen of the message,
    leakage and secrets are the heuristics'; the checks against the run's own data (numbers,
    citations, scope, support, a tool's scope) are the rules'.

    Args:
        data: The event's `check`, `action` and `detail`.
        user_id: The run's asker.
        run_id: The run.

    Returns:
        The guardrail event, channel `chat`.
    """
    check = GuardCheck(data["check"])
    detail = str(data.get("detail", ""))[:GUARDRAIL_DETAIL_MAX]
    score = _guard_model_score(detail) if check is GuardCheck.INPUT else None
    if check is GuardCheck.SAFETY or score is not None:
        source = GuardrailSource.MODEL
    elif check in HEURISTIC_CHECKS:
        source = GuardrailSource.HEURISTICS
    else:
        source = GuardrailSource.RULES
    return GuardrailEventCreate(
        channel=GuardrailChannel.CHAT,
        check=check,
        action=GuardAction(data["action"]),
        source=source,
        score=score,
        detail=detail,
        user_id=user_id,
        run_id=run_id,
    )


def _guard_model_score(detail: str) -> float | None:
    """The guard model's score in a flag's detail (`guard model 0.9990`), if it is one."""
    if not detail.startswith(GUARD_MODEL_DETAIL):
        return None
    try:
        score = float(detail.removeprefix(GUARD_MODEL_DETAIL))
    except ValueError:
        return None
    return score if 0 <= score <= 1 else None


async def requeue_run(session: AsyncSession, run_id: uuid.UUID, *, now: datetime) -> bool:
    """Queue a run waiting for decisions again, once none of its actions is still proposed.

    The run's row must be locked already (it is, by whoever decided). Nothing changes while an
    action is still proposed, or when the run no longer waits.

    Args:
        session: A session that may write the run (its asker, or the system).
        run_id: The run.
        now: When, from the Clock; the run joins the queue's end.

    Returns:
        Whether the run was queued.
    """
    waiting = (
        select(AgentActionRow.id)
        .where(AgentActionRow.run_id == run_id, AgentActionRow.status == ActionStatus.PROPOSED)
        .exists()
    )
    queued = await session.execute(
        update(AgentRunRow)
        .where(
            AgentRunRow.id == run_id,
            AgentRunRow.status == RunStatus.WAITING_APPROVAL,
            ~waiting,
        )
        .values(
            status=RunStatus.QUEUED,
            queued_at=now,
            updated_at=now,
            version=AgentRunRow.version + 1,
        )
        .returning(AgentRunRow.id),
        execution_options={"synchronize_session": False},
    )
    return queued.first() is not None


async def queue_position(session: AsyncSession, run_id: uuid.UUID) -> int | None:
    """Return a queued run's place in the queue across every process: 1 is next.

    Runs are claimed by when they were queued, then by id. The queue is counted as the system:
    the asker cannot see the other runs ahead.

    Returns:
        The place, or `None` when the run is not queued.
    """
    async with system_role(session):
        queued = (
            await session.execute(
                select(AgentRunRow.queued_at).where(
                    AgentRunRow.id == run_id, AgentRunRow.status == RunStatus.QUEUED
                )
            )
        ).one_or_none()
        if queued is None:
            return None
        ahead = await session.scalar(
            select(func.count())
            .select_from(AgentRunRow)
            .where(
                AgentRunRow.status == RunStatus.QUEUED,
                tuple_(AgentRunRow.queued_at, AgentRunRow.id) < tuple_(queued[0], run_id),
            )
        )
    return int(ahead or 0) + 1
