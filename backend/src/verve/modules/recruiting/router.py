"""Routes of recruiting (`/recruiting`): requisitions, applications, interviews and offers.

Managers work on the requisitions they hire for (`recruiting.read` and `recruiting.write`); HR and
admins also add candidates and keep their details (`recruiting.manage`) and work on every
requisition. Offers carry pay, so they are HR's (`compensation.write` too). Routes without a
permission are for everyone signed in: row-level security decides what they see, which is how a
panelist reaches the interviews they sit on. A row the caller cannot see is 404; one they see but
may not change is 403. Creates accept an `Idempotency-Key`; edits and transitions need `If-Match`.
"""

import datetime as dt
import uuid
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from verve.core.config import SettingsDep
from verve.core.context import CurrentPrincipal
from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.schemas import Email
from verve.core.security import Principal
from verve.core.storage import FileKind
from verve.modules.files.limits import RESUME_MAX_BYTES
from verve.modules.files.uploads import check_upload
from verve.modules.org.schemas import Name
from verve.modules.recruiting import (
    applications,
    interviews,
    offers,
    pipeline,
    requisitions,
    scorecards,
)
from verve.modules.recruiting.applications import CandidateIn
from verve.modules.recruiting.models import ApplicationSource, OfferStatus, RequisitionStatus
from verve.modules.recruiting.resumes import attach_resume
from verve.modules.recruiting.schemas import (
    AddedSource,
    Application,
    ApplicationCard,
    Candidate,
    CandidateUpdate,
    CoverNote,
    Interview,
    InterviewCancel,
    InterviewCreate,
    InterviewScope,
    InterviewUpdate,
    MoveRequest,
    Offer,
    OfferCreate,
    OfferDecline,
    OfferTemplate,
    OfferUpdate,
    OfferWithdraw,
    Pipeline,
    Place,
    Requisition,
    RequisitionCard,
    RequisitionClose,
    RequisitionCreate,
    RequisitionUpdate,
    Scorecard,
    ScorecardCreate,
    ScorecardSummary,
    TimelineEntry,
)

router = APIRouter(prefix="/recruiting", tags=["recruiting"])

Reader = Annotated[Principal, require(Permission.RECRUITING_READ)]
Writer = Annotated[Principal, require(Permission.RECRUITING_WRITE)]
Curator = Annotated[Principal, require(Permission.RECRUITING_MANAGE)]
# Offers carry pay: only HR holds both.
OfferDesk = Annotated[
    Principal, require(Permission.COMPENSATION_WRITE, Permission.RECRUITING_WRITE)
]


RESUME_KINDS: Final = frozenset({FileKind.PDF, FileKind.DOCX})


class _AddedApplication(BaseModel):
    """What an added application's `Idempotency-Key` stands for: its fields and resume."""

    requisition_id: uuid.UUID
    first_name: str
    last_name: str
    email: str
    source: str
    location: str | None
    referred_by: uuid.UUID | None
    cover_note: str | None
    resume_sha256: str | None


@router.get("/requisitions", name="list_requisitions")
async def list_requisitions(
    principal: Reader,
    session: SessionDep,
    status: Annotated[
        RequisitionStatus | None, Query(description="Only the requisitions in this status.")
    ] = None,
    department_id: Annotated[
        uuid.UUID | None, Query(description="Only the requisitions of this department.")
    ] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[RequisitionCard]:
    """List requisitions with counts per stage: all for HR and admins, else those you hire for."""
    items, next_cursor = await requisitions.list_requisitions(
        session,
        principal,
        status=status,
        department_id=department_id,
        cursor=cursor,
        limit=limit,
    )
    return Page[RequisitionCard](items=items, next_cursor=next_cursor)


@router.post(
    "/requisitions",
    name="create_requisition",
    status_code=HTTPStatus.CREATED,
    response_model=Requisition,
)
async def create_requisition(
    body: RequisitionCreate,
    principal: Writer,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> Requisition | JSONResponse:
    """Draft a requisition; a manager drafts one only with themselves as the hiring manager."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    requisition = await requisitions.create_requisition(session, principal, body)
    await idempotency.save(session, HTTPStatus.CREATED, requisition)
    set_etag(response, requisition.version)
    return requisition


@router.get("/requisitions/{requisition_id}", name="get_requisition")
async def get_requisition(
    requisition_id: uuid.UUID, principal: Reader, session: SessionDep, response: Response
) -> Requisition:
    """Return a requisition with what you may do to it, and its `ETag`."""
    requisition = await requisitions.get_requisition(session, principal, requisition_id)
    set_etag(response, requisition.version)
    return requisition


@router.patch("/requisitions/{requisition_id}", name="update_requisition")
async def update_requisition(
    requisition_id: uuid.UUID,
    body: RequisitionUpdate,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Requisition:
    """Change a requisition: its hiring manager while it is a draft, HR and admins until closed."""
    requisition = await requisitions.update_requisition(
        session, principal, requisition_id, body, if_match
    )
    set_etag(response, requisition.version)
    return requisition


@router.delete(
    "/requisitions/{requisition_id}",
    name="delete_requisition",
    status_code=HTTPStatus.NO_CONTENT,
)
async def delete_requisition(
    requisition_id: uuid.UUID, principal: Writer, if_match: IfMatchDep, session: SessionDep
) -> None:
    """Delete a draft requisition."""
    await requisitions.delete_requisition(session, principal, requisition_id, if_match)


@router.post("/requisitions/{requisition_id}/submit", name="submit_requisition")
async def submit_requisition(
    requisition_id: uuid.UUID,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Requisition:
    """Send a draft to HR for approval; it opens when HR approves it in the approvals inbox."""
    requisition = await requisitions.submit_requisition(
        session, principal, requisition_id, if_match
    )
    set_etag(response, requisition.version)
    return requisition


@router.post("/requisitions/{requisition_id}/withdraw", name="withdraw_requisition")
async def withdraw_requisition(
    requisition_id: uuid.UUID,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Requisition:
    """Take a requisition back from HR's approval; it is a draft again."""
    requisition = await requisitions.withdraw_requisition(
        session, principal, requisition_id, if_match
    )
    set_etag(response, requisition.version)
    return requisition


@router.post("/requisitions/{requisition_id}/hold", name="hold_requisition")
async def hold_requisition(
    requisition_id: uuid.UUID,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Requisition:
    """Put an open requisition on hold: it leaves the careers page and takes no applications."""
    requisition = await requisitions.hold_requisition(session, principal, requisition_id, if_match)
    set_etag(response, requisition.version)
    return requisition


@router.post("/requisitions/{requisition_id}/reopen", name="reopen_requisition")
async def reopen_requisition(
    requisition_id: uuid.UUID,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Requisition:
    """Open a requisition on hold again."""
    requisition = await requisitions.reopen_requisition(
        session, principal, requisition_id, if_match
    )
    set_etag(response, requisition.version)
    return requisition


@router.post("/requisitions/{requisition_id}/close", name="close_requisition")
async def close_requisition(
    requisition_id: uuid.UUID,
    body: RequisitionClose,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
) -> Requisition:
    """Close an open or held requisition as filled or cancelled."""
    requisition = await requisitions.close_requisition(
        session,
        principal,
        requisition_id,
        body,
        if_match,
        company_name=settings.company_name,
    )
    set_etag(response, requisition.version)
    return requisition


@router.get("/requisitions/{requisition_id}/pipeline", name="get_pipeline")
async def get_pipeline(
    requisition_id: uuid.UUID, principal: Reader, session: SessionDep
) -> Pipeline:
    """Return a requisition's board: its applications by stage, and the closed ones."""
    return await pipeline.get_pipeline(session, principal, requisition_id)


@router.post(
    "/requisitions/{requisition_id}/applications",
    name="add_application",
    status_code=HTTPStatus.CREATED,
    response_model=Application,
)
async def add_application(
    requisition_id: uuid.UUID,
    first_name: Annotated[Name, Form()],
    last_name: Annotated[Name, Form()],
    email: Annotated[Email, Form()],
    source: Annotated[AddedSource, Form()],
    principal: Curator,
    idempotency: IdempotencyDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
    location: Annotated[Place | None, Form()] = None,
    referred_by: Annotated[
        uuid.UUID | None, Form(description="The employee who referred them; referrals only.")
    ] = None,
    cover_note: Annotated[CoverNote | None, Form()] = None,
    resume: Annotated[UploadFile | None, File(description="A PDF or DOCX, up to 5 MB.")] = None,
) -> Application | JSONResponse:
    """Add a candidate's application to an open requisition, with their resume if given.

    A candidate is known by their email address: an existing one is reused as they are.
    """
    upload = None
    if resume is not None:
        upload = await check_upload(resume, allowed=RESUME_KINDS, max_bytes=RESUME_MAX_BYTES)
    candidate = CandidateIn(
        first_name=first_name, last_name=last_name, email=email, location=location
    )
    replayed = await idempotency.replay(
        session,
        _AddedApplication(
            requisition_id=requisition_id,
            first_name=candidate.first_name,
            last_name=candidate.last_name,
            email=candidate.email,
            source=source,
            location=candidate.location,
            referred_by=referred_by,
            cover_note=cover_note,
            resume_sha256=upload.sha256.hex() if upload is not None else None,
        ),
    )
    if replayed is not None:
        return replayed
    application = await applications.add_application(
        session,
        requisition_id,
        candidate,
        source=ApplicationSource(source),
        cover_note=cover_note,
        referred_by=referred_by,
        created_by=principal.user_id,
        company_name=settings.company_name,
    )
    if upload is not None:
        await attach_resume(session, application.id, upload, uploaded_by=principal.user_id)
    result = await applications.get_application(session, principal, application.id)
    await idempotency.save(session, HTTPStatus.CREATED, result)
    set_etag(response, result.version)
    return result


@router.get("/applications/{application_id}", name="get_application")
async def get_application(
    application_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    response: Response,
) -> Application:
    """Return an application you may see, with the moves you may make, and its `ETag`."""
    application = await applications.get_application(session, principal, application_id)
    set_etag(response, application.version)
    return application


@router.post("/applications/{application_id}/move", name="move_application")
async def move_application(
    application_id: uuid.UUID,
    body: MoveRequest,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
) -> ApplicationCard:
    """Move an application to another stage; closing it needs a reason."""
    card = await pipeline.move_application(
        session,
        principal,
        application_id,
        body.to_stage,
        reason=body.reason,
        note=body.note,
        expected=if_match,
        company_name=settings.company_name,
    )
    set_etag(response, card.version)
    return card


@router.get("/applications/{application_id}/timeline", name="get_application_timeline")
async def get_application_timeline(
    application_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> list[TimelineEntry]:
    """List what happened to an application, oldest first: moves, interviews, scorecards, offers."""
    return await applications.application_timeline(session, principal, application_id)


@router.patch("/candidates/{candidate_id}", name="update_candidate")
async def update_candidate(
    candidate_id: uuid.UUID,
    body: CandidateUpdate,
    principal: Curator,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Candidate:
    """Change a candidate's details; the email address must not be another candidate's."""
    candidate = await applications.update_candidate(
        session, principal, candidate_id, body, if_match
    )
    set_etag(response, candidate.version)
    return candidate


@router.get("/applications/{application_id}/interviews", name="list_application_interviews")
async def list_application_interviews(
    application_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> list[Interview]:
    """List an application's interviews you may see, earliest first."""
    return await interviews.application_interviews(session, principal, application_id)


@router.post(
    "/applications/{application_id}/interviews",
    name="schedule_interview",
    status_code=HTTPStatus.CREATED,
    response_model=Interview,
)
async def schedule_interview(
    application_id: uuid.UUID,
    body: InterviewCreate,
    principal: Writer,
    idempotency: IdempotencyDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
) -> Interview | JSONResponse:
    """Schedule an interview of an application at Screening or Interview; the panel is invited."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    interview = await interviews.schedule_interview(
        session, principal, application_id, body, company_name=settings.company_name
    )
    await idempotency.save(session, HTTPStatus.CREATED, interview)
    set_etag(response, interview.version)
    return interview


@router.get("/interviews", name="list_interviews")
async def list_interviews(
    principal: CurrentPrincipal,
    session: SessionDep,
    scope: Annotated[
        InterviewScope,
        Query(description="`mine`: those you sit on; `all` needs `recruiting.read`."),
    ] = "mine",
    from_: Annotated[
        dt.date | None, Query(alias="from", description="Only those starting on or after.")
    ] = None,
    to: Annotated[dt.date | None, Query(description="Only those starting on or before.")] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[Interview]:
    """List interviews by start, earliest first."""
    items, next_cursor = await interviews.list_interviews(
        session,
        principal,
        scope=scope,
        first_day=from_,
        last_day=to,
        cursor=cursor,
        limit=limit,
    )
    return Page[Interview](items=items, next_cursor=next_cursor)


@router.get("/interviews/{interview_id}", name="get_interview")
async def get_interview(
    interview_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, response: Response
) -> Interview:
    """Return an interview with its panel and your seat, and its `ETag`."""
    interview = await interviews.get_interview(session, principal, interview_id)
    set_etag(response, interview.version)
    return interview


@router.patch("/interviews/{interview_id}", name="reschedule_interview")
async def reschedule_interview(
    interview_id: uuid.UUID,
    body: InterviewUpdate,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
) -> Interview:
    """Move a scheduled interview, or change its mode, office or panel; the panel is told."""
    interview = await interviews.reschedule_interview(
        session, principal, interview_id, body, if_match, company_name=settings.company_name
    )
    set_etag(response, interview.version)
    return interview


@router.post("/interviews/{interview_id}/cancel", name="cancel_interview")
async def cancel_interview(
    interview_id: uuid.UUID,
    body: InterviewCancel,
    principal: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
) -> Interview:
    """Cancel a scheduled interview; the panel and the candidate are told."""
    interview = await interviews.cancel_interview(
        session, principal, interview_id, body, if_match, company_name=settings.company_name
    )
    set_etag(response, interview.version)
    return interview


@router.post(
    "/interviews/{interview_id}/scorecards",
    name="submit_scorecard",
    status_code=HTTPStatus.CREATED,
    response_model=Scorecard,
)
async def submit_scorecard(
    interview_id: uuid.UUID,
    body: ScorecardCreate,
    principal: CurrentPrincipal,
    idempotency: IdempotencyDep,
    session: SessionDep,
) -> Scorecard | JSONResponse:
    """Submit your scorecard for an interview you sit on; it is final."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    scorecard = await scorecards.submit_scorecard(session, principal, interview_id, body)
    await idempotency.save(session, HTTPStatus.CREATED, scorecard)
    return scorecard


@router.get("/applications/{application_id}/scorecards", name="list_scorecards")
async def list_scorecards(
    application_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> ScorecardSummary:
    """Return an application's scorecards you may see; others' stay hidden until you submit."""
    return await scorecards.scorecard_summary(session, principal, application_id)


@router.get("/offer-templates", name="list_offer_templates")
async def list_offer_templates(_hr: OfferDesk, session: SessionDep) -> list[OfferTemplate]:
    """List the active offer letter templates."""
    return await offers.list_offer_templates(session)


@router.get("/offers", name="list_offers")
async def list_offers(
    _hr: OfferDesk,
    session: SessionDep,
    application_id: Annotated[
        uuid.UUID | None, Query(description="Only the offers of this application.")
    ] = None,
    status: Annotated[OfferStatus | None, Query(description="Only offers in this status.")] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[Offer]:
    """List offers, newest first."""
    items, next_cursor = await offers.list_offers(
        session, application_id=application_id, status=status, cursor=cursor, limit=limit
    )
    return Page[Offer](items=items, next_cursor=next_cursor)


@router.post(
    "/offers",
    name="create_offer",
    status_code=HTTPStatus.CREATED,
    response_model=Offer,
)
async def create_offer(
    body: OfferCreate,
    principal: OfferDesk,
    idempotency: IdempotencyDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
) -> Offer | JSONResponse:
    """Draft an offer for an application at Offer, with its letter rendered from the template."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    offer = await offers.create_offer(session, principal, body, company_name=settings.company_name)
    await idempotency.save(session, HTTPStatus.CREATED, offer)
    set_etag(response, offer.version)
    return offer


@router.get("/offers/{offer_id}", name="get_offer")
async def get_offer(
    offer_id: uuid.UUID, _hr: OfferDesk, session: SessionDep, response: Response
) -> Offer:
    """Return an offer with its letter, and its `ETag`."""
    offer = await offers.get_offer(session, offer_id)
    set_etag(response, offer.version)
    return offer


@router.patch("/offers/{offer_id}", name="update_offer")
async def update_offer(
    offer_id: uuid.UUID,
    body: OfferUpdate,
    principal: OfferDesk,
    if_match: IfMatchDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
) -> Offer:
    """Change a draft offer; its letter is rendered again."""
    offer = await offers.update_offer(
        session, principal, offer_id, body, if_match, company_name=settings.company_name
    )
    set_etag(response, offer.version)
    return offer


@router.post("/offers/{offer_id}/send", name="send_offer")
async def send_offer(
    offer_id: uuid.UUID,
    principal: OfferDesk,
    if_match: IfMatchDep,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
) -> Offer:
    """Send a draft offer to the candidate; its terms and letter are final from then on."""
    offer = await offers.send_offer(
        session, principal, offer_id, if_match, company_name=settings.company_name
    )
    set_etag(response, offer.version)
    return offer


@router.post("/offers/{offer_id}/accept", name="accept_offer")
async def accept_offer(
    offer_id: uuid.UUID,
    principal: OfferDesk,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Offer:
    """Record that the candidate accepted a sent offer."""
    offer = await offers.accept_offer(session, principal, offer_id, if_match)
    set_etag(response, offer.version)
    return offer


@router.post("/offers/{offer_id}/decline", name="decline_offer")
async def decline_offer(
    offer_id: uuid.UUID,
    body: OfferDecline,
    principal: OfferDesk,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Offer:
    """Record that the candidate declined a sent offer, and why."""
    offer = await offers.decline_offer(session, principal, offer_id, body, if_match)
    set_etag(response, offer.version)
    return offer


@router.post("/offers/{offer_id}/withdraw", name="withdraw_offer")
async def withdraw_offer(
    offer_id: uuid.UUID,
    body: OfferWithdraw,
    principal: OfferDesk,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Offer:
    """Withdraw a draft, sent or accepted offer before the hire."""
    offer = await offers.withdraw_offer(session, principal, offer_id, body, if_match)
    set_etag(response, offer.version)
    return offer
