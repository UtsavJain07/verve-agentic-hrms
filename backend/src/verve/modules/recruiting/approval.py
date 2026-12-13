"""A requisition's approval: HR's decision applied to the requisition, and its inbox card.

The approvals inbox calls `settle_requisition` inside its transaction, after it locked the
approval and checked that the caller is HR and not the person who asked. Approving opens the
requisition; rejecting returns it to draft, and the decider's note stays on the approval.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.errors import Conflict, NotFound
from verve.core.rls import system_role
from verve.modules.approvals.engine import pending_approval
from verve.modules.approvals.models import SubjectType
from verve.modules.approvals.schemas import RequisitionSubject
from verve.modules.audit import service as audit
from verve.modules.recruiting.access import NO_SUCH_REQUISITION, employee_names
from verve.modules.recruiting.cards import department_refs, location_refs
from verve.modules.recruiting.models import RequisitionRow, RequisitionStatus


async def settle_requisition(
    session: AsyncSession, requisition_id: uuid.UUID, *, approved: bool, note: str | None
) -> dict[str, Any]:
    """Apply HR's decision: approving opens the requisition, rejecting makes it a draft again.

    Returns:
        The payload of the `requisition.decided` event.

    Raises:
        NotFound: If the requisition no longer exists.
        Conflict: If it no longer waits for HR.
    """
    requisition = await session.get(RequisitionRow, requisition_id, with_for_update=True)
    if requisition is None:  # pragma: no cover - a draft with a pending approval is not deleted
        raise NotFound(NO_SUCH_REQUISITION)
    if requisition.status is not RequisitionStatus.PENDING_APPROVAL:
        raise Conflict("The requisition no longer waits for HR.")
    approval = await pending_approval(session, SubjectType.REQUISITION, requisition.id)
    submitter = approval.requested_by if approval is not None else None
    if approved:
        requisition.status = RequisitionStatus.OPEN
        requisition.opened_at = session_clock(session).now()
    else:
        requisition.status = RequisitionStatus.DRAFT
    requisition.submitted_at = None
    await session.flush()
    before = {"status": RequisitionStatus.PENDING_APPROVAL}
    after = {"status": requisition.status, "note": note}
    if approved:
        await audit.record(
            session,
            action="requisition.approved",
            entity_type="requisition",
            entity_id=requisition.id,
            before=before,
            after=after,
        )
    else:
        await audit.record(
            session,
            action="requisition.rejected",
            entity_type="requisition",
            entity_id=requisition.id,
            before=before,
            after=after,
        )
    return {
        "requisition_id": requisition.id,
        "title": requisition.title,
        "hiring_manager_id": requisition.hiring_manager_id,
        "employee_id": submitter,
        "decision": "approved" if approved else "rejected",
        "note": note,
    }


async def requisition_subjects(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, RequisitionSubject]:
    """Return the job openings that approvals decide, by requisition id.

    Read as the system: whoever sees the approval (its asker, HR and admins) may see what it
    decides, and only the job's public facts are read.
    """
    if not ids:
        return {}
    async with system_role(session):
        rows = (
            await session.scalars(select(RequisitionRow).where(RequisitionRow.id.in_(ids)))
        ).all()
        departments = await department_refs(session, {row.department_id for row in rows})
        locations = await location_refs(session, {row.location_id for row in rows})
        managers = await employee_names(session, [row.hiring_manager_id for row in rows])
    return {
        row.id: RequisitionSubject(
            id=row.id,
            title=row.title,
            department=departments[row.department_id],
            location=locations[row.location_id],
            employment_type=row.employment_type,
            openings=row.openings,
            grade_from=row.grade_from,
            grade_to=row.grade_to,
            hiring_manager_name=managers.get(row.hiring_manager_id, ""),
        )
        for row in rows
    }
