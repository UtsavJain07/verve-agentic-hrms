"""Requisitions as the API shows them: cards with their stage counts, and the whole record.

A card counts the applications at each stage among those the caller may see, so a hiring
manager's funnel and HR's agree on their own jobs. `allowed_actions` lists what the caller may do
to the requisition now, from the same rules the actions check.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.permissions import Permission, has_permission
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.approvals.models import Approval, ApprovalStatus, SubjectType
from verve.modules.org.cards import full_name
from verve.modules.org.models import Department, Employee, Location
from verve.modules.org.schemas import DepartmentRef, LocationRef, ManagerRef
from verve.modules.payroll.users import user_refs
from verve.modules.recruiting.access import hires_for, is_hr, is_people_admin, works_on
from verve.modules.recruiting.models import (
    ApplicationRow,
    ApplicationStage,
    RequisitionRow,
    RequisitionStatus,
)
from verve.modules.recruiting.schemas import (
    Requisition,
    RequisitionAction,
    RequisitionCard,
    StageCounts,
)

NO_APPLICATIONS: Final = StageCounts(
    applied=0, screening=0, interview=0, offer=0, hired=0, rejected=0, withdrawn=0
)


def allowed_actions(
    principal: Principal, requisition: RequisitionRow, *, submitter_id: uuid.UUID | None
) -> list[RequisitionAction]:
    """Return what the caller may do to a requisition now.

    Args:
        principal: The caller.
        requisition: The requisition.
        submitter_id: The employee who sent it to HR, while it waits for HR.

    Returns:
        The actions, in the order the page shows them.
    """
    if not works_on(principal, requisition) and submitter_id != principal.employee_id:
        return []
    status = requisition.status
    actions = []
    if may_update(principal, requisition):
        actions.append(RequisitionAction.UPDATE)
    if status is RequisitionStatus.DRAFT and works_on(principal, requisition):
        actions += [RequisitionAction.SUBMIT, RequisitionAction.DELETE]
    if status is RequisitionStatus.PENDING_APPROVAL and may_withdraw(
        principal, requisition, submitter_id
    ):
        actions.append(RequisitionAction.WITHDRAW)
    if status is RequisitionStatus.OPEN and works_on(principal, requisition):
        actions.append(RequisitionAction.HOLD)
    if status is RequisitionStatus.ON_HOLD and works_on(principal, requisition):
        actions.append(RequisitionAction.REOPEN)
    if status in (RequisitionStatus.OPEN, RequisitionStatus.ON_HOLD) and works_on(
        principal, requisition
    ):
        actions.append(RequisitionAction.CLOSE)
    if status is RequisitionStatus.OPEN and has_permission(principal, Permission.RECRUITING_MANAGE):
        actions.append(RequisitionAction.ADD_APPLICATION)
    return actions


def may_update(principal: Principal, requisition: RequisitionRow) -> bool:
    """Return whether the caller may edit a requisition now.

    HR and admins edit any requisition that is not closed; its hiring manager edits a draft.
    """
    if is_people_admin(principal):
        return requisition.status is not RequisitionStatus.CLOSED
    return hires_for(principal, requisition) and requisition.status is RequisitionStatus.DRAFT


def may_withdraw(
    principal: Principal, requisition: RequisitionRow, submitter_id: uuid.UUID | None
) -> bool:
    """Return whether the caller may take a requisition back from HR.

    Its submitter, its hiring manager and HR may.
    """
    if principal.employee_id is not None and principal.employee_id == submitter_id:
        return True
    return hires_for(principal, requisition) or is_hr(principal)


async def submitters(
    session: AsyncSession, requisition_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Return who sent each of the given requisitions to HR, for those still waiting.

    Read as the system: the caller already sees the requisition, and only the asker is read.
    """
    if not requisition_ids:
        return {}
    async with system_role(session):
        rows = await session.execute(
            select(Approval.subject_id, Approval.requested_by).where(
                Approval.subject_type == SubjectType.REQUISITION,
                Approval.subject_id.in_(requisition_ids),
                Approval.status == ApprovalStatus.PENDING,
            )
        )
    return dict(rows.all())


async def stage_counts(
    session: AsyncSession, requisition_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, StageCounts]:
    """Return how many of each requisition's applications the caller sees are at each stage."""
    if not requisition_ids:
        return {}
    rows = await session.execute(
        select(ApplicationRow.requisition_id, ApplicationRow.stage, func.count())
        .where(ApplicationRow.requisition_id.in_(requisition_ids))
        .group_by(ApplicationRow.requisition_id, ApplicationRow.stage)
    )
    counts: dict[uuid.UUID, dict[str, int]] = {}
    for requisition_id, stage, count in rows:
        counts.setdefault(requisition_id, {})[ApplicationStage(stage).value] = count
    return {
        requisition_id: NO_APPLICATIONS.model_copy(update=by_stage)
        for requisition_id, by_stage in counts.items()
    }


@dataclass(frozen=True, slots=True)
class _Lookups:
    """What the cards of several requisitions need, read once for all of them."""

    counts: dict[uuid.UUID, StageCounts]
    submitters: dict[uuid.UUID, uuid.UUID]
    departments: dict[uuid.UUID, DepartmentRef]
    locations: dict[uuid.UUID, LocationRef]
    managers: dict[uuid.UUID, ManagerRef]


async def _lookups(session: AsyncSession, rows: Sequence[RequisitionRow]) -> _Lookups:
    pending = [row.id for row in rows if row.status is RequisitionStatus.PENDING_APPROVAL]
    return _Lookups(
        counts=await stage_counts(session, [row.id for row in rows]),
        submitters=await submitters(session, pending),
        departments=await department_refs(session, {row.department_id for row in rows}),
        locations=await location_refs(session, {row.location_id for row in rows}),
        managers=await manager_refs(session, {row.hiring_manager_id for row in rows}),
    )


def _card(principal: Principal, row: RequisitionRow, found: _Lookups) -> RequisitionCard:
    return RequisitionCard(
        id=row.id,
        title=row.title,
        department=found.departments[row.department_id],
        location=found.locations[row.location_id],
        employment_type=row.employment_type,
        status=row.status,
        hiring_manager=found.managers[row.hiring_manager_id],
        openings=row.openings,
        hired_count=row.hired_count,
        opened_at=row.opened_at,
        stage_counts=found.counts.get(row.id, NO_APPLICATIONS),
        allowed_actions=allowed_actions(principal, row, submitter_id=found.submitters.get(row.id)),
        version=row.version,
    )


async def to_cards(
    session: AsyncSession, principal: Principal, rows: Sequence[RequisitionRow]
) -> list[RequisitionCard]:
    """Return the cards of requisitions the caller sees."""
    found = await _lookups(session, rows)
    return [_card(principal, row, found) for row in rows]


async def to_requisition(
    session: AsyncSession, principal: Principal, row: RequisitionRow
) -> Requisition:
    """Return the whole record of a requisition the caller sees, with its counts and actions."""
    found = await _lookups(session, [row])
    creators = await user_refs(session, [row.created_by])
    return Requisition(
        **dict(_card(principal, row, found)),
        grade_from=row.grade_from,
        grade_to=row.grade_to,
        description_md=row.description_md,
        closed_reason=row.closed_reason,
        submitted_at=row.submitted_at,
        closed_at=row.closed_at,
        created_by=creators[row.created_by],
        created_at=row.created_at,
    )


async def department_refs(
    session: AsyncSession, ids: set[uuid.UUID]
) -> dict[uuid.UUID, DepartmentRef]:
    """Return the references of the given departments, by id."""
    if not ids:
        return {}
    rows = await session.scalars(select(Department).where(Department.id.in_(ids)))
    return {row.id: DepartmentRef(id=row.id, name=row.name, hue=row.hue) for row in rows}


async def location_refs(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, LocationRef]:
    """Return the references of the given offices, by id."""
    if not ids:
        return {}
    rows = await session.scalars(select(Location).where(Location.id.in_(ids)))
    return {row.id: LocationRef(id=row.id, name=row.name, city=row.city) for row in rows}


async def manager_refs(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, ManagerRef]:
    """Return the references of the given people as managers, by id."""
    if not ids:
        return {}
    rows = await session.execute(
        select(Employee.id, Employee.first_name, Employee.last_name, Employee.code).where(
            Employee.id.in_(ids)
        )
    )
    return {
        person: ManagerRef(id=person, name=full_name(first, last), code=code)
        for person, first, last, code in rows
    }
