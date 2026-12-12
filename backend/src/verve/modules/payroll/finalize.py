"""Approval hooks of payroll runs: who may decide, settling a decision, who may finalize.

A run in review waits on one approval, which HR decides as a group. Four eyes: whoever asked for
the run's latest compute or sent it for review never finalizes it, and admins never do; a CHECK
in the database holds the same rule. The approvals service asks `may_finalize` before a
decision and calls `settle_payroll_run` with it, and a run's finalize route decides the same
approval through that service. The run is always locked before its approval, as leave locks the
balance first, so two decisions at the same moment take turns.
"""

import uuid
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.errors import NotFound
from verve.core.rls import system_role
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.identity.models import User
from verve.modules.notifications.rules import Recipient
from verve.modules.payroll.errors import FourEyes, PayrollRunState, RulesChanged
from verve.modules.payroll.models import PayrollRun, PayrollRunStatus
from verve.modules.payroll.periods import book_year
from verve.modules.payroll.rules import RulesBook
from verve.modules.payroll.users import user_refs

RUN_AGGREGATE: Final = "payroll_run"
NO_SUCH_RUN: Final = "There is no such payroll run."
FOUR_EYES: Final = "Whoever computed or submitted a run cannot finalize it; another HR user must."


async def lock_run(session: AsyncSession, run_id: uuid.UUID) -> PayrollRun:
    """Lock a run until the transaction ends, and read its latest state.

    Only the system updates runs, so only the system may lock one; every caller has already
    been allowed to act on runs.

    Raises:
        NotFound: If there is no such run.
    """
    async with system_role(session):
        run = await session.get(PayrollRun, run_id, with_for_update=True, populate_existing=True)
    if run is None:
        raise NotFound(NO_SUCH_RUN)
    return run


def may_finalize(principal: Principal, run: PayrollRun) -> bool:
    """Return whether someone may finalize a run: HR, and neither its preparer nor submitter."""
    return principal.role is Role.HR and principal.user_id not in (
        run.computed_by,
        run.submitted_by,
    )


def check_rules(run: PayrollRun, book: RulesBook) -> None:
    """Refuse a step on a run whose results were computed under other rules than those loaded.

    Raises:
        RulesChanged: If the rules of the run's year changed, or are no longer loaded.
    """
    rules = book.get(book_year(run.fy))
    if rules is None or rules.version != run.rules_version:
        raise RulesChanged(
            "The payroll rules changed since this run was computed. Compute it again first."
        )


def run_payload(run: PayrollRun) -> dict[str, Any]:
    """Return what every event about a run carries for its messages."""
    return {"run_id": run.id, "period": run.period, "fy": run.fy}


async def settle_payroll_run(  # noqa: PLR0913 - the decision, its decider and the loaded rules
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    approved: bool,
    note: str | None,
    decider: Principal,
    rules: RulesBook,
) -> dict[str, Any]:
    """Apply a decision on a run in review: approval finalizes it, rejection returns it to draft.

    The approvals service calls it inside its transaction, after it locked the run and the
    approval and checked the decider. Finalizing releases the payslips to the people paid.

    Returns:
        The payload of the `payroll.decided` event.

    Raises:
        PayrollRunState: If the run is no longer in review.
        FourEyes: If the decider computed or submitted the run.
        RulesChanged: If the run was computed under other rules than those loaded.
    """
    run = await lock_run(session, run_id)
    if run.status is not PayrollRunStatus.IN_REVIEW:
        raise PayrollRunState(f"The run is {run.status}, not in review.")
    refs = await user_refs(session, [decider.user_id])
    payload = run_payload(run) | {
        "computed_by": run.computed_by,
        "submitted_by": run.submitted_by,
        "decided_by_name": refs[decider.user_id].name if decider.user_id in refs else "",
        "note": note,
    }
    if approved:
        await _finalize(session, run, decider, rules)
        return payload | {"decision": "finalized"}
    async with system_role(session):
        run.status = PayrollRunStatus.DRAFT
        run.submitted_by = None
        run.submitted_at = None
    await audit.record(
        session,
        action="payroll.returned",
        entity_type=RUN_AGGREGATE,
        entity_id=run.id,
        before={"status": PayrollRunStatus.IN_REVIEW},
        after={"status": run.status, "note": note},
    )
    return payload | {"decision": "returned"}


async def _finalize(
    session: AsyncSession, run: PayrollRun, decider: Principal, rules: RulesBook
) -> None:
    if not may_finalize(decider, run):
        raise FourEyes(FOUR_EYES)
    check_rules(run, rules)
    async with system_role(session):
        run.status = PayrollRunStatus.FINALIZED
        run.finalized_by = decider.user_id
        run.finalized_at = session_clock(session).now()
    await audit.record(
        session,
        action="payroll.finalized",
        entity_type=RUN_AGGREGATE,
        entity_id=run.id,
        before={"status": PayrollRunStatus.IN_REVIEW},
        after={"status": run.status, "rules_version": run.rules_version},
    )
    await record_event(
        session, Topic.PAYSLIP_RELEASED, Aggregate(RUN_AGGREGATE, run.id), run_payload(run)
    )


async def eligible_finalizers(session: AsyncSession, run_id: uuid.UUID) -> list[Recipient]:
    """Return the active HR users who may finalize a run: neither its preparer nor its submitter.

    They hear that the run waits for review, and are reminded while its approval is pending.

    Args:
        session: A session in a `system` context.
        run_id: The payroll run.

    Returns:
        The recipients, in a stable order; none when the run no longer exists.
    """
    run = await session.get(PayrollRun, run_id)
    if run is None:
        return []
    query = select(User.id, User.email).where(User.role == Role.HR, User.is_active)
    for preparer in {run.computed_by, run.submitted_by} - {None}:
        query = query.where(User.id != preparer)
    rows = await session.execute(query.order_by(User.id))
    return [Recipient(user_id, email) for user_id, email in rows]
