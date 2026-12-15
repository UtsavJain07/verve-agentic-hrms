"""The first step: today's calendar at the asker's office, and the conversation so far.

The asker, the page and `today` come with the run. This step reads, as the system, the holidays of
the next 14 days at the asker's office (for the calendar block every prompt shows) and, when the
run starts without them, the thread's rolling summary and its last turn. A run without a database
(the unit tests') gets the calendar without holidays.
"""

import uuid
from datetime import date, timedelta
from typing import Final, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot.models import AgentMessageRow, AgentThreadRow, ChatRole
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.state import CopilotState, StateUpdate, Turn
from verve.ai.text.dates import CALENDAR_DAYS, calendar_block
from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.org.models import Employee
from verve.modules.time.service import holidays_between

READ_REASON: Final = "copilot-context"


async def load_context(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Read what the run needs before it routes the question."""
    del step  # no model call
    sessions = cast(async_sessionmaker[AsyncSession] | None, run.tools.sessions)
    if sessions is None:
        return {"calendar": calendar_block(state.today, {})}
    async with transaction(sessions, system_context(READ_REASON)) as session:
        holidays = await _holidays(session, state.user.employee_id, state.today)
        update: StateUpdate = {"calendar": calendar_block(state.today, holidays)}
        if not state.summary and state.last_turn is None:
            update.update(await _conversation(session, state.thread_id, state.run_id))
    return update


async def _holidays(
    session: AsyncSession, employee_id: uuid.UUID | None, today: date
) -> dict[date, str]:
    if employee_id is None:
        return {}
    location_id = await session.scalar(
        select(Employee.location_id).where(Employee.id == employee_id)
    )
    if location_id is None:
        return {}
    last = today + timedelta(days=CALENDAR_DAYS - 1)
    found = await holidays_between(session, location_id, today, last)
    return {day: holiday.name for day, holiday in found.items()}


async def _conversation(
    session: AsyncSession, thread_id: uuid.UUID, run_id: uuid.UUID
) -> StateUpdate:
    """Return the thread's summary and its last turn before this run."""
    summary = await session.scalar(
        select(AgentThreadRow.summary).where(AgentThreadRow.id == thread_id)
    )
    rows = (
        await session.scalars(
            select(AgentMessageRow)
            .where(AgentMessageRow.thread_id == thread_id, AgentMessageRow.run_id != run_id)
            .order_by(AgentMessageRow.created_at.desc(), AgentMessageRow.id.desc())
            .limit(2)
        )
    ).all()
    by_role = {row.role: row.content for row in rows}
    update: StateUpdate = {"summary": summary or ""}
    if ChatRole.USER in by_role and ChatRole.ASSISTANT in by_role:
        update["last_turn"] = Turn(
            question=by_role[ChatRole.USER], answer=by_role[ChatRole.ASSISTANT]
        )
    return update
