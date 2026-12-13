"""Overdue onboarding tasks are reminded once per checklist a day, at the job's scheduled time."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any, LiteralString

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, fetch_all
from testkit.rls import sessions_on
from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.onboarding.reminders import remind_overdue

# The job runs at 04:00 UTC: 09:30 in company time.
JOB_TIME = time(4, 0)
OVERDUE: LiteralString = (
    "SELECT t.id, t.version, t.reminded_on FROM app.checklist_tasks t "
    "JOIN app.checklists c ON c.id = t.checklist_id "
    "WHERE c.status = 'active' AND t.status = 'open' AND t.due_on < %s ORDER BY t.id"
)


def rows(company: Database, query: LiteralString, *params: Any) -> list[tuple[Any, ...]]:
    return fetch_all(company.owner_url, query, params)


def overdue_checklists(company: Database, day: date) -> int:
    """How many active checklists have open tasks due before `day`."""
    ((count,),) = rows(
        company,
        "SELECT count(DISTINCT c.id) FROM app.checklists c JOIN app.checklist_tasks t "
        "ON t.checklist_id = c.id WHERE c.status = 'active' AND t.status = 'open' "
        "AND t.due_on < %s",
        day,
    )
    return int(count)


async def remind(sessions: async_sessionmaker[AsyncSession], when: datetime) -> int:
    """Run the reminder as the daily job does, in a transaction of its own."""
    async with transaction(sessions, system_context("test")) as session:
        return await remind_overdue(session, when)


async def test_overdue_tasks_are_reminded_once_per_checklist_a_day(
    company: Database, anchor: date
) -> None:
    when = datetime.combine(anchor, JOB_TIME, tzinfo=UTC)
    overdue = rows(company, OVERDUE, anchor)
    checklists, tomorrow = (
        overdue_checklists(company, day) for day in (anchor, anchor + timedelta(1))
    )

    # One session factory for every run, so the ids it hands out never repeat.
    async with sessions_on(company.app_url) as sessions:
        first = await remind(sessions, when)
        again = await remind(sessions, when + timedelta(hours=2))
        after = rows(company, OVERDUE, anchor)
        next_day = await remind(sessions, when + timedelta(days=1))

    assert first == checklists > 0
    assert again == 0
    # Tasks due on the anchor date are overdue the next day too.
    assert next_day == tomorrow >= checklists
    # Marked as reminded that day, without a new version: nobody changed the task.
    assert after == [(task_id, version, anchor) for task_id, version, _ in overdue]
    events = rows(
        company,
        "SELECT payload FROM app.domain_events WHERE topic = 'checklist.task_overdue' "
        "ORDER BY occurred_at, id",
    )
    assert len(events) == first + next_day
    payload = events[0][0]
    assert payload["employee_name"]
    assert payload["kind"] in {"onboarding", "offboarding"}
    assert all(task["due_on"] < anchor.isoformat() for task in payload["tasks"])


async def test_nothing_is_reminded_when_nothing_is_overdue(company: Database, anchor: date) -> None:
    long_ago = datetime.combine(anchor - timedelta(days=400), JOB_TIME, tzinfo=UTC)

    async with sessions_on(company.app_url) as sessions:
        assert await remind(sessions, long_ago) == 0
    assert rows(
        company, "SELECT count(*) FROM app.domain_events WHERE topic = 'checklist.task_overdue'"
    ) == [(0,)]
