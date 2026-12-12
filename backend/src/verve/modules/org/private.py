"""Private records, pay and the employee timeline: data only some people may see.

Who may see what is checked here, to give a clear 403, and again by row-level security in the
database, which holds even if a check here were wrong:

- a private record: the person, everyone above them in the reporting line, HR and admins;
- pay: the person and HR. Admins see other people's pay only through a break-glass read, which
  needs a written reason and is audited; managers never see their reports' pay;
- a timeline (the audit events about a person): HR, admins, and the person themselves.

Pay revisions are insert-only: HR records a new one from a date, and the history keeps every
earlier one. The audit log records that a revision was made, never the amount, since admins
read the audit log.
"""

import uuid
from datetime import date, timedelta
from typing import Final

from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, violated_constraint
from verve.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.core.permissions import Permission, has_permission
from verve.core.rls import enable_break_glass, system_role
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit
from verve.modules.audit.models import AuditLog
from verve.modules.audit.schemas import AuditEvent
from verve.modules.identity.models import User
from verve.modules.identity.users import display_names
from verve.modules.org.models import Compensation as CompensationRow
from verve.modules.org.models import Employee as EmployeeRow
from verve.modules.org.models import EmployeePrivate as PrivateRow
from verve.modules.org.schemas import (
    Compensation,
    CompensationCreate,
    EmployeePrivate,
    PrivateSelfUpdate,
    StructureRef,
)
from verve.modules.org.service import employee_row, in_subtree
from verve.modules.payroll.models import SalaryStructure

# Audit entity types whose entity id is an employee id; a timeline shows all of them.
EMPLOYEE_ENTITY_TYPES: Final = ("employee", "employee_private", "compensation")
NO_PRIVATE_RECORD: Final = "This person has no private record."
PAY_CURRENCY: Final = "INR"
SAME_DATE_CONSTRAINT: Final = "uq_compensations_employee_id_effective_from"


class CompensationDate(ValidationFailed):
    """A pay revision starts before the join date or the previous month, or after an exit (422)."""

    slug = "compensation-date"
    title = "Compensation date"


async def can_see_private(
    session: AsyncSession, principal: Principal, employee_id: uuid.UUID
) -> bool:
    """Return whether `principal` may see the private record of `employee_id`."""
    if principal.employee_id == employee_id or principal.role in (Role.HR, Role.ADMIN):
        return True
    if principal.employee_id is None:
        return False
    return await in_subtree(session, principal.employee_id, employee_id)


async def get_private(
    session: AsyncSession, principal: Principal, employee_id: uuid.UUID
) -> EmployeePrivate:
    """Return a person's private record.

    Raises:
        NotFound: If there is no such person or record.
        Forbidden: If the caller is not the person, above them, HR or an admin.
    """
    await employee_row(session, employee_id)
    if not await can_see_private(session, principal, employee_id):
        raise Forbidden("Only the person, their managers, HR and admins see private records.")
    record = await session.get(PrivateRow, employee_id)
    if record is None:
        raise NotFound(NO_PRIVATE_RECORD)
    return to_private(record)


async def update_own_private(
    session: AsyncSession,
    principal: Principal,
    change: PrivateSelfUpdate,
    expected_versions: frozenset[int],
) -> EmployeePrivate:
    """Change the signed-in person's phone, address or emergency contact.

    Raises:
        NotFound: If the user is not an employee.
        PreconditionFailed: If the record changed since the caller read it.
    """
    if principal.employee_id is None:
        raise NotFound("Your account has no employee record.")
    record = await session.get(PrivateRow, principal.employee_id)
    if record is None:
        raise NotFound(NO_PRIVATE_RECORD)
    check_version(expected_versions, record.version)
    fields = sorted(change.model_fields_set)
    before = {field: getattr(record, field) for field in fields}
    for field in fields:
        value = getattr(change, field)
        # Address and emergency contact are stored as JSON objects.
        setattr(record, field, value.model_dump() if isinstance(value, BaseModel) else value)
    old, new = audit.changed_fields(before, {field: getattr(record, field) for field in fields})
    if new:
        await session.flush()
        await audit.record(
            session,
            action="employee_private.updated",
            entity_type="employee_private",
            entity_id=record.employee_id,
            before=old,
            after=new,
        )
    return to_private(record)


async def list_compensation(
    session: AsyncSession,
    principal: Principal,
    employee_id: uuid.UUID,
    break_glass_reason: str | None,
) -> list[Compensation]:
    """Return a person's pay history, newest first.

    Args:
        session: The caller's session.
        principal: The caller.
        employee_id: Whose pay.
        break_glass_reason: Why an admin needs someone else's pay; required for that read.

    Returns:
        The pay revisions.

    Raises:
        NotFound: If there is no such person.
        Forbidden: If the caller may not see this pay, or is an admin without a reason.
    """
    await employee_row(session, employee_id)
    own = principal.employee_id == employee_id
    if not own and principal.role is Role.ADMIN:
        if break_glass_reason is None:
            raise Forbidden(
                "Admins see other people's pay only through an audited break-glass read: "
                "give a reason in break_glass_reason (10-200 characters)."
            )
        await enable_break_glass(session)
        await audit.record(
            session,
            action="compensation.break_glass_read",
            entity_type="compensation",
            entity_id=employee_id,
            after={"reason": break_glass_reason},
        )
    elif not own and principal.role is not Role.HR:
        raise Forbidden("Only the person and HR see pay.")
    rows = await session.execute(
        select(CompensationRow, SalaryStructure.name)
        .outerjoin(SalaryStructure, SalaryStructure.id == CompensationRow.structure_id)
        .where(CompensationRow.employee_id == employee_id)
        .order_by(CompensationRow.effective_from.desc())
    )
    return [to_compensation(row, structure_name) for row, structure_name in rows]


async def create_compensation(
    session: AsyncSession, employee_id: uuid.UUID, body: CompensationCreate
) -> Compensation:
    """Record a pay revision from a date (HR); the history keeps every earlier one.

    Args:
        session: An HR user's session.
        employee_id: Whose pay.
        body: The revision.

    Returns:
        The new revision.

    Raises:
        NotFound: If there is no such person.
        CompensationDate: If it starts before the join date or the first day of the previous
            month, or after the person's last day.
        ValidationFailed: If the structure does not exist or is no longer active.
        Conflict: If the person already has a revision from that date.
    """
    employee = await employee_row(session, employee_id)
    _check_effective_from(employee, body.effective_from, session_clock(session).today())
    structure_name = await _active_structure_name(session, body.structure_id)
    row = CompensationRow(
        employee_id=employee.id,
        effective_from=body.effective_from,
        annual_ctc=body.annual_ctc,
        currency=PAY_CURRENCY,
        reason=body.reason,
        structure_id=body.structure_id,
    )
    try:
        async with session.begin_nested():
            session.add(row)
    except IntegrityError as exc:
        if violated_constraint(exc) == SAME_DATE_CONSTRAINT:
            raise Conflict("This person already has a pay revision from that date.") from exc
        raise
    # Admins read the audit log, so it says that pay changed, never the amount.
    await audit.record(
        session,
        action="compensation.created",
        entity_type="compensation",
        entity_id=employee.id,
        after={
            "compensation_id": row.id,
            "effective_from": row.effective_from,
            "structure_id": row.structure_id,
            "reason": row.reason,
        },
    )
    return to_compensation(row, structure_name)


def _check_effective_from(employee: EmployeeRow, effective_from: date, today: date) -> None:
    """Refuse a start before the join date or the previous month, or after the last day."""
    pointer = "/body/effective_from"
    previous_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    if effective_from < employee.join_date:
        raise CompensationDate.for_field(pointer, "Pay cannot change before the join date.")
    if effective_from < previous_month:
        raise CompensationDate.for_field(
            pointer,
            f"Pay changes from {previous_month.isoformat()} at the earliest: "
            "the first day of the previous month.",
        )
    if employee.exit_date is not None and effective_from > employee.exit_date:
        raise CompensationDate.for_field(pointer, "Pay cannot change after the last working day.")


async def _active_structure_name(
    session: AsyncSession, structure_id: uuid.UUID | None
) -> str | None:
    """Return the name of an active structure, locked so it stays active until the commit."""
    if structure_id is None:
        return None
    structure = await session.get(SalaryStructure, structure_id, with_for_update={"read": True})
    if structure is None or not structure.active:
        raise ValidationFailed.for_field(
            "/body/structure_id", "Choose an active salary structure, or none for the default."
        )
    return structure.name


def to_compensation(row: CompensationRow, structure_name: str | None) -> Compensation:
    """Build the response body of a pay revision, given its structure's name."""
    structure = None
    if row.structure_id is not None and structure_name is not None:
        structure = StructureRef(id=row.structure_id, name=structure_name)
    return Compensation(
        id=row.id,
        effective_from=row.effective_from,
        annual_ctc=row.annual_ctc,
        currency=row.currency,
        reason=row.reason,
        structure=structure,
    )


async def timeline(
    session: AsyncSession,
    principal: Principal,
    employee_id: uuid.UUID,
    *,
    cursor: str | None,
    limit: int,
) -> tuple[list[AuditEvent], str | None]:
    """Return the audit events about a person, newest first.

    HR and admins read the audit log directly. People reading their own timeline do not have
    that right, so the read runs with the `system` role after the check that it is theirs.

    Raises:
        NotFound: If there is no such person.
        Forbidden: If the caller is neither HR, an admin, nor the person.
    """
    await employee_row(session, employee_id)
    if has_permission(principal, Permission.AUDIT_READ):
        return await _timeline_page(session, employee_id, cursor=cursor, limit=limit)
    if principal.employee_id != employee_id:
        raise Forbidden("Only HR, admins and the person see a timeline.")
    async with system_role(session):
        return await _timeline_page(session, employee_id, cursor=cursor, limit=limit)


async def _timeline_page(
    session: AsyncSession, employee_id: uuid.UUID, *, cursor: str | None, limit: int
) -> tuple[list[AuditEvent], str | None]:
    about_employee: ColumnElement[bool] = and_(
        AuditLog.entity_type.in_(EMPLOYEE_ENTITY_TYPES), AuditLog.entity_id == employee_id
    )
    user_id = await session.scalar(select(User.id).where(User.employee_id == employee_id))
    if user_id is not None:
        about_user = and_(AuditLog.entity_type == "user", AuditLog.entity_id == user_id)
        about_employee = or_(about_employee, about_user)
    return await audit.event_page(
        session, [about_employee], cursor=cursor, limit=limit, names=display_names
    )


def to_private(record: PrivateRow) -> EmployeePrivate:
    """Build the response body of a private record."""
    return EmployeePrivate.model_validate(
        {
            "employee_id": record.employee_id,
            "personal_email": record.personal_email,
            "phone": record.phone,
            "dob": record.dob,
            "address": record.address,
            "emergency": record.emergency,
            "bank_masked": record.bank_masked,
            "pan_masked": record.pan_masked,
            "version": record.version,
        }
    )
