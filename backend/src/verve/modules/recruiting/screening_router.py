"""Routes of rubrics and AI screening (`/recruiting`).

HR and admins (`recruiting.manage`) draft, write and submit a job's rubric, which HR approves,
turn blind screening on or off, and start a screening batch; hiring managers read the rubric and
the screenings of their own jobs (`recruiting.read` and row-level security). Drafting a rubric
and starting a batch call a model, so both are rate limited; a batch accepts an
`Idempotency-Key`, and rubric edits need `If-Match`. Screenings rank and flag applicants for a
person to review: no route here moves, rejects or hides an application.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse

from verve.ai.llm import GatewayDep
from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.permissions import Permission, require
from verve.core.ratelimit import Limit, RateLimiterDep
from verve.core.security import Principal
from verve.modules.recruiting import rubrics, screening
from verve.modules.recruiting.screening_schemas import (
    Rubric,
    RubricCreate,
    RubricUpdate,
    RubricView,
    Screening,
    ScreeningBatch,
    ScreeningList,
    ScreeningRequest,
    ScreeningSettings,
)

DRAFT_LIMIT: Final = 10
SCREEN_LIMIT: Final = 6
LIMIT_WINDOW: Final = timedelta(hours=1)

router = APIRouter(prefix="/recruiting", tags=["recruiting"])

Reader = Annotated[Principal, require(Permission.RECRUITING_READ)]
Curator = Annotated[Principal, require(Permission.RECRUITING_MANAGE)]


async def _drafter(principal: Curator, limiter: RateLimiterDep) -> Principal:
    """Admit HR and admins within their rubric drafting limit."""
    await limiter.check(
        Limit("recruiting:rubric_draft:user", str(principal.user_id), DRAFT_LIMIT, LIMIT_WINDOW)
    )
    return principal


async def _screener(principal: Curator, limiter: RateLimiterDep) -> Principal:
    """Admit HR and admins within their screening limit."""
    await limiter.check(
        Limit("recruiting:screen:user", str(principal.user_id), SCREEN_LIMIT, LIMIT_WINDOW)
    )
    return principal


Drafter = Annotated[Principal, Depends(_drafter)]
Screener = Annotated[Principal, Depends(_screener)]


# Rubrics


@router.get("/requisitions/{requisition_id}/rubric", name="get_rubric")
async def get_rubric(
    requisition_id: uuid.UUID, principal: Reader, session: SessionDep
) -> RubricView:
    """Return a job's rubrics: the approved one, the one in progress and the history."""
    return await rubrics.view(session, principal, requisition_id)


@router.post(
    "/requisitions/{requisition_id}/rubric/draft",
    name="draft_rubric",
    status_code=HTTPStatus.CREATED,
)
async def draft_rubric(
    requisition_id: uuid.UUID,
    principal: Drafter,
    session: SessionDep,
    gateway: GatewayDep,
    response: Response,
) -> Rubric:
    """Draft a rubric from the job's description with a model; it starts as a draft.

    At most 10 drafts an hour (429 with `Retry-After`). A model that cannot draft now is 503 or
    429: write the rubric by hand instead.
    """
    row = await rubrics.draft(session, rubrics.RubricDeps(gateway), principal, requisition_id)
    set_etag(response, row.version)
    return await rubrics.to_rubric(session, row)


@router.post(
    "/requisitions/{requisition_id}/rubric",
    name="create_rubric",
    status_code=HTTPStatus.CREATED,
)
async def create_rubric(
    requisition_id: uuid.UUID,
    principal: Curator,
    body: RubricCreate,
    session: SessionDep,
    response: Response,
) -> Rubric:
    """Write a rubric by hand; it starts as a draft."""
    row = await rubrics.create(session, principal, requisition_id, body)
    set_etag(response, row.version)
    return await rubrics.to_rubric(session, row)


@router.put("/rubrics/{rubric_id}", name="update_rubric")
async def update_rubric(
    rubric_id: uuid.UUID,
    principal: Curator,
    if_match: IfMatchDep,
    body: RubricUpdate,
    session: SessionDep,
    response: Response,
) -> Rubric:
    """Replace a draft rubric's criteria."""
    row = await rubrics.update(session, principal, rubric_id, body, if_match)
    set_etag(response, row.version)
    return await rubrics.to_rubric(session, row)


@router.post("/rubrics/{rubric_id}/submit", name="submit_rubric")
async def submit_rubric(
    rubric_id: uuid.UUID,
    principal: Curator,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Rubric:
    """Submit a draft rubric for HR's approval; it is pending until HR decides."""
    row = await rubrics.submit(session, principal, rubric_id, if_match)
    set_etag(response, row.version)
    return await rubrics.to_rubric(session, row)


# Screening


@router.put("/requisitions/{requisition_id}/screening-settings", name="update_screening_settings")
async def update_screening_settings(
    requisition_id: uuid.UUID,
    principal: Curator,
    body: ScreeningSettings,
    session: SessionDep,
) -> ScreeningSettings:
    """Turn blind screening on or off for a job; later batches and every read follow it."""
    return await screening.update_settings(session, principal, requisition_id, body)


@router.post(
    "/requisitions/{requisition_id}/screenings",
    name="start_screening",
    status_code=HTTPStatus.ACCEPTED,
    response_model=ScreeningBatch,
)
async def start_screening(
    requisition_id: uuid.UUID,
    principal: Screener,
    idempotency: IdempotencyDep,
    body: ScreeningRequest,
    session: SessionDep,
) -> ScreeningBatch | JSONResponse:
    """Screen a job's applications against its approved rubric, in the background.

    At most 6 batches an hour (429 with `Retry-After`). Of the applications named, those that can
    be screened are queued; without any, every one that can, up to 60.
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    row = await screening.request_batch(session, principal, requisition_id, body.application_ids)
    batch = await screening.to_batch(session, row)
    await idempotency.save(session, HTTPStatus.ACCEPTED, batch)
    return batch


@router.get("/requisitions/{requisition_id}/screenings", name="list_screenings")
async def list_screenings(
    requisition_id: uuid.UUID, principal: Reader, session: SessionDep
) -> ScreeningList:
    """Return a job's screenings, ranked, with its latest batch."""
    return await screening.list_for_requisition(session, principal, requisition_id)


@router.get("/screening-batches/{batch_id}", name="get_screening_batch")
async def get_screening_batch(
    batch_id: uuid.UUID, principal: Reader, session: SessionDep
) -> ScreeningBatch:
    """Return a screening batch and its progress."""
    return await screening.get_batch(session, principal, batch_id)


@router.get("/screenings/{screening_id}", name="get_screening")
async def get_screening(
    screening_id: uuid.UUID, principal: Reader, session: SessionDep
) -> Screening:
    """Return one screening with its scores, evidence and the text that was screened."""
    return await screening.get(session, principal, screening_id)


@router.get("/applications/{application_id}/screening", name="get_application_screening")
async def get_application_screening(
    application_id: uuid.UUID, principal: Reader, session: SessionDep
) -> Screening:
    """Return an application's current screening; 404 when it has none."""
    return await screening.latest_for_application(session, principal, application_id)
