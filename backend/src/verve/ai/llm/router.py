"""Routes of the AI gateway: the AI usage card, under the admin pages' prefix."""

from typing import Annotated

from fastapi import APIRouter

from verve.ai.llm.gateway import GatewayDep
from verve.ai.llm.usage import AiUsage, usage_today
from verve.core.db import SessionDep
from verve.core.permissions import Permission, require
from verve.core.security import Principal

router = APIRouter(prefix="/admin/ai-usage", tags=["admin"])

QualityReader = Annotated[Principal, require(Permission.AI_QUALITY_READ)]


@router.get("", name="get_ai_usage")
async def get_ai_usage(_reader: QualityReader, session: SessionDep, gateway: GatewayDep) -> AiUsage:
    """Return today's AI usage (the UTC day of the providers' limits) and the gateway's state.

    Counts come from the usage log; the minute windows and breakers are this process's.
    """
    status = gateway.status()
    return await usage_today(session, status, day=status.day)
