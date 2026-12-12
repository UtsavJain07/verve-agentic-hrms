"""Routes of review cycles, goals and key results, reviews and the 9-box (`/performance/...`).

Managing cycles needs `performance.manage` (HR), and the 9-box `performance.calibrate`
(managers, HR and admins); goals and reviews are open to everyone signed in, and the services and
row-level security decide whose. Creates accept an `Idempotency-Key`; edits need `If-Match`, and
so does moving someone who is already on the 9-box.
"""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import JSONResponse

from verve.core.context import CurrentPrincipal
from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, parse_if_match, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.performance import goals, ninebox, service
from verve.modules.performance.schemas import (
    Goal,
    GoalCreate,
    GoalScope,
    GoalUpdate,
    KeyResult,
    KeyResultCreate,
    KeyResultUpdate,
    ManagerReviewSubmit,
    NineBox,
    NineBoxPlace,
    NineBoxPlacement,
    Review,
    ReviewCycle,
    ReviewCycleCreate,
    ReviewCycleUpdate,
    ReviewScope,
    SelfReviewSubmit,
)

router = APIRouter(prefix="/performance", tags=["performance"])

CycleManager = Annotated[Principal, require(Permission.PERFORMANCE_MANAGE)]
Calibrator = Annotated[Principal, require(Permission.PERFORMANCE_CALIBRATE)]
PlacementIfMatch = Annotated[
    str | None,
    Header(
        alias="If-Match",
        description='The ETag of the placement being moved, such as "3"; required when the '
        "person is already placed.",
    ),
]


@router.get("/cycles", name="list_review_cycles")
async def list_review_cycles(
    _principal: CurrentPrincipal, session: SessionDep
) -> list[ReviewCycle]:
    """List the review cycles, the latest half first."""
    return await service.list_cycles(session)


@router.post(
    "/cycles",
    name="create_review_cycle",
    status_code=HTTPStatus.CREATED,
    response_model=ReviewCycle,
)
async def create_review_cycle(
    body: ReviewCycleCreate,
    _manager: CycleManager,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> ReviewCycle | JSONResponse:
    """Create the review cycle of a half year as a draft (HR); one per half."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    cycle = await service.create_cycle(session, body)
    await idempotency.save(session, HTTPStatus.CREATED, cycle)
    set_etag(response, cycle.version)
    return cycle


@router.patch("/cycles/{cycle_id}", name="update_review_cycle")
async def update_review_cycle(
    cycle_id: uuid.UUID,
    body: ReviewCycleUpdate,
    _manager: CycleManager,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> ReviewCycle:
    """Rename a cycle, or change a draft's due dates (HR); needs `If-Match`."""
    cycle = await service.update_cycle(session, cycle_id, body, if_match)
    set_etag(response, cycle.version)
    return cycle


@router.post("/cycles/{cycle_id}/activate", name="activate_review_cycle")
async def activate_review_cycle(
    cycle_id: uuid.UUID, _manager: CycleManager, session: SessionDep, response: Response
) -> ReviewCycle:
    """Open a draft cycle (HR): everyone working here who joined by its last day gets a review.

    Each reviewer is the person's manager at that moment; HR reviews those without one.
    """
    cycle = await service.activate_cycle(session, cycle_id)
    set_etag(response, cycle.version)
    return cycle


@router.post("/cycles/{cycle_id}/close", name="close_review_cycle")
async def close_review_cycle(
    cycle_id: uuid.UUID, _manager: CycleManager, session: SessionDep, response: Response
) -> ReviewCycle:
    """Close an active cycle (HR): it takes no more reviews."""
    cycle = await service.close_cycle(session, cycle_id)
    set_etag(response, cycle.version)
    return cycle


@router.get("/cycles/{cycle_id}/reviews", name="list_reviews")
async def list_reviews(
    cycle_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    scope: Annotated[
        ReviewScope,
        Query(
            description="`mine` (your own review), `to_write` (the manager's reviews waiting "
            "for you), `team` (your reporting subtree's) or `all` (every review you may see)."
        ),
    ] = "mine",
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[Review]:
    """List the reviews of a cycle, by the reviewee's name."""
    items, next_cursor = await service.list_reviews(
        session, principal, cycle_id, scope=scope, cursor=cursor, limit=limit
    )
    return Page[Review](items=items, next_cursor=next_cursor)


@router.get("/reviews/{review_id}", name="get_review")
async def get_review(
    review_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, response: Response
) -> Review:
    """Return one review, with its `ETag`."""
    review = await service.get_review(session, principal, review_id)
    set_etag(response, review.version)
    return review


@router.post("/reviews/{review_id}/self", name="submit_self_review")
async def submit_self_review(
    review_id: uuid.UUID,
    body: SelfReviewSubmit,
    principal: CurrentPrincipal,
    session: SessionDep,
    response: Response,
) -> Review:
    """Submit your own assessment; your reviewer (or HR) is told."""
    review = await service.submit_self_review(session, principal, review_id, body)
    set_etag(response, review.version)
    return review


@router.post("/reviews/{review_id}/manager", name="submit_manager_review")
async def submit_manager_review(
    review_id: uuid.UUID,
    body: ManagerReviewSubmit,
    principal: CurrentPrincipal,
    session: SessionDep,
    response: Response,
) -> Review:
    """Submit the reviewer's assessment, which completes the review; the reviewee is told.

    The reviewer submits it, or HR when the person has no reviewer or the reviewer has left.
    """
    review = await service.submit_manager_review(session, principal, review_id, body)
    set_etag(response, review.version)
    return review


@router.get("/goals", name="list_goals")
async def list_goals(
    principal: CurrentPrincipal,
    session: SessionDep,
    employee: Annotated[uuid.UUID | None, Query(description="Only this person's goals.")] = None,
    cycle: Annotated[uuid.UUID | None, Query(description="Only goals of this cycle.")] = None,
    scope: Annotated[
        GoalScope | None,
        Query(
            description="`mine` (the default without `employee`), `team` (your reporting "
            "subtree's) or `all` (every goal you may see)."
        ),
    ] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[Goal]:
    """List goals with their key results and progress, the soonest due first."""
    items, next_cursor = await goals.list_goals(
        session,
        principal,
        employee_id=employee,
        cycle_id=cycle,
        scope=scope,
        cursor=cursor,
        limit=limit,
    )
    return Page[Goal](items=items, next_cursor=next_cursor)


@router.post("/goals", name="create_goal", status_code=HTTPStatus.CREATED, response_model=Goal)
async def create_goal(
    body: GoalCreate,
    principal: CurrentPrincipal,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> Goal | JSONResponse:
    """Set a goal for yourself, someone in your reporting subtree, or (HR) anyone."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    goal = await goals.create_goal(session, principal, body)
    await idempotency.save(session, HTTPStatus.CREATED, goal)
    set_etag(response, goal.version)
    return goal


@router.get("/goals/{goal_id}", name="get_goal")
async def get_goal(
    goal_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, response: Response
) -> Goal:
    """Return one goal with its key results, with its `ETag`."""
    goal = await goals.get_goal(session, principal, goal_id)
    set_etag(response, goal.version)
    return goal


@router.patch("/goals/{goal_id}", name="update_goal")
async def update_goal(
    goal_id: uuid.UUID,
    body: GoalUpdate,
    principal: CurrentPrincipal,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Goal:
    """Change a goal, or mark it done or dropped; needs `If-Match`."""
    goal = await goals.update_goal(session, principal, goal_id, body, if_match)
    set_etag(response, goal.version)
    return goal


@router.post(
    "/goals/{goal_id}/key-results",
    name="create_key_result",
    status_code=HTTPStatus.CREATED,
    response_model=KeyResult,
)
async def create_key_result(
    goal_id: uuid.UUID,
    body: KeyResultCreate,
    principal: CurrentPrincipal,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> KeyResult | JSONResponse:
    """Add a key result to a goal."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    key_result = await goals.create_key_result(session, principal, goal_id, body)
    await idempotency.save(session, HTTPStatus.CREATED, key_result)
    set_etag(response, key_result.version)
    return key_result


@router.patch("/key-results/{key_result_id}", name="update_key_result")
async def update_key_result(
    key_result_id: uuid.UUID,
    body: KeyResultUpdate,
    principal: CurrentPrincipal,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> KeyResult:
    """Change a key result; a check-in sends only `current_value`. Needs `If-Match`."""
    key_result = await goals.update_key_result(session, principal, key_result_id, body, if_match)
    set_etag(response, key_result.version)
    return key_result


@router.get("/ninebox", name="get_ninebox")
async def get_ninebox(
    principal: Calibrator,
    session: SessionDep,
    cycle: Annotated[uuid.UUID, Query(description="The review cycle.")],
    department: Annotated[
        uuid.UUID | None, Query(description="Only people of this department.")
    ] = None,
) -> NineBox:
    """Return the 9-box of a cycle: your reporting subtree, or (HR and admins) everyone."""
    return await ninebox.board(session, principal, cycle, department)


@router.put("/ninebox/{cycle_id}/{employee_id}", name="place_on_ninebox")
async def place_on_ninebox(
    cycle_id: uuid.UUID,
    employee_id: uuid.UUID,
    body: NineBoxPlace,
    principal: Calibrator,
    session: SessionDep,
    response: Response,
    if_match: PlacementIfMatch = None,
) -> NineBoxPlacement:
    """Place someone on the 9-box, or move them (audited).

    Moving someone already placed needs `If-Match` with the placement's version.
    """
    expected = _placement_versions(if_match)
    placement = await ninebox.place(
        session, principal, cycle_id, employee_id, body=body, expected_versions=expected
    )
    set_etag(response, placement.version)
    return placement


def _placement_versions(if_match: str | None) -> frozenset[int] | None:
    """Return the versions `If-Match` names, or `None` when it is absent.

    As everywhere else, `*` names no particular version and counts as absent.
    """
    if if_match is None or if_match.strip() in {"", "*"}:
        return None
    return parse_if_match(if_match)
