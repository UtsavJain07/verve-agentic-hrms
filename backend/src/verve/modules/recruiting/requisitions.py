"""Requisitions: job openings from a draft, through HR's approval, to closed.

A requisition moves `draft -> pending_approval -> open <-> on_hold -> closed`, and from
`pending_approval` back to `draft` when its submitter takes it back or HR rejects it. HR decides
it in the approvals inbox (`verve.modules.recruiting.approval` applies the decision). Each step
locks the requisition, checks the version the caller read and the requisition's state, writes,
and audits; a step its state does not allow answers 409 `requisition-state`.

Its hiring manager works on it with HR and admins: a manager drafts requisitions only for
themselves, and edits one only while it is a draft. A manager never sees another hiring
manager's requisition here, even an approved one that row-level security would show: the
recruiting pages answer 404 for it.
"""

import uuid
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.errors import Forbidden, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.security import Principal, Role
from verve.modules.approvals.engine import open_approval, pending_approval, withdraw_approval
from verve.modules.approvals.models import ApproverRule, SubjectType
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.identity.models import User
from verve.modules.org.cards import full_name
from verve.modules.org.grades import check_grade
from verve.modules.org.models import Department, Employee, EmployeeStatus, Location
from verve.modules.recruiting.access import (
    OPEN_STAGES,
    is_people_admin,
    requisition_for,
)
from verve.modules.recruiting.cards import may_update, may_withdraw, to_cards, to_requisition
from verve.modules.recruiting.errors import (
    GradeBandInvalid,
    HiringManagerInvalid,
    OpenApplications,
    RequisitionState,
)
from verve.modules.recruiting.models import (
    ApplicationRow,
    ApplicationStage,
    RejectionReason,
    RequisitionRow,
    RequisitionStatus,
)
from verve.modules.recruiting.pipeline import close_application
from verve.modules.recruiting.schemas import (
    Requisition,
    RequisitionCard,
    RequisitionClose,
    RequisitionCreate,
    RequisitionUpdate,
)

REQUISITION_AGGREGATE: Final = "requisition"
REQUISITIONS_LISTING: Final = "requisitions"
# Who may hire: the roles whose users work on requisitions.
HIRING_ROLES: Final = (Role.MANAGER, Role.HR, Role.ADMIN)
STATE_WORDS: Final = {
    RequisitionStatus.DRAFT: "a draft",
    RequisitionStatus.PENDING_APPROVAL: "waiting for HR",
    RequisitionStatus.OPEN: "open",
    RequisitionStatus.ON_HOLD: "on hold",
    RequisitionStatus.CLOSED: "closed",
}


def state_detail(requisition: RequisitionRow, verb: str) -> str:
    """Return why a requisition in its state cannot be `verb`, such as "sent to HR"."""
    return f"The requisition is {STATE_WORDS[requisition.status]}, so it cannot be {verb}."


# Creating and reading


async def create_requisition(
    session: AsyncSession, principal: Principal, body: RequisitionCreate
) -> Requisition:
    """Draft a requisition.

    Raises:
        ValidationFailed: If the department or the office does not exist.
        HiringManagerInvalid: If the hiring manager is not an active employee whose user is a
            manager, HR or an admin, or a manager names someone other than themselves.
        UnknownGrade: If an end of the grade band is not on the ladder.
        GradeBandInvalid: If the band's lowest grade ranks above its highest.
    """
    await _check_place(session, body.department_id, body.location_id)
    await _check_hiring_manager(session, principal, body.hiring_manager_id)
    await _check_band(session, body.grade_from, body.grade_to)
    requisition = RequisitionRow(
        title=body.title,
        department_id=body.department_id,
        location_id=body.location_id,
        employment_type=body.employment_type,
        grade_from=body.grade_from,
        grade_to=body.grade_to,
        openings=body.openings,
        hired_count=0,
        hiring_manager_id=body.hiring_manager_id,
        description_md=body.description_md,
        status=RequisitionStatus.DRAFT,
        closed_reason=None,
        submitted_at=None,
        opened_at=None,
        closed_at=None,
        created_by=principal.user_id,
    )
    session.add(requisition)
    await session.flush()
    await audit.record(
        session,
        action="requisition.created",
        entity_type="requisition",
        entity_id=requisition.id,
        after=_snapshot(requisition, ("title", "status", "hiring_manager_id", "openings")),
    )
    return await to_requisition(session, principal, requisition)


async def list_requisitions(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    principal: Principal,
    *,
    status: RequisitionStatus | None,
    department_id: uuid.UUID | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[RequisitionCard], str | None]:
    """Return one page of requisitions, newest first: all for HR and admins, else the caller's.

    Returns:
        The page and the cursor of the next one.
    """
    query = select(RequisitionRow)
    if not is_people_admin(principal):
        query = query.where(RequisitionRow.hiring_manager_id == principal.employee_id)
    if status is not None:
        query = query.where(RequisitionRow.status == status)
    if department_id is not None:
        query = query.where(RequisitionRow.department_id == department_id)
    if cursor is not None:
        (after,) = decode_cursor(cursor, REQUISITIONS_LISTING, (key_uuid,))
        query = query.where(RequisitionRow.id < after)
    rows = (await session.scalars(query.order_by(RequisitionRow.id.desc()).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, REQUISITIONS_LISTING, lambda row: (str(row.id),))
    return await to_cards(session, principal, page), next_cursor


async def get_requisition(
    session: AsyncSession, principal: Principal, requisition_id: uuid.UUID
) -> Requisition:
    """Return a requisition the caller works on.

    Raises:
        NotFound: If there is no such requisition, or the caller does not work on it.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    return await to_requisition(session, principal, requisition)


async def unfinished_requisitions(session: AsyncSession, employee_id: uuid.UUID) -> int:
    """Return how many requisitions, not yet closed, the person is hiring manager of.

    Counted as the system: whoever asks (HR exiting someone, or the nightly exits job) needs
    the number, whatever requisitions their own role may read.
    """
    async with system_role(session):
        count = await session.scalar(
            select(func.count())
            .select_from(RequisitionRow)
            .where(
                RequisitionRow.hiring_manager_id == employee_id,
                RequisitionRow.status != RequisitionStatus.CLOSED,
            )
        )
    return count or 0


# Changing


async def update_requisition(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    body: RequisitionUpdate,
    expected: frozenset[int],
) -> Requisition:
    """Change the fields a request sends.

    Raises:
        NotFound: If the caller does not work on the requisition.
        PreconditionFailed: If it changed since the caller read it.
        Forbidden: If its hiring manager tries to hand it to someone else.
        RequisitionState: If it is closed, or its hiring manager edits it after it was sent.
        ValidationFailed: If a new department or office does not exist, or the openings are
            fewer than the people already hired.
        HiringManagerInvalid: If the new hiring manager may not hire.
        UnknownGrade: If an end of the band is not on the ladder.
        GradeBandInvalid: If the band has one end only, or is upside down.
    """
    requisition = await requisition_for(session, principal, requisition_id, for_update=True)
    check_version(expected, requisition.version)
    changes = body.model_dump(exclude_unset=True)
    handing_over = changes.get("hiring_manager_id", requisition.hiring_manager_id)
    if handing_over != requisition.hiring_manager_id and not is_people_admin(principal):
        raise Forbidden("Only HR and admins hand a requisition to another hiring manager.")
    if not may_update(principal, requisition):
        if requisition.status is RequisitionStatus.CLOSED:
            raise RequisitionState("A closed requisition does not change.")
        raise RequisitionState("Only HR and admins change a requisition once it was sent to HR.")
    await _check_changes(session, principal, requisition, changes)
    before = _snapshot(requisition, changes)
    for field, value in changes.items():
        setattr(requisition, field, value)
    after = _snapshot(requisition, changes)
    if before != after:
        await session.flush()
        await audit.record(
            session,
            action="requisition.updated",
            entity_type="requisition",
            entity_id=requisition.id,
            before={field: value for field, value in before.items() if after[field] != value},
            after={field: value for field, value in after.items() if before[field] != value},
        )
    return await to_requisition(session, principal, requisition)


async def delete_requisition(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    expected: frozenset[int],
) -> None:
    """Delete a draft.

    Raises:
        NotFound: If the caller does not work on the requisition.
        PreconditionFailed: If it changed since the caller read it.
        RequisitionState: If it is not a draft.
    """
    requisition = await requisition_for(session, principal, requisition_id, for_update=True)
    check_version(expected, requisition.version)
    if requisition.status is not RequisitionStatus.DRAFT:
        raise RequisitionState(state_detail(requisition, "deleted; close it instead"))
    snapshot = _snapshot(requisition, ("title", "status", "hiring_manager_id"))
    await session.delete(requisition)
    await session.flush()
    await audit.record(
        session,
        action="requisition.deleted",
        entity_type="requisition",
        entity_id=requisition_id,
        before=snapshot,
    )


async def submit_requisition(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    expected: frozenset[int],
) -> Requisition:
    """Send a draft to HR: it waits on an approval that HR decides, never its submitter.

    Raises:
        NotFound: If the caller does not work on the requisition.
        PreconditionFailed: If it changed since the caller read it.
        RequisitionState: If it is not a draft.
        Forbidden: If the caller has no employee record to ask as.
    """
    requisition = await requisition_for(session, principal, requisition_id, for_update=True)
    check_version(expected, requisition.version)
    if requisition.status is not RequisitionStatus.DRAFT:
        raise RequisitionState(state_detail(requisition, "sent to HR"))
    submitter = None
    if principal.employee_id is not None:
        submitter = await session.get(Employee, principal.employee_id)
    if submitter is None:
        raise Forbidden("Only people with an employee record send a requisition to HR.")
    requisition.status = RequisitionStatus.PENDING_APPROVAL
    requisition.submitted_at = session_clock(session).now()
    await session.flush()
    approval = await open_approval(
        session,
        subject_type=SubjectType.REQUISITION,
        subject_id=requisition.id,
        employee=submitter,
        rule=ApproverRule.HR,
    )
    await audit.record(
        session,
        action="requisition.submitted",
        entity_type="requisition",
        entity_id=requisition.id,
        before={"status": RequisitionStatus.DRAFT},
        after={"status": requisition.status},
    )
    await record_event(
        session,
        Topic.REQUISITION_REQUESTED,
        Aggregate(REQUISITION_AGGREGATE, requisition.id),
        requisition_payload(requisition)
        | {
            "approval_id": approval.id,
            "employee_id": submitter.id,
            "employee_name": full_name(submitter.first_name, submitter.last_name),
        },
    )
    return await to_requisition(session, principal, requisition)


async def withdraw_requisition(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    expected: frozenset[int],
) -> Requisition:
    """Take a requisition back from HR; it is a draft again and its approval is cancelled.

    Raises:
        NotFound: If the caller does not work on the requisition.
        PreconditionFailed: If it changed since the caller read it.
        RequisitionState: If it is not waiting for HR.
        Forbidden: If the caller is neither its submitter, its hiring manager nor HR.
    """
    requisition = await requisition_for(session, principal, requisition_id, for_update=True)
    check_version(expected, requisition.version)
    if requisition.status is not RequisitionStatus.PENDING_APPROVAL:
        raise RequisitionState(state_detail(requisition, "taken back from HR"))
    approval = await pending_approval(session, SubjectType.REQUISITION, requisition.id)
    if approval is None:  # pragma: no cover - sending a requisition opens its approval
        raise RequisitionState("The requisition has no pending approval.")
    if not may_withdraw(principal, requisition, approval.requested_by):
        raise Forbidden(
            "Only the person who sent it, its hiring manager or HR takes a requisition back."
        )
    await withdraw_approval(session, approval, principal.user_id)
    requisition.status = RequisitionStatus.DRAFT
    requisition.submitted_at = None
    await session.flush()
    await audit.record(
        session,
        action="requisition.withdrawn",
        entity_type="requisition",
        entity_id=requisition.id,
        before={"status": RequisitionStatus.PENDING_APPROVAL},
        after={"status": requisition.status},
    )
    return await to_requisition(session, principal, requisition)


async def hold_requisition(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    expected: frozenset[int],
) -> Requisition:
    """Put an open requisition on hold: it leaves the careers page and takes no applications.

    Raises:
        NotFound: If the caller does not work on the requisition.
        PreconditionFailed: If it changed since the caller read it.
        RequisitionState: If it is not open.
    """
    requisition = await requisition_for(session, principal, requisition_id, for_update=True)
    check_version(expected, requisition.version)
    if requisition.status is not RequisitionStatus.OPEN:
        raise RequisitionState(state_detail(requisition, "put on hold"))
    requisition.status = RequisitionStatus.ON_HOLD
    await session.flush()
    await audit.record(
        session,
        action="requisition.held",
        entity_type="requisition",
        entity_id=requisition.id,
        before={"status": RequisitionStatus.OPEN},
        after={"status": requisition.status},
    )
    return await to_requisition(session, principal, requisition)


async def reopen_requisition(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    expected: frozenset[int],
) -> Requisition:
    """Open a requisition on hold again.

    Raises:
        NotFound: If the caller does not work on the requisition.
        PreconditionFailed: If it changed since the caller read it.
        RequisitionState: If it is not on hold.
    """
    requisition = await requisition_for(session, principal, requisition_id, for_update=True)
    check_version(expected, requisition.version)
    if requisition.status is not RequisitionStatus.ON_HOLD:
        raise RequisitionState(state_detail(requisition, "reopened"))
    requisition.status = RequisitionStatus.OPEN
    await session.flush()
    await audit.record(
        session,
        action="requisition.reopened",
        entity_type="requisition",
        entity_id=requisition.id,
        before={"status": RequisitionStatus.ON_HOLD},
        after={"status": requisition.status},
    )
    return await to_requisition(session, principal, requisition)


async def close_requisition(  # noqa: PLR0913 - the step, its body, version and wording
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    body: RequisitionClose,
    expected: frozenset[int],
    *,
    company_name: str,
) -> Requisition:
    """Close an open or held requisition as filled or cancelled.

    While it has open applications it closes only with `reject_remaining`, which rejects each
    of them as `position_filled` first, by the same rules as a move.

    Args:
        session: The caller's session.
        principal: The caller.
        requisition_id: The requisition.
        body: Why it closes, and whether its open applications are rejected with it.
        expected: The versions the caller read (`If-Match`).
        company_name: The company's name, for the cancellations candidates get.

    Raises:
        NotFound: If the caller does not work on the requisition.
        PreconditionFailed: If it changed since the caller read it.
        RequisitionState: If it is neither open nor on hold.
        OpenApplications: If it has open applications and `reject_remaining` is false.
        Forbidden: If an open application is at Offer and the caller is not HR.
        OfferLive: If an open application at Offer has a live offer.
    """
    requisition = await requisition_for(session, principal, requisition_id, for_update=True)
    check_version(expected, requisition.version)
    if requisition.status not in (RequisitionStatus.OPEN, RequisitionStatus.ON_HOLD):
        raise RequisitionState(state_detail(requisition, "closed"))
    remaining = (
        await session.scalars(
            select(ApplicationRow)
            .where(
                ApplicationRow.requisition_id == requisition.id,
                ApplicationRow.stage.in_(OPEN_STAGES),
            )
            .order_by(ApplicationRow.id)
            .with_for_update()
        )
    ).all()
    if remaining and not body.reject_remaining:
        raise OpenApplications(
            f"{len(remaining)} applications are still open: close them first, or close the "
            "requisition with reject_remaining to reject them as position filled."
        )
    for application in remaining:
        await close_application(
            session,
            principal,
            application,
            requisition,
            to_stage=ApplicationStage.REJECTED,
            reason=RejectionReason.POSITION_FILLED,
            note=None,
            company_name=company_name,
        )
    before = requisition.status
    requisition.status = RequisitionStatus.CLOSED
    requisition.closed_reason = body.reason
    requisition.closed_at = session_clock(session).now()
    await session.flush()
    await audit.record(
        session,
        action="requisition.closed",
        entity_type="requisition",
        entity_id=requisition.id,
        before={"status": before},
        after={
            "status": requisition.status,
            "closed_reason": body.reason,
            "rejected": len(remaining),
        },
    )
    return await to_requisition(session, principal, requisition)


def requisition_payload(requisition: RequisitionRow) -> dict[str, Any]:
    """Return what every requisition event says about its requisition."""
    return {
        "requisition_id": requisition.id,
        "title": requisition.title,
        "hiring_manager_id": requisition.hiring_manager_id,
        "status": requisition.status,
    }


# Checks


async def _check_place(
    session: AsyncSession, department_id: uuid.UUID | None, location_id: uuid.UUID | None
) -> None:
    if department_id is not None and await session.get(Department, department_id) is None:
        raise ValidationFailed.for_field("/body/department_id", "There is no such department.")
    if location_id is not None and await session.get(Location, location_id) is None:
        raise ValidationFailed.for_field("/body/location_id", "There is no such office.")


async def _check_hiring_manager(
    session: AsyncSession, principal: Principal, employee_id: uuid.UUID
) -> None:
    """Refuse a hiring manager who may not hire, or a manager naming someone else."""
    pointer = "/body/hiring_manager_id"
    if not is_people_admin(principal) and employee_id != principal.employee_id:
        raise HiringManagerInvalid.for_field(
            pointer, "A manager drafts requisitions only with themselves as the hiring manager."
        )
    employee = await session.get(Employee, employee_id)
    if employee is None or employee.status is not EmployeeStatus.ACTIVE:
        raise HiringManagerInvalid.for_field(
            pointer, "The hiring manager must be an employee who is active, not leaving."
        )
    # Users are private to their owners and admins; the check needs only a yes or no.
    async with system_role(session):
        role = await session.scalar(
            select(User.role).where(User.employee_id == employee_id, User.is_active)
        )
    if role not in HIRING_ROLES:
        raise HiringManagerInvalid.for_field(
            pointer, "The hiring manager must sign in as a manager, HR or an admin."
        )


async def _check_band(session: AsyncSession, grade_from: str | None, grade_to: str | None) -> None:
    """Refuse a band with one end, an end off the ladder, or a band upside down."""
    if grade_from is None and grade_to is None:
        return
    if grade_from is None or grade_to is None:
        raise GradeBandInvalid.for_field(
            "/body/grade_from", "A grade band has both ends or neither."
        )
    await check_grade(session, grade_from, "/body/grade_from")
    ranks = await check_grade(session, grade_to, "/body/grade_to")
    if ranks and ranks[grade_from] > ranks[grade_to]:
        raise GradeBandInvalid.for_field(
            "/body/grade_to", f"{grade_from} ranks above {grade_to}: the band is upside down."
        )


async def _check_changes(
    session: AsyncSession,
    principal: Principal,
    requisition: RequisitionRow,
    changes: dict[str, Any],
) -> None:
    await _check_place(session, changes.get("department_id"), changes.get("location_id"))
    hiring_manager = changes.get("hiring_manager_id")
    if hiring_manager is not None and hiring_manager != requisition.hiring_manager_id:
        await _check_hiring_manager(session, principal, hiring_manager)
    if "grade_from" in changes or "grade_to" in changes:
        await _check_band(
            session,
            changes.get("grade_from", requisition.grade_from),
            changes.get("grade_to", requisition.grade_to),
        )
    openings = changes.get("openings")
    if openings is not None and openings < requisition.hired_count:
        raise ValidationFailed.for_field(
            "/body/openings",
            f"The requisition has hired {requisition.hired_count}; it cannot have fewer openings.",
        )


def _snapshot(requisition: RequisitionRow, fields: Any) -> dict[str, Any]:
    return {field: getattr(requisition, field) for field in fields}
