"""Payroll anomalies: listing a run's, and accepting them with a note.

A compute flags what looks unusual about a person's pay. HR accepts an anomaly with a note
while its run is `computed`; an open high-severity anomaly keeps the run from review, and an
accepted one stays accepted through a recompute as long as its details do not change.
Accepting locks the run first, then the anomaly, the order a compute writes them in, so an
accept and a compute asked for at the same moment take turns.
"""

import uuid
from collections.abc import Sequence
from http import HTTPStatus
from typing import Final

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.core.context import RequestContext
from verve.core.db import session_clock, transaction
from verve.core.errors import PROBLEM_TYPE_PREFIX, DomainError, NotFound, database_problem
from verve.core.etag import check_version
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.org.cards import load_cards
from verve.modules.org.models import Employee
from verve.modules.payroll.errors import AnomalyNotOpen
from verve.modules.payroll.finalize import NO_SUCH_RUN, lock_run
from verve.modules.payroll.models import AnomalySeverity, AnomalyStatus, PayrollRunStatus
from verve.modules.payroll.models import PayrollAnomaly as AnomalyRow
from verve.modules.payroll.models import PayrollRun as RunRow
from verve.modules.payroll.schemas import (
    AnomalyAccept,
    BulkAnomalyAccept,
    BulkAnomalyItemResult,
    BulkAnomalyResult,
    PayrollAnomaly,
)
from verve.modules.payroll.users import ref_of, user_refs

NO_SUCH_ANOMALY: Final = "There is no such anomaly."
# High-severity anomalies first: they keep a run from review.
SEVERITY_ORDER: Final = case(
    (AnomalyRow.severity == AnomalySeverity.HIGH, 0),
    (AnomalyRow.severity == AnomalySeverity.MEDIUM, 1),
    else_=2,
)


async def list_anomalies(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    status: AnomalyStatus | None,
    severity: AnomalySeverity | None,
) -> list[PayrollAnomaly]:
    """Return a run's anomalies: high severity first, then by employee code and rule.

    Raises:
        NotFound: If there is no such run.
    """
    if await session.get(RunRow, run_id) is None:
        raise NotFound(NO_SUCH_RUN)
    query = (
        select(AnomalyRow)
        .join(Employee, Employee.id == AnomalyRow.employee_id)
        .where(AnomalyRow.run_id == run_id)
    )
    if status is not None:
        query = query.where(AnomalyRow.status == status)
    if severity is not None:
        query = query.where(AnomalyRow.severity == severity)
    rows = await session.scalars(query.order_by(SEVERITY_ORDER, Employee.code, AnomalyRow.rule))
    return await to_anomalies(session, rows.all())


async def accept(
    session: AsyncSession,
    principal: Principal,
    anomaly_id: uuid.UUID,
    body: AnomalyAccept,
    expected_versions: frozenset[int],
) -> PayrollAnomaly:
    """Accept an open anomaly of a computed run, with a note.

    Raises:
        NotFound: If there is no such anomaly.
        PreconditionFailed: If it changed since the caller read it.
        AnomalyNotOpen: If it is accepted or fixed already, or its run is not `computed`.
    """
    anomaly = await session.get(AnomalyRow, anomaly_id)
    if anomaly is None:
        raise NotFound(NO_SUCH_ANOMALY)
    run = await lock_run(session, anomaly.run_id)
    # Only the system updates anomalies, so only the system may lock one.
    async with system_role(session):
        await session.refresh(anomaly, with_for_update=True)
    check_version(expected_versions, anomaly.version)
    if anomaly.status is not AnomalyStatus.OPEN:
        raise AnomalyNotOpen(f"The anomaly is already {anomaly.status}.")
    if run.status is not PayrollRunStatus.COMPUTED:
        raise AnomalyNotOpen(
            f"Anomalies are accepted while their run is computed; this run is {run.status}."
        )
    async with system_role(session):
        anomaly.status = AnomalyStatus.ACCEPTED
        anomaly.note = body.note
        anomaly.decided_by = principal.user_id
        anomaly.decided_at = session_clock(session).now()
    await audit.record(
        session,
        action="payroll_anomaly.accepted",
        entity_type="payroll_anomaly",
        entity_id=anomaly.id,
        before={"status": AnomalyStatus.OPEN},
        after={"status": anomaly.status, "note": body.note},
    )
    return (await to_anomalies(session, [anomaly]))[0]


async def accept_many(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    principal: Principal,
    body: BulkAnomalyAccept,
) -> BulkAnomalyResult:
    """Accept several anomalies with one note, each in its own transaction.

    One failure (a stale version, an anomaly fixed by a recompute) does not undo the others;
    the result lists what happened to each, in the order given.
    """
    results = []
    note = AnomalyAccept(note=body.note)
    for item in body.items:
        try:
            async with transaction(sessions, context) as session:
                accepted = await accept(
                    session, principal, item.id, note, frozenset({item.version})
                )
        except Exception as exc:  # noqa: BLE001 - each failure becomes that item's result
            results.append(_failure(item.id, exc))
            continue
        results.append(BulkAnomalyItemResult(id=item.id, status=HTTPStatus.OK, anomaly=accepted))
    failed = sum(1 for result in results if result.anomaly is None)
    return BulkAnomalyResult(results=results, succeeded=len(results) - failed, failed=failed)


def _failure(anomaly_id: uuid.UUID, exc: Exception) -> BulkAnomalyItemResult:
    """Return an item's result for a failure that is the client's to handle, or re-raise."""
    problem = database_problem(exc) or (exc if isinstance(exc, DomainError) else None)
    if problem is None:
        raise exc
    return BulkAnomalyItemResult(
        id=anomaly_id,
        status=problem.status,
        problem_type=PROBLEM_TYPE_PREFIX + problem.slug,
        detail=problem.detail,
    )


async def to_anomalies(session: AsyncSession, rows: Sequence[AnomalyRow]) -> list[PayrollAnomaly]:
    """Return the response bodies of anomalies, with their people and who accepted them."""
    cards = await load_cards(session, {row.employee_id for row in rows})
    refs = await user_refs(session, [row.decided_by for row in rows])
    return [
        PayrollAnomaly(
            id=row.id,
            run_id=row.run_id,
            employee=cards[row.employee_id],
            rule=row.rule,
            severity=row.severity,
            details=row.details,
            status=row.status,
            note=row.note,
            accepted_by=ref_of(refs, row.decided_by),
            accepted_at=row.decided_at,
            version=row.version,
        )
        for row in rows
    ]
