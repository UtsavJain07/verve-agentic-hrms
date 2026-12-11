"""Routes of attendance and holidays.

Everyone may clock in and out and see their own month (`attendance.mark`); managers also see
their reporting subtree, and HR and admins everyone. Corrections of a day go to an approver.
Holidays are public to every signed-in user.
"""

import uuid
from datetime import date
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from verve.core.db import SessionDep
from verve.core.idempotency import IdempotencyDep
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.time import service
from verve.modules.time.models import RegularisationStatus
from verve.modules.time.schemas import (
    AttendanceDay,
    AttendanceMonth,
    ClockRequest,
    Holiday,
    Regularisation,
    RegularisationCreate,
    TeamBoard,
)

router = APIRouter(tags=["attendance"])
holidays_router = APIRouter(tags=["holidays"])

Marker = Annotated[Principal, require(Permission.ATTENDANCE_MARK)]
Reader = Annotated[Principal, require(Permission.DIRECTORY_READ)]


@router.post("/attendance/clock", name="clock_attendance")
async def clock_attendance(
    body: ClockRequest, principal: Marker, session: SessionDep
) -> AttendanceDay:
    """Clock in or out for today; a second clock-in or a clock-out without one is a conflict."""
    return await service.clock(session, principal, body)


@router.get("/attendance", name="get_attendance")
async def get_attendance(
    principal: Marker,
    session: SessionDep,
    employee: Annotated[
        uuid.UUID | None, Query(description="Whose attendance; yours when left out.")
    ] = None,
    start: Annotated[
        date | None, Query(alias="from", description="The first day; this month's first.")
    ] = None,
    end: Annotated[
        date | None, Query(alias="to", description="The last day; the first day's month end.")
    ] = None,
) -> AttendanceMonth:
    """Return someone's attendance day by day, with days without a record derived."""
    return await service.month_view(session, principal, employee, start, end)


@router.get("/attendance/team", name="get_team_attendance")
async def get_team_attendance(
    principal: Marker,
    session: SessionDep,
    day: Annotated[
        date | None, Query(alias="date", description="The day; today by default.")
    ] = None,
    manager: Annotated[
        uuid.UUID | None, Query(description="Whose team; yours when left out.")
    ] = None,
) -> TeamBoard:
    """Return a manager's direct reports and their attendance on one day."""
    return await service.team_board(session, principal, day, manager)


@router.post(
    "/attendance/regularisations",
    name="create_regularisation",
    status_code=HTTPStatus.CREATED,
    response_model=Regularisation,
)
async def create_regularisation(
    body: RegularisationCreate,
    principal: Marker,
    session: SessionDep,
    idempotency: IdempotencyDep,
) -> Regularisation | JSONResponse:
    """Ask for a correction of one of your days; your approver decides it."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    regularisation = await service.request_regularisation(session, principal, body)
    await idempotency.save(session, HTTPStatus.CREATED, regularisation)
    return regularisation


@router.get("/attendance/regularisations", name="list_regularisations")
async def list_regularisations(
    principal: Marker,
    session: SessionDep,
    employee: Annotated[uuid.UUID | None, Query(description="Whose; yours when left out.")] = None,
    status: RegularisationStatus | None = None,
) -> list[Regularisation]:
    """List someone's corrections, newest first (the latest 100)."""
    return await service.list_regularisations(session, principal, employee, status)


@router.post("/attendance/regularisations/{regularisation_id}/cancel", name="cancel_regularisation")
async def cancel_regularisation(
    regularisation_id: uuid.UUID, principal: Marker, session: SessionDep
) -> Regularisation:
    """Withdraw your correction while it still waits for a decision."""
    return await service.cancel_regularisation(session, principal, regularisation_id)


@holidays_router.get("/holidays", name="list_holidays")
async def list_holidays(
    principal: Reader,
    session: SessionDep,
    location: Annotated[
        uuid.UUID | None, Query(description="The office; yours when left out.")
    ] = None,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> list[Holiday]:
    """List an office's holidays for a year, optional ones flagged."""
    return await service.list_holidays(session, principal, location, year)
