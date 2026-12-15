"""Leave requests: the preview, applying, the decision's effects, cancelling and withdrawing.

A request moves `pending → approved | rejected`, and `pending | approved → cancelled` while it
has not started. Leave starts with its first working half-day, so leave that begins on a weekend
or a holiday can still be cancelled on that day. Once approved leave has started, withdrawing
gives back what is left: the request is shortened to the half-days already taken and stays
`approved`, so the overlap constraint keeps covering the days that were taken.

The database guards overlaps with an exclusion constraint on the half-day slots of every
pending or approved request of a person. The service also checks first, so the usual answer is
a clear 409 `leave-overlap`; the constraint is what makes two requests sent at the same moment
safe.
"""

import uuid
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import Integer, cast, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, violated_constraint
from verve.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from verve.core.pagination import decode_cursor, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.security import Principal, Role
from verve.core.workdays import (
    Half,
    InvalidRangeError,
    WorkingDays,
    dates_between,
    half_of,
    ranges_overlap,
    slot,
    slot_day,
    slot_range,
    working_days,
    working_days_until,
)
from verve.modules.approvals.engine import open_approval, pending_approval, withdraw_approval
from verve.modules.approvals.models import Approval, SubjectType
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.leave.ledger import (
    ZERO,
    Policy,
    can_consume,
    can_reserve,
    consume_entry,
    reverse_entry,
)
from verve.modules.leave.models import Availability, AvailabilityStatus, RequestStatus
from verve.modules.leave.models import LeaveRequest as LeaveRequestRow
from verve.modules.leave.models import LeaveType as LeaveTypeRow
from verve.modules.leave.schemas import (
    BLOCKING_FLAGS,
    LeaveApplication,
    LeaveRange,
    LeaveRequest,
    LeaveTypeRef,
    OwnLeave,
    Preview,
    PreviewFlag,
)
from verve.modules.leave.service import (
    InsufficientBalance,
    absences,
    add_entry,
    balance_of,
    lock_balance,
    pending_days,
    teammates,
    type_row,
)
from verve.modules.org.cards import full_name, load_cards
from verve.modules.org.models import Employee, EmployeeStatus
from verve.modules.org.private import can_see_private
from verve.modules.time.service import (
    clear_leave,
    days_off,
    mark_leave,
    office_zone,
    own_employee,
)

CODE_PREFIX: Final = "LV-"
OVERLAP_CONSTRAINT: Final = "ex_leave_requests_overlap"
# The unique index on the assistant's reference: one request per approved action.
AGENT_REF_INDEX: Final = "uq_leave_requests_agent_action_ref"
# Leave may be asked for after the fact (a sick day, say), up to two months back, and planned up
# to a year ahead.
BACKDATE_LIMIT: Final = timedelta(days=60)
PLAN_AHEAD_LIMIT: Final = timedelta(days=365)
OPEN_STATUSES: Final = (RequestStatus.PENDING, RequestStatus.APPROVED)


class LeaveOverlap(Conflict):
    """The leave overlaps another pending or approved request of the same person (409)."""

    slug = "leave-overlap"
    title = "Leave overlaps"


class LeaveNotCancellable(Conflict):
    """The request is in a state that cannot be cancelled or withdrawn (409)."""

    slug = "leave-not-cancellable"
    title = "Leave not cancellable"


# Whose leave


async def applicant(
    session: AsyncSession, principal: Principal, employee_id: uuid.UUID | None
) -> Employee:
    """Return the person a request is for: the caller, or someone they may apply for.

    Managers apply for people in their reporting line, HR and admins for anyone.

    Raises:
        Forbidden: If the caller may not apply for that person.
        ValidationFailed: If there is no such person, or they have left.
    """
    if employee_id is None or employee_id == principal.employee_id:
        return await own_employee(session, principal)
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise ValidationFailed.for_field("/body/employee_id", "There is no such person.")
    if not await can_see_private(session, principal, employee.id):
        raise Forbidden("Managers apply for their reporting line, HR and admins for anyone.")
    if employee.status is EmployeeStatus.EXITED:
        raise ValidationFailed.for_field("/body/employee_id", "This person has left.")
    return employee


async def current_half_day(session: AsyncSession, employee: Employee) -> tuple[date, Half]:
    """Return the date and the half-day it is now in the person's office, from the Clock."""
    local = session_clock(session).now().astimezone(await office_zone(session, employee))
    return local.date(), half_of(local.time())


# The preview


async def preview(session: AsyncSession, principal: Principal, body: LeaveRange) -> Preview:
    """Work out what a request would cost and whom it would affect, without writing anything.

    Raises:
        Forbidden: If the caller may not apply for that person.
        ValidationFailed: If the person or leave type does not exist, or the range is backwards.
    """
    employee = await applicant(session, principal, body.employee_id)
    leave_type = await type_row(session, body.leave_type_id, "/body/leave_type_id")
    return await build_preview(session, employee, leave_type, body)


async def build_preview(
    session: AsyncSession, employee: Employee, leave_type: LeaveTypeRow, body: LeaveRange
) -> Preview:
    """Compute the preview of a request of `employee`; applying uses the same checks."""
    working = await _working_days(session, employee, body)
    balance = await balance_of(session, employee.id, leave_type.id)
    waiting = await pending_days(session, employee.id, leave_type.id)
    own = await _own_overlaps(session, employee.id, body)
    team = await session.scalars(select(Employee.id).where(*teammates(employee)))
    today, _ = await current_half_day(session, employee)
    flags = _flags(
        policy=Policy.of(leave_type),
        active=leave_type.active,
        working=working,
        balance=balance,
        waiting=waiting,
        overlapping=bool(own),
        in_range=_in_range(employee, body, today),
        starts_in_past=body.start_date < today,
    )
    return Preview(
        days=working.days,
        working_dates=list(working.working_dates),
        half_dates=sorted(working.half_dates),
        holidays_skipped=list(working.holidays_skipped),
        weekends_skipped=list(working.weekends_skipped),
        balance_before=balance,
        pending_days=waiting,
        balance_after=balance - waiting - working.days,
        overlaps_own=own,
        team_out=await absences(session, list(team), body.start_date, body.end_date),
        flags=flags,
        can_apply=not BLOCKING_FLAGS.intersection(flags),
    )


async def _working_days(session: AsyncSession, employee: Employee, body: LeaveRange) -> WorkingDays:
    try:
        holidays = await days_off(session, employee.location_id, body.start_date, body.end_date)
        return working_days(
            body.start_date, body.start_half, body.end_date, body.end_half, holidays
        )
    except InvalidRangeError as exc:
        raise ValidationFailed.for_field("/body/end_date", str(exc)) from exc


def _in_range(employee: Employee, body: LeaveRange, today: date) -> bool:
    earliest = max(employee.join_date, today - BACKDATE_LIMIT)
    latest = today + PLAN_AHEAD_LIMIT
    if employee.exit_date is not None:
        latest = min(latest, employee.exit_date)
    return body.start_date >= earliest and body.end_date <= latest


def _flags(  # noqa: PLR0913 - one argument per fact the flags depend on
    *,
    policy: Policy,
    active: bool,
    working: WorkingDays,
    balance: Decimal,
    waiting: Decimal,
    overlapping: bool,
    in_range: bool,
    starts_in_past: bool,
) -> list[PreviewFlag]:
    """Return the flags of a request, in a fixed order: the blocking ones first."""
    days = working.days
    checks = [
        (not active, PreviewFlag.TYPE_INACTIVE),
        (not in_range, PreviewFlag.OUT_OF_RANGE),
        (days == ZERO, PreviewFlag.NO_WORKING_DAYS),
        (
            bool(working.half_dates) and not policy.half_day_allowed,
            PreviewFlag.HALF_DAY_NOT_ALLOWED,
        ),
        (overlapping, PreviewFlag.OVERLAPS_OWN),
        (not can_reserve(policy, balance, waiting, days), PreviewFlag.INSUFFICIENT_BALANCE),
        (
            policy.max_consecutive is not None and days > policy.max_consecutive,
            PreviewFlag.OVER_MAX_CONSECUTIVE,
        ),
        (
            policy.doc_after_days is not None and days > policy.doc_after_days,
            PreviewFlag.DOCUMENT_NEEDED,
        ),
        (balance - waiting - days < ZERO and policy.allow_negative, PreviewFlag.NEGATIVE_BALANCE),
        (starts_in_past, PreviewFlag.STARTS_IN_PAST),
    ]
    return [flag for failed, flag in checks if failed]


async def _own_overlaps(
    session: AsyncSession, employee_id: uuid.UUID, body: LeaveRange
) -> list[OwnLeave]:
    """Return the person's pending or approved requests whose half-days meet the range's."""
    wanted = slot_range(body.start_date, body.start_half, body.end_date, body.end_half)
    rows = await session.scalars(
        select(LeaveRequestRow)
        .where(
            LeaveRequestRow.employee_id == employee_id,
            LeaveRequestRow.status.in_(OPEN_STATUSES),
            LeaveRequestRow.start_date <= body.end_date,
            LeaveRequestRow.end_date >= body.start_date,
        )
        .order_by(LeaveRequestRow.start_date, LeaveRequestRow.id)
    )
    return [
        OwnLeave(
            id=row.id,
            code=row.code,
            start_date=row.start_date,
            end_date=row.end_date,
            status=row.status,
        )
        for row in rows
        if ranges_overlap(wanted, _slots_of(row))
    ]


def _slots_of(row: LeaveRequestRow) -> tuple[int, int]:
    # The same range as the database's generated column, without reading it back.
    return slot_range(row.start_date, row.start_half, row.end_date, row.end_half)


# Applying


async def request_leave(
    session: AsyncSession,
    principal: Principal,
    body: LeaveApplication,
    *,
    agent_action_ref: str | None = None,
) -> LeaveRequest:
    """Apply for leave: the request, its public availability, its approval and an event.

    Args:
        session: The applicant's session.
        principal: The applicant.
        body: The request.
        agent_action_ref: The assistant's action that asks for it (`<run id>:<action id>`),
            stored on the request; its unique index makes a second insert of the same action
            fail with an `IntegrityError` on `AGENT_REF_INDEX`.

    Raises:
        Forbidden: If the caller may not apply for that person.
        ValidationFailed: If the request breaks a rule of its leave type or has no working day.
        LeaveOverlap: If it overlaps another pending or approved request of the person.
        InsufficientBalance: If the balance, less pending requests, cannot cover it.
    """
    employee = await applicant(session, principal, body.employee_id)
    leave_type = await type_row(session, body.leave_type_id, "/body/leave_type_id")
    await lock_balance(session, employee.id)
    checked = await build_preview(session, employee, leave_type, body)
    _refuse_blocked(checked)
    request = LeaveRequestRow(
        code=await _next_code(session),
        employee_id=employee.id,
        leave_type_id=leave_type.id,
        start_date=body.start_date,
        end_date=body.end_date,
        start_half=body.start_half,
        end_half=body.end_half,
        days=checked.days,
        reason=body.reason,
        status=RequestStatus.PENDING,
        decided_at=None,
        agent_action_ref=agent_action_ref,
    )
    await _insert_request(session, request)
    async with system_role(session):
        session.add(_availability(request))
    approval = await open_approval(
        session, subject_type=SubjectType.LEAVE_REQUEST, subject_id=request.id, employee=employee
    )
    await audit.record(
        session,
        action="leave_request.created",
        entity_type="leave_request",
        entity_id=request.id,
        after=_snapshot(request) | {"leave_type": leave_type.code},
    )
    await record_event(
        session,
        Topic.LEAVE_REQUESTED,
        Aggregate("leave_request", request.id),
        _payload(request, employee, leave_type)
        | {
            "approval_id": approval.id,
            "approver_id": approval.approver_id,
            "approver_rule": approval.approver_rule,
        },
    )
    return (await to_requests(session, [request]))[0]


def _refuse_blocked(checked: Preview) -> None:
    """Raise the problem of the first flag that stops a request."""
    flags = set(checked.flags)
    if PreviewFlag.TYPE_INACTIVE in flags:
        raise ValidationFailed.for_field(
            "/body/leave_type_id", "This leave type is no longer offered."
        )
    if PreviewFlag.OUT_OF_RANGE in flags:
        raise ValidationFailed.for_field(
            "/body/start_date",
            "Leave goes back at most 60 days and ahead at most a year, within employment.",
        )
    if PreviewFlag.NO_WORKING_DAYS in flags:
        raise ValidationFailed.for_field("/body/end_date", "The range has no working day.")
    if PreviewFlag.HALF_DAY_NOT_ALLOWED in flags:
        raise ValidationFailed.for_field(
            "/body/start_half", "This leave type is taken in whole days only."
        )
    if PreviewFlag.OVERLAPS_OWN in flags:
        codes = ", ".join(leave.code for leave in checked.overlaps_own)
        raise LeaveOverlap(f"These dates overlap {codes}.")
    if PreviewFlag.INSUFFICIENT_BALANCE in flags:
        raise InsufficientBalance(
            f"{checked.days} days asked for; {checked.balance_before - checked.pending_days} "
            "are available after pending requests."
        )


async def _insert_request(session: AsyncSession, request: LeaveRequestRow) -> None:
    try:
        async with session.begin_nested():
            session.add(request)
    except IntegrityError as exc:
        # The last guard, behind the check made under the balance lock: the constraint itself.
        if violated_constraint(exc) == OVERLAP_CONSTRAINT:
            raise LeaveOverlap("These dates overlap another request of the same person.") from exc
        raise


async def _next_code(session: AsyncSession) -> str:
    """Return the next free request code, such as `LV-0042`; concurrent requests take turns."""
    lock_key = func.hashtextextended("verve.leave_code", 0)
    await session.execute(select(func.pg_advisory_xact_lock(lock_key)))
    # Every request counts, including those the caller may not see.
    async with system_role(session):
        highest = await session.scalar(
            select(func.max(cast(func.substr(LeaveRequestRow.code, len(CODE_PREFIX) + 1), Integer)))
        )
    return f"{CODE_PREFIX}{(highest or 0) + 1:04d}"


def _availability(request: LeaveRequestRow) -> Availability:
    return Availability(
        request_id=request.id,
        employee_id=request.employee_id,
        starts_on=request.start_date,
        ends_on=request.end_date,
        half_day_start=request.start_half is Half.SECOND,
        half_day_end=request.end_half is Half.FIRST,
        status=AvailabilityStatus.PENDING,
    )


def _snapshot(request: LeaveRequestRow) -> dict[str, Any]:
    return {
        "code": request.code,
        "employee_id": request.employee_id,
        "start_date": request.start_date,
        "end_date": request.end_date,
        "start_half": request.start_half,
        "end_half": request.end_half,
        "days": request.days,
        "status": request.status,
    }


def _payload(
    request: LeaveRequestRow, employee: Employee, leave_type: LeaveTypeRow
) -> dict[str, Any]:
    """Return what every event about a request carries for its messages."""
    return {
        "request_id": request.id,
        "code": request.code,
        "employee_id": employee.id,
        "employee_name": full_name(employee.first_name, employee.last_name),
        "manager_id": employee.manager_id,
        "leave_type": leave_type.name,
        "start_date": request.start_date,
        "end_date": request.end_date,
        "days": request.days,
    }


async def request_by_agent_ref(session: AsyncSession, ref: str) -> LeaveRequestRow | None:
    """Return the request the assistant's action `ref` created, if it created one.

    Read as the system: the reference is unique across everyone's requests, so the answer must
    not depend on what the caller may see.
    """
    async with system_role(session):
        found: LeaveRequestRow | None = await session.scalar(
            select(LeaveRequestRow).where(LeaveRequestRow.agent_action_ref == ref)
        )
    return found


# Reading


async def to_requests(session: AsyncSession, rows: Sequence[LeaveRequestRow]) -> list[LeaveRequest]:
    """Return the response bodies of requests, with their people, types and approvals."""
    cards = await load_cards(session, {row.employee_id for row in rows})
    types = {
        row.id: row
        for row in await session.scalars(
            select(LeaveTypeRow).where(LeaveTypeRow.id.in_({row.leave_type_id for row in rows}))
        )
    }
    approvals = await _latest_approvals(session, [row.id for row in rows])
    return [
        LeaveRequest(
            id=row.id,
            code=row.code,
            employee=cards[row.employee_id],
            leave_type=LeaveTypeRef(
                id=row.leave_type_id,
                code=types[row.leave_type_id].code,
                name=types[row.leave_type_id].name,
            ),
            start_date=row.start_date,
            end_date=row.end_date,
            start_half=row.start_half,
            end_half=row.end_half,
            days=row.days,
            reason=row.reason,
            status=row.status,
            decided_at=row.decided_at,
            approval_id=approvals.get(row.id),
            created_at=row.created_at,
            version=row.version,
        )
        for row in rows
    ]


async def _latest_approvals(
    session: AsyncSession, request_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Return the latest approval of each request (the caller may not see every approval)."""
    if not request_ids:
        return {}
    rows = await session.execute(
        select(Approval.subject_id, Approval.id)
        .where(
            Approval.subject_type == SubjectType.LEAVE_REQUEST,
            Approval.subject_id.in_(request_ids),
        )
        .order_by(Approval.id)
    )
    return dict(rows.all())


async def list_requests(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    principal: Principal,
    *,
    employee_id: uuid.UUID | None,
    status: RequestStatus | None,
    mine: bool,
    cursor: str | None,
    limit: int,
) -> tuple[list[LeaveRequest], str | None]:
    """Return leave requests, newest first: yours, your reporting line's or (HR) everyone's.

    Row-level security decides which requests the caller sees; the filters only narrow them.
    """
    query = select(LeaveRequestRow)
    if mine:
        query = query.where(LeaveRequestRow.employee_id == principal.employee_id)
    if employee_id is not None:
        query = query.where(LeaveRequestRow.employee_id == employee_id)
    if status is not None:
        query = query.where(LeaveRequestRow.status == status)
    if cursor is not None:
        (after,) = decode_cursor(cursor, "leave-requests", (key_uuid,))
        query = query.where(LeaveRequestRow.id < after)
    rows = (await session.scalars(query.order_by(LeaveRequestRow.id.desc()).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, "leave-requests", lambda row: (str(row.id),))
    return await to_requests(session, page), next_cursor


async def get_request(session: AsyncSession, request_id: uuid.UUID) -> LeaveRequest:
    """Return one request the caller may see.

    Raises:
        NotFound: If there is no such request, or the caller may not see it.
    """
    row = await session.get(LeaveRequestRow, request_id)
    if row is None:
        raise NotFound("There is no such leave request.")
    return (await to_requests(session, [row]))[0]


# Cancelling and withdrawing


async def cancel_request(
    session: AsyncSession, principal: Principal, request_id: uuid.UUID
) -> LeaveRequest:
    """Cancel a request that waits for a decision, or approved leave that has not started.

    Approved days go back to the balance and the leave days leave the attendance.

    Raises:
        NotFound: If the caller may not see the request.
        Forbidden: If the caller is neither the person nor HR or an admin.
        LeaveNotCancellable: If it was decided against, cancelled, or has started.
    """
    request, employee = await _own_request(session, principal, request_id)
    approval = await pending_approval(session, SubjectType.LEAVE_REQUEST, request.id)
    await _relock(session, request)
    was = request.status
    if was is RequestStatus.APPROVED and await _has_started(session, employee, request):
        raise LeaveNotCancellable("The leave has started; withdraw the rest of it instead.")
    if was not in OPEN_STATUSES:
        raise LeaveNotCancellable(f"The request is already {was}.")
    leave_type = await _type_of(session, request)
    async with system_role(session):
        request.status = RequestStatus.CANCELLED
        await session.execute(delete(Availability).where(Availability.request_id == request.id))
        if was is RequestStatus.APPROVED:
            returned = reverse_entry(request.days, request.start_date)
            if returned is not None:
                await add_entry(session, employee.id, leave_type.id, returned, ref_id=request.id)
            await clear_leave(
                session, employee.id, dates_between(request.start_date, request.end_date)
            )
    if approval is not None:
        await withdraw_approval(session, approval, principal.user_id)
    await audit.record(
        session,
        action="leave_request.cancelled",
        entity_type="leave_request",
        entity_id=request.id,
        before={"status": was},
        after={"status": request.status},
    )
    await record_event(
        session,
        Topic.LEAVE_CANCELLED,
        Aggregate("leave_request", request.id),
        _payload(request, employee, leave_type)
        | {
            "was": was,
            "approver_id": approval.approver_id if approval is not None else None,
        },
    )
    return (await to_requests(session, [request]))[0]


async def withdraw_rest(
    session: AsyncSession, principal: Principal, request_id: uuid.UUID
) -> LeaveRequest:
    """End approved leave early: keep the half-days already taken and give back the rest.

    The request stays `approved` with its new end, so its taken days stay covered by the overlap
    constraint; the days given back return to the balance and leave the attendance.

    Raises:
        NotFound: If the caller may not see the request.
        Forbidden: If the caller is neither the person nor HR or an admin.
        LeaveNotCancellable: If it is not approved, has not started, or has no working
            half-day left.
    """
    request, employee = await _own_request(session, principal, request_id)
    await _relock(session, request)
    if request.status is not RequestStatus.APPROVED:
        raise LeaveNotCancellable("Only approved leave can be withdrawn; cancel a pending request.")
    now, kept = await _taken_so_far(session, employee, request)
    if kept.days == ZERO:
        raise LeaveNotCancellable("The leave has not started; cancel it instead.")
    returned = request.days - kept.days
    # Nothing is left once the leave is in its last half-day, or when only days off remain.
    if now >= _slots_of(request)[1] - 1 or returned <= ZERO:
        raise LeaveNotCancellable("No working half-day of the leave is left to withdraw.")
    new_end, new_end_half = slot_day(now)
    old_end, before = request.end_date, _snapshot(request)
    leave_type = await _type_of(session, request)
    async with system_role(session):
        request.end_date, request.end_half, request.days = new_end, new_end_half, kept.days
        availability = await session.get(Availability, request.id, with_for_update=True)
        if availability is not None:
            availability.ends_on = new_end
            availability.half_day_end = new_end_half is Half.FIRST
        entry = reverse_entry(returned, request.start_date)
        if entry is not None:
            await add_entry(session, employee.id, leave_type.id, entry, ref_id=request.id)
        await clear_leave(session, employee.id, dates_between(new_end + timedelta(days=1), old_end))
        await mark_leave(session, employee.id, kept)
    old, new = audit.changed_fields(before, _snapshot(request))
    await audit.record(
        session,
        action="leave_request.withdrawn",
        entity_type="leave_request",
        entity_id=request.id,
        before=old,
        after=new,
    )
    await record_event(
        session,
        Topic.LEAVE_WITHDRAWN,
        Aggregate("leave_request", request.id),
        _payload(request, employee, leave_type) | {"days_returned": returned},
    )
    return (await to_requests(session, [request]))[0]


async def _own_request(
    session: AsyncSession, principal: Principal, request_id: uuid.UUID
) -> tuple[LeaveRequestRow, Employee]:
    """Return a request the caller may cancel, with its person, after locking their balance."""
    request = await session.get(LeaveRequestRow, request_id)
    if request is None:
        raise NotFound("There is no such leave request.")
    mine = request.employee_id == principal.employee_id
    if not mine and principal.role not in (Role.HR, Role.ADMIN):
        raise Forbidden("Only the person, HR and admins may cancel or withdraw leave.")
    employee = await session.get(Employee, request.employee_id)
    if employee is None:  # pragma: no cover - a foreign key guarantees it
        raise NotFound("There is no such person.")
    # The balance lock comes first, in every change of a person's leave, so a decision taken at
    # the same moment waits for this one instead of deadlocking with it.
    await lock_balance(session, employee.id)
    return request, employee


async def _relock(session: AsyncSession, request: LeaveRequestRow) -> None:
    """Lock a request and read its latest state, after the balance and approval locks."""
    async with system_role(session):
        await session.refresh(request, with_for_update=True)


async def _taken_so_far(
    session: AsyncSession, employee: Employee, request: LeaveRequestRow
) -> tuple[int, WorkingDays]:
    """Return the current half-day slot and the working days of a request taken by it.

    Cancelling and withdrawing both decide with this, so they agree on when leave has started:
    once this is more than zero, which for leave that begins on a weekend or a holiday is its
    first working half-day.
    """
    now = slot(*await current_half_day(session, employee))
    holidays = await days_off(session, employee.location_id, request.start_date, request.end_date)
    taken = working_days_until(
        request.start_date,
        request.start_half,
        request.end_date,
        request.end_half,
        now=now,
        holidays=holidays,
    )
    return now, taken


async def _has_started(session: AsyncSession, employee: Employee, request: LeaveRequestRow) -> bool:
    _, taken = await _taken_so_far(session, employee, request)
    return taken.days > ZERO


async def _type_of(session: AsyncSession, request: LeaveRequestRow) -> LeaveTypeRow:
    leave_type = await session.get(LeaveTypeRow, request.leave_type_id)
    if leave_type is None:  # pragma: no cover - a foreign key guarantees it
        raise NotFound("There is no such leave type.")
    return leave_type


# Deciding (called by the approvals service)


async def settle_leave(
    session: AsyncSession, request_id: uuid.UUID, *, approved: bool, note: str | None
) -> dict[str, Any]:
    """Apply a decision on a request: approval consumes the days and marks the attendance.

    The approvals service calls it inside its transaction, after it locked the person's balance
    and the approval and checked the decider. Rejection only removes the request from the
    public availability: nothing was consumed yet.

    Returns:
        The payload of the `leave.decided` event.

    Raises:
        InsufficientBalance: If the balance no longer covers the request (an adjustment or the
            year-end expiry took days since it was made); reject it instead.
    """
    async with system_role(session):
        request = await session.get(LeaveRequestRow, request_id, with_for_update=True)
        if request is None:  # pragma: no cover - the approval refers to it
            raise NotFound("The leave request no longer exists.")
        employee = await session.get(Employee, request.employee_id)
        leave_type = await _type_of(session, request)
        if employee is None:  # pragma: no cover - a foreign key guarantees it
            raise NotFound("There is no such person.")
        if approved:
            await _approve(session, request, employee, leave_type)
        else:
            request.status = RequestStatus.REJECTED
            await session.execute(delete(Availability).where(Availability.request_id == request.id))
        request.decided_at = session_clock(session).now()
    await audit.record(
        session,
        action=f"leave_request.{request.status}",
        entity_type="leave_request",
        entity_id=request.id,
        before={"status": RequestStatus.PENDING},
        after={"status": request.status},
    )
    return _payload(request, employee, leave_type) | {"decision": request.status, "note": note}


async def _approve(
    session: AsyncSession, request: LeaveRequestRow, employee: Employee, leave_type: LeaveTypeRow
) -> None:
    balance = await balance_of(session, employee.id, leave_type.id)
    if not can_consume(Policy.of(leave_type), balance, request.days):
        raise InsufficientBalance(
            f"The balance is {balance}, less than the {request.days} days asked for; "
            "reject the request instead."
        )
    request.status = RequestStatus.APPROVED
    await add_entry(
        session,
        employee.id,
        leave_type.id,
        consume_entry(request.days, request.start_date),
        ref_id=request.id,
    )
    availability = await session.get(Availability, request.id, with_for_update=True)
    if availability is not None:
        availability.status = AvailabilityStatus.APPROVED
    holidays = await days_off(session, employee.location_id, request.start_date, request.end_date)
    await mark_leave(
        session,
        employee.id,
        working_days(
            request.start_date, request.start_half, request.end_date, request.end_half, holidays
        ),
    )
