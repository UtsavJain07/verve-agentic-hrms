"""Candidates and their applications: adding one, reading it, its timeline, and candidate edits.

A candidate is one person, told apart by their email address. Adding an application reuses an
existing candidate as they are (HR edits their details from the drawer), and a candidate applies
to a requisition at most once. `add_application` is the one way an application starts, for HR
and for the careers form alike.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Final

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.config import Settings
from verve.core.db import session_clock, session_ids, violated_constraint
from verve.core.errors import Conflict, NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.core.rls import system_role
from verve.core.schemas import Email
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.audit.models import AuditLog
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.identity.models import User
from verve.modules.org.cards import full_name
from verve.modules.org.models import Employee
from verve.modules.org.schemas import Name
from verve.modules.payroll.users import ref_of, user_refs
from verve.modules.recruiting.access import (
    NO_SUCH_CANDIDATE,
    NO_SUCH_REQUISITION,
    application_row,
    candidate_of,
    employee_names,
    requisition_of,
)
from verve.modules.recruiting.errors import AlreadyApplied, RequisitionState
from verve.modules.recruiting.models import (
    ApplicationMoveRow,
    ApplicationRow,
    ApplicationSource,
    ApplicationStage,
    CandidateRow,
    InterviewRow,
    InterviewStatus,
    OfferRow,
    OfferStatus,
    RejectionReason,
    RequisitionRow,
    RequisitionStatus,
    ScorecardRow,
    WithdrawalReason,
)
from verve.modules.recruiting.pipeline import allowed_moves, mover_of
from verve.modules.recruiting.schemas import (
    Application,
    ApplicationRef,
    Candidate,
    CandidateUpdate,
    Place,
    TimelineEntry,
    TimelineKind,
)

APPLICATION_AGGREGATE: Final = "application"
CANDIDATE_EMAIL_CONSTRAINT: Final = "uq_candidates_email"
ONE_APPLICATION_CONSTRAINT: Final = "uq_applications_candidate_id_requisition_id"
# The careers form and anyone who adds without a request use the configured company's name.
DEFAULT_COMPANY_NAME: Final[str] = Settings.model_fields["company_name"].default


class CandidateIn(BaseModel):
    """A candidate's details, as HR or the careers form gives them.

    Attributes:
        first_name: Their first name, 1-100 characters.
        last_name: Their last name, 1-100 characters.
        email: Their email address, trimmed and lower-cased; it tells candidates apart, so an
            existing candidate with it is reused and keeps their details.
        location: Where they live, up to 80 characters.
    """

    first_name: Name
    last_name: Name
    email: Email
    location: Place | None = None


async def add_application(  # noqa: PLR0913 - the application, and who and what it came from
    session: AsyncSession,
    requisition_id: uuid.UUID,
    candidate: CandidateIn,
    *,
    source: ApplicationSource,
    cover_note: str | None,
    referred_by: uuid.UUID | None,
    created_by: uuid.UUID | None,
    company_name: str = DEFAULT_COMPANY_NAME,
) -> ApplicationRow:
    """Add an application at `applied` to an open requisition, reusing a candidate by email.

    The caller attaches the resume, if any, in the same transaction.

    Args:
        session: HR's session, or the careers form's (`system`).
        requisition_id: The requisition.
        candidate: The candidate's details; an existing candidate with the email is reused.
        source: How the application arrived.
        cover_note: The candidate's note.
        referred_by: The employee who referred them, for a referral.
        created_by: The user who adds it; `None` for the careers form.
        company_name: The company's name, for the acknowledgement the candidate gets.

    Returns:
        The new application.

    Raises:
        NotFound: If there is no such requisition.
        RequisitionState: If it is not open.
        ValidationFailed: If `referred_by` is set for another source, or names nobody.
        AlreadyApplied: If the candidate already applied for the requisition.
    """
    requisition = await session.get(RequisitionRow, requisition_id, with_for_update=True)
    if requisition is None:
        raise NotFound(NO_SUCH_REQUISITION)
    if requisition.status is not RequisitionStatus.OPEN:
        raise RequisitionState("Applications are added only to an open requisition.")
    await _check_referrer(session, source, referred_by)
    person = await _candidate(session, candidate, created_by)
    if await session.scalar(
        select(ApplicationRow.id).where(
            ApplicationRow.candidate_id == person.id,
            ApplicationRow.requisition_id == requisition.id,
        )
    ):
        raise AlreadyApplied(_already_applied(person))
    now = session_clock(session).now()
    application = ApplicationRow(
        requisition_id=requisition.id,
        candidate_id=person.id,
        stage=ApplicationStage.APPLIED,
        stage_entered_at=now,
        source=source,
        referred_by=referred_by,
        cover_note=cover_note,
        rejection_reason=None,
        withdrawal_reason=None,
        closed_note=None,
        closed_from_stage=None,
        employee_id=None,
        hired_at=None,
        applied_at=now,
        created_by=created_by,
    )
    try:
        async with session.begin_nested():
            session.add(application)
    except IntegrityError as exc:
        # Two adds of one candidate to one job at the same moment: the second one loses.
        if violated_constraint(exc) == ONE_APPLICATION_CONSTRAINT:
            raise AlreadyApplied(_already_applied(person)) from exc
        raise
    session.add(
        ApplicationMoveRow(
            id=session_ids(session).new(),
            application_id=application.id,
            requisition_id=requisition.id,
            from_stage=None,
            to_stage=ApplicationStage.APPLIED,
            reason=None,
            note=None,
            moved_by=created_by,
            moved_at=now,
        )
    )
    await session.flush()
    await audit.record(
        session,
        action="application.created",
        entity_type="application",
        entity_id=application.id,
        after={
            "requisition_id": requisition.id,
            "candidate_id": person.id,
            "source": source,
            "stage": application.stage,
        },
    )
    await record_event(
        session,
        Topic.APPLICATION_RECEIVED,
        Aggregate(APPLICATION_AGGREGATE, application.id),
        {
            "application_id": application.id,
            "requisition_id": requisition.id,
            "job_title": requisition.title,
            "hiring_manager_id": requisition.hiring_manager_id,
            "candidate_name": full_name(person.first_name, person.last_name),
            "candidate_email": person.email,
            "source": source,
            "company_name": company_name,
        },
    )
    return application


async def _check_referrer(
    session: AsyncSession, source: ApplicationSource, referred_by: uuid.UUID | None
) -> None:
    if referred_by is None:
        return
    if source is not ApplicationSource.REFERRAL:
        raise ValidationFailed.for_field(
            "/body/referred_by", "Only a referral names who referred the candidate."
        )
    if await session.get(Employee, referred_by) is None:
        raise ValidationFailed.for_field("/body/referred_by", "There is no such employee.")


async def _candidate(
    session: AsyncSession, details: CandidateIn, created_by: uuid.UUID | None
) -> CandidateRow:
    """Return the candidate with the email, adding them when there is none."""
    found = await session.scalar(select(CandidateRow).where(CandidateRow.email == details.email))
    if found is not None:
        return found
    person = CandidateRow(
        first_name=details.first_name,
        last_name=details.last_name,
        email=details.email,
        location=details.location,
        created_by=created_by,
    )
    try:
        async with session.begin_nested():
            session.add(person)
    except IntegrityError as exc:
        # Someone added the same person a moment ago: use theirs.
        if violated_constraint(exc) != CANDIDATE_EMAIL_CONSTRAINT:
            raise
        existing = await session.scalar(
            select(CandidateRow).where(CandidateRow.email == details.email)
        )
        if existing is None:  # pragma: no cover - the conflict means the row exists
            raise
        return existing
    await audit.record(
        session,
        action="candidate.created",
        entity_type="candidate",
        entity_id=person.id,
        after={"first_name": person.first_name, "last_name": person.last_name},
    )
    return person


def _already_applied(person: CandidateRow) -> str:
    return f"{full_name(person.first_name, person.last_name)} already applied for this job."


# Reading


async def get_application(
    session: AsyncSession, principal: Principal, application_id: uuid.UUID
) -> Application:
    """Return an application the caller may see, with the moves the caller may make.

    Read in the session's own context, so it shows what the caller may see, as it is now in
    this transaction (the hire reads it right after recording the hire).

    Raises:
        NotFound: If there is no such application, or row-level security hides it.
    """
    application = await application_row(session, application_id)
    return await to_application(session, principal, application)


async def to_application(
    session: AsyncSession, principal: Principal, application: ApplicationRow
) -> Application:
    """Return the response body of an application the caller sees."""
    requisition = await requisition_of(session, application)
    candidate = await candidate_of(session, application)
    names = await employee_names(session, [application.referred_by])
    creators = await user_refs(session, [application.created_by])
    mover = await mover_of(session, principal, requisition, application.id)
    return Application(
        id=application.id,
        requisition_id=application.requisition_id,
        job_title=requisition.title,
        candidate=_to_candidate(candidate),
        stage=application.stage,
        stage_entered_at=application.stage_entered_at,
        source=application.source,
        referred_by=application.referred_by,
        referrer_name=names.get(application.referred_by) if application.referred_by else None,
        cover_note=application.cover_note,
        rejection_reason=application.rejection_reason,
        withdrawal_reason=application.withdrawal_reason,
        closed_note=application.closed_note,
        closed_from_stage=application.closed_from_stage,
        employee_id=application.employee_id,
        hired_at=application.hired_at,
        applied_at=application.applied_at,
        created_by=ref_of(creators, application.created_by),
        allowed_moves=allowed_moves(application, requisition, mover),
        other_applications=await _other_applications(session, application),
        version=application.version,
    )


async def _other_applications(
    session: AsyncSession, application: ApplicationRow
) -> list[ApplicationRef]:
    """Return the candidate's other applications the caller may see, newest first.

    Read in the caller's own context: row-level security decides which appear, so a hiring
    manager sees those of their own jobs only.
    """
    rows = await session.execute(
        select(ApplicationRow, RequisitionRow.title)
        .join(RequisitionRow, RequisitionRow.id == ApplicationRow.requisition_id)
        .where(
            ApplicationRow.candidate_id == application.candidate_id,
            ApplicationRow.id != application.id,
        )
        .order_by(ApplicationRow.applied_at.desc(), ApplicationRow.id.desc())
    )
    return [
        ApplicationRef(
            id=other.id,
            requisition_id=other.requisition_id,
            job_title=title,
            stage=other.stage,
            applied_at=other.applied_at,
        )
        for other, title in rows
    ]


def _to_candidate(row: CandidateRow) -> Candidate:
    return Candidate(
        id=row.id,
        first_name=row.first_name,
        last_name=row.last_name,
        email=row.email,
        location=row.location,
        version=row.version,
    )


async def application_timeline(
    session: AsyncSession, principal: Principal, application_id: uuid.UUID
) -> list[TimelineEntry]:
    """Return what happened to an application, oldest first, as far as the caller may see.

    Moves, interviews scheduled and cancelled, the scorecards the caller may see, and (for HR)
    the offer's steps.

    Raises:
        NotFound: If there is no such application, or row-level security hides it.
    """
    del principal  # row-level security already decides what each kind of row shows
    application = await application_row(session, application_id)
    entries = await _moves(session, application.id)
    entries += await _interviews(session, application.id)
    entries += await _scorecards(session, application.id)
    entries += await _offers(session, application.id)
    users = await user_refs(session, [user for _, user, _ in entries])
    return [
        entry.model_copy(update={"actor": ref_of(users, user)})
        for _, user, entry in sorted(entries, key=lambda item: item[0])
    ]


type _Entry = tuple[tuple[datetime, int], uuid.UUID | None, TimelineEntry]


def _entry(  # noqa: PLR0913 - one argument per field a timeline entry may have
    at: datetime,
    kind: TimelineKind,
    *,
    actor: uuid.UUID | None,
    order: int = 0,
    from_stage: ApplicationStage | None = None,
    to_stage: ApplicationStage | None = None,
    reason: str | None = None,
    note: str | None = None,
    interview_id: uuid.UUID | None = None,
    offer_id: uuid.UUID | None = None,
) -> _Entry:
    entry = TimelineEntry(
        at=at,
        kind=kind,
        actor=None,
        from_stage=from_stage,
        to_stage=to_stage,
        reason=_reason(reason),
        note=note,
        interview_id=interview_id,
        offer_id=offer_id,
    )
    return (at, order), actor, entry


def _reason(code: str | None) -> RejectionReason | WithdrawalReason | None:
    if code is None:
        return None
    if code in RejectionReason:
        return RejectionReason(code)
    return WithdrawalReason(code)


async def _moves(session: AsyncSession, application_id: uuid.UUID) -> list[_Entry]:
    rows = await session.scalars(
        select(ApplicationMoveRow)
        .where(ApplicationMoveRow.application_id == application_id)
        .order_by(ApplicationMoveRow.moved_at, ApplicationMoveRow.id)
    )
    return [
        _entry(
            row.moved_at,
            "moved",
            actor=row.moved_by,
            from_stage=row.from_stage,
            to_stage=row.to_stage,
            reason=row.reason,
            note=row.note,
        )
        for row in rows
    ]


async def _interviews(session: AsyncSession, application_id: uuid.UUID) -> list[_Entry]:
    rows = (
        await session.scalars(
            select(InterviewRow).where(InterviewRow.application_id == application_id)
        )
    ).all()
    cancellers = await _actors(
        session,
        "interview.cancelled",
        [row.id for row in rows if row.status is InterviewStatus.CANCELLED],
    )
    entries = [
        _entry(row.created_at, "interview_scheduled", actor=row.scheduled_by, interview_id=row.id)
        for row in rows
    ]
    entries += [
        _entry(
            row.updated_at,
            "interview_cancelled",
            actor=cancellers.get(row.id),
            order=1,
            note=row.cancel_reason,
            interview_id=row.id,
        )
        for row in rows
        if row.status is InterviewStatus.CANCELLED
    ]
    return entries


async def _scorecards(session: AsyncSession, application_id: uuid.UUID) -> list[_Entry]:
    rows = (
        await session.scalars(
            select(ScorecardRow).where(ScorecardRow.application_id == application_id)
        )
    ).all()
    writers = await _users_of(session, [row.interviewer_id for row in rows])
    return [
        _entry(
            row.submitted_at,
            "scorecard_submitted",
            actor=writers.get(row.interviewer_id),
            interview_id=row.interview_id,
        )
        for row in rows
    ]


async def _offers(session: AsyncSession, application_id: uuid.UUID) -> list[_Entry]:
    """The steps of the application's offers; only HR reads offers, so others get none."""
    rows = (
        await session.scalars(select(OfferRow).where(OfferRow.application_id == application_id))
    ).all()
    withdrawers = await _actors(
        session,
        "offer.withdrawn",
        [row.id for row in rows if row.status is OfferStatus.WITHDRAWN],
    )
    entries = []
    for row in rows:
        entries.append(
            _entry(row.created_at, "offer_created", actor=row.created_by, offer_id=row.id)
        )
        if row.sent_at is not None:
            entries.append(
                _entry(row.sent_at, "offer_sent", actor=row.sent_by, order=1, offer_id=row.id)
            )
        if row.decided_at is not None:
            kind: TimelineKind = (
                "offer_accepted" if row.decline_reason is None else "offer_declined"
            )
            entries.append(
                _entry(row.decided_at, kind, actor=row.decided_by, order=2, offer_id=row.id)
            )
        if row.status is OfferStatus.WITHDRAWN:
            entries.append(
                _entry(
                    row.updated_at,
                    "offer_withdrawn",
                    actor=withdrawers.get(row.id),
                    order=3,
                    note=row.withdraw_reason,
                    offer_id=row.id,
                )
            )
    return entries


async def _actors(
    session: AsyncSession, action: str, entity_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Return who took `action` on each of the given records, from the audit log.

    Read as the system: the caller already sees the record, and only who acted is read.
    """
    if not entity_ids:
        return {}
    async with system_role(session):
        rows = await session.execute(
            select(AuditLog.entity_id, AuditLog.actor_user_id).where(
                AuditLog.action == action,
                AuditLog.entity_id.in_(entity_ids),
                AuditLog.actor_user_id.is_not(None),
            )
        )
    return {entity: actor for entity, actor in rows if entity and actor}


async def _users_of(
    session: AsyncSession, employee_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Return the user of each of the given people, by employee id (users are private)."""
    if not employee_ids:
        return {}
    async with system_role(session):
        rows = await session.execute(
            select(User.employee_id, User.id).where(User.employee_id.in_(employee_ids))
        )
    return {employee: user for employee, user in rows if employee}


# Candidate edits


async def update_candidate(
    session: AsyncSession,
    principal: Principal,
    candidate_id: uuid.UUID,
    body: CandidateUpdate,
    expected: frozenset[int],
) -> Candidate:
    """Change a candidate's details; only the fields sent change.

    Raises:
        NotFound: If there is no such candidate.
        PreconditionFailed: If they changed since the caller read them.
        Conflict: If the new email address is another candidate's.
    """
    del principal  # only HR and admins reach this route, and they see every candidate
    candidate = await session.get(CandidateRow, candidate_id, with_for_update=True)
    if candidate is None:
        raise NotFound(NO_SUCH_CANDIDATE)
    check_version(expected, candidate.version)
    changes = body.model_dump(exclude_unset=True)
    email = changes.get("email")
    if email is not None and email != candidate.email:
        taken = await session.scalar(
            select(CandidateRow.id).where(
                CandidateRow.email == email, CandidateRow.id != candidate.id
            )
        )
        if taken is not None:
            raise Conflict("Another candidate has this email address.")
    before = {field: getattr(candidate, field) for field in changes}
    for field, value in changes.items():
        setattr(candidate, field, value)
    old, new = audit.changed_fields(before, changes)
    if new:
        try:
            await session.flush()
        except IntegrityError as exc:
            if violated_constraint(exc) == CANDIDATE_EMAIL_CONSTRAINT:
                raise Conflict("Another candidate has this email address.") from exc
            raise
        await audit.record(
            session,
            action="candidate.updated",
            entity_type="candidate",
            entity_id=candidate.id,
            before=old,
            after=new,
        )
    return _to_candidate(candidate)
