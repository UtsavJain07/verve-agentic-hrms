"""The pipeline: the stages an application moves through, its moves, and the hire's two steps.

An application moves one stage at a time, forwards and back, through `applied -> screening ->
interview -> offer`, and reaches `hired` only through the hire. From an open stage it closes as
`rejected` or `withdrawn`, with a reason of that kind, and it reopens only to the stage it was
closed from. `TABLE` holds every cell; the database's stage guard refuses the same pairs, so a
move the service refuses can never be written by hand either.

Who may make a move: the job's hiring manager, HR and admins move between the early stages and
close applications there; only HR moves a candidate to Offer and out of it, and only while no
live offer stands. Anyone else who sees the application (a panelist) may not move it (403).
Moves send no notification.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, session_ids
from verve.core.errors import ApplicationStageConflict, DomainError, Forbidden
from verve.core.etag import check_version
from verve.core.models import Base
from verve.core.rls import session_context
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.org.cards import full_name
from verve.modules.recruiting.access import (
    CLOSED_STAGES,
    LIVE_OFFER_STATUSES,
    OPEN_STAGES,
    application_row,
    candidate_of,
    initials,
    is_hr,
    live_offer,
    requisition_for,
    requisition_of,
    works_on,
)
from verve.modules.recruiting.cards import to_cards as requisition_cards
from verve.modules.recruiting.errors import (
    AlreadyHired,
    OfferLive,
    OfferNotAccepted,
    ReasonRequired,
    RequisitionFilled,
    RequisitionState,
)
from verve.modules.recruiting.interviews import cancel_scheduled_interviews
from verve.modules.recruiting.models import (
    ApplicationMoveRow,
    ApplicationRow,
    ApplicationStage,
    CandidateRow,
    ClosedReason,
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
from verve.modules.recruiting.schemas import (
    AllowedMove,
    ApplicationCard,
    ParseStatusValue,
    Pipeline,
    PipelineColumn,
)

NOT_A_MOVER: Final = "Only the job's hiring manager, HR and admins move its applications."
ONLY_HR_TO_OFFER: Final = "Only HR moves a candidate to Offer."
ONLY_HR_FROM_OFFER: Final = "Only HR moves a candidate out of Offer."
WITHDRAW_THE_OFFER: Final = "Withdraw the offer first."
CLOSED_NOTE: Final = "The application was closed."
RESUMES_TABLE: Final = "app.resumes"
BOARD_STAGES: Final = (*OPEN_STAGES, ApplicationStage.HIRED)
STAGE_ORDER: Final = (*BOARD_STAGES, *CLOSED_STAGES)
REASONS: Final[Mapping[ApplicationStage, frozenset[str]]] = {
    ApplicationStage.REJECTED: frozenset(RejectionReason),
    ApplicationStage.WITHDRAWN: frozenset(WithdrawalReason),
}
REASON_KINDS: Final = {
    ApplicationStage.REJECTED: "rejection",
    ApplicationStage.WITHDRAWN: "withdrawal",
}


class Cell(StrEnum):
    """What the transition table says about one move, from a stage to another."""

    SAME = "="
    MANAGE = "M"  # the job's hiring manager, HR or an admin
    HR = "H"  # HR only
    HR_NO_LIVE_OFFER = "H+"  # HR only, and only without a live offer
    CLOSE = "C"  # as MANAGE from applied, screening and interview; as HR_NO_LIVE_OFFER from offer
    REOPEN = "R"  # only to the stage it was closed from
    ONE_AT_A_TIME = "x1"
    HIRE_ONLY = "x2"
    HIRED_IS_FINAL = "x3"
    REOPEN_FIRST = "x4"


REFUSALS: Final = {
    Cell.ONE_AT_A_TIME: "Move one stage at a time.",
    Cell.HIRE_ONLY: "Hire from an accepted offer.",
    Cell.HIRED_IS_FINAL: "Hired is final.",
    Cell.REOPEN_FIRST: "Reopen it first.",
}
_A, _S, _I, _O, _H, _R, _W = STAGE_ORDER
# One row per stage the move starts from; the columns follow STAGE_ORDER.
_ROWS: Final = {
    _A: (Cell.SAME, Cell.MANAGE, Cell.ONE_AT_A_TIME, Cell.ONE_AT_A_TIME, Cell.HIRE_ONLY,
         Cell.CLOSE, Cell.CLOSE),
    _S: (Cell.MANAGE, Cell.SAME, Cell.MANAGE, Cell.ONE_AT_A_TIME, Cell.HIRE_ONLY,
         Cell.CLOSE, Cell.CLOSE),
    _I: (Cell.ONE_AT_A_TIME, Cell.MANAGE, Cell.SAME, Cell.HR, Cell.HIRE_ONLY,
         Cell.CLOSE, Cell.CLOSE),
    _O: (Cell.ONE_AT_A_TIME, Cell.ONE_AT_A_TIME, Cell.HR_NO_LIVE_OFFER, Cell.SAME,
         Cell.HIRE_ONLY, Cell.CLOSE, Cell.CLOSE),
    _H: (Cell.HIRED_IS_FINAL, Cell.HIRED_IS_FINAL, Cell.HIRED_IS_FINAL, Cell.HIRED_IS_FINAL,
         Cell.SAME, Cell.HIRED_IS_FINAL, Cell.HIRED_IS_FINAL),
    _R: (Cell.REOPEN, Cell.REOPEN, Cell.REOPEN, Cell.REOPEN, Cell.HIRE_ONLY, Cell.SAME,
         Cell.REOPEN_FIRST),
    _W: (Cell.REOPEN, Cell.REOPEN, Cell.REOPEN, Cell.REOPEN, Cell.HIRE_ONLY,
         Cell.REOPEN_FIRST, Cell.SAME),
}  # fmt: skip
TABLE: Final[Mapping[ApplicationStage, Mapping[ApplicationStage, Cell]]] = {
    start: dict(zip(STAGE_ORDER, row, strict=True)) for start, row in _ROWS.items()
}


@dataclass(frozen=True, slots=True)
class HireTarget:
    """What a hire works on, locked for its transaction.

    Attributes:
        application: The application, at stage offer.
        requisition: Its requisition, open and with an opening left.
        offer: The application's accepted offer.
        candidate: The candidate who is hired.
    """

    application: ApplicationRow
    requisition: RequisitionRow
    offer: OfferRow
    candidate: CandidateRow


@dataclass(frozen=True, slots=True)
class Mover:
    """Who asks for a move, and what about the application the rules weigh.

    Attributes:
        manages: Whether they are the job's hiring manager, HR or an admin.
        hr: Whether they are HR.
        live_offer: Whether the application has a live offer (known only to HR).
        accepted_offer: Whether that offer is accepted (known only to HR).
    """

    manages: bool
    hr: bool
    live_offer: bool
    accepted_offer: bool


def cell(start: ApplicationStage, target: ApplicationStage) -> Cell:
    """Return what the transition table says about a move from `start` to `target`."""
    return TABLE[start][target]


def refusal(
    application: ApplicationRow,
    requisition: RequisitionRow,
    target: ApplicationStage,
    mover: Mover,
) -> DomainError | None:
    """Return why the mover may not move an application to `target`, or `None` if they may.

    Reasons are checked by the move itself: this answers whether the move is possible at all,
    so the board offers exactly these targets.
    """
    if not mover.manages:
        return Forbidden(NOT_A_MOVER)
    found = cell(application.stage, target)
    if found is Cell.SAME:
        return None
    state = _state_refusal(requisition, found)
    if state is not None:
        return state
    if found in REFUSALS:
        return ApplicationStageConflict(REFUSALS[found])
    if found is Cell.REOPEN:
        return _reopen_refusal(application, target, mover)
    return _offer_refusal(application, found, mover)


def _state_refusal(requisition: RequisitionRow, found: Cell) -> DomainError | None:
    if requisition.status in (RequisitionStatus.DRAFT, RequisitionStatus.PENDING_APPROVAL):
        return RequisitionState("The requisition is not open.")
    if requisition.status is RequisitionStatus.CLOSED and found is not Cell.CLOSE:
        return RequisitionState(
            "The requisition is closed: its open applications can only be closed."
        )
    return None


def _offer_refusal(application: ApplicationRow, found: Cell, mover: Mover) -> DomainError | None:
    """Return why a move to or from Offer is refused: only HR, and never past a live offer."""
    from_offer = application.stage is ApplicationStage.OFFER
    hr_only = found in (Cell.HR, Cell.HR_NO_LIVE_OFFER) or (found is Cell.CLOSE and from_offer)
    if hr_only and not mover.hr:
        return Forbidden(ONLY_HR_FROM_OFFER if from_offer else ONLY_HR_TO_OFFER)
    if from_offer and mover.live_offer:
        return OfferLive(WITHDRAW_THE_OFFER)
    return None


def _reopen_refusal(
    application: ApplicationRow, target: ApplicationStage, mover: Mover
) -> DomainError | None:
    closed_from = application.closed_from_stage
    if target is not closed_from:
        where = closed_from.value if closed_from is not None else "the stage it was closed from"
        return ApplicationStageConflict(f"Reopen it to {where}, where it was closed.")
    # Whoever may move a candidate into the stage may reopen it there.
    if target is ApplicationStage.OFFER and not mover.hr:
        return Forbidden(ONLY_HR_TO_OFFER)
    return None


def allowed_moves(
    application: ApplicationRow, requisition: RequisitionRow, mover: Mover
) -> list[AllowedMove]:
    """Return the stages the mover may move an application to now, in the board's order.

    Hired is offered (`via: hire`) to HR for an application at Offer whose offer is accepted,
    while its requisition is open with an opening left: only the hire reaches it.
    """
    moves = []
    for target in STAGE_ORDER:
        if target is application.stage:
            continue
        if target is ApplicationStage.HIRED:
            if _may_hire(application, requisition, mover):
                moves.append(AllowedMove(stage=target, needs_reason=False, via="hire"))
            continue
        if refusal(application, requisition, target, mover) is None:
            moves.append(
                AllowedMove(stage=target, needs_reason=target in CLOSED_STAGES, via="move")
            )
    return moves


def _may_hire(application: ApplicationRow, requisition: RequisitionRow, mover: Mover) -> bool:
    return (
        mover.hr
        and mover.accepted_offer
        and application.stage is ApplicationStage.OFFER
        and application.employee_id is None
        and requisition.status is RequisitionStatus.OPEN
        and requisition.hired_count < requisition.openings
    )


async def mover_of(
    session: AsyncSession,
    principal: Principal,
    requisition: RequisitionRow,
    application_id: uuid.UUID,
) -> Mover:
    """Return what the move rules need to know about the caller and an application."""
    offer = await live_offer(session, application_id) if is_hr(principal) else None
    return Mover(
        manages=works_on(principal, requisition),
        hr=is_hr(principal),
        live_offer=offer is not None,
        accepted_offer=offer is not None and offer.status is OfferStatus.ACCEPTED,
    )


# Moving


async def move_application(  # noqa: PLR0913 - the move, its version and the candidate's wording
    session: AsyncSession,
    principal: Principal,
    application_id: uuid.UUID,
    target: ApplicationStage,
    *,
    reason: RejectionReason | WithdrawalReason | None,
    note: str | None,
    expected: frozenset[int],
    company_name: str,
) -> ApplicationCard:
    """Move an application to another stage.

    Args:
        session: The caller's session.
        principal: The caller.
        application_id: The application.
        target: The stage to move it to.
        reason: The reason, when it closes.
        note: A note; the reason `other` needs one.
        expected: The versions the caller read (`If-Match`).
        company_name: The company's name, for the cancellations a close sends candidates.

    Returns:
        The application's card after the move; a move to its own stage changes nothing.

    Raises:
        NotFound: If the caller may not see the application.
        Forbidden: If the caller may not make the move.
        PreconditionFailed: If it changed since the caller read it.
        ApplicationStageConflict: If the transition table refuses the move.
        RequisitionState: If the requisition does not allow it.
        OfferLive: If the move leaves Offer while a live offer stands.
        ReasonRequired: If a close has no reason of its kind, or `other` has no note.
    """
    application = await application_row(session, application_id)
    requisition = await requisition_of(session, application)
    if not works_on(principal, requisition):
        raise Forbidden(NOT_A_MOVER)
    # Locked only now: a lock needs the right to change the row, which a panelist lacks, and
    # a panelist sees the application, so is told 403 rather than 404.
    await session.refresh(application, with_for_update=True)
    check_version(expected, application.version)
    if target is application.stage:
        return await card_of(session, principal, application, requisition)
    mover = await mover_of(session, principal, requisition, application.id)
    refused = refusal(application, requisition, target, mover)
    if refused is not None:
        raise refused
    if target in CLOSED_STAGES:
        await close_application(
            session,
            principal,
            application,
            requisition,
            to_stage=target,
            reason=reason,
            note=note,
            company_name=company_name,
        )
    elif application.stage in CLOSED_STAGES:
        await _reopen(session, principal, application, target)
    else:
        await _write_move(session, principal, application, target, reason=None, note=note)
    return await card_of(session, principal, application, requisition)


async def close_application(  # noqa: PLR0913 - the close, its reason and the candidate's wording
    session: AsyncSession,
    principal: Principal,
    application: ApplicationRow,
    requisition: RequisitionRow,
    *,
    to_stage: ApplicationStage,
    reason: RejectionReason | WithdrawalReason | None,
    note: str | None,
    company_name: str,
) -> None:
    """Close an open application as rejected or withdrawn, and cancel its scheduled interviews.

    The caller has locked the application. A close from Offer is HR's, and only while no live
    offer stands.

    Raises:
        Forbidden: If the application is at Offer and the caller is not HR.
        OfferLive: If it is at Offer with a live offer.
        ReasonRequired: If the reason is missing or of the other kind, or `other` has no note.
    """
    if application.stage is ApplicationStage.OFFER:
        if not is_hr(principal):
            raise Forbidden(ONLY_HR_FROM_OFFER)
        if await live_offer(session, application.id) is not None:
            raise OfferLive(WITHDRAW_THE_OFFER)
    code = _check_reason(to_stage, reason, note)
    start = application.stage
    application.closed_from_stage = start
    application.rejection_reason = (
        RejectionReason(code) if to_stage is ApplicationStage.REJECTED else None
    )
    application.withdrawal_reason = (
        WithdrawalReason(code) if to_stage is ApplicationStage.WITHDRAWN else None
    )
    application.closed_note = note
    await _write_move(session, principal, application, to_stage, reason=code, note=note)
    await cancel_scheduled_interviews(
        session,
        principal,
        application,
        requisition,
        reason=CLOSED_NOTE,
        company_name=company_name,
    )


def _check_reason(
    to_stage: ApplicationStage,
    reason: RejectionReason | WithdrawalReason | None,
    note: str | None,
) -> str:
    """Return the reason's code, refusing one that is missing or of the other kind."""
    kind = REASON_KINDS[to_stage]
    if reason is None:
        raise ReasonRequired.for_field(
            "/body/reason", f"Closing an application as {to_stage} needs a {kind} reason."
        )
    # A code both kinds share, such as `other`, is parsed as either; the value decides.
    if reason.value not in REASONS[to_stage]:
        raise ReasonRequired.for_field("/body/reason", f"{reason.value} is not a {kind} reason.")
    if reason.value == "other" and not note:
        raise ReasonRequired.for_field("/body/note", "The reason other needs a note.")
    return reason.value


async def _reopen(
    session: AsyncSession,
    principal: Principal,
    application: ApplicationRow,
    target: ApplicationStage,
) -> None:
    application.closed_from_stage = None
    application.rejection_reason = None
    application.withdrawal_reason = None
    application.closed_note = None
    await _write_move(session, principal, application, target, reason=None, note=None)


async def _write_move(  # noqa: PLR0913 - the move and what it records
    session: AsyncSession,
    principal: Principal,
    application: ApplicationRow,
    target: ApplicationStage,
    *,
    reason: str | None,
    note: str | None,
) -> None:
    """Write a move: the stage, a move row, and the audit row."""
    start = application.stage
    now = session_clock(session).now()
    application.stage = target
    application.stage_entered_at = now
    session.add(
        ApplicationMoveRow(
            id=session_ids(session).new(),
            application_id=application.id,
            requisition_id=application.requisition_id,
            from_stage=start,
            to_stage=target,
            reason=reason,
            note=note,
            moved_by=principal.user_id,
            moved_at=now,
        )
    )
    await session.flush()
    await audit.record(
        session,
        action="application.moved",
        entity_type="application",
        entity_id=application.id,
        before={"stage": start},
        after={"stage": target, "reason": reason},
    )


# The hire's two steps


async def lock_for_hire(
    session: AsyncSession, application_id: uuid.UUID, expected_versions: frozenset[int]
) -> HireTarget:
    """Lock an application at offer, with its accepted offer and open requisition, for a hire.

    The order of the checks matters: a hired application is 409 before its version is checked,
    so the second of two hires at the same moment is told why, rather than 412.

    Args:
        session: An HR session.
        application_id: The application.
        expected_versions: The application's versions named by `If-Match`.

    Returns:
        The application, its requisition, accepted offer and candidate, all locked.

    Raises:
        NotFound: If there is no such application.
        AlreadyHired: If its candidate was hired already.
        ApplicationStageConflict: If it is not at Offer.
        OfferNotAccepted: If it has no accepted offer.
        PreconditionFailed: If it changed since the caller read it.
        RequisitionState: If its requisition is not open.
        RequisitionFilled: If its requisition has hired all its openings.
    """
    application = await application_row(session, application_id, for_update=True)
    if application.employee_id is not None:
        raise AlreadyHired("The candidate was hired already.")
    if application.stage is not ApplicationStage.OFFER:
        raise ApplicationStageConflict(
            "Hire from an accepted offer: the application is not at Offer."
        )
    offer = await session.scalar(
        select(OfferRow)
        .where(OfferRow.application_id == application.id, OfferRow.status == OfferStatus.ACCEPTED)
        .with_for_update()
    )
    if offer is None:
        raise OfferNotAccepted("The application has no accepted offer.")
    check_version(expected_versions, application.version)
    requisition = await session.get(
        RequisitionRow, application.requisition_id, with_for_update=True
    )
    if requisition is None or requisition.status is not RequisitionStatus.OPEN:
        raise RequisitionState("The requisition is not open, so nobody is hired for it now.")
    if requisition.hired_count >= requisition.openings:
        raise RequisitionFilled("Every opening of the requisition is filled.")
    candidate = await candidate_of(session, application)
    return HireTarget(application, requisition, offer, candidate)


async def record_hire(
    session: AsyncSession, target: HireTarget, *, employee_id: uuid.UUID
) -> RequisitionRow:
    """Mark the application hired as `employee_id`, and count the hire on its requisition.

    The requisition closes as filled when the hire takes its last opening; its other open
    applications stay, and may only be closed.

    Args:
        session: The hire's session, in which `lock_for_hire` locked the target.
        target: The locked application, requisition, offer and candidate.
        employee_id: The employee the candidate became.

    Returns:
        The requisition, counted.
    """
    application, requisition = target.application, target.requisition
    now = session_clock(session).now()
    start = application.stage
    application.stage = ApplicationStage.HIRED
    application.stage_entered_at = now
    application.employee_id = employee_id
    application.hired_at = now
    context = session_context(session)
    session.add(
        ApplicationMoveRow(
            id=session_ids(session).new(),
            application_id=application.id,
            requisition_id=application.requisition_id,
            from_stage=start,
            to_stage=ApplicationStage.HIRED,
            reason=None,
            note=None,
            moved_by=context.user_id if context is not None else None,
            moved_at=now,
        )
    )
    requisition.hired_count += 1
    filled = requisition.hired_count >= requisition.openings
    if filled:
        requisition.status = RequisitionStatus.CLOSED
        requisition.closed_reason = ClosedReason.FILLED
        requisition.closed_at = now
    await session.flush()
    await audit.record(
        session,
        action="application.hired",
        entity_type="application",
        entity_id=application.id,
        before={"stage": start},
        after={"stage": ApplicationStage.HIRED, "employee_id": employee_id},
    )
    if filled:
        await audit.record(
            session,
            action="requisition.closed",
            entity_type="requisition",
            entity_id=requisition.id,
            before={"status": RequisitionStatus.OPEN},
            after={"status": requisition.status, "closed_reason": requisition.closed_reason},
        )
    return requisition


# Reading


async def get_pipeline(
    session: AsyncSession, principal: Principal, requisition_id: uuid.UUID
) -> Pipeline:
    """Return a requisition's board: every application of the job, by stage.

    Raises:
        NotFound: If the caller does not work on the requisition.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    applications = (
        await session.scalars(
            select(ApplicationRow)
            .where(ApplicationRow.requisition_id == requisition.id)
            .order_by(ApplicationRow.stage_entered_at, ApplicationRow.id)
        )
    ).all()
    cards = await to_cards(session, principal, applications, requisition)
    (requisition_card,) = await requisition_cards(session, principal, [requisition])
    closed = [card for card in cards if card.stage in CLOSED_STAGES]
    closed.sort(key=lambda card: card.stage_entered_at, reverse=True)
    return Pipeline(
        requisition=requisition_card,
        columns=[
            PipelineColumn(stage=stage, applications=[c for c in cards if c.stage is stage])
            for stage in BOARD_STAGES
        ],
        closed=closed,
    )


async def card_of(
    session: AsyncSession,
    principal: Principal,
    application: ApplicationRow,
    requisition: RequisitionRow,
) -> ApplicationCard:
    """Return one application's card."""
    (card,) = await to_cards(session, principal, [application], requisition)
    return card


async def to_cards(
    session: AsyncSession,
    principal: Principal,
    applications: Sequence[ApplicationRow],
    requisition: RequisitionRow,
) -> list[ApplicationCard]:
    """Return the cards of one requisition's applications, as the caller may see them."""
    ids = [application.id for application in applications]
    candidates = await _candidates(session, {a.candidate_id for a in applications})
    upcoming = await _next_interviews(session, ids)
    scorecards = await _scorecard_counts(session, ids)
    offers = await _offers(session, ids) if is_hr(principal) else {}
    resumes = await resume_statuses(session, ids)
    cards = []
    for application in applications:
        candidate = candidates[application.candidate_id]
        offer = offers.get(application.id)
        mover = Mover(
            manages=works_on(principal, requisition),
            hr=is_hr(principal),
            live_offer=offer is not None and offer.status in LIVE_OFFER_STATUSES,
            accepted_offer=offer is not None and offer.status is OfferStatus.ACCEPTED,
        )
        cards.append(
            ApplicationCard(
                id=application.id,
                candidate_id=candidate.id,
                candidate_name=full_name(candidate.first_name, candidate.last_name),
                initials=initials(candidate.first_name, candidate.last_name),
                stage=application.stage,
                stage_entered_at=application.stage_entered_at,
                source=application.source,
                closed_from_stage=application.closed_from_stage,
                resume_status=resumes.get(application.id),
                next_interview_at=upcoming.get(application.id),
                scorecards=scorecards.get(application.id, 0),
                offer_status=offer.status if offer is not None else None,
                allowed_moves=allowed_moves(application, requisition, mover),
                version=application.version,
            )
        )
    return cards


async def _candidates(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, CandidateRow]:
    if not ids:
        return {}
    rows = await session.scalars(select(CandidateRow).where(CandidateRow.id.in_(ids)))
    return {row.id: row for row in rows}


async def _next_interviews(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, datetime]:
    if not ids:
        return {}
    rows = await session.execute(
        select(InterviewRow.application_id, func.min(InterviewRow.starts_at))
        .where(
            InterviewRow.application_id.in_(ids),
            InterviewRow.status == InterviewStatus.SCHEDULED,
            InterviewRow.starts_at >= session_clock(session).now(),
        )
        .group_by(InterviewRow.application_id)
    )
    return dict(rows.all())


async def _scorecard_counts(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = await session.execute(
        select(ScorecardRow.application_id, func.count())
        .where(ScorecardRow.application_id.in_(ids))
        .group_by(ScorecardRow.application_id)
    )
    return dict(rows.all())


async def _offers(session: AsyncSession, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, OfferRow]:
    """Return each application's latest offer (HR only)."""
    if not ids:
        return {}
    rows = await session.scalars(
        select(OfferRow).where(OfferRow.application_id.in_(ids)).order_by(OfferRow.id)
    )
    # Ordered by id, the latest offer of each application is the last one written.
    return {row.application_id: row for row in rows}


async def resume_statuses(
    session: AsyncSession, application_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, ParseStatusValue]:
    """Return where the extraction of each application's resume stands, by application.

    The resumes table belongs to the resumes module, which imports this module's models; it is
    read through the shared metadata so that the imports stay one way. Without that table
    (before its revision), no application has a resume.
    """
    resumes = Base.metadata.tables.get(RESUMES_TABLE)
    if resumes is None or not application_ids:
        return {}
    rows = await session.execute(
        select(resumes.c.application_id, resumes.c.parse_status).where(
            resumes.c.application_id.in_(application_ids)
        )
    )
    # The column's CHECK holds exactly the values of `ParseStatusValue`.
    return {application_id: cast("ParseStatusValue", status) for application_id, status in rows}
