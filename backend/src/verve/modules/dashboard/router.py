"""Routes of the Command Center, under `/dashboard`."""

from typing import Annotated

from fastapi import APIRouter

from verve.core.clock import ClockDep
from verve.core.db import SessionDep
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.dashboard import service
from verve.modules.dashboard.schemas import DashboardSummary

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", name="get_dashboard_summary")
async def get_dashboard_summary(
    _reader: Annotated[Principal, require(Permission.DIRECTORY_READ)],
    session: SessionDep,
    clock: ClockDep,
) -> DashboardSummary:
    """Return headcount, the last 30 days' joiners, and people per department and office."""
    return await service.summary(session, clock.today())
