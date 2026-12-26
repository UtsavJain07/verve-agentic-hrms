"""Pinned answers: a question's SQL and chart kept on the Command Center and run again.

A person pins at most eight answers, each of their own answered questions, once per statement.
Listing re-validates each pin for the viewer's role and runs it; a pin the role may no longer
read comes back with the problem "no longer available" instead of rows.

Pinning takes a transaction-scoped advisory lock per person, so two pins at once cannot pass the
limit together.
"""

import hashlib
import uuid
from typing import Final

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.analytics.answer import AnalyticsDeps
from verve.ai.analytics.charts import ChartSpec, check_chart
from verve.ai.analytics.execute import ExecutionError, run_validated
from verve.ai.analytics.models import AnalyticsQueryRow, AnalyticsQueryStatus
from verve.ai.analytics.validate import SqlRejection, validate_sql
from verve.core.context import Channel, RequestContext
from verve.core.db import transaction
from verve.core.errors import NotFound
from verve.core.security import Principal
from verve.modules.analytics.errors import PinLimit
from verve.modules.analytics.models import AnalyticsPinRow
from verve.modules.analytics.schemas import AnalyticsPin
from verve.modules.analytics.service import result_of
from verve.modules.audit import service as audit

MAX_PINS: Final = 8
NO_LONGER_AVAILABLE: Final = "no longer available"
NOT_RUN: Final = "not available right now"
MAX_TITLE: Final = 80
_LOCK: Final = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")


async def pin(
    session: AsyncSession, principal: Principal, query_id: uuid.UUID
) -> tuple[AnalyticsPin, bool]:
    """Pin one of the principal's answered questions.

    Args:
        session: The principal's session.
        principal: Who pins.
        query_id: The answered question.

    Returns:
        The pin, and whether it is new (an existing pin of the same statement is returned).

    Raises:
        NotFound: If the principal has no answered question of that id.
        PinLimit: If the principal has eight pins already.
    """
    await session.execute(_LOCK, {"key": f"analytics_pins:{principal.user_id}"})
    asked = await session.get(AnalyticsQueryRow, query_id)
    if (
        asked is None
        or asked.user_id != principal.user_id
        or asked.status is not AnalyticsQueryStatus.ANSWERED
        or asked.sql is None
        or asked.chart is None
    ):
        raise NotFound("You have no answered question with that id.")
    digest = hashlib.sha256(asked.sql.encode()).hexdigest()
    existing = await session.scalar(
        select(AnalyticsPinRow).where(
            AnalyticsPinRow.user_id == principal.user_id, AnalyticsPinRow.sql_sha256 == digest
        )
    )
    if existing is not None:
        return to_pin(existing), False
    count = await session.scalar(
        select(func.count())
        .select_from(AnalyticsPinRow)
        .where(AnalyticsPinRow.user_id == principal.user_id)
    )
    if (count or 0) >= MAX_PINS:
        raise PinLimit(f"You have {MAX_PINS} pins already: unpin one first.")
    title = str(asked.chart.get("title") or asked.question)[:MAX_TITLE]
    row = AnalyticsPinRow(
        user_id=principal.user_id,
        question=asked.question,
        sql=asked.sql,
        sql_sha256=digest,
        chart=asked.chart,
        title=title,
        query_id=asked.id,
    )
    session.add(row)
    await session.flush()
    await audit.record(
        session,
        action="analytics_pin.created",
        entity_type="analytics_pin",
        entity_id=row.id,
        after={"query_id": str(asked.id), "title": title},
    )
    return to_pin(row), True


async def list_with_results(deps: AnalyticsDeps, principal: Principal) -> list[AnalyticsPin]:
    """Return the principal's pins, oldest first, each validated and run again for them."""
    context = RequestContext(principal=principal, channel=Channel.UI)
    async with transaction(deps.sessions, context) as session:
        rows = (
            await session.scalars(
                select(AnalyticsPinRow)
                .where(AnalyticsPinRow.user_id == principal.user_id)
                .order_by(AnalyticsPinRow.created_at, AnalyticsPinRow.id)
            )
        ).all()
    today = deps.clock.today()
    pins: list[AnalyticsPin] = []
    for row in rows:
        checked = validate_sql(row.sql, deps.catalogue, role=principal.role)
        if isinstance(checked, SqlRejection):
            pins.append(to_pin(row, problem=NO_LONGER_AVAILABLE))
            continue
        try:
            result = await run_validated(deps.analytics_sessions, context, checked, today=today)
        except ExecutionError:
            pins.append(to_pin(row, problem=NOT_RUN))
            continue
        chart = check_chart(ChartSpec.model_validate(row.chart), result.columns, result.rows)
        pins.append(to_pin(row, chart=chart).model_copy(update={"result": result_of(result)}))
    return pins


async def unpin(session: AsyncSession, principal: Principal, pin_id: uuid.UUID) -> None:
    """Remove one of the principal's pins.

    Raises:
        NotFound: If the principal has no pin of that id.
    """
    row = await session.get(AnalyticsPinRow, pin_id)
    if row is None or row.user_id != principal.user_id:
        raise NotFound("You have no pin with that id.")
    await session.delete(row)
    await session.flush()
    await audit.record(
        session,
        action="analytics_pin.deleted",
        entity_type="analytics_pin",
        entity_id=pin_id,
        before={"query_id": None if row.query_id is None else str(row.query_id)},
    )


def to_pin(
    row: AnalyticsPinRow, *, chart: ChartSpec | None = None, problem: str | None = None
) -> AnalyticsPin:
    """Return a pin as the API shows it, without its rows."""
    return AnalyticsPin(
        id=row.id,
        question=row.question,
        title=row.title,
        sql=row.sql,
        chart=chart if chart is not None else ChartSpec.model_validate(row.chart),
        query_id=row.query_id,
        created_at=row.created_at,
        result=None,
        problem=problem,
    )
