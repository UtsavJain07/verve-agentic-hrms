"""Routes of guardrail events, under `/admin/guardrail-events` (permission `ai.quality.read`).

HR and admins list the events newest first, filtered by check, channel, action and time; row-level
security lets the same people read them. An event holds reasons and ids, never the text a check
read.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query

from verve.ai.guardrails.events import list_events
from verve.ai.guardrails.schemas import GuardrailChannel, GuardrailEvent
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.core.db import SessionDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal

router = APIRouter(prefix="/admin/guardrail-events", tags=["admin"])

QualityReader = Annotated[Principal, require(Permission.AI_QUALITY_READ)]


@router.get("", name="list_guardrail_events")
async def list_guardrail_events(  # noqa: PLR0913, PLR0917 - one parameter per query parameter
    _reader: QualityReader,
    session: SessionDep,
    check: Annotated[GuardCheck | None, Query(description="Only events of this check.")] = None,
    channel: Annotated[
        GuardrailChannel | None, Query(description="Only events from this channel.")
    ] = None,
    action: Annotated[
        GuardAction | None, Query(description="Only events with this action.")
    ] = None,
    since: Annotated[
        datetime | None, Query(description="Only events at or after this instant.")
    ] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[GuardrailEvent]:
    """List guardrail events, newest first; they hold reasons and ids, never the text read."""
    items, next_cursor = await list_events(
        session,
        check=check,
        channel=channel,
        action=action,
        since=since,
        cursor=cursor,
        limit=limit,
    )
    return Page[GuardrailEvent](items=items, next_cursor=next_cursor)
