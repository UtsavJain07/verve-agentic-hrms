"""Routes of the inbox, the email preferences and the realtime stream.

Every route serves the signed-in user's own notifications only. `GET /stream` is a server-sent
event stream: a `notification` event for each new notification, a `payroll.progress` event with a
run's id each time a payroll compute the user follows moves on, a `knowledge.progress` event with
a version's id each time the ingestion of a policy document's version moves on a stage, a
`: ping` comment every 15 seconds so proxies keep the connection open, and `retry: 3000` so a
dropped browser reconnects after three seconds. A stream ends after ten minutes; the web app
reconnects through its server, which refreshes the access token on the way. When the broker
cannot be reached, the stream ends right after it opens, and the browser tries again three
seconds later. The broker's `agent.run` events, which say an assistant's run has new events,
belong to that run's own stream and never pass through this one.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import timedelta
from typing import Annotated, Final

import structlog
from fastapi import APIRouter, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sse_starlette import EventSourceResponse, ServerSentEvent

from verve.core.broker import (
    AGENT_RUN_EVENT,
    KNOWLEDGE_PROGRESS_EVENT,
    PAYROLL_PROGRESS_EVENT,
    Broker,
    BrokerUnavailableError,
)
from verve.core.context import ContextDep, CurrentPrincipal, RequestContext
from verve.core.db import SessionDep, SessionFactoryDep, transaction
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery
from verve.modules.notifications import service
from verve.modules.notifications.schemas import (
    NotificationItem,
    NotificationPage,
    NotificationPreferences,
    PreferencesUpdate,
    ReadAllResult,
)

STREAM_LIFETIME: Final = timedelta(minutes=10)
PING_SECONDS: Final = 15
RETRY_MILLISECONDS: Final = 3000
NOTIFICATION_EVENT: Final = "notification"
# Progress events pass through with the record's id only, under the name of what it is: the page
# fetches the record itself, with its reader's own rights.
PROGRESS_EVENT_FIELDS: Final = {
    PAYROLL_PROGRESS_EVENT: "run_id",
    KNOWLEDGE_PROGRESS_EVENT: "version_id",
}
# Events of the broker that other streams serve: the assistant's runs have a stream of their own.
OTHER_STREAMS_EVENTS: Final = frozenset({AGENT_RUN_EVENT})

log = structlog.get_logger(__name__)
router = APIRouter(tags=["notifications"])


@router.get("/notifications", name="list_notifications")
async def list_notifications(
    principal: CurrentPrincipal,
    session: SessionDep,
    unread: Annotated[bool, Query(description="Only unread notifications.")] = False,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> NotificationPage:
    """Return your notifications, newest first, with the unread count."""
    return await service.list_notifications(
        session, principal, unread_only=unread, cursor=cursor, limit=limit
    )


@router.post("/notifications/read-all", name="read_all_notifications")
async def read_all_notifications(principal: CurrentPrincipal, session: SessionDep) -> ReadAllResult:
    """Mark all your notifications read."""
    return ReadAllResult(marked=await service.mark_all_read(session, principal))


@router.post("/notifications/{notification_id}/read", name="read_notification")
async def read_notification(
    notification_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> NotificationItem:
    """Mark one of your notifications read; marking it again changes nothing."""
    return await service.mark_read(session, principal, notification_id)


@router.get("/notifications/preferences", name="get_notification_preferences")
async def get_notification_preferences(
    principal: CurrentPrincipal, session: SessionDep
) -> NotificationPreferences:
    """Return which kinds of notification you also receive by email."""
    return await service.get_preferences(session, principal)


@router.put("/notifications/preferences", name="update_notification_preferences")
async def update_notification_preferences(
    body: PreferencesUpdate, principal: CurrentPrincipal, session: SessionDep
) -> NotificationPreferences:
    """Choose which kinds of notification you also receive by email."""
    return await service.set_preferences(session, principal, body)


@router.get(
    "/stream",
    name="stream_events",
    response_class=EventSourceResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "The event stream."}},
)
async def stream_events(
    request: Request,
    _principal: CurrentPrincipal,
    context: ContextDep,
    sessions: SessionFactoryDep,
) -> EventSourceResponse:
    """Stream your new notifications and the progress of jobs you follow (ten minutes)."""
    broker: Broker = request.app.state.broker
    lifetime: timedelta = getattr(request.app.state, "stream_lifetime", STREAM_LIFETIME)
    return EventSourceResponse(
        _events(sessions, context, broker, lifetime),
        ping=PING_SECONDS,
        ping_message_factory=lambda: ServerSentEvent(comment="ping"),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _events(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    broker: Broker,
    lifetime: timedelta,
) -> AsyncIterator[ServerSentEvent]:
    """Yield the stream: the reconnect delay, then an event per notification or progress step."""
    user_id = context.user_id
    if user_id is None:  # pragma: no cover - a signed-in context always has a user
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + lifetime.total_seconds()
    yield ServerSentEvent(comment="connected", retry=RETRY_MILLISECONDS)
    async with aclosing(broker.subscribe(user_id)) as events:
        while (remaining := deadline - loop.time()) > 0:
            # A deadline per wait rather than one timeout around the loop: a timeout must never
            # fire while the generator is paused at a `yield`, outside its own code.
            try:
                event = await asyncio.wait_for(anext(events), remaining)
            except TimeoutError:
                return
            except BrokerUnavailableError as exc:
                # End like any other stream rather than fail the response: the browser
                # reconnects after the retry delay and reads the notification list again.
                log.warning("stream_broker_unavailable", error=str(exc))
                return
            if event.type in OTHER_STREAMS_EVENTS:
                continue
            if (field := PROGRESS_EVENT_FIELDS.get(event.type)) is not None:
                yield ServerSentEvent(data=json.dumps({field: str(event.id)}), event=event.type)
                continue
            if event.type != NOTIFICATION_EVENT:
                continue
            async with transaction(sessions, context) as session:
                item = await service.stream_item(session, user_id, event.id)
            if item is not None:
                yield ServerSentEvent(
                    data=item.model_dump_json(), event=NOTIFICATION_EVENT, id=str(item.id)
                )
