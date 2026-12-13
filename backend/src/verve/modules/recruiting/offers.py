"""Offers: from a draft to sent, then accepted, declined or withdrawn.

An offer carries pay, so only HR handles offers (row-level security shows them to HR and the
system only). HR drafts one for an application at Offer, from a template whose merge fields take
the offer's terms; the letter is rendered again while the offer is a draft and frozen when it is
sent. HR records the candidate's answer. An application has at most one live offer (draft, sent
or accepted); a declined or withdrawn one makes room for the next, and the hire turns an accepted
one into an employee. Pay never enters the audit log's before or after.

A step the offer's state does not allow answers 409 `offer-state`; the database's offer guard
refuses the same steps, and any change of a sent offer's terms, for raw SQL too.
"""

import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, violated_constraint
from verve.core.errors import ApplicationStageConflict, NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_uuid, page_of
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.org.cards import CURRENT_STATUSES, full_name
from verve.modules.org.grades import check_grade
from verve.modules.org.models import Department, Employee, EmploymentType, Location
from verve.modules.payroll.users import ref_of, user_refs
from verve.modules.recruiting.access import (
    NO_SUCH_OFFER,
    live_offer,
)
from verve.modules.recruiting.cards import department_refs, location_refs, manager_refs
from verve.modules.recruiting.errors import (
    GradeBandInvalid,
    OfferExists,
    OfferNotAccepted,
    OfferState,
    OfferTemplateInvalid,
)
from verve.modules.recruiting.letters import LetterFields, render_letter
from verve.modules.recruiting.models import (
    ApplicationRow,
    ApplicationStage,
    CandidateRow,
    OfferRow,
    OfferStatus,
    OfferTemplateRow,
    RequisitionRow,
)
from verve.modules.recruiting.schemas import (
    Offer,
    OfferCreate,
    OfferDecline,
    OfferTemplate,
    OfferUpdate,
    OfferWithdraw,
)

OFFER_AGGREGATE: Final = "offer"
OFFERS_LISTING: Final = "offers"
LIVE_OFFER_CONSTRAINT: Final = "uq_offers_application_id_live"
CURRENCY: Final = "INR"
# The terms a draft may change; the database freezes them once the offer is sent.
TERMS: Final = (
    "template_id",
    "title",
    "grade",
    "department_id",
    "location_id",
    "manager_id",
    "employment_type",
    "start_date",
    "annual_ctc",
    "expires_on",
)
# What the audit log may say of an offer: never its pay, which the letter states too.
AUDITED: Final = tuple(term for term in TERMS if term != "annual_ctc")
STATE_WORDS: Final = {
    OfferStatus.DRAFT: "a draft",
    OfferStatus.SENT: "sent",
    OfferStatus.ACCEPTED: "accepted",
    OfferStatus.DECLINED: "declined",
    OfferStatus.WITHDRAWN: "withdrawn",
}


def state_detail(offer: OfferRow, verb: str) -> str:
    """Return why an offer in its state cannot be `verb`."""
    return f"The offer is {STATE_WORDS[offer.status]}, so it cannot be {verb}."


# Reading


async def accepted_offer(session: AsyncSession, application_id: uuid.UUID) -> OfferRow:
    """Return the application's accepted offer; 409 `offer-not-accepted` when it has none.

    Args:
        session: An HR session (only HR reads offers).
        application_id: The application.

    Raises:
        OfferNotAccepted: If the application has no accepted offer.
    """
    offer = await session.scalar(
        select(OfferRow).where(
            OfferRow.application_id == application_id, OfferRow.status == OfferStatus.ACCEPTED
        )
    )
    if offer is None:
        raise OfferNotAccepted("The application has no accepted offer.")
    return offer


async def list_offer_templates(session: AsyncSession) -> list[OfferTemplate]:
    """Return the active offer letter templates, by name."""
    rows = await session.scalars(
        select(OfferTemplateRow)
        .where(OfferTemplateRow.active)
        .order_by(OfferTemplateRow.name, OfferTemplateRow.id)
    )
    return [
        OfferTemplate(
            id=row.id,
            name=row.name,
            employment_type=row.employment_type,
            body_md=row.body_md,
            active=row.active,
        )
        for row in rows
    ]


async def list_offers(
    session: AsyncSession,
    *,
    application_id: uuid.UUID | None,
    status: OfferStatus | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[Offer], str | None]:
    """Return one page of offers, newest first.

    Returns:
        The page and the cursor of the next one.
    """
    query = select(OfferRow)
    if application_id is not None:
        query = query.where(OfferRow.application_id == application_id)
    if status is not None:
        query = query.where(OfferRow.status == status)
    if cursor is not None:
        (after,) = decode_cursor(cursor, OFFERS_LISTING, (key_uuid,))
        query = query.where(OfferRow.id < after)
    rows = (await session.scalars(query.order_by(OfferRow.id.desc()).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, OFFERS_LISTING, lambda row: (str(row.id),))
    return await to_offers(session, page), next_cursor


async def get_offer(session: AsyncSession, offer_id: uuid.UUID) -> Offer:
    """Return an offer.

    Raises:
        NotFound: If there is no such offer.
    """
    offer = await _offer(session, offer_id)
    return (await to_offers(session, [offer]))[0]


async def _offer(
    session: AsyncSession, offer_id: uuid.UUID, *, for_update: bool = False
) -> OfferRow:
    offer = await session.get(OfferRow, offer_id, with_for_update=for_update)
    if offer is None:
        raise NotFound(NO_SUCH_OFFER)
    return offer


# Drafting


async def create_offer(
    session: AsyncSession, principal: Principal, body: OfferCreate, *, company_name: str
) -> Offer:
    """Draft an offer for an application at Offer, its letter rendered from the template.

    The terms the request leaves out come from the requisition: its title, department, office,
    type of employment, the lowest grade of its band, and its hiring manager as the manager.

    Args:
        session: An HR session.
        principal: The caller.
        body: The offer.
        company_name: The company's name, for the letter.

    Returns:
        The draft, with its letter.

    Raises:
        ValidationFailed: If the application, department, office or manager does not exist, the
            grade is missing, or a date is in the past or out of order.
        ApplicationStageConflict: If the application is not at Offer.
        OfferExists: If it has a live offer.
        OfferTemplateInvalid: If the template is not active, is for another type of employment,
            or names a field the letter cannot fill.
        UnknownGrade: If the grade is not on the ladder.
        GradeBandInvalid: If the grade is outside the requisition's band.
    """
    application = await session.get(ApplicationRow, body.application_id, with_for_update=True)
    if application is None:
        raise ValidationFailed.for_field("/body/application_id", "There is no such application.")
    if application.stage is not ApplicationStage.OFFER:
        raise ApplicationStageConflict("Offers are made to applications at Offer.")
    if await live_offer(session, application.id) is not None:
        raise OfferExists("The application already has a live offer.")
    requisition = await _requisition(session, application)
    given = body.model_dump(include=set(TERMS), exclude_unset=True)
    # A term left out (or null) takes the requisition's; a null manager means nobody.
    terms = _defaults(requisition) | {
        term: value for term, value in given.items() if value is not None or term == "manager_id"
    }
    offer = OfferRow(
        application_id=application.id,
        requisition_id=application.requisition_id,
        status=OfferStatus.DRAFT,
        currency=CURRENCY,
        letter_md="",
        sent_at=None,
        sent_by=None,
        decided_at=None,
        decided_by=None,
        decline_reason=None,
        decline_note=None,
        withdraw_reason=None,
        created_by=principal.user_id,
        **terms,
    )
    await _check_terms(session, offer, requisition)
    offer.letter_md = await _letter(session, offer, application, company_name)
    try:
        async with session.begin_nested():
            session.add(offer)
    except IntegrityError as exc:
        # Two drafts for one application at the same moment: the second one loses.
        if violated_constraint(exc) == LIVE_OFFER_CONSTRAINT:
            raise OfferExists("The application already has a live offer.") from exc
        raise
    await audit.record(
        session,
        action="offer.created",
        entity_type="offer",
        entity_id=offer.id,
        after={"status": offer.status, "application_id": offer.application_id} | _audited(offer),
    )
    return (await to_offers(session, [offer]))[0]


async def update_offer(  # noqa: PLR0913 - the change, its version and the letter's wording
    session: AsyncSession,
    principal: Principal,
    offer_id: uuid.UUID,
    body: OfferUpdate,
    expected: frozenset[int],
    *,
    company_name: str,
) -> Offer:
    """Change a draft's terms; its letter is rendered again.

    Raises:
        NotFound: If there is no such offer.
        PreconditionFailed: If it changed since the caller read it.
        OfferState: If it is not a draft.
        ValidationFailed, OfferTemplateInvalid, UnknownGrade, GradeBandInvalid: As for a new
            offer.
    """
    del principal  # only HR reaches this route, and HR sees every offer
    offer = await _offer(session, offer_id, for_update=True)
    check_version(expected, offer.version)
    if offer.status is not OfferStatus.DRAFT:
        raise OfferState(state_detail(offer, "changed"))
    application = await session.get(ApplicationRow, offer.application_id)
    if application is None:  # pragma: no cover - a foreign key guarantees it
        raise NotFound(NO_SUCH_OFFER)
    requisition = await _requisition(session, application)
    before = _audited(offer)
    pay = offer.annual_ctc
    # One change, one version: the checks read other rows, and must not flush halfway.
    with session.no_autoflush:
        for field, value in body.model_dump(exclude_unset=True).items():
            setattr(offer, field, value)
        await _check_terms(session, offer, requisition)
        offer.letter_md = await _letter(session, offer, application, company_name)
    old, new = audit.changed_fields(before, _audited(offer))
    if offer.annual_ctc != pay:
        # The audit log says that the pay changed, never what it is.
        new["pay_changed"] = True
    if new:
        await session.flush()
        await audit.record(
            session,
            action="offer.updated",
            entity_type="offer",
            entity_id=offer.id,
            before=old,
            after=new,
        )
    return (await to_offers(session, [offer]))[0]


async def _requisition(session: AsyncSession, application: ApplicationRow) -> RequisitionRow:
    requisition = await session.get(RequisitionRow, application.requisition_id)
    if requisition is None:  # pragma: no cover - a foreign key guarantees it
        raise NotFound(NO_SUCH_OFFER)
    return requisition


def _defaults(requisition: RequisitionRow) -> dict[str, Any]:
    return {
        "title": requisition.title,
        "grade": requisition.grade_from,
        "department_id": requisition.department_id,
        "location_id": requisition.location_id,
        "manager_id": requisition.hiring_manager_id,
        "employment_type": requisition.employment_type,
    }


async def _check_terms(session: AsyncSession, offer: OfferRow, requisition: RequisitionRow) -> None:
    """Refuse terms the offer cannot have."""
    template = await session.get(OfferTemplateRow, offer.template_id)
    if template is None or not template.active:
        raise OfferTemplateInvalid.for_field("/body/template_id", "Choose an active template.")
    if template.employment_type not in (None, offer.employment_type):
        raise OfferTemplateInvalid.for_field(
            "/body/template_id",
            f"The template is for {_employment(template.employment_type)} offers.",
        )
    if await session.get(Department, offer.department_id) is None:
        raise ValidationFailed.for_field("/body/department_id", "There is no such department.")
    if await session.get(Location, offer.location_id) is None:
        raise ValidationFailed.for_field("/body/location_id", "There is no such office.")
    if offer.manager_id is not None:
        manager = await session.get(Employee, offer.manager_id)
        if manager is None or manager.status not in CURRENT_STATUSES:
            raise ValidationFailed.for_field(
                "/body/manager_id", "The manager does not exist or has left."
            )
    await _check_grade(session, offer.grade, requisition)
    _check_dates(session_clock(session).today(), offer.start_date, offer.expires_on)


async def _check_grade(
    session: AsyncSession, grade: str | None, requisition: RequisitionRow
) -> None:
    if grade is None:
        raise ValidationFailed.for_field(
            "/body/grade", "The requisition has no grade band: give the grade."
        )
    ranks = await check_grade(session, grade, "/body/grade")
    low, high = requisition.grade_from, requisition.grade_to
    if low is None or high is None or not ranks:
        return
    if not ranks.get(low, 0) <= ranks[grade] <= ranks.get(high, 0):
        raise GradeBandInvalid.for_field(
            "/body/grade", f"{grade} is outside the requisition's band, {low} to {high}."
        )


def _check_dates(today: date, start_date: date, expires_on: date) -> None:
    if start_date < today:
        raise ValidationFailed.for_field("/body/start_date", "The start date is today or later.")
    if expires_on < today:
        raise ValidationFailed.for_field("/body/expires_on", "The offer expires today or later.")
    if expires_on > start_date:
        raise ValidationFailed.for_field(
            "/body/expires_on", "The offer expires on or before the start date."
        )


async def _letter(
    session: AsyncSession, offer: OfferRow, application: ApplicationRow, company_name: str
) -> str:
    """Render the offer's letter from its template, with the candidate's and the terms' values."""
    template = await session.get(OfferTemplateRow, offer.template_id)
    candidate = await session.get(CandidateRow, application.candidate_id)
    department = await session.get(Department, offer.department_id)
    location = await session.get(Location, offer.location_id)
    manager = await session.get(Employee, offer.manager_id) if offer.manager_id else None
    if template is None or candidate is None or department is None or location is None:
        raise NotFound(NO_SUCH_OFFER)  # pragma: no cover - checked before, and foreign keys
    return render_letter(
        template.body_md,
        LetterFields(
            candidate_first_name=candidate.first_name,
            candidate_last_name=candidate.last_name,
            job_title=offer.title,
            department=department.name,
            location=f"{location.name}, {location.city}",
            employment_type=offer.employment_type,
            grade=offer.grade,
            start_date=offer.start_date,
            annual_ctc=offer.annual_ctc,
            manager_name=full_name(manager.first_name, manager.last_name) if manager else None,
            offer_expires_on=offer.expires_on,
            company_name=company_name,
        ),
    )


def _audited(offer: OfferRow) -> dict[str, Any]:
    return {term: getattr(offer, term) for term in AUDITED}


def _employment(value: EmploymentType | None) -> str:
    return "any" if value is None else value.value.replace("_", " ")


# Steps


async def send_offer(
    session: AsyncSession,
    principal: Principal,
    offer_id: uuid.UUID,
    expected: frozenset[int],
    *,
    company_name: str,
) -> Offer:
    """Send a draft to the candidate: its terms and letter are final from now on.

    Raises:
        NotFound: If there is no such offer.
        PreconditionFailed: If it changed since the caller read it.
        OfferState: If it is not a draft, or has expired.
    """
    offer = await _offer(session, offer_id, for_update=True)
    check_version(expected, offer.version)
    if offer.status is not OfferStatus.DRAFT:
        raise OfferState(state_detail(offer, "sent"))
    if offer.expires_on < session_clock(session).today():
        raise OfferState("The offer has expired: give it a later expiry date before sending it.")
    offer.status = OfferStatus.SENT
    offer.sent_at = session_clock(session).now()
    offer.sent_by = principal.user_id
    await session.flush()
    await audit.record(
        session,
        action="offer.sent",
        entity_type="offer",
        entity_id=offer.id,
        before={"status": OfferStatus.DRAFT},
        after={"status": offer.status},
    )
    await _record(
        session,
        Topic.OFFER_SENT,
        principal,
        offer,
        {"letter_md": offer.letter_md, "company_name": company_name},
    )
    return (await to_offers(session, [offer]))[0]


async def accept_offer(
    session: AsyncSession, principal: Principal, offer_id: uuid.UUID, expected: frozenset[int]
) -> Offer:
    """Record that the candidate accepted a sent offer.

    Raises:
        NotFound: If there is no such offer.
        PreconditionFailed: If it changed since the caller read it.
        OfferState: If it is not sent.
    """
    offer = await _offer(session, offer_id, for_update=True)
    check_version(expected, offer.version)
    if offer.status is not OfferStatus.SENT:
        raise OfferState(state_detail(offer, "accepted"))
    offer.status = OfferStatus.ACCEPTED
    offer.decided_at = session_clock(session).now()
    offer.decided_by = principal.user_id
    await session.flush()
    await audit.record(
        session,
        action="offer.accepted",
        entity_type="offer",
        entity_id=offer.id,
        before={"status": OfferStatus.SENT},
        after={"status": offer.status},
    )
    await _record(session, Topic.OFFER_DECIDED, principal, offer, {"decision": "accepted"})
    return (await to_offers(session, [offer]))[0]


async def decline_offer(
    session: AsyncSession,
    principal: Principal,
    offer_id: uuid.UUID,
    body: OfferDecline,
    expected: frozenset[int],
) -> Offer:
    """Record that the candidate declined a sent offer, and why.

    The application stays at Offer: HR makes another offer, or closes it.

    Raises:
        NotFound: If there is no such offer.
        PreconditionFailed: If it changed since the caller read it.
        OfferState: If it is not sent.
    """
    offer = await _offer(session, offer_id, for_update=True)
    check_version(expected, offer.version)
    if offer.status is not OfferStatus.SENT:
        raise OfferState(state_detail(offer, "declined"))
    offer.status = OfferStatus.DECLINED
    offer.decided_at = session_clock(session).now()
    offer.decided_by = principal.user_id
    offer.decline_reason = body.reason
    offer.decline_note = body.note
    # The candidate's own words stay out of the audit log; the reason is enough there.
    await session.flush()
    await audit.record(
        session,
        action="offer.declined",
        entity_type="offer",
        entity_id=offer.id,
        before={"status": OfferStatus.SENT},
        after={"status": offer.status} | {"reason": body.reason},
    )
    await _record(session, Topic.OFFER_DECIDED, principal, offer, {"decision": "declined"})
    return (await to_offers(session, [offer]))[0]


async def withdraw_offer(
    session: AsyncSession,
    principal: Principal,
    offer_id: uuid.UUID,
    body: OfferWithdraw,
    expected: frozenset[int],
) -> Offer:
    """Withdraw a draft, sent or accepted offer, until the candidate is hired.

    An accepted offer keeps when it was accepted, and by whom.

    Raises:
        NotFound: If there is no such offer.
        PreconditionFailed: If it changed since the caller read it.
        OfferState: If it is declined or withdrawn, or the candidate was hired.
    """
    offer = await _offer(session, offer_id, for_update=True)
    check_version(expected, offer.version)
    before = offer.status
    if before not in (OfferStatus.DRAFT, OfferStatus.SENT, OfferStatus.ACCEPTED):
        raise OfferState(state_detail(offer, "withdrawn"))
    application = await session.get(ApplicationRow, offer.application_id, with_for_update=True)
    if application is not None and application.stage is ApplicationStage.HIRED:
        raise OfferState("The candidate was hired: the offer stands.")
    offer.status = OfferStatus.WITHDRAWN
    offer.withdraw_reason = body.reason
    await session.flush()
    await audit.record(
        session,
        action="offer.withdrawn",
        entity_type="offer",
        entity_id=offer.id,
        before={"status": before},
        after={"status": offer.status} | {"reason": body.reason},
    )
    await _record(session, Topic.OFFER_DECIDED, principal, offer, {"decision": "withdrawn"})
    return (await to_offers(session, [offer]))[0]


async def _record(
    session: AsyncSession,
    topic: Topic,
    principal: Principal,
    offer: OfferRow,
    extra: dict[str, Any],
) -> None:
    """Record an offer event: who is told, and (for a sent offer) the candidate's email."""
    application = await session.get(ApplicationRow, offer.application_id)
    candidate = await session.get(CandidateRow, application.candidate_id) if application else None
    requisition = await session.get(RequisitionRow, offer.requisition_id)
    await record_event(
        session,
        topic,
        Aggregate(OFFER_AGGREGATE, offer.id),
        {
            "offer_id": offer.id,
            "application_id": offer.application_id,
            "requisition_id": offer.requisition_id,
            "job_title": offer.title,
            "hiring_manager_id": requisition.hiring_manager_id if requisition else None,
            "candidate_name": (
                full_name(candidate.first_name, candidate.last_name) if candidate else ""
            ),
            "candidate_email": candidate.email if candidate else None,
            "actor_id": principal.employee_id,
        }
        | extra,
    )


# Response bodies


async def to_offers(session: AsyncSession, rows: Sequence[OfferRow]) -> list[Offer]:
    """Return the response bodies of offers (HR only)."""
    if not rows:
        return []
    applications = {
        row.id: row
        for row in await session.scalars(
            select(ApplicationRow).where(ApplicationRow.id.in_({r.application_id for r in rows}))
        )
    }
    candidates = {
        row.id: row
        for row in await session.scalars(
            select(CandidateRow).where(
                CandidateRow.id.in_({a.candidate_id for a in applications.values()})
            )
        )
    }
    departments = await department_refs(session, {row.department_id for row in rows})
    locations = await location_refs(session, {row.location_id for row in rows})
    managers = await manager_refs(session, {row.manager_id for row in rows if row.manager_id})
    users = await user_refs(
        session, [user for row in rows for user in (row.sent_by, row.decided_by, row.created_by)]
    )
    today = session_clock(session).today()
    result = []
    for row in rows:
        application = applications.get(row.application_id)
        candidate = candidates.get(application.candidate_id) if application else None
        result.append(
            Offer(
                id=row.id,
                application_id=row.application_id,
                requisition_id=row.requisition_id,
                candidate_name=(
                    full_name(candidate.first_name, candidate.last_name) if candidate else ""
                ),
                template_id=row.template_id,
                status=row.status,
                title=row.title,
                grade=row.grade,
                department=departments[row.department_id],
                location=locations[row.location_id],
                manager=managers.get(row.manager_id) if row.manager_id else None,
                employment_type=row.employment_type,
                start_date=row.start_date,
                annual_ctc=row.annual_ctc,
                currency=row.currency,
                expires_on=row.expires_on,
                expired=row.status is OfferStatus.SENT and row.expires_on < today,
                letter_md=row.letter_md,
                sent_at=row.sent_at,
                sent_by=ref_of(users, row.sent_by),
                decided_at=row.decided_at,
                decided_by=ref_of(users, row.decided_by),
                decline_reason=row.decline_reason,
                decline_note=row.decline_note,
                withdraw_reason=row.withdraw_reason,
                created_by=users[row.created_by],
                created_at=row.created_at,
                version=row.version,
            )
        )
    return result
