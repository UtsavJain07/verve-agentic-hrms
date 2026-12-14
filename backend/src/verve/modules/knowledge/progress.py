"""Telling open pages that a version's ingestion moved on a stage.

After each ingestion step commits, `knowledge.progress` with the version's id goes to the person
who uploaded it and to every active user whose role manages the library; their pages then read
the version again with their own permissions, so nothing private travels through the broker.
Publishing is best effort: each publish may take 2 seconds, and after one fails the rest are
skipped, since the broker is most likely down for them too.
"""

import asyncio
import uuid
from collections.abc import Sequence
from typing import Final

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.broker import KNOWLEDGE_PROGRESS_EVENT, Broker, BrokerEvent, BrokerUnavailableError
from verve.core.permissions import Permission, permissions_for
from verve.core.security import Role
from verve.modules.identity.models import User

PUBLISH_TIMEOUT_SECONDS: Final = 2.0
# The roles that manage the library, who follow every upload's progress.
MANAGER_ROLES: Final = tuple(
    role for role in Role if Permission.KNOWLEDGE_MANAGE in permissions_for(role)
)

log = structlog.get_logger(__name__)


async def progress_recipients(
    session: AsyncSession, uploaded_by: uuid.UUID
) -> tuple[uuid.UUID, ...]:
    """Return who hears of a version's progress: its uploader and the active library managers."""
    managers = await session.scalars(
        select(User.id).where(User.role.in_(MANAGER_ROLES), User.is_active).order_by(User.id)
    )
    others = [user_id for user_id in managers if user_id != uploaded_by]
    return (uploaded_by, *others)


async def publish_progress(
    broker: Broker, version_id: uuid.UUID, recipients: Sequence[uuid.UUID]
) -> None:
    """Tell each recipient's open pages that the version moved on, until a publish fails."""
    event = BrokerEvent(KNOWLEDGE_PROGRESS_EVENT, version_id)
    for sent, user_id in enumerate(recipients):
        try:
            async with asyncio.timeout(PUBLISH_TIMEOUT_SECONDS):
                await broker.publish(user_id, event)
        except (TimeoutError, BrokerUnavailableError) as exc:
            log.warning(
                "broker_publish_failed",
                version_id=str(version_id),
                error="timed out" if isinstance(exc, TimeoutError) else str(exc),
                unsent=len(recipients) - sent,
            )
            return
