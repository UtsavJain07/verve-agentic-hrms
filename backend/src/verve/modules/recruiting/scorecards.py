"""Scorecards: a panelist's ratings of a candidate, final once submitted.

Each panelist submits one scorecard on their own seat, rating five competencies from 1 to 4,
with a recommendation and notes. Nobody who holds an open seat on an application, HR included,
sees anyone else's scorecard of it until they submit their own: row-level security hides them,
and the aggregate is `null` meanwhile, since an aggregate of one's own card alone would mislead.
The seat's `submitted_at` and the interview's completion are written as the system: a panelist
may update neither.
"""

import uuid
from collections import Counter
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, session_ids, violated_constraint
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.org.cards import full_name
from verve.modules.recruiting.access import (
    application_row,
    candidate_of,
    employee_names,
    interview_row,
    requisition_of,
)
from verve.modules.recruiting.errors import InterviewState, NotOnPanel, ScorecardExists
from verve.modules.recruiting.interviews import complete_if_done
from verve.modules.recruiting.models import (
    Competency,
    InterviewPanelistRow,
    InterviewRow,
    InterviewStatus,
    Recommendation,
    ScorecardRatingRow,
    ScorecardRow,
)
from verve.modules.recruiting.schemas import (
    CompetencyRatings,
    Scorecard,
    ScorecardAggregate,
    ScorecardCreate,
    ScorecardSummary,
)

SCORECARD_AGGREGATE: Final = "scorecard"
ONE_PER_SEAT: Final = "uq_scorecards_interview_id_interviewer_id"
TENTH: Final = Decimal("0.1")
ALREADY_SUBMITTED: Final = "You already submitted your scorecard for this interview."


async def submit_scorecard(
    session: AsyncSession, principal: Principal, interview_id: uuid.UUID, body: ScorecardCreate
) -> Scorecard:
    """Submit the caller's scorecard on their own seat of an interview.

    Args:
        session: The panelist's session.
        principal: The panelist.
        interview_id: The interview.
        body: The ratings, recommendation and notes.

    Returns:
        The scorecard.

    Raises:
        NotFound: If the caller may not see the interview.
        NotOnPanel: If the caller has no seat on it.
        InterviewState: If it was cancelled.
        ScorecardExists: If the caller already submitted one.
    """
    interview = await interview_row(session, interview_id)
    seat = None
    if principal.employee_id is not None:
        seat = await session.get(InterviewPanelistRow, (interview.id, principal.employee_id))
    if seat is None or principal.employee_id is None:
        raise NotOnPanel("Only a panelist of this interview submits a scorecard for it.")
    if interview.status is InterviewStatus.CANCELLED:
        raise InterviewState("The interview was cancelled.")
    if seat.submitted_at is not None:
        raise ScorecardExists(ALREADY_SUBMITTED)
    now = session_clock(session).now()
    scorecard = ScorecardRow(
        id=session_ids(session).new(),
        interview_id=interview.id,
        interviewer_id=principal.employee_id,
        application_id=interview.application_id,
        requisition_id=interview.requisition_id,
        recommendation=body.recommendation,
        notes=body.notes,
        submitted_at=now,
        created_at=now,
    )
    try:
        async with session.begin_nested():
            session.add(scorecard)
    except IntegrityError as exc:
        # The same panelist submitting twice at the same moment: the second one loses.
        if violated_constraint(exc) == ONE_PER_SEAT:
            raise ScorecardExists(ALREADY_SUBMITTED) from exc
        raise
    ratings = body.ratings.model_dump()
    for competency in Competency:
        session.add(
            ScorecardRatingRow(
                scorecard_id=scorecard.id, competency=competency, rating=ratings[competency]
            )
        )
    await session.flush()
    async with system_role(session):
        seat.submitted_at = now
    await complete_if_done(session, interview.id)
    await audit.record(
        session,
        action="scorecard.submitted",
        entity_type="scorecard",
        entity_id=scorecard.id,
        after={"interview_id": interview.id, "recommendation": body.recommendation},
    )
    await _record(session, scorecard, interview)
    return (await _to_scorecards(session, [scorecard]))[0]


async def _record(session: AsyncSession, scorecard: ScorecardRow, interview: InterviewRow) -> None:
    application = await application_row(session, interview.application_id)
    requisition = await requisition_of(session, application)
    candidate = await candidate_of(session, application)
    names = await employee_names(session, [scorecard.interviewer_id])
    await record_event(
        session,
        Topic.SCORECARD_SUBMITTED,
        Aggregate(SCORECARD_AGGREGATE, scorecard.id),
        {
            "scorecard_id": scorecard.id,
            "interview_id": interview.id,
            "application_id": application.id,
            "requisition_id": requisition.id,
            "job_title": requisition.title,
            "hiring_manager_id": requisition.hiring_manager_id,
            "interviewer_id": scorecard.interviewer_id,
            "interviewer_name": names.get(scorecard.interviewer_id, ""),
            "candidate_name": full_name(candidate.first_name, candidate.last_name),
        },
    )


async def scorecard_summary(
    session: AsyncSession, principal: Principal, application_id: uuid.UUID
) -> ScorecardSummary:
    """Return an application's scorecards as far as the caller may see them.

    Args:
        session: The caller's session; row-level security decides which scorecards it shows.
        principal: The caller.
        application_id: The application.

    Returns:
        The scorecards, their aggregate (`null` while the caller holds an open seat on an
        interview of the application that is not cancelled), and who has yet to submit.

    Raises:
        NotFound: If the caller may not see the application.
    """
    application = await application_row(session, application_id)
    rows = (
        await session.scalars(
            select(ScorecardRow)
            .where(ScorecardRow.application_id == application.id)
            .order_by(ScorecardRow.submitted_at, ScorecardRow.id)
        )
    ).all()
    scorecards = await _to_scorecards(session, rows)
    hidden = await _holds_open_seat(session, principal, application.id)
    return ScorecardSummary(
        scorecards=scorecards,
        aggregate=None if hidden else aggregate(scorecards),
        hidden_until_submitted=hidden,
        awaiting=await _awaiting(session, application.id),
    )


def aggregate(scorecards: Sequence[Scorecard]) -> ScorecardAggregate:
    """Return what scorecards say together.

    The mean of each competency is given to one decimal, with how many scorecards made each
    recommendation.
    """
    count = len(scorecards)
    means = {}
    if count:
        for competency in Competency:
            total = sum(getattr(card.ratings, competency.value) for card in scorecards)
            means[competency] = (Decimal(total) / count).quantize(TENTH, rounding=ROUND_HALF_UP)
    made = Counter(card.recommendation for card in scorecards)
    return ScorecardAggregate(
        count=count,
        means=means,
        recommendations={recommendation: made[recommendation] for recommendation in Recommendation},
    )


async def _holds_open_seat(
    session: AsyncSession, principal: Principal, application_id: uuid.UUID
) -> bool:
    """Whether the caller holds an open seat on an interview of the application, not cancelled."""
    if principal.employee_id is None:
        return False
    found = await session.scalar(
        select(
            exists().where(
                InterviewPanelistRow.application_id == application_id,
                InterviewPanelistRow.employee_id == principal.employee_id,
                InterviewPanelistRow.submitted_at.is_(None),
                InterviewRow.id == InterviewPanelistRow.interview_id,
                InterviewRow.status != InterviewStatus.CANCELLED,
            )
        )
    )
    return bool(found)


async def _awaiting(session: AsyncSession, application_id: uuid.UUID) -> list[str]:
    """Return the names of the panelists whose seats are still open, by name.

    Read as the system, after the caller's access to the application was checked: a panelist
    sees only their own seat, but who has yet to submit is shown to everyone on the case.
    """
    async with system_role(session):
        people = await session.scalars(
            select(InterviewPanelistRow.employee_id)
            .join(InterviewRow, InterviewRow.id == InterviewPanelistRow.interview_id)
            .where(
                InterviewPanelistRow.application_id == application_id,
                InterviewPanelistRow.submitted_at.is_(None),
                InterviewRow.status != InterviewStatus.CANCELLED,
            )
        )
        names = await employee_names(session, set(people))
    return sorted(set(names.values()))


async def _to_scorecards(session: AsyncSession, rows: Sequence[ScorecardRow]) -> list[Scorecard]:
    if not rows:
        return []
    # A panelist who submitted sees the application's other scorecards, but not the interviews
    # they did not sit on; the kind of interview is read as the system.
    async with system_role(session):
        kinds = dict(
            (
                await session.execute(
                    select(InterviewRow.id, InterviewRow.kind).where(
                        InterviewRow.id.in_({row.interview_id for row in rows})
                    )
                )
            ).all()
        )
    ratings: dict[uuid.UUID, dict[str, int]] = {}
    for rating in await session.scalars(
        select(ScorecardRatingRow).where(ScorecardRatingRow.scorecard_id.in_([r.id for r in rows]))
    ):
        ratings.setdefault(rating.scorecard_id, {})[rating.competency.value] = rating.rating
    names = await employee_names(session, [row.interviewer_id for row in rows])
    return [
        Scorecard(
            id=row.id,
            interview_id=row.interview_id,
            interview_kind=kinds[row.interview_id],
            interviewer_id=row.interviewer_id,
            interviewer_name=names.get(row.interviewer_id, ""),
            recommendation=row.recommendation,
            ratings=CompetencyRatings(**ratings[row.id]),
            notes=row.notes,
            submitted_at=row.submitted_at,
        )
        for row in rows
    ]
