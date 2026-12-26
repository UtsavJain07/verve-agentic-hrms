"""Request and response bodies of rubrics and AI screening.

A screening ranks and flags applicants for a person to review; it never moves, rejects or hides
one. In a blind job, every screening read shows `candidate` as a label such as "Candidate 07",
the redacted text, and no link to the resume file.
"""

import uuid
from decimal import Decimal
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field

from verve.ai.recruiting.evidence import QuoteMatch, QuoteRejection
from verve.ai.recruiting.rubric import (
    CRITERION_ID_PATTERN,
    MAX_CRITERIA,
    MIN_CRITERIA,
    CriterionDescription,
    CriterionName,
    RubricCriterion,
    Weight,
)
from verve.ai.recruiting.screen import MAX_SCORE, ScreeningFlag
from verve.core.config import RecordSource
from verve.core.schemas import Instant, UserRef
from verve.modules.recruiting.models import (
    ApplicationStage,
    RubricStatus,
    ScreeningBatchStatus,
    ScreeningGuardSource,
    ScreeningStatus,
)

__all__ = [
    "EvidenceQuote",
    "Rubric",
    "RubricCreate",
    "RubricCriterionIn",
    "RubricRevision",
    "RubricStatus",
    "RubricUpdate",
    "RubricView",
    "Screening",
    "ScreeningBatch",
    "ScreeningBatchStatus",
    "ScreeningCriterion",
    "ScreeningCriterionScore",
    "ScreeningGuard",
    "ScreeningGuardSource",
    "ScreeningList",
    "ScreeningProvenance",
    "ScreeningRequest",
    "ScreeningSettings",
    "ScreeningStatus",
    "ScreeningSummary",
]

MAX_BATCH: Final = 60

Score = Annotated[int, Field(ge=0, le=MAX_SCORE)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Requests


class RubricCriterionIn(_Body):
    """A criterion of a rubric written or edited by hand.

    Attributes:
        id: The criterion's id, `c1` to `c8`, kept across edits; leave it out for a new one.
        name: Its name, 2-60 characters, unique in the rubric ignoring case.
        description: What evidence of it looks like, 10-300 characters.
        weight: Its weight, 1-100; the weights add up to 100.
        must_have: Whether an applicant without it is flagged.
    """

    id: str | None = Field(default=None, pattern=CRITERION_ID_PATTERN)
    name: CriterionName
    description: CriterionDescription
    weight: Weight
    must_have: bool = False


# The count is checked by the service, so a rubric of the wrong size is `rubric-invalid` like
# any other broken rule; the schema still states it.
CriteriaIn = Annotated[
    list[RubricCriterionIn],
    Field(json_schema_extra={"minItems": MIN_CRITERIA, "maxItems": MAX_CRITERIA}),
]


class RubricCreate(_Body):
    """A rubric written by hand; it starts as a draft.

    Attributes:
        criteria: Four to eight criteria.
    """

    criteria: CriteriaIn


class RubricUpdate(_Body):
    """A draft rubric's criteria, replaced whole.

    Attributes:
        criteria: Four to eight criteria.
    """

    criteria: CriteriaIn


class ScreeningSettings(_Body):
    """A job's screening settings.

    Attributes:
        blind_screening: Whether screenings of the job hide who the applicants are.
    """

    blind_screening: bool


class ScreeningRequest(_Body):
    """Which applications to screen.

    Attributes:
        application_ids: The applications; leave it out for every one that can be screened
            (open, with an extracted resume), at most 60.
    """

    application_ids: list[uuid.UUID] | None = Field(
        default=None, min_length=1, max_length=MAX_BATCH
    )


# Responses


class ScreeningProvenance(BaseModel):
    """Which model and prompt produced a rubric draft or a screening.

    Attributes:
        model: The model, or None when no call answered.
        prompt_id: The prompt.
        prompt_version: Its version.
        request_sha256: The request's digest, the key of its recording; None without one.
        source: Who answered a recorded or replayed call: the providers or the fake.
    """

    model: str | None
    prompt_id: str
    prompt_version: int
    request_sha256: str | None
    source: RecordSource | None


class Rubric(BaseModel):
    """One revision of a job's rubric.

    Attributes:
        id: The revision's id.
        requisition_id: The job.
        revision: Its number, 1, 2, ... per job.
        status: Where it stands.
        criteria: Its criteria, in order.
        drafted_by_ai: Whether a model drafted it.
        provenance: The model and prompt that drafted it, when one did.
        created_by: Who drafted or wrote it.
        approval_id: Its approval, once submitted.
        submitted_at: When it was submitted.
        decided_at: When it was approved, rejected or superseded.
        decided_by: Who decided.
        version: Send it back as `If-Match` to change or submit the draft.
    """

    id: uuid.UUID
    requisition_id: uuid.UUID
    revision: int
    status: RubricStatus
    criteria: list[RubricCriterion]
    drafted_by_ai: bool
    provenance: ScreeningProvenance | None
    created_by: UserRef
    approval_id: uuid.UUID | None
    submitted_at: Instant | None
    decided_at: Instant | None
    decided_by: UserRef | None
    version: int


class RubricRevision(BaseModel):
    """A past revision of a job's rubric, in the history.

    Attributes:
        id: The revision's id.
        revision: Its number.
        status: Where it ended.
        drafted_by_ai: Whether a model drafted it.
        created_at: When it was drafted or written.
        decided_at: When it was decided.
    """

    id: uuid.UUID
    revision: int
    status: RubricStatus
    drafted_by_ai: bool
    created_at: Instant
    decided_at: Instant | None


class RubricView(BaseModel):
    """A job's rubrics: the approved one, the one in progress, and the history.

    Attributes:
        requisition_id: The job.
        approved: The approved revision, which screenings use.
        open: The draft or pending revision.
        history: Every revision, newest first.
    """

    requisition_id: uuid.UUID
    approved: Rubric | None
    open: Rubric | None
    history: list[RubricRevision]


class ScreeningBatch(BaseModel):
    """A request to screen a job's applications, and its progress.

    Attributes:
        id: The batch's id.
        requisition_id: The job.
        rubric_id: The approved rubric it screens against.
        status: Where it stands.
        blind: Whether its screenings hide who the applicants are.
        total: How many applications it screens.
        done: How many are screened.
        failed: How many could not be.
        requested_by: Who asked.
        created_at: When.
        started_at: When the worker started it.
        finished_at: When it finished.
        error_code: Why it failed, when it did.
    """

    id: uuid.UUID
    requisition_id: uuid.UUID
    rubric_id: uuid.UUID
    status: ScreeningBatchStatus
    blind: bool
    total: int
    done: int
    failed: int
    requested_by: UserRef
    created_at: Instant
    started_at: Instant | None
    finished_at: Instant | None
    error_code: str | None


class ScreeningCriterionScore(BaseModel):
    """One criterion's score, in a ranking row.

    Attributes:
        criterion_id: The criterion.
        score: The score that counts, 0-3.
        no_evidence: Whether no quote was verified.
    """

    criterion_id: str
    score: Score
    no_evidence: bool


class ScreeningSummary(BaseModel):
    """One application in a job's screening ranking.

    Attributes:
        id: The screening's id.
        application_id: The application.
        candidate: The applicant's name, or their label in a blind job.
        stage: Where the application stands.
        applied_at: When they applied.
        status: Whether the screening finished.
        total: The weighted total, 0-3, when it finished.
        flags: What a reviewer should know.
        scores: The score per criterion.
        source: Who answered the screening's call: the providers, or the fake (a test model).
        screened_at: When it was screened.
    """

    id: uuid.UUID
    application_id: uuid.UUID
    candidate: str
    stage: ApplicationStage
    applied_at: Instant
    status: ScreeningStatus
    total: Decimal | None
    flags: list[ScreeningFlag]
    scores: list[ScreeningCriterionScore]
    source: RecordSource | None
    screened_at: Instant


class ScreeningList(BaseModel):
    """A job's screenings, ranked: by total, then fewer flags, then who applied first.

    Attributes:
        batch: The job's latest batch, if any.
        blind: Whether the job screens blind.
        eligible: How many applications a batch would screen now: open (applied, screening
            or interview) with an extracted resume, at most 60.
        items: The applications' current screenings.
    """

    batch: ScreeningBatch | None
    blind: bool
    eligible: int
    items: list[ScreeningSummary]


class EvidenceQuote(BaseModel):
    """A quote the model gave as evidence, with what checking it found.

    Attributes:
        ordinal: Its place among the criterion's quotes, 1-3.
        quote: The quote as given.
        verified: Whether it was found in the screened text and counts.
        match: How it was found.
        similarity: Its similarity, for a fuzzy match.
        span_start: Where it starts in `screened_text`, when found: a Python code-point offset
            into the text the model saw (the redacted text in a blind job, never the raw
            resume).
        span_end: Where it ends in `screened_text`, when found: a code-point offset, exclusive.
        rejected_because: Why it does not count, when it does not.
    """

    ordinal: int
    quote: str
    verified: bool
    match: QuoteMatch
    similarity: float | None
    span_start: int | None
    span_end: int | None
    rejected_because: QuoteRejection | None


class ScreeningCriterion(BaseModel):
    """One criterion of a screening, with its evidence.

    Attributes:
        criterion_id: The criterion.
        name: Its name.
        weight: Its weight.
        must_have: Whether it is a must-have.
        model_score: The score the model gave.
        score: The score that counts: the model's with a verified quote, else 0.
        no_evidence: Whether no quote was verified.
        rationale: The model's rationale, or why it was withheld.
        evidence: The quotes, in the model's order.
    """

    criterion_id: str
    name: str
    weight: int
    must_have: bool
    model_score: Score
    score: Score
    no_evidence: bool
    rationale: str
    evidence: list[EvidenceQuote]


class ScreeningGuard(BaseModel):
    """What the check for instructions aimed at an AI found in the resume.

    Attributes:
        flagged: Whether the resume was flagged.
        max_score: The highest window score, when a window was scored.
        reasons: The heuristics' reasons, and the guard's.
        quarantined: The `[start, end)` spans set aside as instructions aimed at an AI:
            Python code-point offsets into the screening's `screened_text` (the redacted text
            in a blind job, never the raw resume).
        source: What judged it.
        threshold: The score at or above which a window flags the resume.
        windows: How many windows the text has.
        windows_scored: How many were scored.
    """

    flagged: bool
    max_score: Decimal | None
    reasons: list[str]
    quarantined: list[tuple[int, int]]
    source: ScreeningGuardSource
    threshold: Decimal
    windows: int
    windows_scored: int


class Screening(BaseModel):
    """One application's screening, with everything a reviewer checks it against.

    Attributes:
        id: The screening's id.
        batch_id: The batch it ran in.
        application_id: The application.
        requisition_id: The job.
        candidate: The applicant's name, or their label in a blind job.
        blind: Whether it was screened blind.
        status: Whether it finished.
        total: The weighted total, 0-3, when it finished.
        flags: What a reviewer should know.
        rubric_id: The rubric it was screened against.
        rubric_revision: That rubric's revision.
        criteria: The criteria, with scores and evidence.
        screened_text: The text the model was shown: the resume, redacted in a blind job.
        screened_text_matches: Whether that text still has the digest stored when it was screened.
        guard: The check for instructions aimed at an AI, when one ran.
        total_years: The total years of experience code worked out, if any.
        years_note: Why the years are missing or partial, if they are.
        resume_id: The resume screened; None in a blind job.
        provenance: The model and prompt that screened it.
        screened_at: When.
        error_code: Why it failed, when it did.
    """

    id: uuid.UUID
    batch_id: uuid.UUID
    application_id: uuid.UUID
    requisition_id: uuid.UUID
    candidate: str
    blind: bool
    status: ScreeningStatus
    total: Decimal | None
    flags: list[ScreeningFlag]
    rubric_id: uuid.UUID
    rubric_revision: int
    criteria: list[ScreeningCriterion]
    screened_text: str
    screened_text_matches: bool
    guard: ScreeningGuard | None
    total_years: Decimal | None
    years_note: str | None
    resume_id: uuid.UUID | None
    provenance: ScreeningProvenance
    screened_at: Instant
    error_code: str | None
