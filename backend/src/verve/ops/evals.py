"""Loading evaluation reports from the command line into the quality tables.

`verve evals load <folder> [--if-changed]` reads each `<run>/summary.json` with its
`results.jsonl`, validated against schema 1 (`verve.ai.quality.reports`), and writes each run with
its results in the caller's transaction, as the system. With `--if-changed`, a run whose report
digest matches the stored one is skipped. Every run is validated before anything is written, so a
folder that fails validation is refused with its path (`ReportRefused`) and nothing of the load is
written. Loading is a data load, logged with its counts (`eval_reports_loaded`), not audited.
"""

from dataclasses import dataclass
from pathlib import Path

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.quality.loader import ReportRefused, read_reports, store_report, stored_digest
from verve.core.db import session_clock

__all__ = ["LoadResult", "ReportRefused", "load_reports"]

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LoadResult:
    """What a load did.

    Attributes:
        loaded: The runs written, new or changed.
        skipped: The runs left as they were, their report unchanged.
    """

    loaded: int = 0
    skipped: int = 0


async def load_reports(folder: Path, session: AsyncSession, *, if_changed: bool) -> LoadResult:
    """Load every run report under `folder` into the quality tables.

    Args:
        folder: A folder of run folders, each holding `summary.json` and `results.jsonl`; any
            other file beside them (such as a README) is passed over.
        session: A session acting as the system, inside the caller's transaction.
        if_changed: Whether to skip a run whose stored report has the same digest.

    Returns:
        How many runs were loaded and skipped.

    Raises:
        ReportRefused: If a run fails validation; nothing was written.
    """
    reports = read_reports(folder)
    loaded = skipped = 0
    # An empty folder asks nothing of the session, not even its clock.
    if reports:
        loaded_at = session_clock(session).now()
        for report in reports:
            run_id = report.summary.run_id
            if if_changed and await stored_digest(session, run_id) == report.report_sha256:
                skipped += 1
                continue
            await store_report(session, report, loaded_at=loaded_at)
            loaded += 1
    log.info("eval_reports_loaded", loaded=loaded, skipped=skipped, if_changed=if_changed)
    return LoadResult(loaded=loaded, skipped=skipped)
