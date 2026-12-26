"""Routes of fairness audits (`/recruiting`): HR and admins only (`recruiting.manage`).

An audit re-screens a sample of a job's screened resumes with only identity swapped, in the
background, and reports how far the totals moved beyond the noise floor. Starting one calls a
model many times, so it is rate limited and accepts an `Idempotency-Key`.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from verve.core.db import SessionDep
from verve.core.idempotency import IdempotencyDep
from verve.core.permissions import Permission, require
from verve.core.ratelimit import Limit, RateLimiterDep
from verve.core.security import Principal
from verve.modules.recruiting import fairness
from verve.modules.recruiting.fairness_schemas import (
    FairnessAudit,
    FairnessAuditRequest,
    FairnessAuditSummary,
)

AUDIT_LIMIT: Final = 4
LIMIT_WINDOW: Final = timedelta(hours=1)

router = APIRouter(prefix="/recruiting", tags=["recruiting"])

Curator = Annotated[Principal, require(Permission.RECRUITING_MANAGE)]


async def _auditor(principal: Curator, limiter: RateLimiterDep) -> Principal:
    """Admit HR and admins within their audit limit."""
    await limiter.check(
        Limit("recruiting:fairness_audit:user", str(principal.user_id), AUDIT_LIMIT, LIMIT_WINDOW)
    )
    return principal


Auditor = Annotated[Principal, Depends(_auditor)]


@router.post(
    "/requisitions/{requisition_id}/fairness-audits",
    name="start_fairness_audit",
    status_code=HTTPStatus.ACCEPTED,
    response_model=FairnessAudit,
)
async def start_fairness_audit(
    requisition_id: uuid.UUID,
    principal: Auditor,
    session: SessionDep,
    idempotency: IdempotencyDep,
    body: FairnessAuditRequest,
) -> FairnessAudit | JSONResponse:
    """Audit a job's screenings for changes that follow identity alone, in the background.

    At most 4 audits an hour (429 with `Retry-After`).
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    started = await fairness.request_audit(session, principal, requisition_id, body)
    await idempotency.save(session, HTTPStatus.ACCEPTED, started)
    return started


@router.get("/requisitions/{requisition_id}/fairness-audits", name="list_fairness_audits")
async def list_fairness_audits(
    requisition_id: uuid.UUID, principal: Curator, session: SessionDep
) -> list[FairnessAuditSummary]:
    """Return a job's fairness audits, newest first."""
    return await fairness.list_for_requisition(session, principal, requisition_id)


@router.get("/fairness-audits/{audit_id}", name="get_fairness_audit")
async def get_fairness_audit(
    audit_id: uuid.UUID, principal: Curator, session: SessionDep
) -> FairnessAudit:
    """Return a fairness audit with its report."""
    return await fairness.get(session, principal, audit_id)
