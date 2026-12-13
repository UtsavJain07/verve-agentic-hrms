"""Routes of the hire (`/recruiting/applications/{id}/hire-preview` and `.../hire`).

Both need `compensation.write` and `recruiting.write`, and the hire also `employee.write`: HR has
all three. The hire accepts an `Idempotency-Key` and needs `If-Match` with the application's
`ETag`.
"""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse

from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.onboarding import hire
from verve.modules.onboarding.schemas import HirePreview, HireRequest, HireResult

router = APIRouter(prefix="/recruiting/applications", tags=["recruiting"])

Previewer = Annotated[
    Principal, require(Permission.COMPENSATION_WRITE, Permission.RECRUITING_WRITE)
]
Hirer = Annotated[
    Principal,
    require(Permission.COMPENSATION_WRITE, Permission.RECRUITING_WRITE, Permission.EMPLOYEE_WRITE),
]


@router.get("/{application_id}/hire-preview", name="preview_hire")
async def preview_hire(
    application_id: uuid.UUID, _previewer: Previewer, session: SessionDep
) -> HirePreview:
    """Show what hiring the candidate of an accepted offer would create (HR).

    The proposed work email is `first.last` at the hiring manager's email domain, with a number
    added while someone already has it. Refused (409) without an accepted offer, or once hired.
    """
    return await hire.preview_hire(session, application_id)


@router.post(
    "/{application_id}/hire",
    name="hire_candidate",
    status_code=HTTPStatus.CREATED,
    response_model=HireResult,
)
async def hire_candidate(
    application_id: uuid.UUID,
    body: HireRequest,
    principal: Hirer,
    if_match: IfMatchDep,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> HireResult | JSONResponse:
    """Hire the candidate of an accepted offer (HR); needs the application's `If-Match`.

    In one transaction: the employee with their user, private record and job history, the first
    pay revision from the offer, the onboarding checklist, and the application at `hired`, counted
    on its requisition. The `ETag` is the application's.
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    result = await hire.hire_candidate(session, principal, application_id, body, if_match)
    await idempotency.save(session, HTTPStatus.CREATED, result)
    set_etag(response, result.application.version)
    return result
