"""How many people a run pays and how many of its anomalies are open, for several runs at once."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.modules.payroll.models import AnomalySeverity, AnomalyStatus, PayrollAnomaly, Payslip
from verve.modules.payroll.schemas import AnomalyCounts

NO_ANOMALIES = AnomalyCounts(high=0, medium=0, low=0)


async def people_counts(
    session: AsyncSession, run_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Return how many payslips each run's latest results hold; runs without any are left out."""
    if not run_ids:
        return {}
    rows = await session.execute(
        select(Payslip.run_id, func.count())
        .where(Payslip.run_id.in_(run_ids))
        .group_by(Payslip.run_id)
    )
    return dict(rows.all())


async def open_anomaly_counts(
    session: AsyncSession, run_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, AnomalyCounts]:
    """Return each run's open anomalies by severity; runs without any are left out."""
    if not run_ids:
        return {}
    rows = await session.execute(
        select(PayrollAnomaly.run_id, PayrollAnomaly.severity, func.count())
        .where(PayrollAnomaly.run_id.in_(run_ids), PayrollAnomaly.status == AnomalyStatus.OPEN)
        .group_by(PayrollAnomaly.run_id, PayrollAnomaly.severity)
    )
    counts: dict[uuid.UUID, dict[AnomalySeverity, int]] = {}
    for run_id, severity, count in rows:
        counts.setdefault(run_id, {})[severity] = count
    return {
        run_id: AnomalyCounts(
            high=by_severity.get(AnomalySeverity.HIGH, 0),
            medium=by_severity.get(AnomalySeverity.MEDIUM, 0),
            low=by_severity.get(AnomalySeverity.LOW, 0),
        )
        for run_id, by_severity in counts.items()
    }
