"""Routes of the AI gateway: the AI usage card and its history, under the admin pages' prefix."""

from typing import Annotated, Final

from fastapi import APIRouter, Query

from verve.ai.llm.gateway import GatewayDep
from verve.ai.llm.usage import AiUsage, AiUsageHistory, usage_history, usage_today
from verve.core.db import SessionDep
from verve.core.permissions import Permission, require
from verve.core.security import Principal

router = APIRouter(prefix="/admin/ai-usage", tags=["admin"])

QualityReader = Annotated[Principal, require(Permission.AI_QUALITY_READ)]

DEFAULT_HISTORY_DAYS: Final = 14
# The usage log keeps 90 days of calls.
MAX_HISTORY_DAYS: Final = 90


@router.get("", name="get_ai_usage")
async def get_ai_usage(_reader: QualityReader, session: SessionDep, gateway: GatewayDep) -> AiUsage:
    """Return today's AI usage (the UTC day of the providers' limits) and the gateway's state.

    Counts come from the usage log; the minute windows and breakers are this process's.
    """
    status = gateway.status()
    return await usage_today(session, status, day=status.day)


@router.get("/history", name="get_ai_usage_history")
async def get_ai_usage_history(
    _reader: QualityReader,
    session: SessionDep,
    gateway: GatewayDep,
    days: Annotated[
        int, Query(ge=1, le=MAX_HISTORY_DAYS, description="The UTC days to count (1-90).")
    ] = DEFAULT_HISTORY_DAYS,
) -> AiUsageHistory:
    """Return each model's calls per UTC day over the last days, with its daily limits."""
    return await usage_history(session, gateway.status(), days=days)
