"""Approvals of recruiting: HR's decisions applied to requisitions and rubrics, and their cards.

The approvals inbox calls `settle_requisition` and `settle_rubric` inside its transaction, after
it locked the approval and checked that the caller is HR and not the person who asked. Approving
a requisition opens it; rejecting returns it to draft. Approving a rubric revision makes it the
one screenings use and supersedes the job's previous approved revision; rejecting it ends it, and
a new draft may follow. The decider's note stays on the approval.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.recruiting.rubric import RubricCriterion
from verve.core.db import session_clock
from verve.core.errors import Conflict, NotFound
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.approvals.engine import pending_approval
from verve.modules.approvals.models import SubjectType
from verve.modules.approvals.schemas import RequisitionSubject, RubricSubject
from verve.modules.audit import service as audit
from verve.modules.recruiting.access import NO_SUCH_REQUISITION, employee_names
from verve.modules.recruiting.cards import department_refs, location_refs
from verve.modules.recruiting.models import (
    JobRubricRow,
    RequisitionRow,
    RequisitionStatus,
    RubricStatus,
)

NO_SUCH_RUBRIC = "There is no such rubric, or you cannot see it."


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


async def settle_rubric(
    session: AsyncSession,
    rubric_id: uuid.UUID,
    *,
    approved: bool,
    note: str | None,
    decider: Principal,
) -> dict[str, Any]:
    """Apply HR's decision to a rubric revision, as the system.

    Approving makes it the job's approved rubric and supersedes the one approved before it, so
    screenings from now on use it and earlier screenings keep the revision they used. Rejecting
    ends it; the job's author may then start a new draft.

    Returns:
        What was decided; rubric approvals record no event.

    Raises:
        NotFound: If the rubric no longer exists.
        Conflict: If it no longer waits for HR.
    """
    async with system_role(session):
        rubric = await session.get(JobRubricRow, rubric_id, with_for_update=True)
        if rubric is None:  # pragma: no cover - a revision is never deleted
            raise NotFound(NO_SUCH_RUBRIC)
        if rubric.status is not RubricStatus.PENDING_APPROVAL:
            raise Conflict("The rubric no longer waits for HR.")
        now = session_clock(session).now()
        if approved:
            await _supersede_approved(session, rubric.requisition_id)
        rubric.status = RubricStatus.APPROVED if approved else RubricStatus.REJECTED
        rubric.decided_at = now
        rubric.decided_by = decider.user_id
        await session.flush()
    # Each action written out whole, so the audit filter's vocabulary check finds both.
    action = "rubric.rejected"
    if approved:
        action = "rubric.approved"
    await audit.record(
        session,
        action=action,
        entity_type="rubric",
        entity_id=rubric.id,
        before={"status": RubricStatus.PENDING_APPROVAL},
        after={"status": rubric.status, "revision": rubric.revision, "note": note},
    )
    return {
        "rubric_id": rubric.id,
        "requisition_id": rubric.requisition_id,
        "revision": rubric.revision,
        "decision": "approved" if approved else "rejected",
        "note": note,
    }


async def _supersede_approved(session: AsyncSession, requisition_id: uuid.UUID) -> None:
    """Mark the job's approved revision superseded, before another takes its place.

    A job has at most one approved revision (a unique index), so this is flushed first.
    """
    previous = await session.scalar(
        select(JobRubricRow)
        .where(
            JobRubricRow.requisition_id == requisition_id,
            JobRubricRow.status == RubricStatus.APPROVED,
        )
        .with_for_update()
    )
    if previous is None:
        return
    previous.status = RubricStatus.SUPERSEDED
    await session.flush()
    await audit.record(
        session,
        action="rubric.superseded",
        entity_type="rubric",
        entity_id=previous.id,
        before={"status": RubricStatus.APPROVED},
        after={"status": RubricStatus.SUPERSEDED, "revision": previous.revision},
    )


async def rubric_subjects(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, RubricSubject]:
    """Return the rubric revisions that approvals decide, by rubric id.

    Read as the system: whoever sees the approval (its author, HR and admins) may see the
    criteria it decides and the job's title.
    """
    if not ids:
        return {}
    async with system_role(session):
        rows = (
            await session.execute(
                select(JobRubricRow, RequisitionRow.title)
                .join(RequisitionRow, RequisitionRow.id == JobRubricRow.requisition_id)
                .where(JobRubricRow.id.in_(ids))
            )
        ).all()
    return {
        rubric.id: RubricSubject(
            id=rubric.id,
            requisition_id=rubric.requisition_id,
            job_title=title,
            revision=rubric.revision,
            drafted_by_ai=rubric.drafted_by_ai,
            criteria=[RubricCriterion.model_validate(item) for item in rubric.criteria],
        )
        for rubric, title in rows
    }
