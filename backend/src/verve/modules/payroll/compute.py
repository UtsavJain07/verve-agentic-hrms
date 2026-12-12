"""The compute job of payroll runs, the consumer of `payroll.compute_requested`.

A compute runs in steps, each in its own transaction as the system:

1. It locks the run and goes on only while the run is computing with the event's token: a newer
   request has a newer token, and an older job then stops. It counts the people to pay.
2. One read transaction loads everything the month needs, in bulk (`inputs`).
3. The pay engine works out each person's payslip and anomalies in memory, by employee code
   (`calculate`). Every 50 people the job records how far it got, without changing the run's
   version, and tells HR's open pages; a job whose token is no longer current stops there.
4. It locks the run again, checks the token again, and replaces the run's results: payslips,
   lines and totals are rewritten and anomalies merged (`results`). The run is `computed`.

A person whose inputs the engine refuses gets a `compute_error` anomaly and no payslip. Any other
error in the data sends the run back to `draft`, with the reason in `last_error`, and is not
retried: computing again would fail the same way. A database outage raises instead, so the queue
retries the job, which then starts again from the first step. The same inputs always give the
same results, apart from ids and timestamps.

HR's pages hear of every step over the broker (`payroll.progress`, with the run's id only), after
it commits. Publishing is best effort: a page that missed an event reads the run when it polls.
"""

import asyncio
import uuid
from dataclasses import dataclass
from typing import Final

import structlog
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.broker import PAYROLL_PROGRESS_EVENT, Broker, BrokerEvent, BrokerUnavailableError
from verve.core.context import system_context
from verve.core.db import rows_changed, session_clock, session_ids, transaction
from verve.core.security import Role
from verve.jobs.deps import JobDeps
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, load_event, record_event
from verve.modules.identity.models import User
from verve.modules.payroll import calculate
from verve.modules.payroll.counts import NO_ANOMALIES, open_anomaly_counts
from verve.modules.payroll.finalize import RUN_AGGREGATE, run_payload
from verve.modules.payroll.inputs import count_people, load_inputs
from verve.modules.payroll.models import (
    PayrollAnomaly,
    PayrollRun,
    PayrollRunStatus,
    PayrollRunTotals,
    Payslip,
    PayslipLine,
)
from verve.modules.payroll.periods import Month, book_year
from verve.modules.payroll.results import (
    AnomalyResult,
    ComputeDataError,
    PayslipResult,
    RunResults,
    merge_anomalies,
    payslip_rows,
    totals_row,
)

JOB_REASON: Final = "payroll compute"
PROGRESS_EVERY: Final = 50
PUBLISH_TIMEOUT_SECONDS: Final = 2.0
LAST_ERROR_LENGTH: Final = 500
# What the queue retries: the database could not be reached or answered too slowly.
OUTAGES: Final = (OperationalError, InterfaceError, PoolTimeoutError, OSError, TimeoutError)

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _Job:
    """A compute that may go on.

    Attributes:
        run_id: The run.
        token: The token of the request it serves.
        month: The run's month.
        fy: The run's financial year, such as `FY2026-27`.
        hr_users: The active HR users, who hear of its progress.
    """

    run_id: uuid.UUID
    token: uuid.UUID
    month: Month
    fy: str
    hr_users: tuple[uuid.UUID, ...]


async def run(deps: JobDeps, event_id: uuid.UUID) -> None:
    """Compute the payroll run that the event `event_id` asks for.

    Args:
        deps: The worker's sessions, broker, clock and payroll rules.
        event_id: The `payroll.compute_requested` event.

    Raises:
        Exception: A database outage, for the queue to retry the job.
    """
    job = await _start(deps, event_id)
    if job is None:
        return
    await _publish(deps.broker, job)
    try:
        results = await _compute(deps, job)
        stored = results is not None and await _store(deps, job, results)
    except Exception as exc:
        if outage(exc):
            raise
        if isinstance(exc, ComputeDataError):
            log.warning("payroll_compute_refused", run_id=str(job.run_id), reason=str(exc))
        else:
            log.exception("payroll_compute_failed", run_id=str(job.run_id))
        stored = await _fail(deps, job, failure_reason(exc))
    if stored:
        await _publish(deps.broker, job)


def outage(exc: BaseException) -> bool:
    """Return whether an error is the database's or the network's, not the data's."""
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    return isinstance(exc, OUTAGES)


def failure_reason(exc: Exception) -> str:
    """Return the `last_error` of a compute that failed on its data.

    Only the compute's own refusals are shown as they are: another error's message may hold
    the database's statement or values.
    """
    if isinstance(exc, ComputeDataError):
        reason = str(exc)
    else:
        reason = (
            f"The compute failed unexpectedly ({type(exc).__name__}); the worker's log has "
            "the details. Check the month's inputs and compute again."
        )
    return reason[:LAST_ERROR_LENGTH]


# Steps


async def _start(deps: JobDeps, event_id: uuid.UUID) -> _Job | None:
    """Check the run still waits for this compute, count its people and find who hears of it."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        event = await load_event(session, event_id)
        if event is None:
            log.info("event_gone", consumer="payroll_compute", event_id=str(event_id))
            return None
        token = _token(event.payload.get("compute_token"))
        run = await _lock(session, event.aggregate_id)
        if run is None or token is None or not _current(run, token):
            log.info(
                "payroll_compute_superseded",
                event_id=str(event_id),
                run_id=str(event.aggregate_id),
            )
            return None
        month = Month.parse(run.period)
        await _bookkeep(session, run.id, done=0, total=await count_people(session, month))
        hr_users = await session.scalars(
            select(User.id).where(User.role == Role.HR, User.is_active).order_by(User.id)
        )
        return _Job(run.id, token, month, run.fy, tuple(hr_users))


async def _compute(deps: JobDeps, job: _Job) -> RunResults | None:
    """Load the month and pay everyone; `None` when a newer compute took over meanwhile.

    Raises:
        ComputeDataError: If no rules cover the month, or its inputs cannot be computed.
    """
    rules = deps.payroll_rules.get(book_year(job.fy))
    if rules is None:
        raise ComputeDataError(f"No payroll rules file covers {job.fy}; the run cannot be paid.")
    history_from = calculate.history_start(job.month, rules)
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        inputs = await load_inputs(
            session, job.month, deps.clock.today(), history_from=history_from
        )
    calculator = calculate.prepare(inputs, rules)
    people = len(inputs.people)
    payslips: list[PayslipResult] = []
    anomalies: list[AnomalyResult] = []
    for done, person in enumerate(inputs.people, start=1):
        pay = calculator.pay(person)
        if pay.payslip is not None:
            payslips.append(pay.payslip)
        anomalies.extend(pay.anomalies)
        if (
            done % PROGRESS_EVERY == 0
            and done < people
            and not await _progress(deps, job, done, people)
        ):
            return None
    return RunResults(
        people=people,
        payslips=tuple(payslips),
        anomalies=tuple(anomalies),
        totals=calculator.totals(),
        rules_version=calculator.rules_version,
    )


async def _progress(deps: JobDeps, job: _Job, done: int, total: int) -> bool:
    """Record how far the compute got and tell HR; `False` when a newer compute took over."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        current = await _bookkeep(session, job.run_id, done=done, total=total, token=job.token)
    if not current:
        log.info("payroll_compute_superseded", run_id=str(job.run_id))
        return False
    await _publish(deps.broker, job)
    return True


async def _store(deps: JobDeps, job: _Job, results: RunResults) -> bool:
    """Replace the run's results and mark it computed; `False` when a newer compute took over."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        run = await _lock(session, job.run_id)
        if run is None or not _current(run, job.token):
            log.info("payroll_compute_superseded", run_id=str(job.run_id))
            return False
        now = session_clock(session).now()
        for table in (PayslipLine, Payslip, PayrollRunTotals):
            await session.execute(
                delete(table).where(table.run_id == run.id),
                execution_options={"synchronize_session": False},
            )
        payslips, lines = payslip_rows(
            results, run_id=run.id, period=run.period, now=now, new_id=session_ids(session).new
        )
        if payslips:
            await session.execute(insert(Payslip), payslips)
        if lines:
            await session.execute(insert(PayslipLine), lines)
        await session.execute(
            insert(PayrollRunTotals).values(totals_row(results, run_id=run.id, now=now))
        )
        earlier = await session.scalars(
            select(PayrollAnomaly).where(PayrollAnomaly.run_id == run.id).with_for_update()
        )
        session.add_all(merge_anomalies(run.id, earlier.all(), results.anomalies))
        run.status = PayrollRunStatus.COMPUTED
        run.computed_at = now
        run.rules_version = results.rules_version
        run.progress_done = run.progress_total = results.people
        run.last_error = None
        await session.flush()
        counts = (await open_anomaly_counts(session, [run.id])).get(run.id, NO_ANOMALIES)
        await audit.record(
            session,
            action="payroll.computed",
            entity_type=RUN_AGGREGATE,
            entity_id=run.id,
            before={"status": PayrollRunStatus.COMPUTING},
            after={
                "status": run.status,
                "rules_version": run.rules_version,
                "people": results.people,
                "payslips": len(payslips),
                "open_anomalies": counts.high + counts.medium + counts.low,
            },
        )
        await record_event(
            session,
            Topic.PAYROLL_COMPUTED,
            Aggregate(RUN_AGGREGATE, run.id),
            run_payload(run)
            | {
                "ok": True,
                "computed_by": run.computed_by,
                "people": results.people,
                "payslips": len(payslips),
                "open_anomalies": counts.high + counts.medium + counts.low,
                "open_high": counts.high,
            },
        )
    return True


async def _fail(deps: JobDeps, job: _Job, reason: str) -> bool:
    """Send the run back to draft with why its compute failed; `False` when it was superseded."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        run = await _lock(session, job.run_id)
        if run is None or not _current(run, job.token):
            log.info("payroll_compute_superseded", run_id=str(job.run_id))
            return False
        run.status = PayrollRunStatus.DRAFT
        run.last_error = reason
        run.progress_done = 0
        await audit.record(
            session,
            action="payroll.compute_failed",
            entity_type=RUN_AGGREGATE,
            entity_id=run.id,
            before={"status": PayrollRunStatus.COMPUTING},
            after={"status": run.status, "last_error": reason},
        )
        await record_event(
            session,
            Topic.PAYROLL_COMPUTED,
            Aggregate(RUN_AGGREGATE, run.id),
            run_payload(run) | {"ok": False, "computed_by": run.computed_by, "error": reason},
        )
    return True


# Helpers


async def _lock(session: AsyncSession, run_id: uuid.UUID) -> PayrollRun | None:
    return await session.get(PayrollRun, run_id, with_for_update=True, populate_existing=True)


def _current(run: PayrollRun, token: uuid.UUID) -> bool:
    """Whether the run still waits for the compute that holds `token`."""
    return run.status is PayrollRunStatus.COMPUTING and run.compute_token == token


def _token(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def _bookkeep(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    done: int,
    total: int,
    token: uuid.UUID | None = None,
) -> bool:
    """Record a compute's progress as a plain UPDATE, which keeps the run's version.

    With a token, only a run that still waits for that compute changes.

    Returns:
        Whether the run changed.
    """
    statement = (
        update(PayrollRun)
        .where(PayrollRun.id == run_id)
        .values(progress_done=done, progress_total=total)
    )
    if token is not None:
        statement = statement.where(
            PayrollRun.status == PayrollRunStatus.COMPUTING, PayrollRun.compute_token == token
        )
    result = await session.execute(statement, execution_options={"synchronize_session": False})
    return rows_changed(result) > 0


async def _publish(broker: Broker, job: _Job) -> None:
    """Tell each active HR user's open pages that the run moved on, until a publish fails.

    After a failure the rest are skipped: the broker is most likely down for them too.
    """
    event = BrokerEvent(PAYROLL_PROGRESS_EVENT, job.run_id)
    for sent, user_id in enumerate(job.hr_users):
        try:
            async with asyncio.timeout(PUBLISH_TIMEOUT_SECONDS):
                await broker.publish(user_id, event)
        except (TimeoutError, BrokerUnavailableError) as exc:
            log.warning(
                "broker_publish_failed",
                run_id=str(job.run_id),
                error="timed out" if isinstance(exc, TimeoutError) else str(exc),
                unsent=len(job.hr_users) - sent,
            )
            return
