"""Job rubrics: drafted by a model from the job description or written by hand, approved by HR.

A job has at most one approved rubric, which screenings use, and at most one draft or pending
revision. `draft` asks the model for criteria and stores them as a new draft revision; `create`
stores criteria written by hand the same way; `update` replaces a draft's criteria; `submit`
opens its approval with HR as the approver, on behalf of the revision's author, so its author
never approves it. Settling the approval (`approval.settle_rubric`) approves it, superseding the
previous approved revision, or rejects it, after which a new draft may follow.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.llm import Gateway
from verve.ai.llm.errors import (
    BudgetExceeded,
    ModelOutputError,
    ProviderUnavailable,
    QuotaExhausted,
)
from verve.ai.recruiting.rubric import (
    MAX_CRITERIA,
    MIN_CRITERIA,
    TOTAL_WEIGHT,
    JobForRubric,
    RubricCriterion,
    draft_rubric,
    first_duplicate,
)
from verve.core.db import session_clock, violated_constraint
from verve.core.errors import Forbidden, NotFound, RateLimited, ServiceUnavailable
from verve.core.etag import check_version
from verve.core.rls import system_role
from verve.core.schemas import UserRef
from verve.core.security import Principal
from verve.modules.approvals.engine import open_approval
from verve.modules.approvals.models import ApproverRule, SubjectType
from verve.modules.audit import service as audit
from verve.modules.identity.models import User
from verve.modules.identity.users import display_names
from verve.modules.org.models import Department, Employee
from verve.modules.recruiting.access import requisition_for
from verve.modules.recruiting.ai_errors import RubricDraftExists, RubricInvalid, RubricNotEditable
from verve.modules.recruiting.models import JobRubricRow, RequisitionRow, RubricStatus
from verve.modules.recruiting.screening_schemas import (
    Rubric,
    RubricCreate,
    RubricCriterionIn,
    RubricRevision,
    RubricUpdate,
    RubricView,
    ScreeningProvenance,
)

NO_SUCH_RUBRIC: Final = "No such rubric."
NO_DESCRIPTION: Final = "Add a job description first: a rubric is drafted from it."
NOT_A_RUBRIC: Final = "The model's draft was not a usable rubric; try again or write one by hand."
AI_UNAVAILABLE: Final = "AI drafting is unavailable now: write the rubric by hand, or try later."
# Revisions that are still being worked on: a job has at most one.
OPEN_STATUSES: Final = (RubricStatus.DRAFT, RubricStatus.PENDING_APPROVAL)
OPEN_INDEX: Final = "uq_job_rubrics_requisition_id_open"
# How long to wait after the AI budget runs out, when it does not say.
DEFAULT_RETRY_SECONDS: Final = 60


@dataclass(frozen=True, slots=True)
class RubricDeps:
    """What drafting a rubric needs beyond the session.

    Attributes:
        gateway: The model gateway.
    """

    gateway: Gateway


async def draft(
    session: AsyncSession, deps: RubricDeps, principal: Principal, requisition_id: uuid.UUID
) -> JobRubricRow:
    """Draft a rubric for a job from its description, as a new draft revision.

    The model is asked before anything is written, so no lock is held while it answers; the
    unique index on open revisions settles a race with another draft.

    Args:
        session: The caller's session.
        deps: The model gateway.
        principal: Who asks: HR or an admin.
        requisition_id: The job.

    Returns:
        The draft.

    Raises:
        NotFound: If the caller does not work on the job.
        RubricDraftExists: If the job has a draft or pending revision already.
        RubricInvalid: If the job has no description, or the model's draft is not a rubric.
        RateLimited: If the AI budget or quota is spent for now.
        ServiceUnavailable: If no model can draft now.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    await _no_open_revision(session, requisition.id)
    if not requisition.description_md.strip():
        raise RubricInvalid(NO_DESCRIPTION)
    job = await _job_for_rubric(session, requisition)
    try:
        outcome = await draft_rubric(deps.gateway, job)
    except ModelOutputError as error:
        raise RubricInvalid(NOT_A_RUBRIC) from error
    except (QuotaExhausted, BudgetExceeded) as error:
        retry = error.retry_after or DEFAULT_RETRY_SECONDS
        raise RateLimited(round(retry), AI_UNAVAILABLE) from error
    except ProviderUnavailable as error:
        raise ServiceUnavailable(AI_UNAVAILABLE) from error
    row = JobRubricRow(
        requisition_id=requisition.id,
        revision=await _next_revision(session, requisition.id),
        status=RubricStatus.DRAFT,
        criteria=_stored(outcome.criteria),
        drafted_by_ai=True,
        model=outcome.call.model,
        prompt_id=outcome.call.prompt_id,
        prompt_version=outcome.call.prompt_version,
        request_sha256=outcome.call.request_sha256,
        source=outcome.call.source,
        created_by=principal.user_id,
    )
    await _insert(session, row)
    await audit.record(
        session,
        action="rubric.drafted",
        entity_type="rubric",
        entity_id=row.id,
        after=_audited(row),
    )
    return row


async def create(
    session: AsyncSession, principal: Principal, requisition_id: uuid.UUID, body: RubricCreate
) -> JobRubricRow:
    """Store a rubric written by hand as a new draft revision.

    Raises:
        NotFound: If the caller does not work on the job.
        RubricDraftExists: If the job has a draft or pending revision already.
        RubricInvalid: If the criteria repeat a name or an id, or their weights do not add up
            to 100.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    await _no_open_revision(session, requisition.id)
    row = JobRubricRow(
        requisition_id=requisition.id,
        revision=await _next_revision(session, requisition.id),
        status=RubricStatus.DRAFT,
        criteria=_stored(checked_criteria(body.criteria)),
        drafted_by_ai=False,
        created_by=principal.user_id,
    )
    await _insert(session, row)
    await audit.record(
        session,
        action="rubric.created",
        entity_type="rubric",
        entity_id=row.id,
        after=_audited(row),
    )
    return row


async def update(
    session: AsyncSession,
    principal: Principal,
    rubric_id: uuid.UUID,
    body: RubricUpdate,
    if_match: frozenset[int],
) -> JobRubricRow:
    """Replace a draft rubric's criteria.

    Raises:
        NotFound: If there is no such rubric, or the caller does not work on its job.
        PreconditionFailed: If it changed since the caller read it.
        RubricNotEditable: If it is not a draft.
        RubricInvalid: If the criteria repeat a name or an id, or their weights do not add up
            to 100.
    """
    row = await rubric_for(session, principal, rubric_id, for_update=True)
    check_version(if_match, row.version)
    _editable(row)
    before = _audited(row)
    row.criteria = _stored(checked_criteria(body.criteria))
    await session.flush()
    await audit.record(
        session,
        action="rubric.updated",
        entity_type="rubric",
        entity_id=row.id,
        before=before,
        after=_audited(row),
    )
    return row


async def submit(
    session: AsyncSession, principal: Principal, rubric_id: uuid.UUID, if_match: frozenset[int]
) -> JobRubricRow:
    """Submit a draft rubric for HR's approval.

    The approval is asked on behalf of the revision's author (or, when the author has no
    employee record, of whoever submits it), so that person never decides it.

    Raises:
        NotFound: If there is no such rubric, or the caller does not work on its job.
        PreconditionFailed: If it changed since the caller read it.
        RubricNotEditable: If it is not a draft.
        Forbidden: If neither the author nor the caller has an employee record to ask as.
    """
    row = await rubric_for(session, principal, rubric_id, for_update=True)
    check_version(if_match, row.version)
    _editable(row)
    requester = await _requester(session, row.created_by, principal)
    approval = await open_approval(
        session,
        subject_type=SubjectType.RUBRIC,
        subject_id=row.id,
        employee=requester,
        rule=ApproverRule.HR,
    )
    # The status, the time and the approval change together: the table checks they agree.
    row.status = RubricStatus.PENDING_APPROVAL
    row.submitted_at = session_clock(session).now()
    row.approval_id = approval.id
    await session.flush()
    await audit.record(
        session,
        action="rubric.submitted",
        entity_type="rubric",
        entity_id=row.id,
        before={"status": RubricStatus.DRAFT},
        after={"status": row.status, "approval_id": approval.id, "revision": row.revision},
    )
    return row


async def view(
    session: AsyncSession, principal: Principal, requisition_id: uuid.UUID
) -> RubricView:
    """Return a job's approved and open rubric revisions and its history.

    Raises:
        NotFound: If the caller does not work on the job.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    rows = list(
        await session.scalars(
            select(JobRubricRow)
            .where(JobRubricRow.requisition_id == requisition.id)
            .order_by(JobRubricRow.revision.desc())
        )
    )
    approved = next((row for row in rows if row.status is RubricStatus.APPROVED), None)
    current = next((row for row in rows if row.status in OPEN_STATUSES), None)
    shown = [row for row in (approved, current) if row is not None]
    rubrics = dict(zip((row.id for row in shown), await to_rubrics(session, shown), strict=True))
    return RubricView(
        requisition_id=requisition.id,
        approved=None if approved is None else rubrics[approved.id],
        open=None if current is None else rubrics[current.id],
        history=[
            RubricRevision(
                id=row.id,
                revision=row.revision,
                status=row.status,
                drafted_by_ai=row.drafted_by_ai,
                created_at=row.created_at,
                decided_at=row.decided_at,
            )
            for row in rows
        ],
    )


async def rubric_for(
    session: AsyncSession, principal: Principal, rubric_id: uuid.UUID, *, for_update: bool = False
) -> JobRubricRow:
    """Return a rubric revision of a job the caller works on, locked for update if asked.

    Raises:
        NotFound: If there is no such revision, or the caller does not work on its job.
    """
    row = await session.get(JobRubricRow, rubric_id, with_for_update=for_update)
    if row is None:
        raise NotFound(NO_SUCH_RUBRIC)
    try:
        await requisition_for(session, principal, row.requisition_id)
    except NotFound as error:
        raise NotFound(NO_SUCH_RUBRIC) from error
    return row


async def approved_rubric(session: AsyncSession, requisition_id: uuid.UUID) -> JobRubricRow | None:
    """Return the job's approved rubric revision, the one screenings use, if it has one."""
    row: JobRubricRow | None = await session.scalar(
        select(JobRubricRow).where(
            JobRubricRow.requisition_id == requisition_id,
            JobRubricRow.status == RubricStatus.APPROVED,
        )
    )
    return row


def criteria_of(row: JobRubricRow) -> list[RubricCriterion]:
    """Return a stored revision's criteria, in order."""
    return [RubricCriterion.model_validate(criterion) for criterion in row.criteria]


async def to_rubric(session: AsyncSession, row: JobRubricRow) -> Rubric:
    """Return a rubric revision as the API shows it."""
    return (await to_rubrics(session, [row]))[0]


async def to_rubrics(session: AsyncSession, rows: Sequence[JobRubricRow]) -> list[Rubric]:
    """Return rubric revisions as the API shows them, naming who wrote and decided them.

    Users are private to themselves and to admins, so names are read as the system: the
    caller already sees the revisions that name them, and a name is all that is read.
    """
    ids = {row.created_by for row in rows} | {row.decided_by for row in rows if row.decided_by}
    async with system_role(session):
        names = await display_names(session, ids)
    return [
        Rubric(
            id=row.id,
            requisition_id=row.requisition_id,
            revision=row.revision,
            status=row.status,
            criteria=criteria_of(row),
            drafted_by_ai=row.drafted_by_ai,
            provenance=provenance_of(row),
            created_by=UserRef(id=row.created_by, name=names.get(row.created_by, "")),
            approval_id=row.approval_id,
            submitted_at=row.submitted_at,
            decided_at=row.decided_at,
            decided_by=None
            if row.decided_by is None
            else UserRef(id=row.decided_by, name=names.get(row.decided_by, "")),
            version=row.version,
        )
        for row in rows
    ]


def provenance_of(row: JobRubricRow) -> ScreeningProvenance | None:
    """Return the model and prompt that drafted a revision, when one did."""
    if not row.drafted_by_ai or row.prompt_id is None or row.prompt_version is None:
        return None
    return ScreeningProvenance(
        model=row.model,
        prompt_id=row.prompt_id,
        prompt_version=row.prompt_version,
        request_sha256=row.request_sha256,
        source=row.source,
    )


def checked_criteria(criteria: Sequence[RubricCriterionIn]) -> list[RubricCriterion]:
    """Return criteria written by hand with their ids, after the rules a rubric keeps.

    A criterion keeps the id it was sent with; a new one gets the lowest id not taken.

    Raises:
        RubricInvalid: If there are not four to eight criteria, two share a name or an id, or
            the weights do not add up to 100.
    """
    if not MIN_CRITERIA <= len(criteria) <= MAX_CRITERIA:
        raise RubricInvalid(
            f"A rubric has {MIN_CRITERIA} to {MAX_CRITERIA} criteria, not {len(criteria)}."
        )
    duplicate = first_duplicate(criterion.name for criterion in criteria)
    if duplicate is not None:
        raise RubricInvalid(f"Two criteria are named {duplicate!r}; each name must differ.")
    given = [criterion.id for criterion in criteria if criterion.id is not None]
    if len(set(given)) != len(given):
        raise RubricInvalid("Two criteria have the same id.")
    total = sum(criterion.weight for criterion in criteria)
    if total != TOTAL_WEIGHT:
        raise RubricInvalid(f"The weights add up to {total}; they must add up to {TOTAL_WEIGHT}.")
    free = (f"c{number}" for number in range(1, MAX_CRITERIA + 1) if f"c{number}" not in given)
    return [
        RubricCriterion(
            id=criterion.id or next(free),
            name=criterion.name,
            description=criterion.description,
            weight=criterion.weight,
            must_have=criterion.must_have,
        )
        for criterion in criteria
    ]


async def _no_open_revision(session: AsyncSession, requisition_id: uuid.UUID) -> None:
    """Refuse a new revision while the job has a draft or pending one."""
    open_revision = await session.scalar(
        select(JobRubricRow.revision).where(
            JobRubricRow.requisition_id == requisition_id,
            JobRubricRow.status.in_(OPEN_STATUSES),
        )
    )
    if open_revision is not None:
        raise RubricDraftExists(_open_detail(open_revision))


def _open_detail(revision: int) -> str:
    return f"Revision {revision} of this job's rubric is still open: edit it instead."


async def _next_revision(session: AsyncSession, requisition_id: uuid.UUID) -> int:
    latest = await session.scalar(
        select(func.max(JobRubricRow.revision)).where(JobRubricRow.requisition_id == requisition_id)
    )
    return int(latest or 0) + 1


async def _insert(session: AsyncSession, row: JobRubricRow) -> None:
    """Add a new revision; a draft that another request opened first is a conflict."""
    session.add(row)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as error:
        if violated_constraint(error) == OPEN_INDEX:
            raise RubricDraftExists(
                "Another draft of this job's rubric was just started."
            ) from error
        raise


async def _job_for_rubric(session: AsyncSession, requisition: RequisitionRow) -> JobForRubric:
    department = await session.get(Department, requisition.department_id)
    return JobForRubric(
        title=requisition.title,
        department="" if department is None else department.name,
        grade_from=requisition.grade_from,
        grade_to=requisition.grade_to,
        description_md=requisition.description_md,
    )


async def _requester(session: AsyncSession, author_id: uuid.UUID, principal: Principal) -> Employee:
    """Return the employee the approval is asked for: the author's, else the submitter's."""
    async with system_role(session):
        employee_id = await session.scalar(select(User.employee_id).where(User.id == author_id))
        employee = None if employee_id is None else await session.get(Employee, employee_id)
    if employee is None and principal.employee_id is not None:
        employee = await session.get(Employee, principal.employee_id)
    if employee is None:
        raise Forbidden("Only people with an employee record submit a rubric for approval.")
    return employee


def _editable(row: JobRubricRow) -> None:
    if row.status is not RubricStatus.DRAFT:
        state = row.status.value.replace("_", " ")
        raise RubricNotEditable(f"Revision {row.revision} is {state}: only a draft changes.")


def _stored(criteria: Sequence[RubricCriterion]) -> list[dict[str, Any]]:
    return [criterion.model_dump() for criterion in criteria]


def _audited(row: JobRubricRow) -> dict[str, Any]:
    """What the audit log keeps of a revision: never the model's raw answer, only the result."""
    return {
        "requisition_id": row.requisition_id,
        "revision": row.revision,
        "status": row.status,
        "drafted_by_ai": row.drafted_by_ai,
        "criteria": [
            {"id": c["id"], "name": c["name"], "weight": c["weight"], "must_have": c["must_have"]}
            for c in row.criteria
        ],
    }
