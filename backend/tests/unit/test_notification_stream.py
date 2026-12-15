"""The notification stream passes over the events other streams serve."""

import asyncio
import uuid
from contextlib import aclosing
from datetime import timedelta
from typing import Any, Final

from fastapi.sse import ServerSentEvent

from testkit.jobs import until
from verve.core.broker import AGENT_RUN_EVENT, PAYROLL_PROGRESS_EVENT, BrokerEvent, MemoryBroker
from verve.core.context import Channel, RequestContext
from verve.core.security import Principal, Role
from verve.modules.notifications import router as notifications

ME: Final = Principal(user_id=uuid.UUID(int=1), employee_id=uuid.UUID(int=2), role=Role.EMPLOYEE)


def test_the_assistants_run_events_belong_to_another_stream() -> None:
    assert AGENT_RUN_EVENT == "agent.run"
    assert AGENT_RUN_EVENT in notifications.OTHER_STREAMS_EVENTS
    assert not notifications.OTHER_STREAMS_EVENTS & set(notifications.PROGRESS_EVENT_FIELDS)
    assert notifications.NOTIFICATION_EVENT not in notifications.OTHER_STREAMS_EVENTS


async def test_a_run_event_is_passed_over_and_what_follows_still_arrives() -> None:
    broker = MemoryBroker()
    context = RequestContext(principal=ME, channel=Channel.UI)
    run_id, payroll_run = uuid.uuid4(), uuid.uuid4()
    sessions: Any = None  # progress and run events never read the database
    received: list[ServerSentEvent] = []

    async def read() -> None:
        stream = notifications._events(sessions, context, broker, timedelta(seconds=5))
        async with aclosing(stream) as events:
            async for event in events:
                received.append(event)
                if event.event == PAYROLL_PROGRESS_EVENT:
                    return

    reading = asyncio.create_task(read())
    await until(lambda: broker.subscriber_count(ME.user_id) == 1)
    await broker.publish(ME.user_id, BrokerEvent(AGENT_RUN_EVENT, run_id))
    await broker.publish(ME.user_id, BrokerEvent(PAYROLL_PROGRESS_EVENT, payroll_run))
    await asyncio.wait_for(reading, 5)
    await broker.aclose()

    assert [event.event for event in received] == [None, PAYROLL_PROGRESS_EVENT]
    assert all(str(run_id) not in str(event.data) for event in received)
