"""Routes of leave: types, balances, the ledger, requests, the calendar and who is out.

Everyone may apply (`leave.apply`): for themselves, managers also for their reporting line, HR
and admins for anyone. Leave types and balance adjustments are HR's (`leave.manage`). The team
calendar and "who is out" show only the public availability, so every signed-in user may read
them. Creates accept an `Idempotency-Key`; leave-type edits need `If-Match`.
"""

import uuid
from datetime import date
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse

from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.leave import requests, service
from verve.modules.leave.models import RequestStatus
from verve.modules.leave.schemas import (
    Absence,
    Adjustment,
    Balances,
    LeaveApplication,
    LeaveRange,
    LeaveRequest,
    LeaveType,
    LeaveTypeCreate,
    LeaveTypeUpdate,
    LedgerItem,
    Preview,
    TeamCalendar,
)

router = APIRouter(tags=["leave"])
availability_router = APIRouter(tags=["leave"])

Reader = Annotated[Principal, require(Permission.DIRECTORY_READ)]
Applicant = Annotated[Principal, require(Permission.LEAVE_APPLY)]
Manager = Annotated[Principal, require(Permission.LEAVE_MANAGE)]
EmployeeQuery = Annotated[uuid.UUID | None, Query(description="Whose; yours when left out.")]
Start = Annotated[date | None, Query(alias="from", description="The first date.")]
End = Annotated[date | None, Query(alias="to", description="The last date.")]


@router.get("/leave/types", name="list_leave_types")
async def list_leave_types(_reader: Reader, session: SessionDep) -> list[LeaveType]:
    """List every leave type and its policy, by code."""
    return await service.list_types(session)


@router.post(
    "/leave/types",
    name="create_leave_type",
    status_code=HTTPStatus.CREATED,
    response_model=LeaveType,
)
async def create_leave_type(
    body: LeaveTypeCreate,
    _manager: Manager,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> LeaveType | JSONResponse:
    """Add a leave type (HR)."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    leave_type = await service.create_type(session, body)
    await idempotency.save(session, HTTPStatus.CREATED, leave_type)
    set_etag(response, leave_type.version)
    return leave_type


@router.patch("/leave/types/{leave_type_id}", name="update_leave_type")
async def update_leave_type(
    leave_type_id: uuid.UUID,
    body: LeaveTypeUpdate,
    _manager: Manager,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> LeaveType:
    """Change a leave type's policy (HR); needs `If-Match`."""
    leave_type = await service.update_type(session, leave_type_id, body, if_match)
    set_etag(response, leave_type.version)
    return leave_type


@router.get("/leave/balances", name="get_leave_balances")
async def get_leave_balances(
    principal: Applicant, session: SessionDep, employee: EmployeeQuery = None
) -> Balances:
    """Return someone's balance, pending days and this year's figures for each leave type."""
    return await service.balances(session, principal, employee)


@router.get("/leave/ledger", name="list_leave_ledger")
async def list_leave_ledger(
    principal: Applicant,
    session: SessionDep,
    employee: EmployeeQuery = None,
    leave_type: Annotated[uuid.UUID | None, Query(alias="type")] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[LedgerItem]:
    """List someone's ledger entries, newest first."""
    items, next_cursor = await service.ledger_page(
        session, principal, employee, leave_type, cursor=cursor, limit=limit
    )
    return Page[LedgerItem](items=items, next_cursor=next_cursor)


@router.post("/leave/requests/preview", name="preview_leave_request")
async def preview_leave_request(
    body: LeaveRange, principal: Applicant, session: SessionDep
) -> Preview:
    """Work out what a request would cost and whom it would affect; nothing is written."""
    return await requests.preview(session, principal, body)


@router.post(
    "/leave/requests",
    name="create_leave_request",
    status_code=HTTPStatus.CREATED,
    response_model=LeaveRequest,
)
async def create_leave_request(
    body: LeaveApplication,
    principal: Applicant,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> LeaveRequest | JSONResponse:
    """Apply for leave; the approver is told at once."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    request = await requests.request_leave(session, principal, body)
    await idempotency.save(session, HTTPStatus.CREATED, request)
    set_etag(response, request.version)
    return request


@router.get("/leave/requests", name="list_leave_requests")
async def list_leave_requests(
    principal: Applicant,
    session: SessionDep,
    employee: Annotated[uuid.UUID | None, Query(description="Only this person's.")] = None,
    status: RequestStatus | None = None,
    mine: Annotated[bool, Query(description="Only your own.")] = False,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[LeaveRequest]:
    """List the requests you may see, newest first: yours, your team's, or (HR) everyone's."""
    items, next_cursor = await requests.list_requests(
        session,
        principal,
        employee_id=employee,
        status=status,
        mine=mine,
        cursor=cursor,
        limit=limit,
    )
    return Page[LeaveRequest](items=items, next_cursor=next_cursor)


@router.get("/leave/requests/{request_id}", name="get_leave_request")
async def get_leave_request(
    request_id: uuid.UUID, _principal: Applicant, session: SessionDep, response: Response
) -> LeaveRequest:
    """Return one request, with its `ETag`."""
    request = await requests.get_request(session, request_id)
    set_etag(response, request.version)
    return request


@router.post("/leave/requests/{request_id}/cancel", name="cancel_leave_request")
async def cancel_leave_request(
    request_id: uuid.UUID, principal: Applicant, session: SessionDep, response: Response
) -> LeaveRequest:
    """Cancel a pending request, or approved leave that has not started."""
    request = await requests.cancel_request(session, principal, request_id)
    set_etag(response, request.version)
    return request


@router.post("/leave/requests/{request_id}/withdraw", name="withdraw_leave_request")
async def withdraw_leave_request(
    request_id: uuid.UUID, principal: Applicant, session: SessionDep, response: Response
) -> LeaveRequest:
    """End approved leave early: the half-days not yet taken go back to the balance."""
    request = await requests.withdraw_rest(session, principal, request_id)
    set_etag(response, request.version)
    return request


@router.post(
    "/leave/adjustments",
    name="adjust_leave_balance",
    status_code=HTTPStatus.CREATED,
    response_model=LedgerItem,
)
async def adjust_leave_balance(
    body: Adjustment,
    principal: Manager,
    session: SessionDep,
    idempotency: IdempotencyDep,
) -> LedgerItem | JSONResponse:
    """Correct someone's balance, with the reason (HR; audited)."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    entry = await service.adjust_balance(session, principal, body)
    await idempotency.save(session, HTTPStatus.CREATED, entry)
    return entry


@router.get("/leave/calendar", name="get_leave_calendar")
async def get_leave_calendar(
    principal: Reader,
    session: SessionDep,
    team: Annotated[
        uuid.UUID | None, Query(description="The manager whose team; yours when left out.")
    ] = None,
    start: Start = None,
    end: End = None,
) -> TeamCalendar:
    """Return a team's absences between two dates (this month by default; at most 92 days)."""
    return await service.team_calendar(session, principal, team, start, end)


@availability_router.get("/availability", name="list_availability")
async def list_availability(
    principal: Reader,
    session: SessionDep,
    start: Start = None,
    end: End = None,
    department: Annotated[uuid.UUID | None, Query(description="Only this department.")] = None,
) -> list[Absence]:
    """Return who is out between two dates (today by default; at most 31 days)."""
    return await service.who_is_out(session, principal, start, end, department)
