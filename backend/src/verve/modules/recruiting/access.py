"""Who works on recruiting records, and loading the records a caller may see.

Row-level security decides which rows a caller sees; these helpers turn a row it hides into 404
and say who may act on a row the caller does see. HR and admins work on every requisition, and a
manager on the requisitions they hire for. A panelist sees the application they interview for but
acts only on their own seat. Offers carry pay, so only HR (and the system) ever reads them.
"""

import uuid
from collections.abc import Iterable
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.errors import NotFound
from verve.core.security import Principal, Role
from verve.modules.org.cards import full_name
from verve.modules.org.models import Employee
from verve.modules.recruiting.models import (
    ApplicationRow,
    ApplicationStage,
    CandidateRow,
    InterviewRow,
    OfferRow,
    OfferStatus,
    RequisitionRow,
)

NO_SUCH_REQUISITION: Final = "There is no such requisition."
NO_SUCH_APPLICATION: Final = "There is no such application."
NO_SUCH_CANDIDATE: Final = "There is no such candidate."
NO_SUCH_INTERVIEW: Final = "There is no such interview."
NO_SUCH_OFFER: Final = "There is no such offer."
PEOPLE_ADMIN_ROLES: Final = frozenset({Role.HR, Role.ADMIN})
# An offer is live until it is declined or withdrawn; an application has at most one.
LIVE_OFFER_STATUSES: Final = (OfferStatus.DRAFT, OfferStatus.SENT, OfferStatus.ACCEPTED)
OPEN_STAGES: Final = (
    ApplicationStage.APPLIED,
    ApplicationStage.SCREENING,
    ApplicationStage.INTERVIEW,
    ApplicationStage.OFFER,
)
CLOSED_STAGES: Final = (ApplicationStage.REJECTED, ApplicationStage.WITHDRAWN)


def is_people_admin(principal: Principal) -> bool:
    """Return whether the caller is HR or an admin, who work on every requisition."""
    return principal.role in PEOPLE_ADMIN_ROLES


def is_hr(principal: Principal) -> bool:
    """Return whether the caller is HR, who alone handles offers."""
    return principal.role is Role.HR


def hires_for(principal: Principal, requisition: RequisitionRow) -> bool:
    """Return whether the caller is the requisition's hiring manager."""
    return principal.employee_id is not None and principal.employee_id == (
        requisition.hiring_manager_id
    )


def works_on(principal: Principal, requisition: RequisitionRow) -> bool:
    """Return whether the caller works on a requisition: HR, an admin, or its hiring manager."""
    return is_people_admin(principal) or hires_for(principal, requisition)


async def requisition_for(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> RequisitionRow:
    """Return a requisition the caller works on, locked for update if asked.

    Every signed-in person may read an approved requisition, but the recruiting pages show a
    manager only the jobs they hire for: anyone else's is 404, as if it did not exist.

    Raises:
        NotFound: If there is no such requisition, or the caller does not work on it.
    """
    requisition = await session.get(RequisitionRow, requisition_id, with_for_update=for_update)
    if requisition is None or not works_on(principal, requisition):
        raise NotFound(NO_SUCH_REQUISITION)
    return requisition


async def application_row(
    session: AsyncSession, application_id: uuid.UUID, *, for_update: bool = False
) -> ApplicationRow:
    """Return an application the caller may see, locked for update if asked.

    Raises:
        NotFound: If there is no such application, or row-level security hides it.
    """
    application = await session.get(ApplicationRow, application_id, with_for_update=for_update)
    if application is None:
        raise NotFound(NO_SUCH_APPLICATION)
    return application


async def requisition_of(session: AsyncSession, application: ApplicationRow) -> RequisitionRow:
    """Return the requisition of an application the caller sees.

    Whoever sees an application sees its requisition: HR, admins and its hiring manager every
    one, and a panelist an approved one, the only kind with applications.
    """
    requisition = await session.get(RequisitionRow, application.requisition_id)
    if requisition is None:  # pragma: no cover - row-level security shows it with the application
        raise NotFound(NO_SUCH_REQUISITION)
    return requisition


async def candidate_of(session: AsyncSession, application: ApplicationRow) -> CandidateRow:
    """Return the candidate of an application the caller sees."""
    candidate = await session.get(CandidateRow, application.candidate_id)
    if candidate is None:  # pragma: no cover - row-level security shows it with the application
        raise NotFound(NO_SUCH_CANDIDATE)
    return candidate


async def interview_row(session: AsyncSession, interview_id: uuid.UUID) -> InterviewRow:
    """Return an interview the caller may see.

    It is not locked: a lock needs the right to change the row, which a panelist who may read it
    lacks. Whoever changes it locks it after checking that they may.

    Raises:
        NotFound: If there is no such interview, or row-level security hides it.
    """
    interview = await session.get(InterviewRow, interview_id)
    if interview is None:
        raise NotFound(NO_SUCH_INTERVIEW)
    return interview


async def live_offer(session: AsyncSession, application_id: uuid.UUID) -> OfferRow | None:
    """Return the application's live offer (draft, sent or accepted), if any.

    Only HR reads offers; for anyone else this finds nothing, so callers ask only for HR.
    """
    found: OfferRow | None = await session.scalar(
        select(OfferRow).where(
            OfferRow.application_id == application_id,
            OfferRow.status.in_(LIVE_OFFER_STATUSES),
        )
    )
    return found


async def employee_names(
    session: AsyncSession, employee_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    """Return the full names of the given people, by id; the directory is public."""
    wanted = {employee_id for employee_id in employee_ids if employee_id is not None}
    if not wanted:
        return {}
    rows = await session.execute(
        select(Employee.id, Employee.first_name, Employee.last_name).where(Employee.id.in_(wanted))
    )
    return {person: full_name(first, last) for person, first, last in rows}


def initials(first_name: str, last_name: str) -> str:
    """Return a person's initials for an avatar, such as `PN`."""
    return f"{first_name[:1]}{last_name[:1]}".upper()
