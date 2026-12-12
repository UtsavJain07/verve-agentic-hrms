"""Bank-account changes: a person asks, HR decides, and only the masked number is ever stored.

The service, its approval hook and the routes, which live under `/me/bank-account-changes`.
Every signed-in user may ask for their own account to change, see their requests and cancel one
while it waits; asking accepts an `Idempotency-Key`. HR decides in the approvals inbox, as a
group: never the person who asked, and never an admin. An approval writes the new masked
number on the person's private record, where payroll reads it; a rejection changes nothing.

Cancelling locks the approval, then the request: the order a decision locks them in, so a
person cancelling while HR decides never deadlocks. One waits, then sees the other's result.
"""

import uuid
from collections.abc import Sequence
from http import HTTPStatus
from typing import Any, Final

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.context import CurrentPrincipal
from verve.core.db import SessionDep, session_clock, violated_constraint
from verve.core.errors import Conflict, Forbidden, NotFound
from verve.core.etag import set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.approvals.engine import open_approval, pending_approval, withdraw_approval
from verve.modules.approvals.models import Approval, ApprovalStatus, ApproverRule, SubjectType
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.org.cards import full_name
from verve.modules.org.models import Employee, EmployeeStatus
from verve.modules.org.models import EmployeePrivate as PrivateRow
from verve.modules.payroll.errors import BankChangePending
from verve.modules.payroll.models import BankChangeRequest as ChangeRow
from verve.modules.payroll.models import BankChangeStatus
from verve.modules.payroll.schemas import BankChangeCreate, BankChangeRequest
from verve.modules.payroll.users import ref_of, user_refs

router = APIRouter(prefix="/me/bank-account-changes", tags=["payroll"])

# Masked as the private record masks accounts: always eight Xs, so the length stays private.
MASK: Final = "X" * 8
SHOWN_DIGITS: Final = 4
PENDING_CONSTRAINT: Final = "uq_bank_change_requests_employee_id_pending"
PENDING_DETAIL: Final = "An earlier request is still waiting for HR; cancel it to ask again."
# A person has a handful of requests; the list shows the latest hundred.
LIST_LIMIT: Final = 100
DECIDED: Final = (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED)


def mask_account(account_number: str) -> str:
    """Return an account number with all but its last four digits masked."""
    return MASK + account_number[-SHOWN_DIGITS:]


# Asking, listing and cancelling


async def request_change(
    session: AsyncSession, principal: Principal, body: BankChangeCreate
) -> BankChangeRequest:
    """Ask to be paid into another account: the request, its approval and an event.

    Raises:
        Forbidden: If the user has no employee record, or has left.
        BankChangePending: If an earlier request still waits for HR.
    """
    employee = await _requester(session, principal)
    waiting = await session.scalar(
        select(ChangeRow.id).where(
            ChangeRow.employee_id == employee.id, ChangeRow.status == BankChangeStatus.PENDING
        )
    )
    if waiting is not None:
        raise BankChangePending(PENDING_DETAIL)
    change = ChangeRow(
        employee_id=employee.id,
        account_masked=mask_account(body.account_number),
        reason=body.reason,
        status=BankChangeStatus.PENDING,
        decided_at=None,
    )
    try:
        async with session.begin_nested():
            session.add(change)
    except IntegrityError as exc:
        # The last guard, behind the check above: two requests sent at the same moment.
        if violated_constraint(exc) == PENDING_CONSTRAINT:
            raise BankChangePending(PENDING_DETAIL) from exc
        raise
    approval = await open_approval(
        session,
        subject_type=SubjectType.BANK_CHANGE,
        subject_id=change.id,
        employee=employee,
        rule=ApproverRule.HR,
    )
    await audit.record(
        session,
        action="bank_change.requested",
        entity_type="bank_change",
        entity_id=change.id,
        after={
            "employee_id": employee.id,
            "account_masked": change.account_masked,
            "reason": change.reason,
        },
    )
    await record_event(
        session,
        Topic.BANK_CHANGE_REQUESTED,
        Aggregate(SubjectType.BANK_CHANGE, change.id),
        _payload(change, employee)
        | {
            "approval_id": approval.id,
            "approver_id": approval.approver_id,
            "approver_rule": approval.approver_rule,
        },
    )
    return (await to_changes(session, [change]))[0]


async def list_own(session: AsyncSession, principal: Principal) -> list[BankChangeRequest]:
    """Return the caller's own requests, newest first."""
    if principal.employee_id is None:
        return []
    rows = await session.scalars(
        select(ChangeRow)
        .where(ChangeRow.employee_id == principal.employee_id)
        .order_by(ChangeRow.id.desc())
        .limit(LIST_LIMIT)
    )
    return await to_changes(session, rows.all())


async def cancel_change(
    session: AsyncSession, principal: Principal, change_id: uuid.UUID
) -> BankChangeRequest:
    """Withdraw your own request while it waits for HR.

    Raises:
        NotFound: If you have no such request.
        Conflict: If it was already decided or cancelled.
    """
    change = await session.get(ChangeRow, change_id)
    if change is None or change.employee_id != principal.employee_id:
        raise NotFound("You have no such bank-account change request.")
    approval = await pending_approval(session, SubjectType.BANK_CHANGE, change.id)
    # Only the system updates requests, so only the system may lock one.
    async with system_role(session):
        await session.refresh(change, with_for_update=True)
    if change.status is not BankChangeStatus.PENDING:
        raise Conflict(f"The request is already {change.status}.")
    async with system_role(session):
        change.status = BankChangeStatus.CANCELLED
        change.decided_at = session_clock(session).now()
    if approval is not None:
        await withdraw_approval(session, approval, principal.user_id)
    await audit.record(
        session,
        action="bank_change.cancelled",
        entity_type="bank_change",
        entity_id=change.id,
        before={"status": BankChangeStatus.PENDING},
        after={"status": change.status},
    )
    return (await to_changes(session, [change]))[0]


async def _requester(session: AsyncSession, principal: Principal) -> Employee:
    """Return the signed-in person, who must still work here."""
    employee = await session.get(Employee, principal.employee_id) if principal.employee_id else None
    if employee is None or employee.status is EmployeeStatus.EXITED:
        raise Forbidden("Only people who work here have a bank account on record.")
    return employee


def _payload(change: ChangeRow, employee: Employee) -> dict[str, Any]:
    """Return what every event about a request carries for its messages."""
    return {
        "change_id": change.id,
        "employee_id": employee.id,
        "employee_name": full_name(employee.first_name, employee.last_name),
        "account_masked": change.account_masked,
    }


# Deciding (called by the approvals service)


async def settle_bank_change(
    session: AsyncSession, change_id: uuid.UUID, *, approved: bool, note: str | None
) -> dict[str, Any]:
    """Apply HR's decision: an approval writes the new masked number on the private record.

    The approvals service calls it inside its transaction, after it locked the approval and
    checked the decider.

    Returns:
        The payload of the `bank_change.decided` event.

    Raises:
        Conflict: If the person cancelled the request first.
    """
    async with system_role(session):
        change = await session.get(ChangeRow, change_id, with_for_update=True)
        if change is None:  # pragma: no cover - the approval refers to it
            raise NotFound("The bank-account change no longer exists.")
        employee = await session.get(Employee, change.employee_id)
        if employee is None:  # pragma: no cover - a foreign key guarantees it
            raise NotFound("There is no such person.")
    if change.status is not BankChangeStatus.PENDING:
        raise Conflict("The person cancelled the request.")
    async with system_role(session):
        change.status = BankChangeStatus.APPROVED if approved else BankChangeStatus.REJECTED
        change.decided_at = session_clock(session).now()
        previous = await _write_account(session, change) if approved else None
    await audit.record(
        session,
        action=f"bank_change.{change.status}",
        entity_type="bank_change",
        entity_id=change.id,
        before={"status": BankChangeStatus.PENDING},
        after={"status": change.status},
    )
    if approved:
        await audit.record(
            session,
            action="employee.bank_changed",
            entity_type="employee",
            entity_id=change.employee_id,
            before={"bank_masked": previous},
            after={"bank_masked": change.account_masked},
        )
    return _payload(change, employee) | {"decision": change.status, "note": note}


async def _write_account(session: AsyncSession, change: ChangeRow) -> str | None:
    """Put the new masked number on the private record; return the one it replaces."""
    private = await session.get(PrivateRow, change.employee_id, with_for_update=True)
    if private is None:
        session.add(
            PrivateRow(
                employee_id=change.employee_id,
                personal_email=None,
                phone=None,
                dob=None,
                address=None,
                emergency=None,
                bank_masked=change.account_masked,
                pan_masked=None,
            )
        )
        return None
    previous = private.bank_masked
    private.bank_masked = change.account_masked
    return previous


# Reading


async def to_changes(session: AsyncSession, rows: Sequence[ChangeRow]) -> list[BankChangeRequest]:
    """Return the response bodies of requests; who decided each comes from its approval."""
    deciders = await _deciders(session, [row.id for row in rows])
    refs = await user_refs(session, deciders.values())
    return [
        BankChangeRequest(
            id=row.id,
            employee_id=row.employee_id,
            account_masked=row.account_masked,
            reason=row.reason,
            status=row.status,
            decided_by=ref_of(refs, deciders.get(row.id)),
            decided_at=row.decided_at,
            created_at=row.created_at,
            version=row.version,
        )
        for row in rows
    ]


async def _deciders(
    session: AsyncSession, change_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Return who approved or rejected each request; a cancelled one has no decider."""
    if not change_ids:
        return {}
    rows = await session.execute(
        select(Approval.subject_id, Approval.decided_by).where(
            Approval.subject_type == SubjectType.BANK_CHANGE,
            Approval.subject_id.in_(change_ids),
            Approval.status.in_(DECIDED),
            Approval.decided_by.is_not(None),
        )
    )
    return {subject_id: decided_by for subject_id, decided_by in rows if decided_by is not None}


# Routes


@router.post(
    "",
    name="request_bank_change",
    status_code=HTTPStatus.CREATED,
    response_model=BankChangeRequest,
)
async def request_bank_change(
    body: BankChangeCreate,
    principal: CurrentPrincipal,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> BankChangeRequest | JSONResponse:
    """Ask to be paid into another account; HR decides (409 while another request waits)."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    change = await request_change(session, principal, body)
    await idempotency.save(session, HTTPStatus.CREATED, change)
    set_etag(response, change.version)
    return change


@router.get("", name="list_my_bank_changes")
async def list_my_bank_changes(
    principal: CurrentPrincipal, session: SessionDep
) -> list[BankChangeRequest]:
    """List your bank-account change requests, newest first."""
    return await list_own(session, principal)


@router.post("/{change_id}/cancel", name="cancel_bank_change")
async def cancel_bank_change(
    change_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, response: Response
) -> BankChangeRequest:
    """Cancel your request while it waits for HR."""
    change = await cancel_change(session, principal, change_id)
    set_etag(response, change.version)
    return change
