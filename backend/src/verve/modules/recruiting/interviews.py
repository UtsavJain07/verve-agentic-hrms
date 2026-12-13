"""Interviews: scheduling one with its panel, rescheduling and cancelling it, and reading them.

The job's hiring manager, HR and admins schedule interviews of an application at Screening or
Interview while its requisition is open or on hold. Any employee who still works here may sit on
a panel (one seat each); a panelist reads the interviews they sit on and submits a scorecard on
their own seat. An interview is completed when its last seat submits, and a completed or
cancelled interview changes no more.

Every change tells the panel (except whoever made it) and writes the candidate's email, whose
calendar entry carries the interview's version as its `SEQUENCE`, so a calendar replaces an
older entry with a newer one.
"""

import uuid
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from typing import Any, Final

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ
from verve.core.db import session_clock, session_ids
from verve.core.errors import Forbidden, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_text, key_uuid, page_of
from verve.core.permissions import Permission, has_permission
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.identity.models import User
from verve.modules.org.cards import CURRENT_STATUSES, full_name
from verve.modules.org.models import Employee, Location
from verve.modules.payroll.users import user_refs
from verve.modules.recruiting.access import (
    application_row,
    candidate_of,
    interview_row,
    requisition_of,
    works_on,
)
from verve.modules.recruiting.cards import location_refs
from verve.modules.recruiting.errors import InterviewSlot, InterviewState, PanelInvalid
from verve.modules.recruiting.models import (
    ApplicationRow,
    ApplicationStage,
    CandidateRow,
    InterviewMode,
    InterviewPanelistRow,
    InterviewRow,
    InterviewStatus,
    RequisitionRow,
    RequisitionStatus,
    ScorecardRow,
)
from verve.modules.recruiting.schemas import (
    Interview,
    InterviewCancel,
    InterviewCreate,
    InterviewScope,
    InterviewUpdate,
    PanelSeat,
)

INTERVIEW_AGGREGATE: Final = "interview"
INTERVIEWS_LISTING: Final = "interviews"
MAX_LENGTH: Final = timedelta(hours=4)
MAX_PANEL: Final = 5
SCHEDULABLE_STAGES: Final = (ApplicationStage.SCREENING, ApplicationStage.INTERVIEW)
RUNNING_REQUISITION: Final = (RequisitionStatus.OPEN, RequisitionStatus.ON_HOLD)
NOT_A_SCHEDULER: Final = "Only the job's hiring manager, HR and admins schedule its interviews."
FINAL: Final = "A completed or cancelled interview changes no more."


def meeting_link(interview_id: uuid.UUID) -> str:
    """Return the (mock) video link of an interview."""
    return f"https://meet.example.com/{interview_id}"


def key_instant(value: object) -> datetime:
    """Cursor key parser for instants written in ISO 8601."""
    return datetime.fromisoformat(key_text(value))


# Scheduling


async def schedule_interview(
    session: AsyncSession,
    principal: Principal,
    application_id: uuid.UUID,
    body: InterviewCreate,
    *,
    company_name: str,
) -> Interview:
    """Schedule an interview of an application, with one seat per panelist.

    Args:
        session: The caller's session.
        principal: The caller.
        application_id: The application.
        body: The interview.
        company_name: The company's name, for the candidate's invite.

    Returns:
        The interview.

    Raises:
        NotFound: If the caller may not see the application.
        Forbidden: If the caller is neither the job's hiring manager, HR nor an admin.
        InterviewState: If the application is not at Screening or Interview, or its requisition
            is neither open nor on hold.
        InterviewSlot: If it does not start in the future, or lasts no time or over four hours.
        PanelInvalid: If the panel is not one to five different people who still work here.
        ValidationFailed: If the office does not exist.
    """
    application = await application_row(session, application_id)
    requisition = await requisition_of(session, application)
    if not works_on(principal, requisition):
        raise Forbidden(NOT_A_SCHEDULER)
    await session.refresh(application, with_for_update=True)
    if application.stage not in SCHEDULABLE_STAGES or requisition.status not in RUNNING_REQUISITION:
        raise InterviewState(
            "Interviews are scheduled at Screening or Interview, while the requisition is open "
            "or on hold."
        )
    _check_slot(session, body.starts_at, body.ends_at)
    await _check_panel(session, body.panel, keep=set())
    await _check_office(session, body.location_id)
    interview_id = session_ids(session).new()
    interview = InterviewRow(
        id=interview_id,
        application_id=application.id,
        requisition_id=application.requisition_id,
        kind=body.kind,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        mode=body.mode,
        location_id=body.location_id,
        meeting_link=meeting_link(interview_id) if body.mode is InterviewMode.VIDEO else None,
        panel_ids=list(body.panel),
        status=InterviewStatus.SCHEDULED,
        cancel_reason=None,
        scheduled_by=principal.user_id,
    )
    session.add(interview)
    await session.flush()
    _seat(session, interview, body.panel)
    await session.flush()
    await audit.record(
        session,
        action="interview.scheduled",
        entity_type="interview",
        entity_id=interview.id,
        after=_snapshot(interview),
    )
    candidate = await candidate_of(session, application)
    await _record(
        session,
        Topic.INTERVIEW_SCHEDULED,
        principal,
        interview,
        requisition=requisition,
        candidate=candidate,
        company_name=company_name,
        extra={"rescheduled": False},
    )
    return (await to_interviews(session, principal, [interview]))[0]


async def reschedule_interview(  # noqa: PLR0913 - the change, its version and the wording
    session: AsyncSession,
    principal: Principal,
    interview_id: uuid.UUID,
    body: InterviewUpdate,
    expected: frozenset[int],
    *,
    company_name: str,
) -> Interview:
    """Move a scheduled interview, or change its mode, office or panel.

    A panelist who submitted a scorecard stays on the panel. The candidate's new invite says it
    replaces the old one, and its calendar entry's `SEQUENCE` rises with the version.

    Raises:
        NotFound: If the caller may not see the interview.
        Forbidden: If the caller is neither the job's hiring manager, HR nor an admin.
        PreconditionFailed: If it changed since the caller read it.
        InterviewState: If it is completed or cancelled.
        InterviewSlot: If the new slot does not start in the future or lasts too long.
        PanelInvalid: If the new panel is invalid or leaves out someone who submitted.
        ValidationFailed: If an onsite interview has no office, or a video one gets one.
    """
    interview = await interview_row(session, interview_id)
    requisition = await _requisition_of_interview(session, interview)
    if not works_on(principal, requisition):
        raise Forbidden(NOT_A_SCHEDULER)
    # Locked only now: a lock needs the right to change the row, which a panelist lacks.
    await session.refresh(interview, with_for_update=True)
    check_version(expected, interview.version)
    if interview.status is not InterviewStatus.SCHEDULED:
        raise InterviewState(FINAL)
    changes = body.model_dump(exclude_unset=True)
    before = _snapshot(interview)
    # One change, one version: the checks read other rows, and must not flush halfway.
    with session.no_autoflush:
        await _apply_slot(session, interview, changes)
        await _apply_place(session, interview, changes)
        if "panel" in changes:
            await _apply_panel(session, interview, body.panel or [])
    after = _snapshot(interview)
    if before == after:
        return (await to_interviews(session, principal, [interview]))[0]
    await session.flush()
    old, new = audit.changed_fields(before, after)
    await audit.record(
        session,
        action="interview.updated",
        entity_type="interview",
        entity_id=interview.id,
        before=old,
        after=new,
    )
    application = await application_row(session, interview.application_id)
    candidate = await candidate_of(session, application)
    await _record(
        session,
        Topic.INTERVIEW_SCHEDULED,
        principal,
        interview,
        requisition=requisition,
        candidate=candidate,
        company_name=company_name,
        extra={"rescheduled": True},
    )
    return (await to_interviews(session, principal, [interview]))[0]


async def cancel_interview(  # noqa: PLR0913 - the cancellation, its version and the wording
    session: AsyncSession,
    principal: Principal,
    interview_id: uuid.UUID,
    body: InterviewCancel,
    expected: frozenset[int],
    *,
    company_name: str,
) -> Interview:
    """Cancel a scheduled interview; its seats stay, as history.

    Raises:
        NotFound: If the caller may not see the interview.
        Forbidden: If the caller is neither the job's hiring manager, HR nor an admin.
        PreconditionFailed: If it changed since the caller read it.
        InterviewState: If it is completed or cancelled.
    """
    interview = await interview_row(session, interview_id)
    requisition = await _requisition_of_interview(session, interview)
    if not works_on(principal, requisition):
        raise Forbidden(NOT_A_SCHEDULER)
    # Locked only now: a lock needs the right to change the row, which a panelist lacks.
    await session.refresh(interview, with_for_update=True)
    check_version(expected, interview.version)
    if interview.status is not InterviewStatus.SCHEDULED:
        raise InterviewState(FINAL)
    application = await application_row(session, interview.application_id)
    candidate = await candidate_of(session, application)
    await _cancel(
        session,
        principal,
        interview,
        requisition,
        candidate,
        reason=body.reason,
        company_name=company_name,
    )
    return (await to_interviews(session, principal, [interview]))[0]


async def cancel_scheduled_interviews(  # noqa: PLR0913 - the application and the wording
    session: AsyncSession,
    principal: Principal,
    application: ApplicationRow,
    requisition: RequisitionRow,
    *,
    reason: str,
    company_name: str,
) -> int:
    """Cancel an application's scheduled interviews, as closing it does.

    Returns:
        How many interviews were cancelled.
    """
    interviews = (
        await session.scalars(
            select(InterviewRow)
            .where(
                InterviewRow.application_id == application.id,
                InterviewRow.status == InterviewStatus.SCHEDULED,
            )
            .order_by(InterviewRow.starts_at, InterviewRow.id)
            .with_for_update()
        )
    ).all()
    if not interviews:
        return 0
    candidate = await candidate_of(session, application)
    for interview in interviews:
        await _cancel(
            session,
            principal,
            interview,
            requisition,
            candidate,
            reason=reason,
            company_name=company_name,
        )
    return len(interviews)


async def complete_if_done(session: AsyncSession, interview_id: uuid.UUID) -> None:
    """Mark an interview completed once none of its seats is open.

    Runs as the system: a panelist may update neither the seats nor the interview.
    """
    async with system_role(session):
        open_seat = await session.scalar(
            select(
                exists().where(
                    InterviewPanelistRow.interview_id == interview_id,
                    InterviewPanelistRow.submitted_at.is_(None),
                )
            )
        )
        if open_seat:
            return
        interview = await session.get(InterviewRow, interview_id, with_for_update=True)
        if interview is not None and interview.status is InterviewStatus.SCHEDULED:
            interview.status = InterviewStatus.COMPLETED


async def _cancel(  # noqa: PLR0913 - the interview, what it belongs to and the wording
    session: AsyncSession,
    principal: Principal,
    interview: InterviewRow,
    requisition: RequisitionRow,
    candidate: CandidateRow,
    *,
    reason: str,
    company_name: str,
) -> None:
    interview.status = InterviewStatus.CANCELLED
    interview.cancel_reason = reason
    await session.flush()
    await audit.record(
        session,
        action="interview.cancelled",
        entity_type="interview",
        entity_id=interview.id,
        before={"status": InterviewStatus.SCHEDULED},
        after={"status": interview.status, "reason": reason},
    )
    await _record(
        session,
        Topic.INTERVIEW_CANCELLED,
        principal,
        interview,
        requisition=requisition,
        candidate=candidate,
        company_name=company_name,
        extra={"reason": reason},
    )


# Checks and changes


def _check_slot(session: AsyncSession, starts_at: datetime, ends_at: datetime) -> None:
    if starts_at <= session_clock(session).now():
        raise InterviewSlot.for_field("/body/starts_at", "An interview starts in the future.")
    if not starts_at < ends_at <= starts_at + MAX_LENGTH:
        raise InterviewSlot.for_field(
            "/body/ends_at", "An interview ends after it starts, and at most four hours later."
        )


async def _check_panel(
    session: AsyncSession, panel: Sequence[uuid.UUID], *, keep: set[uuid.UUID]
) -> None:
    """Refuse a panel that is not one to five different people who still work here.

    Args:
        session: The session.
        panel: The panelists' employee ids.
        keep: Panelists who submitted a scorecard and so must stay.
    """
    if not 1 <= len(panel) <= MAX_PANEL or len(set(panel)) != len(panel):
        raise PanelInvalid.for_field("/body/panel", "A panel has one to five different people.")
    current = set(
        await session.scalars(
            select(Employee.id).where(Employee.id.in_(panel), Employee.status.in_(CURRENT_STATUSES))
        )
    )
    if missing := [person for person in panel if person not in current]:
        raise PanelInvalid.for_field(
            "/body/panel",
            f"{len(missing)} of the panelists do not work here or have left.",
        )
    if leaving := keep - set(panel):
        names = await _names(session, leaving)
        raise PanelInvalid.for_field(
            "/body/panel",
            f"{', '.join(sorted(names.values()))} submitted a scorecard and stays on the panel.",
        )


async def _check_office(session: AsyncSession, location_id: uuid.UUID | None) -> None:
    if location_id is not None and await session.get(Location, location_id) is None:
        raise ValidationFailed.for_field("/body/location_id", "There is no such office.")


async def _apply_slot(
    session: AsyncSession, interview: InterviewRow, changes: dict[str, Any]
) -> None:
    if "starts_at" not in changes and "ends_at" not in changes:
        return
    starts_at = changes.get("starts_at", interview.starts_at)
    ends_at = changes.get("ends_at", interview.ends_at)
    if (starts_at, ends_at) == (interview.starts_at, interview.ends_at):
        return
    _check_slot(session, starts_at, ends_at)
    interview.starts_at, interview.ends_at = starts_at, ends_at


async def _apply_place(
    session: AsyncSession, interview: InterviewRow, changes: dict[str, Any]
) -> None:
    mode = changes.get("mode", interview.mode)
    if mode is InterviewMode.VIDEO:
        if changes.get("location_id") is not None:
            raise ValidationFailed.for_field(
                "/body/location_id", "A video interview has a link, not an office."
            )
        interview.mode = mode
        interview.location_id = None
        interview.meeting_link = interview.meeting_link or meeting_link(interview.id)
        return
    location_id = changes.get("location_id", interview.location_id)
    if location_id is None:
        raise ValidationFailed.for_field(
            "/body/location_id", "An onsite interview needs an office."
        )
    await _check_office(session, location_id)
    interview.mode = mode
    interview.location_id = location_id
    interview.meeting_link = None


async def _apply_panel(
    session: AsyncSession, interview: InterviewRow, panel: Sequence[uuid.UUID]
) -> None:
    seats = (
        await session.scalars(
            select(InterviewPanelistRow).where(InterviewPanelistRow.interview_id == interview.id)
        )
    ).all()
    submitted = {seat.employee_id for seat in seats if seat.submitted_at is not None}
    # A seat with a scorecard cannot go: the scorecard refers to it.
    scored = set(
        await session.scalars(
            select(ScorecardRow.interviewer_id).where(ScorecardRow.interview_id == interview.id)
        )
    )
    await _check_panel(session, panel, keep=submitted | scored)
    wanted = set(panel)
    for seat in seats:
        if seat.employee_id not in wanted:
            await session.delete(seat)
    seated = {seat.employee_id for seat in seats}
    _seat(session, interview, [person for person in panel if person not in seated])
    interview.panel_ids = list(panel)


def _seat(session: AsyncSession, interview: InterviewRow, panel: Sequence[uuid.UUID]) -> None:
    now = session_clock(session).now()
    for employee_id in panel:
        session.add(
            InterviewPanelistRow(
                interview_id=interview.id,
                employee_id=employee_id,
                application_id=interview.application_id,
                requisition_id=interview.requisition_id,
                submitted_at=None,
                created_at=now,
            )
        )


def _snapshot(interview: InterviewRow) -> dict[str, Any]:
    return {
        "kind": interview.kind,
        "starts_at": interview.starts_at,
        "ends_at": interview.ends_at,
        "mode": interview.mode,
        "location_id": interview.location_id,
        "panel": list(interview.panel_ids),
    }


async def _requisition_of_interview(
    session: AsyncSession, interview: InterviewRow
) -> RequisitionRow:
    requisition = await session.get(RequisitionRow, interview.requisition_id)
    if requisition is None:  # pragma: no cover - whoever sees the interview sees its job
        raise Forbidden(NOT_A_SCHEDULER)
    return requisition


# Events


async def _record(  # noqa: PLR0913 - the event, what it is about and the wording
    session: AsyncSession,
    topic: Topic,
    principal: Principal,
    interview: InterviewRow,
    *,
    requisition: RequisitionRow,
    candidate: CandidateRow,
    company_name: str,
    extra: dict[str, Any],
) -> None:
    """Record an interview event.

    The payload holds everything its notifications and the candidate's email say, as it was at
    the change, so a later change never rewrites an earlier message.
    """
    organizer = await _organizer(session, interview.scheduled_by)
    where = interview.meeting_link
    if interview.location_id is not None:
        location = await session.get(Location, interview.location_id)
        where = f"{location.name}, {location.city}" if location is not None else None
    await record_event(
        session,
        topic,
        Aggregate(INTERVIEW_AGGREGATE, interview.id),
        {
            "interview_id": interview.id,
            "application_id": interview.application_id,
            "requisition_id": requisition.id,
            "job_title": requisition.title,
            "hiring_manager_id": requisition.hiring_manager_id,
            "candidate_name": full_name(candidate.first_name, candidate.last_name),
            "candidate_email": candidate.email,
            "kind": interview.kind,
            "starts_at": interview.starts_at,
            "ends_at": interview.ends_at,
            "mode": interview.mode,
            "where": where,
            "panel_ids": list(interview.panel_ids),
            "actor_id": principal.employee_id,
            "organizer_name": organizer[0],
            "organizer_email": organizer[1],
            "sequence": interview.version - 1,
            "stamp": session_clock(session).now(),
            "company_name": company_name,
        }
        | extra,
    )


async def _organizer(session: AsyncSession, user_id: uuid.UUID) -> tuple[str, str]:
    """Return the name and email of whoever scheduled an interview: the calendar's organizer.

    Users are private to their owners and admins; only the name and the address are read.
    """
    async with system_role(session):
        row = (
            await session.execute(
                select(User.email, Employee.first_name, Employee.last_name, Employee.work_email)
                .outerjoin(Employee, Employee.id == User.employee_id)
                .where(User.id == user_id)
            )
        ).first()
    if row is None:  # pragma: no cover - the interview's scheduler is a user
        return "", ""
    email, first, last, work_email = row
    name = full_name(first, last) if first else email
    return name, work_email or email


async def _names(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(
        select(Employee.id, Employee.first_name, Employee.last_name).where(Employee.id.in_(ids))
    )
    return {person: full_name(first, last) for person, first, last in rows}


# Reading


async def get_interview(
    session: AsyncSession, principal: Principal, interview_id: uuid.UUID
) -> Interview:
    """Return an interview the caller may see.

    Raises:
        NotFound: If there is no such interview, or row-level security hides it.
    """
    interview = await interview_row(session, interview_id)
    return (await to_interviews(session, principal, [interview]))[0]


async def application_interviews(
    session: AsyncSession, principal: Principal, application_id: uuid.UUID
) -> list[Interview]:
    """Return an application's interviews the caller may see, earliest first.

    Raises:
        NotFound: If the caller may not see the application.
    """
    application = await application_row(session, application_id)
    rows = (
        await session.scalars(
            select(InterviewRow)
            .where(InterviewRow.application_id == application.id)
            .order_by(InterviewRow.starts_at, InterviewRow.id)
        )
    ).all()
    return await to_interviews(session, principal, rows)


async def list_interviews(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    principal: Principal,
    *,
    scope: InterviewScope,
    first_day: date | None,
    last_day: date | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[Interview], str | None]:
    """Return one page of interviews by start, earliest first.

    Args:
        session: The caller's session.
        principal: The caller.
        scope: `mine` for the interviews the caller sits on, `all` for every one they may see.
        first_day: Only those starting on or after this company date.
        last_day: Only those starting on or before this company date.
        cursor: The cursor of the previous page.
        limit: The page size.

    Returns:
        The page and the cursor of the next one.

    Raises:
        Forbidden: If `all` is asked for without `recruiting.read`.
    """
    query = select(InterviewRow)
    if scope == "all":
        if not has_permission(principal, Permission.RECRUITING_READ):
            raise Forbidden("Listing every interview needs recruiting.read.")
    else:
        query = query.where(
            exists().where(
                InterviewPanelistRow.interview_id == InterviewRow.id,
                InterviewPanelistRow.employee_id == principal.employee_id,
            )
        )
    if first_day is not None:
        query = query.where(InterviewRow.starts_at >= _start_of(first_day))
    if last_day is not None:
        query = query.where(InterviewRow.starts_at < _start_of(last_day) + timedelta(days=1))
    if cursor is not None:
        after, after_id = decode_cursor(cursor, INTERVIEWS_LISTING, (key_instant, key_uuid))
        query = query.where(
            (InterviewRow.starts_at > after)
            | ((InterviewRow.starts_at == after) & (InterviewRow.id > after_id))
        )
    rows = (
        await session.scalars(
            query.order_by(InterviewRow.starts_at, InterviewRow.id).limit(limit + 1)
        )
    ).all()
    page, next_cursor = page_of(
        rows, limit, INTERVIEWS_LISTING, lambda row: (row.starts_at.isoformat(), str(row.id))
    )
    return await to_interviews(session, principal, page), next_cursor


def _start_of(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=COMPANY_TZ)


async def to_interviews(
    session: AsyncSession, principal: Principal, rows: Sequence[InterviewRow]
) -> list[Interview]:
    """Return the response bodies of interviews the caller sees."""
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
    titles = dict(
        (
            await session.execute(
                select(RequisitionRow.id, RequisitionRow.title).where(
                    RequisitionRow.id.in_({r.requisition_id for r in rows})
                )
            )
        ).all()
    )
    people = await _panel_people(session, {person for row in rows for person in row.panel_ids})
    seats = await _seats(session, [row.id for row in rows])
    offices = await location_refs(session, {r.location_id for r in rows if r.location_id})
    schedulers = await user_refs(session, [row.scheduled_by for row in rows])
    result = []
    for row in rows:
        candidate = candidates[applications[row.application_id].candidate_id]
        mine = seats.get((row.id, principal.employee_id)) if principal.employee_id else None
        result.append(
            Interview(
                id=row.id,
                application_id=row.application_id,
                requisition_id=row.requisition_id,
                candidate_id=candidate.id,
                candidate_name=full_name(candidate.first_name, candidate.last_name),
                job_title=titles.get(row.requisition_id, ""),
                kind=row.kind,
                starts_at=row.starts_at,
                ends_at=row.ends_at,
                mode=row.mode,
                location=offices.get(row.location_id) if row.location_id else None,
                meeting_link=row.meeting_link,
                status=row.status,
                cancel_reason=row.cancel_reason,
                panel=[
                    PanelSeat(
                        employee_id=person,
                        name=people[person][0],
                        title=people[person][1],
                        submitted_at=(
                            seats[(row.id, person)].submitted_at
                            if (row.id, person) in seats
                            else None
                        ),
                    )
                    for person in row.panel_ids
                    if person in people
                ],
                my_seat=None if mine is None else ("submitted" if mine.submitted_at else "open"),
                scheduled_by=schedulers[row.scheduled_by],
                created_at=row.created_at,
                version=row.version,
            )
        )
    return result


async def _panel_people(
    session: AsyncSession, ids: set[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, str]]:
    if not ids:
        return {}
    rows = await session.execute(
        select(Employee.id, Employee.first_name, Employee.last_name, Employee.title).where(
            Employee.id.in_(ids)
        )
    )
    return {person: (full_name(first, last), title) for person, first, last, title in rows}


async def _seats(
    session: AsyncSession, interview_ids: Sequence[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], InterviewPanelistRow]:
    """Return the seats of the given interviews the caller may see, by interview and person."""
    rows = await session.scalars(
        select(InterviewPanelistRow).where(InterviewPanelistRow.interview_id.in_(interview_ids))
    )
    return {(row.interview_id, row.employee_id): row for row in rows}
