"""Payroll runs: creating and reading them, and every step HR takes on one.

A run moves `draft -> computing -> computed -> in_review -> finalized -> paid`, and from
`in_review` back to `draft` when it is reopened (or rejected in the approvals inbox). Each step
locks the run (as the system: only the system updates runs), checks the version the caller read
and the run's state, writes, audits, and records the event that tells others. A step the run's
state does not allow answers 409 `payroll-run-state`.

The compute itself runs in the background (`verve.modules.payroll.compute`): asking for it gives
the run a new token, and only the job holding the latest token may write results, so a compute
asked for again (after a stalled job, say) always wins over an older one.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, session_ids, violated_constraint
from verve.core.errors import Forbidden, NotFound
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_text, page_of
from verve.core.permissions import Permission, has_permission
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.approvals.engine import open_approval, pending_approval, withdraw_approval
from verve.modules.approvals.models import ApproverRule, Decision, SubjectType
from verve.modules.approvals.schemas import DecisionRequest
from verve.modules.approvals.service import decide
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.org.models import Employee
from verve.modules.payroll.counts import NO_ANOMALIES, open_anomaly_counts, people_counts
from verve.modules.payroll.errors import (
    FourEyes,
    NoRulesForPeriod,
    OpenAnomalies,
    PayrollRunExists,
    PayrollRunState,
    PeriodNotOpen,
)
from verve.modules.payroll.finalize import (
    FOUR_EYES,
    NO_SUCH_RUN,
    RUN_AGGREGATE,
    check_rules,
    lock_run,
    may_finalize,
    run_payload,
)
from verve.modules.payroll.models import PayrollRun as RunRow
from verve.modules.payroll.models import PayrollRunStatus
from verve.modules.payroll.periods import Month, book_year
from verve.modules.payroll.rules import RulesBook
from verve.modules.payroll.schemas import (
    PayrollAction,
    PayrollRun,
    PayrollRunCreate,
    PayrollRunReopen,
    PayrollRunSubmit,
)
from verve.modules.payroll.users import ref_of, user_refs

# A compute that has not finished ten minutes after it was asked for is taken as stalled, and
# may be asked for again.
COMPUTE_STALLED_AFTER: Final = timedelta(minutes=10)
RUNS_LISTING: Final = "payroll-runs"
PERIOD_CONSTRAINT: Final = "uq_payroll_runs_period"
COMPUTABLE: Final = (PayrollRunStatus.DRAFT, PayrollRunStatus.COMPUTED)


# Creating and reading


async def create_run(
    session: AsyncSession, principal: Principal, body: PayrollRunCreate, rules: RulesBook
) -> PayrollRun:
    """Create the run of the current or the previous month, in `draft`.

    Raises:
        PeriodNotOpen: If the month is neither this month nor the previous one.
        NoRulesForPeriod: If no loaded rules file covers the month's financial year.
        PayrollRunExists: If the month already has a run.
    """
    month = Month.parse(body.period)
    this_month = Month.of(session_clock(session).today())
    if month not in (this_month, this_month.previous()):
        raise PeriodNotOpen.for_field(
            "/body/period",
            f"Runs are made for this month ({this_month.key}) or the previous one "
            f"({this_month.previous().key}).",
        )
    if rules.get(book_year(month.fy)) is None:
        raise NoRulesForPeriod.for_field(
            "/body/period", f"No payroll rules file covers {month.fy}."
        )
    if await session.scalar(select(RunRow.id).where(RunRow.period == month.key)) is not None:
        raise PayrollRunExists(f"The run of {month.key} already exists.")
    run = RunRow(
        period=month.key,
        fy=month.fy,
        status=PayrollRunStatus.DRAFT,
        rules_version=None,
        created_by=principal.user_id,
        compute_requested_at=None,
        compute_token=None,
        computed_by=None,
        computed_at=None,
        progress_done=0,
        progress_total=0,
        last_error=None,
        submitted_by=None,
        submitted_at=None,
        finalized_by=None,
        finalized_at=None,
        paid_by=None,
        paid_at=None,
    )
    try:
        async with session.begin_nested():
            session.add(run)
    except IntegrityError as exc:
        # Two runs of the same month asked for at the same moment: the second one loses.
        if violated_constraint(exc) == PERIOD_CONSTRAINT:
            raise PayrollRunExists(f"The run of {month.key} already exists.") from exc
        raise
    await audit.record(
        session,
        action="payroll.created",
        entity_type=RUN_AGGREGATE,
        entity_id=run.id,
        after={"period": run.period, "fy": run.fy, "status": run.status},
    )
    return (await to_runs(session, principal, [run]))[0]


async def list_runs(
    session: AsyncSession, principal: Principal, *, cursor: str | None, limit: int
) -> tuple[list[PayrollRun], str | None]:
    """Return one page of runs, the newest month first."""
    query = select(RunRow)
    if cursor is not None:
        (after,) = decode_cursor(cursor, RUNS_LISTING, (key_text,))
        query = query.where(RunRow.period < after)
    rows = (await session.scalars(query.order_by(RunRow.period.desc()).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, RUNS_LISTING, lambda row: (row.period,))
    return await to_runs(session, principal, page), next_cursor


async def get_run(session: AsyncSession, principal: Principal, run_id: uuid.UUID) -> PayrollRun:
    """Return one run.

    Raises:
        NotFound: If there is no such run.
    """
    run = await session.get(RunRow, run_id)
    if run is None:
        raise NotFound(NO_SUCH_RUN)
    return (await to_runs(session, principal, [run]))[0]


# Steps


async def request_compute(
    session: AsyncSession, principal: Principal, run_id: uuid.UUID, expected: frozenset[int]
) -> PayrollRun:
    """Ask for a run's results to be computed (again), in the background.

    A draft or computed run may be computed; a run that is computing only once its compute
    has stalled. The new token makes any older compute's results be dropped.

    Raises:
        NotFound: If there is no such run.
        PreconditionFailed: If it changed since the caller read it.
        PayrollRunState: If its state does not allow a compute now.
    """
    run = await lock_run(session, run_id)
    check_version(expected, run.version)
    now = session_clock(session).now()
    if run.status not in COMPUTABLE and not _stalled(run, now):
        raise PayrollRunState(_state_detail(run, "computed"))
    token = session_ids(session).new()
    before = run.status
    async with system_role(session):
        run.status = PayrollRunStatus.COMPUTING
        run.compute_token = token
        run.computed_by = principal.user_id
        run.compute_requested_at = now
        run.progress_done = 0
        run.progress_total = 0
        run.last_error = None
    await audit.record(
        session,
        action="payroll.compute_requested",
        entity_type=RUN_AGGREGATE,
        entity_id=run.id,
        before={"status": before},
        after={"status": run.status},
    )
    await record_event(
        session,
        Topic.PAYROLL_COMPUTE_REQUESTED,
        Aggregate(RUN_AGGREGATE, run.id),
        # Not `token`: the audit helpers redact any value of that name.
        run_payload(run) | {"compute_token": token, "computed_by": principal.user_id},
    )
    return (await to_runs(session, principal, [run]))[0]


async def submit_run(  # noqa: PLR0913, PLR0917 - the step's run, body, version and rules
    session: AsyncSession,
    principal: Principal,
    run_id: uuid.UUID,
    body: PayrollRunSubmit,
    expected: frozenset[int],
    rules: RulesBook,
) -> PayrollRun:
    """Send a computed run for review: it waits on an approval that another HR user decides.

    Raises:
        NotFound: If there is no such run.
        PreconditionFailed: If it changed since the caller read it.
        PayrollRunState: If it is not computed.
        OpenAnomalies: If a high-severity anomaly is still open.
        RulesChanged: If it was computed under other rules than those loaded.
        Forbidden: If the caller has no employee record to ask as.
    """
    run = await lock_run(session, run_id)
    check_version(expected, run.version)
    if run.status is not PayrollRunStatus.COMPUTED:
        raise PayrollRunState(_state_detail(run, "sent for review"))
    high = (await open_anomaly_counts(session, [run.id])).get(run.id, NO_ANOMALIES).high
    if high:
        raise OpenAnomalies(
            f"{high} high-severity anomalies are open. Accept them with a note, or fix the "
            "inputs and compute again."
        )
    check_rules(run, rules)
    submitter = None
    if principal.employee_id is not None:
        submitter = await session.get(Employee, principal.employee_id)
    if submitter is None:
        raise Forbidden("Only HR users with an employee record may send a run for review.")
    async with system_role(session):
        run.status = PayrollRunStatus.IN_REVIEW
        run.submitted_by = principal.user_id
        run.submitted_at = session_clock(session).now()
    approval = await open_approval(
        session,
        subject_type=SubjectType.PAYROLL_RUN,
        subject_id=run.id,
        employee=submitter,
        rule=ApproverRule.HR,
    )
    await audit.record(
        session,
        action="payroll.submitted",
        entity_type=RUN_AGGREGATE,
        entity_id=run.id,
        before={"status": PayrollRunStatus.COMPUTED},
        after={"status": run.status, "note": body.note},
    )
    refs = await user_refs(session, [principal.user_id])
    await record_event(
        session,
        Topic.PAYROLL_REVIEW_REQUESTED,
        Aggregate(RUN_AGGREGATE, run.id),
        run_payload(run)
        | {
            "approval_id": approval.id,
            "employee_id": submitter.id,
            "submitted_by": principal.user_id,
            "submitted_by_name": refs[principal.user_id].name,
            "computed_by": run.computed_by,
            "note": body.note,
        },
    )
    return (await to_runs(session, principal, [run]))[0]


async def finalize_run(
    session: AsyncSession,
    principal: Principal,
    run_id: uuid.UUID,
    expected: frozenset[int],
    rules: RulesBook,
) -> PayrollRun:
    """Finalize a run in review by approving its pending approval, and release its payslips.

    Raises:
        NotFound: If there is no such run.
        PreconditionFailed: If it changed since the caller read it.
        PayrollRunState: If it is not in review.
        FourEyes: If the caller computed or submitted it.
        RulesChanged: If it was computed under other rules than those loaded.
    """
    run = await lock_run(session, run_id)
    check_version(expected, run.version)
    if run.status is not PayrollRunStatus.IN_REVIEW:
        raise PayrollRunState(_state_detail(run, "finalized"))
    if not may_finalize(principal, run):
        raise FourEyes(FOUR_EYES)
    approval = await pending_approval(session, SubjectType.PAYROLL_RUN, run.id)
    if approval is None:  # pragma: no cover - submitting a run opens its approval
        raise PayrollRunState("The run has no pending approval; reopen it and submit it again.")
    await decide(
        session,
        principal,
        approval.id,
        DecisionRequest(decision=Decision.APPROVE, note=None),
        frozenset({approval.version}),
        rules=rules,
    )
    return (await to_runs(session, principal, [run]))[0]


async def reopen_run(
    session: AsyncSession,
    principal: Principal,
    run_id: uuid.UUID,
    body: PayrollRunReopen,
    expected: frozenset[int],
) -> PayrollRun:
    """Take a run in review back to `draft`; its pending approval is cancelled with the note.

    Raises:
        NotFound: If there is no such run.
        PreconditionFailed: If it changed since the caller read it.
        PayrollRunState: If it is not in review.
    """
    run = await lock_run(session, run_id)
    check_version(expected, run.version)
    if run.status is not PayrollRunStatus.IN_REVIEW:
        raise PayrollRunState(_state_detail(run, "reopened"))
    approval = await pending_approval(session, SubjectType.PAYROLL_RUN, run.id)
    async with system_role(session):
        run.status = PayrollRunStatus.DRAFT
        run.submitted_by = None
        run.submitted_at = None
    if approval is not None:
        await withdraw_approval(session, approval, principal.user_id)
        async with system_role(session):
            approval.decision_note = body.note
    await audit.record(
        session,
        action="payroll.reopened",
        entity_type=RUN_AGGREGATE,
        entity_id=run.id,
        before={"status": PayrollRunStatus.IN_REVIEW},
        after={"status": run.status, "note": body.note},
    )
    return (await to_runs(session, principal, [run]))[0]


async def mark_paid(
    session: AsyncSession, principal: Principal, run_id: uuid.UUID, expected: frozenset[int]
) -> PayrollRun:
    """Record that a finalized run has been paid; a paid run never changes again.

    Raises:
        NotFound: If there is no such run.
        PreconditionFailed: If it changed since the caller read it.
        PayrollRunState: If it is not finalized.
    """
    run = await lock_run(session, run_id)
    check_version(expected, run.version)
    if run.status is not PayrollRunStatus.FINALIZED:
        raise PayrollRunState(_state_detail(run, "marked paid"))
    async with system_role(session):
        run.status = PayrollRunStatus.PAID
        run.paid_by = principal.user_id
        run.paid_at = session_clock(session).now()
    await audit.record(
        session,
        action="payroll.paid",
        entity_type=RUN_AGGREGATE,
        entity_id=run.id,
        before={"status": PayrollRunStatus.FINALIZED},
        after={"status": run.status},
    )
    return (await to_runs(session, principal, [run]))[0]


def _stalled(run: RunRow, now: datetime) -> bool:
    """Whether a computing run's compute was asked for more than ten minutes ago."""
    return (
        run.status is PayrollRunStatus.COMPUTING
        and run.compute_requested_at is not None
        and now - run.compute_requested_at > COMPUTE_STALLED_AFTER
    )


def _state_detail(run: RunRow, step: str) -> str:
    if run.status is PayrollRunStatus.COMPUTING:
        return f"The run is computing, so it cannot be {step} until the compute ends."
    return f"A run that is {run.status} cannot be {step}."


# Response bodies


def allowed_actions(principal: Principal, run: RunRow, now: datetime) -> list[PayrollAction]:
    """Return the steps the caller may take on a run now, by its state, their role and four eyes.

    Data checks (open high-severity anomalies, changed rules) are made when the step is taken.
    """
    runs = has_permission(principal, Permission.PAYROLL_RUN)
    finalizes = has_permission(principal, Permission.PAYROLL_FINALIZE)
    possible = {
        PayrollAction.COMPUTE: runs and (run.status in COMPUTABLE or _stalled(run, now)),
        PayrollAction.SUBMIT_REVIEW: runs and run.status is PayrollRunStatus.COMPUTED,
        PayrollAction.FINALIZE: finalizes
        and run.status is PayrollRunStatus.IN_REVIEW
        and may_finalize(principal, run),
        PayrollAction.REOPEN: runs and run.status is PayrollRunStatus.IN_REVIEW,
        PayrollAction.MARK_PAID: finalizes and run.status is PayrollRunStatus.FINALIZED,
    }
    return [action for action in PayrollAction if possible[action]]


async def to_runs(
    session: AsyncSession, principal: Principal, rows: Sequence[RunRow]
) -> list[PayrollRun]:
    """Return the response bodies of runs, with their counts, people and allowed steps."""
    ids = [row.id for row in rows]
    people = await people_counts(session, ids)
    anomalies = await open_anomaly_counts(session, ids)
    refs = await user_refs(
        session,
        [
            user_id
            for row in rows
            for user_id in (
                row.created_by,
                row.computed_by,
                row.submitted_by,
                row.finalized_by,
                row.paid_by,
            )
        ],
    )
    now = session_clock(session).now()
    return [
        PayrollRun(
            id=row.id,
            period=row.period,
            fy=row.fy,
            status=row.status,
            rules_version=row.rules_version,
            people=people.get(row.id, 0),
            progress_done=row.progress_done,
            progress_total=row.progress_total,
            last_error=row.last_error,
            open_anomalies=anomalies.get(row.id, NO_ANOMALIES),
            allowed_actions=allowed_actions(principal, row, now),
            created_by=refs[row.created_by],
            created_at=row.created_at,
            compute_requested_at=row.compute_requested_at,
            computed_by=ref_of(refs, row.computed_by),
            computed_at=row.computed_at,
            submitted_by=ref_of(refs, row.submitted_by),
            submitted_at=row.submitted_at,
            finalized_by=ref_of(refs, row.finalized_by),
            finalized_at=row.finalized_at,
            paid_by=ref_of(refs, row.paid_by),
            paid_at=row.paid_at,
            version=row.version,
        )
        for row in rows
    ]
