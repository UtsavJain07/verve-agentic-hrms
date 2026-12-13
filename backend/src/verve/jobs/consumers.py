"""The event consumers: in-app notifications and (mock) emails.

Each consumer runs in its own transaction as the system and is idempotent: a notification is
unique per (event, user) and an email per (event, address), so a repeated delivery of the same
event (after a relay crash, a retry or a manual retry) adds nothing. Only notifications that
this run created are published to the broker, after the commit, so an open stream never hears
of a notification that does not exist yet, nor twice of one.

Publishing is best effort. By then the notifications are stored, so a broker that is down or
hangs must not fail the job: a retry would find them already there and publish nothing. Each
publish has a short timeout, and the inbox shows what a stream missed when it is read again.
"""

import asyncio
import uuid
from collections.abc import Sequence
from typing import Final

import structlog

from verve.core.broker import Broker, BrokerEvent, BrokerUnavailableError
from verve.core.context import system_context
from verve.core.db import transaction
from verve.jobs.deps import JobDeps
from verve.modules.events.service import load_event
from verve.modules.notifications.service import deliver, send_emails

NOTIFICATION_EVENT = "notification"
PUBLISH_TIMEOUT_SECONDS: Final = 2.0

log = structlog.get_logger(__name__)


async def notify(deps: JobDeps, event_id: uuid.UUID) -> int:
    """Create the in-app notifications of an event and tell the recipients' open streams.

    Returns:
        How many notifications were created; 0 when they already existed or the event is gone.
    """
    async with transaction(deps.sessions, system_context("notify")) as session:
        event = await load_event(session, event_id)
        if event is None:
            log.info("event_gone", consumer="notify", event_id=str(event_id))
            return 0
        created = await deliver(session, event)
    await _publish(deps.broker, event_id, created)
    return len(created)


async def _publish(
    broker: Broker, event_id: uuid.UUID, created: Sequence[tuple[uuid.UUID, uuid.UUID]]
) -> None:
    """Tell each recipient's open streams of their new notification, until a publish fails.

    After a failure the rest are skipped: the broker is most likely down for them too, and
    each would wait out its own timeout.
    """
    for sent, (notification_id, user_id) in enumerate(created):
        try:
            async with asyncio.timeout(PUBLISH_TIMEOUT_SECONDS):
                await broker.publish(user_id, BrokerEvent(NOTIFICATION_EVENT, notification_id))
        except (TimeoutError, BrokerUnavailableError) as exc:
            log.warning(
                "broker_publish_failed",
                event_id=str(event_id),
                error="timed out" if isinstance(exc, TimeoutError) else str(exc),
                unsent=len(created) - sent,
            )
            return


async def email(deps: JobDeps, event_id: uuid.UUID) -> int:
    """Store the (mock) emails of an event: to the users who want that kind, and to candidates.

    Returns:
        How many emails were stored; 0 when they already existed or the event is gone.
    """
    async with transaction(deps.sessions, system_context("email")) as session:
        event = await load_event(session, event_id)
        if event is None:
            log.info("event_gone", consumer="email", event_id=str(event_id))
            return 0
        return await send_emails(session, event)
