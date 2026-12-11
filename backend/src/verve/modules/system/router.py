"""Routes of the system module: health probes at `/health`, metadata under the API prefix."""

from http import HTTPStatus

from fastapi import APIRouter, Response

from verve.core.clock import ClockDep
from verve.core.config import SettingsDep
from verve.core.db import EngineDep
from verve.core.redis import RedisDep
from verve.modules.system import service
from verve.modules.system.schemas import LiveResponse, MetaResponse, ReadyResponse, ReadyStatus
from verve.ops.migrations import head_revision, known_revisions

health_router = APIRouter(prefix="/health", tags=["health"])
router = APIRouter(tags=["system"])


@health_router.get("/live", name="health_live")
async def health_live() -> LiveResponse:
    """Report that the process is up. Checks no dependency, so it stays cheap."""
    return service.live()


@health_router.get(
    "/ready",
    name="health_ready",
    responses={
        HTTPStatus.SERVICE_UNAVAILABLE.value: {
            "model": ReadyResponse,
            "description": "Not ready: the database or its migrations need attention.",
        }
    },
)
async def health_ready(
    response: Response, clock: ClockDep, engine: EngineDep, redis: RedisDep
) -> ReadyResponse:
    """Report whether the API can serve requests: database, migrations, Redis and jobs."""
    report = await service.check_readiness(
        database=service.EngineDatabase(engine) if engine is not None else None,
        redis=redis,
        clock=clock,
        head=head_revision(),
        known_revisions=known_revisions(),
    )
    if report.status is ReadyStatus.NOT_READY:
        response.status_code = HTTPStatus.SERVICE_UNAVAILABLE
    return report


@router.get("/meta", name="get_meta")
async def get_meta(settings: SettingsDep, clock: ClockDep) -> MetaResponse:
    """Describe the running build: version, commit, profile, LLM mode and clock."""
    return service.build_meta(settings, clock)
