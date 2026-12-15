"""Conversations: their messages, the rolling summary of each, and their retention.

A conversation (thread) holds its turns: each run is one, with the asker's message and the
assistant's answer (the sentences it released). After a run completes, `record_turn` keeps the
answer and rewrites the conversation's summary without a model call: the last six turns as
"Q: ... / A: <first sentence>", the oldest dropped first until it fits 4,000 characters and 300
tokens. The next run starts from that summary and the last turn.

`prune_threads` deletes conversations untouched since a date, with their runs, events, actions,
feedback and checkpoints; what executed actions created stays. A run still waiting for decisions
is cancelled first, so its approvals leave the asker's inbox.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Final

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.copilot.actions import cancel_run_rows, usage_of
from verve.ai.copilot.models import (
    OPEN_STATUSES,
    SUMMARY_MAX,
    TITLE_MAX,
    AgentMessageRow,
    AgentRunRow,
    AgentThreadRow,
    ChatRole,
    RunStatus,
)
from verve.ai.copilot.runtime.store import delete_checkpoints
from verve.ai.copilot.schemas import CopilotRunSummary, Message, Thread, ThreadSummary
from verve.ai.copilot.state import RouteKind, RunOutcome, Turn
from verve.ai.text.sentences import split_sentences
from verve.ai.text.tokens import count_tokens, truncate_tokens
from verve.core.db import rows_changed, session_clock, session_ids
from verve.core.errors import NotFound
from verve.core.pagination import decode_cursor, key_text, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.identity.models import User
from verve.modules.org.cards import full_name
from verve.modules.org.models import Employee

SUMMARY_TURNS: Final = 6
SUMMARY_TOKENS: Final = 300
NEW_TITLE: Final = "New conversation"
ELLIPSIS: Final = "…"
ANSWER_MAX: Final = 8000
THREADS_LISTING: Final = "copilot:threads"


# Writing


def title_of(message: str) -> str:
    """Return a conversation's title: its first message on one line, cut at a word."""
    line = " ".join(message.split())
    if not line:
        return NEW_TITLE
    if len(line) <= TITLE_MAX:
        return line
    cut = line[: TITLE_MAX - 1].rsplit(" ", 1)[0] or line[: TITLE_MAX - 1]
    return cut + ELLIPSIS


async def new_thread(
    session: AsyncSession, principal: Principal, message: str, *, title: str | None = None
) -> AgentThreadRow:
    """Start a conversation for the asker, titled after its first message unless titled."""
    thread = AgentThreadRow(
        user_id=principal.user_id,
        title=title_of(title if title is not None else message),
        summary="",
        summary_runs=0,
        last_run_at=None,
    )
    session.add(thread)
    await session.flush()
    return thread


def first_sentence(text: str) -> str:
    """Return the first sentence of a text, or nothing for a text without one."""
    spans = split_sentences(text)
    return text[spans[0].start : spans[0].end] if spans else ""


def summary_of(turns: Sequence[Turn]) -> str:
    """Return the rolling summary of a conversation's turns, oldest first.

    The last six turns, one line each, dropping the oldest until the summary fits 4,000
    characters and 300 tokens; a single turn too long for that is cut.
    """
    lines = [
        f"Q: {' '.join(turn.question.split())} / A: {first_sentence(turn.answer)}"
        for turn in turns[-SUMMARY_TURNS:]
    ]
    while len(lines) > 1 and not _fits("\n".join(lines)):
        lines.pop(0)
    summary = "\n".join(lines)
    return truncate_tokens(summary, SUMMARY_TOKENS)[:SUMMARY_MAX]


def _fits(summary: str) -> bool:
    return len(summary) <= SUMMARY_MAX and count_tokens(summary) <= SUMMARY_TOKENS


async def record_turn(
    session: AsyncSession, run_id: uuid.UUID, answer: str, *, now: datetime
) -> None:
    """Keep a completed run's answer and rewrite its conversation's summary.

    Args:
        session: A system session.
        run_id: The run, which has just completed.
        answer: The sentences it released, and its confirmation.
        now: When, from the Clock.
    """
    run = await session.get(AgentRunRow, run_id)
    if run is None:
        return
    session.add(
        AgentMessageRow(
            id=session_ids(session).new(),
            created_at=now,
            thread_id=run.thread_id,
            run_id=run.id,
            user_id=run.user_id,
            role=ChatRole.ASSISTANT,
            content=answer[:ANSWER_MAX],
        )
    )
    await session.flush()
    turns = await _turns(session, run.thread_id, limit=SUMMARY_TURNS)
    await session.execute(
        update(AgentThreadRow)
        .where(AgentThreadRow.id == run.thread_id)
        .values(
            summary=summary_of(turns),
            summary_runs=AgentThreadRow.summary_runs + 1,
            updated_at=now,
            version=AgentThreadRow.version + 1,
        ),
        execution_options={"synchronize_session": False},
    )


async def turn_context(session: AsyncSession, thread_id: uuid.UUID) -> tuple[str, Turn | None]:
    """Return what a new run of a conversation starts from: its summary and its last turn."""
    summary = await session.scalar(
        select(AgentThreadRow.summary).where(AgentThreadRow.id == thread_id)
    )
    turns = await _turns(session, thread_id, limit=1)
    return summary or "", turns[-1] if turns else None


async def _turns(session: AsyncSession, thread_id: uuid.UUID, *, limit: int) -> list[Turn]:
    """The conversation's last answered turns, oldest first."""
    asked = AgentMessageRow.__table__.alias("asked")
    answered = AgentMessageRow.__table__.alias("answered")
    rows = (
        await session.execute(
            select(asked.c.content, answered.c.content)
            .join(
                answered,
                and_(answered.c.run_id == asked.c.run_id, answered.c.role == ChatRole.ASSISTANT),
            )
            .where(asked.c.thread_id == thread_id, asked.c.role == ChatRole.USER)
            .order_by(answered.c.created_at.desc(), answered.c.id.desc())
            .limit(limit)
        )
    ).all()
    return [Turn(question=question, answer=answer) for question, answer in reversed(rows)]


# Reading


def thread_summary(row: AgentThreadRow, open_run_id: uuid.UUID | None) -> ThreadSummary:
    """Return a conversation as the list shows it."""
    return ThreadSummary(
        id=row.id,
        title=row.title,
        updated_at=row.updated_at,
        last_run_at=row.last_run_at,
        open_run_id=open_run_id,
    )


async def list_threads(
    session: AsyncSession, principal: Principal, *, cursor: str | None, limit: int
) -> tuple[list[ThreadSummary], str | None]:
    """Return the asker's conversations, last changed first, and the next page's cursor."""
    query = select(AgentThreadRow).where(AgentThreadRow.user_id == principal.user_id)
    if cursor is not None:
        changed, after = decode_cursor(cursor, THREADS_LISTING, (key_text, key_uuid))
        last = datetime.fromisoformat(changed)
        query = query.where(
            or_(
                AgentThreadRow.updated_at < last,
                and_(AgentThreadRow.updated_at == last, AgentThreadRow.id < after),
            )
        )
    rows = (
        await session.scalars(
            query.order_by(AgentThreadRow.updated_at.desc(), AgentThreadRow.id.desc()).limit(
                limit + 1
            )
        )
    ).all()
    page, next_cursor = page_of(
        rows, limit, THREADS_LISTING, lambda row: (row.updated_at.isoformat(), str(row.id))
    )
    open_runs = await _open_runs(session, [row.id for row in page])
    return [thread_summary(row, open_runs.get(row.id)) for row in page], next_cursor


async def own_thread(
    session: AsyncSession, principal: Principal, thread_id: uuid.UUID, *, lock: bool = False
) -> AgentThreadRow:
    """Return one of the asker's conversations.

    Raises:
        NotFound: If it is not theirs (an admin's reading included).
    """
    query = select(AgentThreadRow).where(
        AgentThreadRow.id == thread_id, AgentThreadRow.user_id == principal.user_id
    )
    if lock:
        query = query.with_for_update()
    thread = await session.scalar(query)
    if thread is None:
        raise NotFound(f"There is no conversation {thread_id}.")
    return thread


async def thread_body(session: AsyncSession, principal: Principal, thread_id: uuid.UUID) -> Thread:
    """Return one of the asker's conversations with its messages and runs, oldest first.

    Raises:
        NotFound: If it is not theirs.
    """
    thread = await own_thread(session, principal, thread_id)
    messages = (
        await session.scalars(
            select(AgentMessageRow)
            .where(AgentMessageRow.thread_id == thread_id)
            .order_by(AgentMessageRow.created_at, AgentMessageRow.id)
        )
    ).all()
    runs = await run_summaries(
        session,
        (
            await session.scalars(
                select(AgentRunRow)
                .where(AgentRunRow.thread_id == thread_id)
                .order_by(AgentRunRow.created_at, AgentRunRow.id)
            )
        ).all(),
    )
    open_runs = await _open_runs(session, [thread.id])
    return Thread(
        **thread_summary(thread, open_runs.get(thread.id)).model_dump(),
        messages=[
            Message(
                id=message.id,
                role=message.role,
                content=message.content,
                run_id=message.run_id,
                created_at=message.created_at,
            )
            for message in messages
        ],
        runs=runs,
    )


async def run_summaries(
    session: AsyncSession, rows: Sequence[AgentRunRow]
) -> list[CopilotRunSummary]:
    """Return runs as lists show them, each with its asker's name, in their order."""
    names = await _names(session, {row.user_id for row in rows})
    return [
        CopilotRunSummary(
            id=row.id,
            thread_id=row.thread_id,
            user_id=row.user_id,
            user_name=names.get(row.user_id, ""),
            status=row.status,
            outcome=RunOutcome(row.outcome) if row.outcome is not None else None,
            route=RouteKind(row.route["route"]) if row.route and "route" in row.route else None,
            message=row.message,
            queued_at=row.queued_at,
            started_at=row.started_at,
            ended_at=row.ended_at,
            usage=usage_of(row),
            sandbox_of=row.sandbox_of,
        )
        for row in rows
    ]


async def _names(session: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Askers' display names: their employee's name, else their email address."""
    if not user_ids:
        return {}
    # Users are private to themselves and admins; a list needs only the names.
    async with system_role(session):
        rows = (
            await session.execute(
                select(User.id, User.email, Employee.first_name, Employee.last_name)
                .outerjoin(Employee, Employee.id == User.employee_id)
                .where(User.id.in_(user_ids))
            )
        ).all()
    names = {}
    for user_id, email, first, last in rows:
        # An outer join: a user without an employee record has no name but their address.
        employee: tuple[str | None, str | None] = (first, last)
        match employee:
            case (str(), str()):
                names[user_id] = full_name(first, last)
            case _:
                names[user_id] = email
    return names


async def _open_runs(
    session: AsyncSession, thread_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    if not thread_ids:
        return {}
    rows = await session.execute(
        select(AgentRunRow.thread_id, AgentRunRow.id).where(
            AgentRunRow.thread_id.in_(thread_ids), AgentRunRow.status.in_(OPEN_STATUSES)
        )
    )
    return dict(rows.all())


# Deleting


async def delete_thread(session: AsyncSession, principal: Principal, thread_id: uuid.UUID) -> None:
    """Delete one of the asker's conversations, with its runs and their checkpoints.

    Its open run is cancelled first (a run executing is asked to stop), so its proposals leave
    the inbox; replays of its runs go with them.

    Raises:
        NotFound: If it is not theirs.
    """
    await own_thread(session, principal, thread_id, lock=True)
    now = session_clock(session).now()
    await _stop_open_runs(session, [thread_id], now)
    runs = await _runs_with_replays(session, [thread_id])
    await delete_checkpoints(session, runs)
    await session.execute(
        delete(AgentThreadRow).where(AgentThreadRow.id == thread_id),
        execution_options={"synchronize_session": False},
    )


async def prune_threads(session: AsyncSession, before: datetime) -> int:
    """Delete the conversations last changed before `before`.

    Args:
        session: A system session.
        before: The oldest change kept.

    Returns:
        How many conversations were deleted.
    """
    stale = (
        await session.scalars(
            select(AgentThreadRow.id)
            .where(AgentThreadRow.updated_at < before)
            .with_for_update(skip_locked=True)
        )
    ).all()
    if not stale:
        return 0
    await _stop_open_runs(session, stale, session_clock(session).now())
    await delete_checkpoints(session, await _runs_with_replays(session, stale))
    deleted = await session.execute(
        delete(AgentThreadRow).where(AgentThreadRow.id.in_(stale)),
        execution_options={"synchronize_session": False},
    )
    return rows_changed(deleted)


async def _stop_open_runs(
    session: AsyncSession, thread_ids: Sequence[uuid.UUID], now: datetime
) -> None:
    """Cancel the conversations' open runs; one executing is asked to stop."""
    open_runs = (
        await session.scalars(
            select(AgentRunRow.id)
            .where(AgentRunRow.thread_id.in_(thread_ids), AgentRunRow.status.in_(OPEN_STATUSES))
            .order_by(AgentRunRow.id)
            .with_for_update()
        )
    ).all()
    for run_id in open_runs:
        if not await cancel_run_rows(session, run_id, now):
            await session.execute(
                update(AgentRunRow)
                .where(AgentRunRow.id == run_id, AgentRunRow.status == RunStatus.RUNNING)
                .values(cancel_requested=True),
                execution_options={"synchronize_session": False},
            )


async def _runs_with_replays(
    session: AsyncSession, thread_ids: Sequence[uuid.UUID]
) -> list[uuid.UUID]:
    """The conversations' runs and the replays of those runs, which go with them."""
    runs = select(AgentRunRow.id).where(AgentRunRow.thread_id.in_(thread_ids))
    # Replays live in conversations of their own, and may be someone else's (an admin's).
    async with system_role(session):
        found = await session.scalars(
            select(AgentRunRow.id).where(
                or_(AgentRunRow.id.in_(runs), AgentRunRow.sandbox_of.in_(runs))
            )
        )
        return list(found)
