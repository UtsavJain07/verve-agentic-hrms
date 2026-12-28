"""The Inspector: a run's steps, calls, tool calls, checks and checkpoints, and replays.

`run_detail` builds a run's detail from its events (there is no second record of its steps) and
its checkpoints, for its asker and for admins, with pay details masked for anyone else.
`fork_for_replay` starts a replay from one of its checkpoints, in a new conversation of the
viewer's: a sandbox run whose tool calls are answered from the source run's recorded results
and whose writes are never staged.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.copilot.actions import hides_pay, run_body
from verve.ai.copilot.events import event_of, masked_card
from verve.ai.copilot.models import AgentEventRow, AgentFeedbackRow, AgentRunRow
from verve.ai.copilot.runs import queue_run
from verve.ai.copilot.runtime.base import CheckpointView, GraphRuntime
from verve.ai.copilot.runtime.store import CheckpointNotFound, CheckpointStore
from verve.ai.copilot.schemas import (
    SUMMARY_MAX,
    ActionCard,
    CallInfo,
    GuardFlaggedEvent,
    NodeCompletedEvent,
    NodeStartedEvent,
    Run,
    RunCreate,
    RunDetail,
    RunEvent,
    RunFeedback,
    Step,
    ToolCalledEvent,
    ToolInfo,
    ToolReturnedEvent,
)
from verve.ai.copilot.state import NodeName, PageContext
from verve.ai.copilot.threads import new_thread
from verve.ai.guardrails.verdicts import Verdict
from verve.ai.tools.base import Specialist
from verve.ai.tracing import trace_link
from verve.core.errors import NotFound, ValidationFailed
from verve.core.permissions import Permission, has_permission
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit

REPLAY_TITLE: Final = "Replay of"
CHECKPOINT_POINTER: Final = "/body/checkpoint_id"
NO_CHECKPOINT: Final = "The run has no such checkpoint."


class InspectorDeps(Protocol):
    """What the Inspector needs besides the viewer's session."""

    @property
    def runtime(self) -> GraphRuntime:
        """Runs the graph: lists a run's checkpoints and forks one."""

    @property
    def store(self) -> CheckpointStore:
        """Keeps the checkpoints; opened before use."""

    @property
    def max_active_runs(self) -> int:
        """Runs executed at once, for a replay's expected wait."""


async def visible_run(session: AsyncSession, viewer: Principal, run_id: uuid.UUID) -> AgentRunRow:
    """Return a run the viewer may read: their own, or anyone's for an admin.

    Raises:
        NotFound: For anyone else, as for a run that does not exist.
    """
    row = await session.scalar(
        select(AgentRunRow)
        .where(AgentRunRow.id == run_id)
        .execution_options(populate_existing=True)
    )
    if row is None or (row.user_id != viewer.user_id and viewer.role is not Role.ADMIN):
        raise NotFound(f"There is no run {run_id}.")
    return row


async def run_detail(
    session: AsyncSession,
    viewer: Principal,
    run_id: uuid.UUID,
    *,
    deps: InspectorDeps | None = None,
) -> RunDetail:
    """Return a run as the Inspector shows it.

    Args:
        session: The viewer's session (row-level security decides what it reads).
        viewer: The run's asker, or an admin, who sees pay details masked.
        run_id: The run.
        deps: The runtime and its store, for the checkpoints; without them none are listed.

    Returns:
        The run, with its trace's address for a viewer holding `ai.quality.read` while spans
        are exported to Langfuse.

    Raises:
        NotFound: If the viewer may not read the run.
    """
    row = await visible_run(session, viewer, run_id)
    body = await run_body(session, run_id)
    masked = row.user_id != viewer.user_id
    stored = (
        await session.scalars(
            select(AgentEventRow).where(AgentEventRow.run_id == run_id).order_by(AgentEventRow.seq)
        )
    ).all()
    events = [
        event
        for event_row in stored
        if (event := event_of(event_row, masked=masked and event_row.sensitive)) is not None
    ]
    actions = [_masked(card) if masked and hides_pay([card]) else card for card in body.actions]
    checkpoints: list[CheckpointView] = []
    if deps is not None:
        await deps.store.open()
        checkpoints = await deps.runtime.history(run_id)
    # Built from the run id alone (it is the trace's id): nothing is stored.
    quality = has_permission(viewer, Permission.AI_QUALITY_READ)
    return RunDetail(
        **body.model_dump(exclude={"actions"}),
        actions=actions,
        message=row.message,
        steps=steps_of(events),
        checkpoints=checkpoints,
        feedback=await _feedback(session, row),
        trace_url=trace_link(run_id) if quality else None,
    )


def _masked(card: ActionCard) -> ActionCard:
    return ActionCard.model_validate(masked_card(card.model_dump(mode="json")))


async def _feedback(session: AsyncSession, run: AgentRunRow) -> RunFeedback | None:
    row = await session.scalar(
        select(AgentFeedbackRow).where(
            AgentFeedbackRow.run_id == run.id, AgentFeedbackRow.user_id == run.user_id
        )
    )
    if row is None:
        return None
    return RunFeedback(
        run_id=run.id,
        rating=row.rating,
        tags=list(row.tags),
        comment=row.comment,
        updated_at=row.updated_at,
    )


# Steps


@dataclass(slots=True)
class _Draft:
    node: NodeName
    task_id: str | None
    specialist: Specialist | None
    started_seq: int
    at: datetime
    ended_seq: int | None = None
    ms: int | None = None
    calls: list[CallInfo] = field(default_factory=list)
    tools: list[ToolInfo] = field(default_factory=list)
    verdicts: list[Verdict] = field(default_factory=list)

    def step(self) -> Step:
        return Step(
            node=self.node,
            task_id=self.task_id,
            specialist=self.specialist,
            started_seq=self.started_seq,
            ended_seq=self.ended_seq,
            at=self.at,
            ms=self.ms,
            calls=self.calls,
            tools=self.tools,
            verdicts=self.verdicts,
        )


def steps_of(events: Sequence[RunEvent]) -> list[Step]:
    """Return a run's steps from its events, in the order they started.

    A step runs from its `node.started` to its `node.completed` (a step cut short by a crash
    or a pause has no end). A tool call belongs to the open step of its task (else the latest
    open step); a failed check, to the latest open step.
    """
    drafts: list[_Draft] = []
    calls: dict[str, tuple[_Draft, str]] = {}
    for event in events:
        match event:
            case NodeStartedEvent():
                drafts.append(
                    _Draft(
                        node=event.node,
                        task_id=event.task_id,
                        specialist=event.specialist,
                        started_seq=event.seq,
                        at=event.ts,
                    )
                )
            case NodeCompletedEvent():
                if (draft := _open(drafts, event.node, event.task_id)) is not None:
                    draft.ended_seq = event.seq
                    draft.ms = event.ms
                    draft.calls = list(event.calls)
            case ToolCalledEvent():
                if (draft := _working_on(drafts, event.task_id)) is not None:
                    calls[event.call_id] = (draft, event.tool)
            case ToolReturnedEvent():
                if (found := calls.pop(event.call_id, None)) is not None:
                    draft, tool = found
                    draft.tools.append(
                        ToolInfo(
                            call_id=event.call_id,
                            tool=tool,
                            ok=event.ok,
                            summary=event.summary,
                            error=event.error,
                            ms=event.ms,
                        )
                    )
            case GuardFlaggedEvent():
                if (draft := _working_on(drafts, None)) is not None:
                    draft.verdicts.append(
                        Verdict(check=event.check, ok=False, detail=event.detail[:SUMMARY_MAX])
                    )
            case _:
                pass
    return [draft.step() for draft in drafts]


def _open(drafts: Sequence[_Draft], node: NodeName, task_id: str | None) -> _Draft | None:
    """The latest step of this node and task that has not ended."""
    for draft in reversed(drafts):
        if draft.ended_seq is None and draft.node is node and draft.task_id == task_id:
            return draft
    return None


def _working_on(drafts: Sequence[_Draft], task_id: str | None) -> _Draft | None:
    """The latest open step of the task, else the latest open step, else the latest step."""
    running = [draft for draft in drafts if draft.ended_seq is None]
    for draft in reversed(running):
        if task_id is not None and draft.task_id == task_id:
            return draft
    if running:
        return running[-1]
    return drafts[-1] if drafts else None


# Replays


async def fork_for_replay(
    session: AsyncSession,
    viewer: Principal,
    run_id: uuid.UUID,
    checkpoint_id: str,
    *,
    deps: InspectorDeps,
) -> Run:
    """Start a replay of a run from one of its checkpoints, in a new conversation.

    The replay is the viewer's: a run queued with `sandbox_of` and `forked_from`, in a
    conversation titled "Replay of ...", with the checkpoint copied to it.

    Args:
        session: The viewer's transaction; the caller commits, then nudges the supervisor.
        viewer: The run's asker, or an admin.
        run_id: The run replayed.
        checkpoint_id: Its checkpoint the replay starts from.
        deps: The runtime and its store.

    Raises:
        NotFound: If the viewer may not read the run.
        ValidationFailed: If the run has no such checkpoint (422).
    """
    source = await visible_run(session, viewer, run_id)
    await deps.store.open()
    if checkpoint_id not in {view.id for view in await deps.runtime.history(run_id)}:
        raise ValidationFailed.for_field(CHECKPOINT_POINTER, NO_CHECKPOINT)
    thread = await new_thread(
        session, viewer, source.message, title=f"{REPLAY_TITLE} {source.message}"
    )
    page = PageContext.model_validate(source.page_context) if source.page_context else None
    run = await queue_run(
        session,
        viewer,
        thread,
        RunCreate(message=source.message, page=page),
        max_active_runs=deps.max_active_runs,
        sandbox_of=source.id,
        forked_from=checkpoint_id,
    )
    try:
        await deps.runtime.fork(run_id, checkpoint_id, run.id)
    except (CheckpointNotFound, NotFound) as exc:
        # The store's and the LangGraph runtime's way of saying the checkpoint is gone.
        raise ValidationFailed.for_field(CHECKPOINT_POINTER, NO_CHECKPOINT) from exc
    await audit.record(
        session,
        action="agent_run.replayed",
        entity_type="agent_run",
        entity_id=run.id,
        after={"sandbox_of": str(source.id), "forked_from": checkpoint_id},
    )
    return run
