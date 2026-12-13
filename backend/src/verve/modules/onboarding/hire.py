"""The hire: the candidate of an accepted offer becomes an employee, in one transaction.

The employee, their user, private record, job history, first pay revision and onboarding
checklist, and the application at `hired` with its requisition counted, are written together, so
a failure at any step leaves none of them.
"""

import re
import unicodedata
import uuid
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.errors import NotFound
from verve.core.security import Principal, Role
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.identity.models import User
from verve.modules.onboarding.checklists import plan_checklist
from verve.modules.onboarding.models import ChecklistKind, ChecklistRow, ChecklistStatus
from verve.modules.onboarding.schemas import HirePreview, HireRequest, HireResult
from verve.modules.org.cards import load_card
from verve.modules.org.models import Department, EmployeePrivate, Location
from verve.modules.org.models import Employee as EmployeeRow
from verve.modules.org.private import create_compensation
from verve.modules.org.schemas import (
    CompensationCreate,
    DepartmentRef,
    EmployeeCreate,
    LocationRef,
    ManagerRef,
)
from verve.modules.org.service import create_employee
from verve.modules.recruiting.applications import get_application
from verve.modules.recruiting.errors import AlreadyHired
from verve.modules.recruiting.models import ApplicationRow, CandidateRow, RequisitionRow
from verve.modules.recruiting.offers import accepted_offer
from verve.modules.recruiting.pipeline import lock_for_hire, record_hire

PAY_REASON: Final = "Offer accepted"
# Used when no letter of a name survives the change to plain ASCII.
FALLBACK_LOCAL_PART: Final = "joiner"


async def preview_hire(session: AsyncSession, application_id: uuid.UUID) -> HirePreview:
    """Return what hiring an application's accepted offer would create.

    Args:
        session: An HR session.
        application_id: The application.

    Returns:
        The new person's details, the proposed work email and their onboarding checklist's size.

    Raises:
        NotFound: If there is no such application.
        OfferNotAccepted: If the application has no accepted offer.
        AlreadyHired: If the candidate was hired already.
    """
    application = await session.get(ApplicationRow, application_id)
    if application is None:
        raise NotFound("There is no such application.")
    if application.employee_id is not None:
        raise AlreadyHired("This candidate was hired already.")
    offer = await accepted_offer(session, application_id)
    candidate = await session.get(CandidateRow, application.candidate_id)
    requisition = await session.get(RequisitionRow, application.requisition_id)
    department = await session.get(Department, offer.department_id)
    location = await session.get(Location, offer.location_id)
    if candidate is None or requisition is None or department is None or location is None:
        raise NotFound("The application's candidate, job, department or office is missing.")
    manager = None if offer.manager_id is None else await load_card(session, offer.manager_id)
    plan = await plan_checklist(
        session, ChecklistKind.ONBOARDING, offer.department_id, offer.employment_type
    )
    return HirePreview(
        first_name=candidate.first_name,
        last_name=candidate.last_name,
        work_email=await propose_work_email(
            session, candidate.first_name, candidate.last_name, requisition.hiring_manager_id
        ),
        title=offer.title,
        grade=offer.grade,
        department=DepartmentRef(id=department.id, name=department.name, hue=department.hue),
        location=LocationRef(id=location.id, name=location.name, city=location.city),
        manager=(
            None
            if manager is None
            else ManagerRef(id=manager.id, name=manager.name, code=manager.code)
        ),
        employment_type=offer.employment_type,
        start_date=offer.start_date,
        annual_ctc=offer.annual_ctc,
        onboarding_templates=plan.templates,
        onboarding_tasks=len(plan.tasks),
    )


async def hire_candidate(
    session: AsyncSession,
    principal: Principal,
    application_id: uuid.UUID,
    body: HireRequest,
    expected: frozenset[int],
) -> HireResult:
    """Hire the candidate of an application's accepted offer.

    Args:
        session: An HR session.
        principal: Who hires.
        application_id: The application.
        body: The new person's work email.
        expected: The application's versions named by `If-Match`.

    Returns:
        The new employee, their onboarding checklist and the application.

    Raises:
        NotFound: If there is no such application.
        AlreadyHired: If the candidate was hired already.
        ApplicationStage: If the application is not at the offer stage.
        OfferNotAccepted: If its offer is not accepted.
        PreconditionFailed: If the application changed since it was read.
        RequisitionState: If the requisition is not open.
        RequisitionFilled: If the requisition has hired all its openings.
        Conflict: If the work email is already taken.
    """
    target = await lock_for_hire(session, application_id, expected)
    offer, candidate = target.offer, target.candidate
    # The org rules apply as for anyone added by HR, and the onboarding checklist starts here.
    employee = await create_employee(
        session,
        principal,
        EmployeeCreate(
            first_name=candidate.first_name,
            last_name=candidate.last_name,
            work_email=body.work_email,
            title=offer.title,
            grade=offer.grade,
            department_id=offer.department_id,
            location_id=offer.location_id,
            manager_id=offer.manager_id,
            employment_type=offer.employment_type,
            join_date=offer.start_date,
            create_user=True,
            role=Role.EMPLOYEE,
        ),
        application_id=target.application.id,
    )
    await create_compensation(
        session,
        employee.id,
        CompensationCreate(
            effective_from=offer.start_date,
            annual_ctc=offer.annual_ctc,
            structure_id=None,
            reason=PAY_REASON,
        ),
    )
    # HR may change it later; until then the candidate's address is the one on record.
    private = await session.scalar(
        select(EmployeePrivate).where(EmployeePrivate.employee_id == employee.id)
    )
    if private is not None:
        private.personal_email = candidate.email
        await session.flush()
    requisition = await record_hire(session, target, employee_id=employee.id)
    checklist_id = await session.scalar(
        select(ChecklistRow.id).where(
            ChecklistRow.employee_id == employee.id,
            ChecklistRow.kind == ChecklistKind.ONBOARDING,
            ChecklistRow.status == ChecklistStatus.ACTIVE,
        )
    )
    await record_event(
        session,
        Topic.APPLICATION_HIRED,
        Aggregate("application", target.application.id),
        {
            "application_id": target.application.id,
            "requisition_id": requisition.id,
            "employee_id": employee.id,
            "employee_name": employee.name,
            "department_name": employee.department.name,
            "start_date": offer.start_date,
            "job_title": requisition.title,
            "hiring_manager_id": requisition.hiring_manager_id,
            "manager_id": offer.manager_id,
            "actor_id": principal.employee_id,
        },
    )
    return HireResult(
        employee_id=employee.id,
        employee_code=employee.code,
        checklist_id=checklist_id,
        # Read after the hire, in the same transaction, so it shows the hired state.
        application=await get_application(session, principal, target.application.id),
    )


async def propose_work_email(
    session: AsyncSession, first_name: str, last_name: str, hiring_manager_id: uuid.UUID
) -> str:
    """Return `first.last` at the hiring manager's email domain, numbered while it is taken.

    The name is turned into plain lower-case ASCII; `2`, `3` and so on are appended while an
    employee or a user already has the address.
    """
    manager_email = await session.scalar(
        select(EmployeeRow.work_email).where(EmployeeRow.id == hiring_manager_id)
    )
    domain = (manager_email or "").rpartition("@")[2] or "example.com"
    parts = [_ascii_word(first_name), _ascii_word(last_name)]
    local = ".".join(part for part in parts if part) or FALLBACK_LOCAL_PART
    pattern = f"{local}%@{domain}"
    taken = set(
        await session.scalars(
            select(EmployeeRow.work_email).where(EmployeeRow.work_email.like(pattern))
        )
    )
    taken |= {
        str(email)
        for email in await session.scalars(select(User.email).where(User.email.like(pattern)))
    }
    number = 1
    proposal = f"{local}@{domain}"
    while proposal in taken:
        number += 1
        proposal = f"{local}{number}@{domain}"
    return proposal


def _ascii_word(name: str) -> str:
    """Return a name as lower-case ASCII letters and digits, accents dropped."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", plain.lower())
