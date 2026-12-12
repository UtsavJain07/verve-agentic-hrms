"""Routes of the audit log, under `/audit` (permission `audit.read`: HR and admins)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from verve.core.context import system_context
from verve.core.db import SessionDep, SessionFactoryDep, transaction
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.audit import service
from verve.modules.audit.schemas import AuditEvent, AuditVerifyResult
from verve.modules.audit.service import EventFilters
from verve.modules.identity.users import display_names

router = APIRouter(prefix="/audit", tags=["audit"])

Auditor = Annotated[Principal, require(Permission.AUDIT_READ)]
ShortText = Annotated[str | None, Query(max_length=100)]


@router.get("/events", name="list_audit_events")
async def list_audit_events(
    _auditor: Auditor,
    session: SessionDep,
    entity_type: ShortText = None,
    entity_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    action: ShortText = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[AuditEvent]:
    """List audited changes, newest first."""
    filters = EventFilters(
        entity_type=entity_type, entity_id=entity_id, actor_user_id=actor_user_id, action=action
    )
    items, next_cursor = await service.event_page(
        session, filters.conditions(), cursor=cursor, limit=limit, names=display_names
    )
    return Page[AuditEvent](items=items, next_cursor=next_cursor)


@router.get("/verify", name="verify_audit_chain")
async def verify_audit_chain(_auditor: Auditor, sessions: SessionFactoryDep) -> AuditVerifyResult:
    """Recompute the hash chain and report the first event that was changed or removed."""
    # The chain runs through every event, including the few a reader may not see (a 9-box
    # placement of their own), so it is checked as the system; only the summary goes back.
    async with transaction(sessions, system_context("audit_verify")) as session:
        return await service.verify(session)
