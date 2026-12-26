"""Request and response bodies of fairness audits."""

import uuid
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from verve.ai.recruiting.fairness import FairnessSource, FairnessSummary
from verve.ai.recruiting.swaps import SwapKind
from verve.core.schemas import Instant, UserRef

MIN_SAMPLE: Final = 3
MAX_SAMPLE: Final = 10
DEFAULT_SAMPLE: Final = 5


class FairnessAuditStatus(StrEnum):
    """Where a fairness audit stands."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class FairnessAuditRequest(BaseModel):
    """How many of the job's screened resumes to audit.

    Attributes:
        sample_size: 3-10; 5 when left out.
    """

    model_config = ConfigDict(extra="forbid")

    sample_size: int | None = Field(default=None, ge=MIN_SAMPLE, le=MAX_SAMPLE)


class FairnessAuditSummary(BaseModel):
    """A fairness audit, in a job's list.

    Attributes:
        id: The audit's id.
        requisition_id: The job.
        rubric_id: The rubric its screenings used.
        rubric_revision: That rubric's revision.
        status: Where it stands.
        sample_size: How many resumes it audits.
        kinds: The swap kinds it tries.
        source: Who answered its calls, once it is done.
        passed: Whether every kind passed, once it is done.
        requested_by: Who asked.
        created_at: When.
        finished_at: When it finished.
    """

    id: uuid.UUID
    requisition_id: uuid.UUID
    rubric_id: uuid.UUID
    rubric_revision: int
    status: FairnessAuditStatus
    sample_size: int
    kinds: list[SwapKind]
    source: FairnessSource | None
    passed: bool | None
    requested_by: UserRef
    created_at: Instant
    finished_at: Instant | None


class FairnessAudit(FairnessAuditSummary):
    """A fairness audit with its report.

    Attributes:
        started_at: When the worker started it.
        summary: The report, once it is done: per kind, the floor, the worst pairs.
        error_code: Why it failed, when it did.
    """

    started_at: Instant | None
    summary: FairnessSummary | None
    error_code: str | None
