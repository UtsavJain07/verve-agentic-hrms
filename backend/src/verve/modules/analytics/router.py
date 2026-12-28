"""Routes of Ask your data (`/analytics`): managers, HR and admins (`analytics.query`).

A question is answered from the analytics views, which show each person only the rows their
role and reporting line allow: a manager's subtree, everyone for HR and admins, payroll cost
for HR alone. Asking calls a model, so it is rate limited, holds a place of the AI bulkhead,
and keeps its records through the AI requests' own pool (the SQL still runs on the analytics
connections). Pins keep an answer's SQL and chart on the Command Center and run it again, for
whoever views it, each time.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Response

from verve.ai.analytics.answer import AnalyticsDeps
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.llm import GatewayDep
from verve.core.bulkhead import AiKind, ai_slot
from verve.core.clock import ClockDep
from verve.core.context import ContextDep
from verve.core.db import AiSessionsDep, AnalyticsSessionsDep, SessionDep, SessionFactoryDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.ratelimit import Limit, RateLimiterDep
from verve.core.security import Principal
from verve.modules.analytics import pins, service
from verve.modules.analytics.schemas import (
    AnalyticsAnswer,
    AnalyticsCatalogue,
    AnalyticsDashboards,
    AnalyticsPin,
    AnalyticsPinCreate,
    AnalyticsQuestion,
    AnalyticsQuestionSummary,
)

ASK_LIMIT: Final = 30
LIMIT_WINDOW: Final = timedelta(hours=1)

router = APIRouter(prefix="/analytics", tags=["analytics"])

Analyst = Annotated[Principal, require(Permission.ANALYTICS_QUERY)]


async def _asker(principal: Analyst, limiter: RateLimiterDep) -> Principal:
    """Admit analysts within their question limit."""
    await limiter.check(
        Limit("analytics:ask:user", str(principal.user_id), ASK_LIMIT, LIMIT_WINDOW)
    )
    return principal


Asker = Annotated[Principal, Depends(_asker)]


def _deps(
    sessions: SessionFactoryDep,
    analytics_sessions: AnalyticsSessionsDep,
    gateway: GatewayDep,
    clock: ClockDep,
) -> AnalyticsDeps:
    """What answering a question needs: both session factories, the gateway and the clock."""
    return AnalyticsDeps(
        sessions=sessions,
        analytics_sessions=analytics_sessions,
        gateway=gateway,
        clock=clock,
        catalogue=Catalogue.load(),
    )


Deps = Annotated[AnalyticsDeps, Depends(_deps)]


def _ask_deps(
    sessions: AiSessionsDep,
    analytics_sessions: AnalyticsSessionsDep,
    gateway: GatewayDep,
    clock: ClockDep,
) -> AnalyticsDeps:
    """What answering a question needs, its records kept through the AI requests' pool."""
    return _deps(sessions, analytics_sessions, gateway, clock)


AskDeps = Annotated[AnalyticsDeps, Depends(_ask_deps)]
# A place of the AI bulkhead, taken after the asker's permission and limit are checked.
AskSlot = Annotated[None, ai_slot(AiKind.ANALYTICS)]


@router.get("/catalogue", name="get_analytics_catalogue")
async def get_analytics_catalogue(principal: Analyst) -> AnalyticsCatalogue:
    """Return the views you may ask about, with their columns and example questions."""
    return service.catalogue_for(Catalogue.load(), principal)


@router.get("/dashboards", name="get_analytics_dashboards")
async def get_analytics_dashboards(
    _principal: Analyst,
    context: ContextDep,
    analytics_sessions: AnalyticsSessionsDep,
    clock: ClockDep,
) -> AnalyticsDashboards:
    """Return the prebuilt dashboards you may see, with their data (no model is called)."""
    return await service.dashboards(analytics_sessions, Catalogue.load(), clock, context)


@router.post("/questions", name="ask_analytics_question")
async def ask_analytics_question(
    _principal: Asker,
    _slot: AskSlot,
    body: AnalyticsQuestion,
    context: ContextDep,
    deps: AskDeps,
) -> AnalyticsAnswer:
    """Answer a question from the analytics views, with the SQL, a chart and the rows.

    At most 30 questions an hour (429 with `Retry-After`). A question refused before any SQL
    is drafted is 422 `question-refused`; SQL rejected or failed twice is 422 `sql-rejected` or
    `sql-failed`; one that runs longer than 3 seconds is 422 `sql-timeout`; while the model is
    paused, 503 `service-unavailable` (the dashboards still work).
    """
    return await service.ask(deps, context, body.question)


@router.get("/questions", name="list_analytics_questions")
async def list_analytics_questions(
    principal: Analyst,
    session: SessionDep,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[AnalyticsQuestionSummary]:
    """List the questions you asked, newest first."""
    items, next_cursor = await service.questions(session, principal, cursor=cursor, limit=limit)
    return Page(items=items, next_cursor=next_cursor)


@router.get("/pins", name="list_analytics_pins")
async def list_analytics_pins(principal: Analyst, deps: Deps) -> list[AnalyticsPin]:
    """Return your pinned answers, each run again for you."""
    return await pins.list_with_results(deps, principal)


@router.post(
    "/pins",
    name="create_analytics_pin",
    status_code=HTTPStatus.CREATED,
    responses={HTTPStatus.OK: {"model": AnalyticsPin, "description": "Already pinned."}},
)
async def create_analytics_pin(
    principal: Analyst, body: AnalyticsPinCreate, session: SessionDep, response: Response
) -> AnalyticsPin:
    """Pin one of your answers to the Command Center; at most eight pins (409 `pin-limit`)."""
    pinned, created = await pins.pin(session, principal, body.query_id)
    if not created:
        response.status_code = HTTPStatus.OK
    return pinned


@router.delete("/pins/{pin_id}", name="delete_analytics_pin", status_code=HTTPStatus.NO_CONTENT)
async def delete_analytics_pin(pin_id: uuid.UUID, principal: Analyst, session: SessionDep) -> None:
    """Unpin one of your answers."""
    await pins.unpin(session, principal, pin_id)
