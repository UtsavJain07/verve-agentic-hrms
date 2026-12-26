"""Tables of the recruiting module (migrations 0015, 0017 and 0028 to 0031), and their values."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import (
    CHAR,
    ForeignKey,
    ForeignKeyConstraint,
    Numeric,
    SmallInteger,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.ai.recruiting.evidence import QuoteMatch, QuoteRejection
from verve.core.config import RecordSource
from verve.core.models import Base, Entity, TextEnum
from verve.modules.org.models import EmploymentType

MONEY: Final = Numeric(12, 2)


class RequisitionStatus(StrEnum):
    """Where a job opening stands: drafted, waiting for HR, open, on hold, or closed."""

    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    OPEN = "open"
    ON_HOLD = "on_hold"
    CLOSED = "closed"


class ClosedReason(StrEnum):
    """Why a job opening closed: its openings were filled, or it was cancelled."""

    FILLED = "filled"
    CANCELLED = "cancelled"


class ApplicationStage(StrEnum):
    """Where an application stands in the pipeline; `hired` is final."""

    APPLIED = "applied"
    SCREENING = "screening"
    INTERVIEW = "interview"
    OFFER = "offer"
    HIRED = "hired"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class ApplicationSource(StrEnum):
    """How an application arrived: the careers form, or HR adding it."""

    CAREERS = "careers"
    REFERRAL = "referral"
    SOURCED = "sourced"
    AGENCY = "agency"


class RejectionReason(StrEnum):
    """Why the company closed an application (`rejected`)."""

    SKILLS_MISMATCH = "skills_mismatch"
    EXPERIENCE_MISMATCH = "experience_mismatch"
    INTERVIEW_FEEDBACK = "interview_feedback"
    POSITION_FILLED = "position_filled"
    COMPENSATION_MISMATCH = "compensation_mismatch"
    LOCATION_MISMATCH = "location_mismatch"
    NO_SHOW = "no_show"
    DUPLICATE = "duplicate"
    OTHER = "other"


class WithdrawalReason(StrEnum):
    """Why the candidate stepped back (`withdrawn`)."""

    ACCEPTED_OTHER_OFFER = "accepted_other_offer"
    COMPENSATION = "compensation"
    LOCATION = "location"
    ROLE_FIT = "role_fit"
    PERSONAL = "personal"
    NO_RESPONSE = "no_response"
    OTHER = "other"


class InterviewKind(StrEnum):
    """What an interview is for."""

    SCREENING_CALL = "screening_call"
    TECHNICAL = "technical"
    CASE_STUDY = "case_study"
    HIRING_MANAGER = "hiring_manager"
    FINAL = "final"


class InterviewMode(StrEnum):
    """Where an interview happens: on a video call, or at an office."""

    VIDEO = "video"
    ONSITE = "onsite"


class InterviewStatus(StrEnum):
    """Where an interview stands; it is completed when its last panelist submits."""

    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Recommendation(StrEnum):
    """A panelist's overall call on the candidate."""

    STRONG_NO = "strong_no"
    NO = "no"
    YES = "yes"
    STRONG_YES = "strong_yes"


class Competency(StrEnum):
    """What a scorecard rates, 1 to 4 each."""

    ROLE_SKILLS = "role_skills"
    PROBLEM_SOLVING = "problem_solving"
    COMMUNICATION = "communication"
    COLLABORATION = "collaboration"
    OWNERSHIP = "ownership"


class OfferStatus(StrEnum):
    """Where an offer stands; a draft, a sent offer and an accepted one are live."""

    DRAFT = "draft"
    SENT = "sent"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


class DeclineReason(StrEnum):
    """Why the candidate declined an offer."""

    COMPENSATION = "compensation"
    ACCEPTED_OTHER_OFFER = "accepted_other_offer"
    LOCATION = "location"
    ROLE_FIT = "role_fit"
    START_DATE = "start_date"
    PERSONAL = "personal"
    NO_RESPONSE = "no_response"
    OTHER = "other"


class RequisitionRow(Entity, Base):
    """A job requisition: an opening a hiring manager asks for and HR approves.

    Attributes:
        title: The job's title.
        department_id: The department it is in.
        location_id: The office it is at.
        employment_type: Full time, part time, contract or intern.
        grade_from: The lowest grade of its band; `None` without a band.
        grade_to: The highest grade of its band; `None` without a band.
        openings: How many people it hires, 1 to 50.
        hired_count: How many it has hired; it closes as filled when they are all hired.
        hiring_manager_id: The employee who hires for it.
        description_md: The job description, in Markdown.
        status: Draft, waiting for HR, open, on hold or closed.
        closed_reason: Why it closed, once it is closed.
        submitted_at: When it was sent to HR, while it waits for HR.
        opened_at: When HR approved it.
        closed_at: When it closed.
        created_by: The user who drafted it.
        blind_screening: Whether its AI screenings hide who the applicants are.
    """

    __tablename__ = "requisitions"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    title: Mapped[str]
    department_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.departments.id"))
    location_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.locations.id"))
    employment_type: Mapped[EmploymentType] = mapped_column(TextEnum(EmploymentType))
    grade_from: Mapped[str | None]
    grade_to: Mapped[str | None]
    openings: Mapped[int] = mapped_column(SmallInteger)
    hired_count: Mapped[int] = mapped_column(SmallInteger)
    hiring_manager_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    description_md: Mapped[str]
    status: Mapped[RequisitionStatus] = mapped_column(TextEnum(RequisitionStatus))
    closed_reason: Mapped[ClosedReason | None] = mapped_column(TextEnum(ClosedReason))
    submitted_at: Mapped[datetime | None]
    opened_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    blind_screening: Mapped[bool] = mapped_column(default=False)


class CandidateRow(Entity, Base):
    """A candidate; their email address tells them apart from every other candidate.

    Attributes:
        first_name: Their first name.
        last_name: Their last name.
        email: Their email address, lower-cased.
        location: Where they live, as they wrote it.
        created_by: The user who added them; `None` when they applied through the careers form.
    """

    __tablename__ = "candidates"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    first_name: Mapped[str]
    last_name: Mapped[str]
    email: Mapped[str]
    location: Mapped[str | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))


class ApplicationRow(Entity, Base):
    """One candidate's application to one requisition, and the stage it has reached.

    Attributes:
        requisition_id: The job.
        candidate_id: The candidate.
        stage: Where it stands in the pipeline.
        stage_entered_at: When it reached its stage.
        source: How it arrived.
        referred_by: The employee who referred the candidate; referrals only.
        cover_note: The candidate's note.
        rejection_reason: Why it was rejected, while it is rejected.
        withdrawal_reason: Why the candidate withdrew, while it is withdrawn.
        closed_note: What the reason `other` was, or more about another reason.
        closed_from_stage: The stage it was closed from, while it is closed; it reopens there.
        employee_id: The employee the candidate became, once hired.
        hired_at: When the candidate was hired.
        applied_at: When it arrived.
        created_by: The user who added it; `None` for the careers form.
    """

    __tablename__ = "applications"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    requisition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.requisitions.id"))
    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.candidates.id"))
    stage: Mapped[ApplicationStage] = mapped_column(TextEnum(ApplicationStage))
    stage_entered_at: Mapped[datetime]
    source: Mapped[ApplicationSource] = mapped_column(TextEnum(ApplicationSource))
    referred_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.employees.id"))
    cover_note: Mapped[str | None]
    rejection_reason: Mapped[RejectionReason | None] = mapped_column(TextEnum(RejectionReason))
    withdrawal_reason: Mapped[WithdrawalReason | None] = mapped_column(TextEnum(WithdrawalReason))
    closed_note: Mapped[str | None]
    closed_from_stage: Mapped[ApplicationStage | None] = mapped_column(TextEnum(ApplicationStage))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.employees.id"))
    hired_at: Mapped[datetime | None]
    applied_at: Mapped[datetime]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))


class ApplicationMoveRow(Base):
    """One move of an application between stages; never changed.

    Attributes:
        id: Its id.
        application_id: The application.
        requisition_id: Its job.
        from_stage: The stage it left; `None` for the move that created the application.
        to_stage: The stage it reached.
        reason: The rejection or withdrawal reason, for a move that closed it.
        note: The note given with the move.
        moved_by: The user who moved it; `None` for the careers form.
        moved_at: When.
    """

    __tablename__ = "application_moves"
    # A move names its application's own job: the reference covers both columns.
    __table_args__ = (
        ForeignKeyConstraint(
            ["application_id", "requisition_id"],
            ["app.applications.id", "app.applications.requisition_id"],
        ),
        {"schema": "app"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    application_id: Mapped[uuid.UUID]
    requisition_id: Mapped[uuid.UUID]
    from_stage: Mapped[ApplicationStage | None] = mapped_column(TextEnum(ApplicationStage))
    to_stage: Mapped[ApplicationStage] = mapped_column(TextEnum(ApplicationStage))
    reason: Mapped[str | None]
    note: Mapped[str | None]
    moved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    moved_at: Mapped[datetime]


class InterviewRow(Entity, Base):
    """An interview of an application, with its panel.

    Attributes:
        application_id: The application.
        requisition_id: Its job.
        kind: What the interview is for.
        starts_at: When it starts.
        ends_at: When it ends, at most four hours later.
        mode: Video or onsite.
        location_id: The office, for an onsite interview.
        meeting_link: The video link, for a video interview.
        panel_ids: The employees on the panel, for display; the seats are what access uses.
        status: Scheduled, completed or cancelled.
        cancel_reason: Why it was cancelled.
        scheduled_by: The user who scheduled it.
    """

    __tablename__ = "interviews"
    __table_args__ = (
        ForeignKeyConstraint(
            ["application_id", "requisition_id"],
            ["app.applications.id", "app.applications.requisition_id"],
        ),
        {"schema": "app"},
    )

    application_id: Mapped[uuid.UUID]
    requisition_id: Mapped[uuid.UUID]
    kind: Mapped[InterviewKind] = mapped_column(TextEnum(InterviewKind))
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    mode: Mapped[InterviewMode] = mapped_column(TextEnum(InterviewMode))
    location_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.locations.id"))
    meeting_link: Mapped[str | None]
    panel_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    status: Mapped[InterviewStatus] = mapped_column(TextEnum(InterviewStatus))
    cancel_reason: Mapped[str | None]
    scheduled_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))


class InterviewPanelistRow(Base):
    """One panelist's seat on an interview.

    Attributes:
        interview_id: The interview.
        employee_id: The panelist.
        application_id: The interview's application.
        requisition_id: Its job.
        submitted_at: When the panelist submitted their scorecard; `None` while the seat is open.
        created_at: When the seat was added.
    """

    __tablename__ = "interview_panelists"
    # A seat names its interview's own application and job.
    __table_args__ = (
        ForeignKeyConstraint(
            ["interview_id", "application_id", "requisition_id"],
            ["app.interviews.id", "app.interviews.application_id", "app.interviews.requisition_id"],
            name="fk_interview_panelists_interview_id_interviews",
        ),
        {"schema": "app"},
    )

    interview_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"), primary_key=True)
    application_id: Mapped[uuid.UUID]
    requisition_id: Mapped[uuid.UUID]
    submitted_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class ScorecardRow(Base):
    """A panelist's scorecard for an interview; final once written.

    Attributes:
        id: Its id.
        interview_id: The interview.
        interviewer_id: The panelist who wrote it.
        application_id: The interview's application.
        requisition_id: Its job.
        recommendation: The panelist's overall call.
        notes: What they saw.
        submitted_at: When it was submitted.
        created_at: When it was written.
    """

    __tablename__ = "scorecards"
    __table_args__ = (
        ForeignKeyConstraint(
            ["interview_id", "interviewer_id"],
            ["app.interview_panelists.interview_id", "app.interview_panelists.employee_id"],
        ),
        ForeignKeyConstraint(
            ["interview_id", "application_id", "requisition_id"],
            ["app.interviews.id", "app.interviews.application_id", "app.interviews.requisition_id"],
            name="fk_scorecards_interview_id_interviews",
        ),
        {"schema": "app"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    interview_id: Mapped[uuid.UUID]
    interviewer_id: Mapped[uuid.UUID]
    application_id: Mapped[uuid.UUID]
    requisition_id: Mapped[uuid.UUID]
    recommendation: Mapped[Recommendation] = mapped_column(TextEnum(Recommendation))
    notes: Mapped[str]
    submitted_at: Mapped[datetime]
    created_at: Mapped[datetime]


class ScorecardRatingRow(Base):
    """A scorecard's rating of one competency, 1 to 4.

    Attributes:
        scorecard_id: The scorecard.
        competency: The competency.
        rating: The rating.
    """

    __tablename__ = "scorecard_ratings"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    scorecard_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.scorecards.id"), primary_key=True
    )
    competency: Mapped[Competency] = mapped_column(TextEnum(Competency), primary_key=True)
    rating: Mapped[int] = mapped_column(SmallInteger)


class OfferTemplateRow(Entity, Base):
    """An offer letter template; its merge fields are filled with an offer's terms.

    Attributes:
        name: Its name.
        employment_type: The type of employment it is for; `None` for any.
        body_md: The letter, in Markdown, with merge fields such as `{{candidate_name}}`.
        active: Whether new offers may use it.
    """

    __tablename__ = "offer_templates"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    name: Mapped[str]
    employment_type: Mapped[EmploymentType | None] = mapped_column(TextEnum(EmploymentType))
    body_md: Mapped[str]
    active: Mapped[bool]


class OfferRow(Entity, Base):
    """An offer made to the candidate of an application.

    Attributes:
        application_id: The application.
        requisition_id: Its job.
        template_id: The template its letter came from.
        status: Draft, sent, accepted, declined or withdrawn.
        title: The job title offered.
        grade: The grade offered.
        department_id: The department.
        location_id: The office.
        manager_id: The manager the new employee reports to.
        employment_type: Full time, part time, contract or intern.
        start_date: The first working day.
        annual_ctc: The annual cost to company.
        currency: Always `INR`.
        expires_on: The last day to accept; not after the start date.
        letter_md: The letter, in Markdown, as the candidate gets it.
        sent_at: When it was sent.
        sent_by: The HR user who sent it.
        decided_at: When the candidate's answer was recorded; an accepted offer that is withdrawn
            keeps it.
        decided_by: The HR user who recorded it.
        decline_reason: Why the candidate declined.
        decline_note: What the candidate said when declining; kept out of the audit log.
        withdraw_reason: Why the company withdrew it.
        created_by: The HR user who drafted it.
    """

    __tablename__ = "offers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["application_id", "requisition_id"],
            ["app.applications.id", "app.applications.requisition_id"],
        ),
        {"schema": "app"},
    )

    application_id: Mapped[uuid.UUID]
    requisition_id: Mapped[uuid.UUID]
    template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.offer_templates.id"))
    status: Mapped[OfferStatus] = mapped_column(TextEnum(OfferStatus))
    title: Mapped[str]
    grade: Mapped[str]
    department_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.departments.id"))
    location_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.locations.id"))
    manager_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.employees.id"))
    employment_type: Mapped[EmploymentType] = mapped_column(TextEnum(EmploymentType))
    start_date: Mapped[date]
    annual_ctc: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(CHAR(3))
    expires_on: Mapped[date]
    letter_md: Mapped[str]
    sent_at: Mapped[datetime | None]
    sent_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    decided_at: Mapped[datetime | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    decline_reason: Mapped[DeclineReason | None] = mapped_column(TextEnum(DeclineReason))
    decline_note: Mapped[str | None]
    withdraw_reason: Mapped[str | None]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))


# AI screening (migrations 0028 to 0031)


class ResumeProfileStatus(StrEnum):
    """Whether parsing a resume into a profile worked."""

    PARSED = "parsed"
    FAILED = "failed"


class RubricStatus(StrEnum):
    """Where a rubric revision stands."""

    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class ScreeningBatchStatus(StrEnum):
    """Where a screening batch stands; `partial` finished with some applications failed."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    PARTIAL = "partial"
    FAILED = "failed"


class ScreeningStatus(StrEnum):
    """Whether one application's screening finished."""

    DONE = "done"
    FAILED = "failed"


class ScreeningGuardSource(StrEnum):
    """What judged a resume for instructions aimed at an AI: the guard model or the heuristics."""

    MODEL = "model"
    HEURISTICS = "heuristics"


class ResumeProfileRow(Entity, Base):
    """The structured profile parsed from one upload of a resume.

    Attributes:
        resume_id: The resume.
        resume_version: The resume's version when it was parsed; a new upload is parsed again.
        application_id: The resume's application.
        status: Whether the parse worked.
        profile: The profile without contact details, once parsed.
        contact: The contact details: personal data, never sent to a screening prompt.
        total_years: The years of experience code worked out from the dated roles, if any.
        years_note: Why the years are missing or partial, if they are.
        model: The model that answered.
        prompt_id: The prompt.
        prompt_version: Its version.
        request_sha256: The request's digest, the key of its recording.
        source: Who answered a recorded or replayed call: the providers or the fake.
        error_code: Why the parse failed, when it did.
        parsed_at: When it was parsed.
    """

    __tablename__ = "resume_profiles"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    resume_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.resumes.id"))
    resume_version: Mapped[int]
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.applications.id"))
    status: Mapped[ResumeProfileStatus] = mapped_column(TextEnum(ResumeProfileStatus))
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    contact: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    total_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    years_note: Mapped[str | None]
    model: Mapped[str | None]
    prompt_id: Mapped[str | None]
    prompt_version: Mapped[int | None]
    request_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    source: Mapped[RecordSource | None] = mapped_column(TextEnum(RecordSource))
    error_code: Mapped[str | None]
    parsed_at: Mapped[datetime]


class ResumeGuardCheckRow(Entity, Base):
    """What the check for instructions aimed at an AI found in one upload of a resume.

    Attributes:
        resume_id: The resume.
        resume_version: The resume's version when it was checked.
        application_id: The resume's application.
        flagged: Whether the heuristics or the guard model flagged it.
        max_score: The highest window score, when a window was scored.
        windows: How many windows the text has.
        windows_scored: How many the guard model scored.
        reasons: The heuristics' reasons, and `guard_score` or `guard_truncated`.
        quarantined: The `[start, end)` character spans of the resume's text set aside.
        source: Whether the guard model or only the heuristics judged it.
        guard_model: The guard model, when it judged.
        threshold: The window score at or above which a resume is flagged.
        checked_at: When it was checked.
    """

    __tablename__ = "resume_guard_checks"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    resume_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.resumes.id"))
    resume_version: Mapped[int]
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.applications.id"))
    flagged: Mapped[bool]
    max_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    windows: Mapped[int] = mapped_column(SmallInteger)
    windows_scored: Mapped[int] = mapped_column(SmallInteger)
    reasons: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    quarantined: Mapped[list[list[int]]] = mapped_column(JSONB, default=list)
    source: Mapped[ScreeningGuardSource] = mapped_column(TextEnum(ScreeningGuardSource))
    guard_model: Mapped[str | None]
    threshold: Mapped[Decimal] = mapped_column(Numeric(3, 2))
    checked_at: Mapped[datetime]


class JobRubricRow(Entity, Base):
    """One revision of a job's rubric: the weighted criteria its applications are screened on.

    Attributes:
        requisition_id: The job.
        revision: Its number, 1, 2, ... per job.
        status: Where it stands.
        criteria: Four to eight `{id, name, description, weight, must_have}`, weights adding up
            to 100.
        drafted_by_ai: Whether a model drafted it.
        model: The model that drafted it, when one did.
        prompt_id: The prompt, when a model drafted it.
        prompt_version: Its version.
        request_sha256: The request's digest, the key of its recording.
        source: Who answered a recorded or replayed call: the providers or the fake.
        created_by: The user who drafted or wrote it.
        approval_id: Its approval, once submitted.
        submitted_at: When it was submitted.
        decided_at: When its approval was decided.
        decided_by: The user who decided it.
    """

    __tablename__ = "job_rubrics"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    requisition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.requisitions.id"))
    revision: Mapped[int]
    status: Mapped[RubricStatus] = mapped_column(TextEnum(RubricStatus))
    criteria: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    drafted_by_ai: Mapped[bool]
    model: Mapped[str | None]
    prompt_id: Mapped[str | None]
    prompt_version: Mapped[int | None]
    request_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    source: Mapped[RecordSource | None] = mapped_column(TextEnum(RecordSource))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.approvals.id"))
    submitted_at: Mapped[datetime | None]
    decided_at: Mapped[datetime | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))


class ScreeningBatchRow(Entity, Base):
    """A request to screen some of a job's applications, and its progress.

    Attributes:
        requisition_id: The job.
        rubric_id: The approved rubric it screens against.
        requested_by: The user who asked.
        status: Where it stands.
        blind: Whether its screenings hide who the applicants are, as the job said when asked.
        application_ids: The applications it screens, in the order they applied.
        total: How many.
        done: How many are screened.
        failed: How many could not be.
        started_at: When the worker started it.
        finished_at: When it finished.
        error_code: Why it failed as a whole, when it did.
    """

    __tablename__ = "screening_batches"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    requisition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.requisitions.id"))
    rubric_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.job_rubrics.id"))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    status: Mapped[ScreeningBatchStatus] = mapped_column(TextEnum(ScreeningBatchStatus))
    blind: Mapped[bool]
    application_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    total: Mapped[int] = mapped_column(SmallInteger)
    done: Mapped[int] = mapped_column(SmallInteger, default=0)
    failed: Mapped[int] = mapped_column(SmallInteger, default=0)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    error_code: Mapped[str | None]


class ScreeningRow(Entity, Base):
    """One application's screening in a batch; an application's current one is its latest done.

    Attributes:
        batch_id: The batch.
        application_id: The application.
        requisition_id: Its job.
        rubric_id: The rubric revision screened against.
        rubric_revision: That revision's number.
        resume_id: The resume screened.
        resume_version: Its version.
        status: Whether it finished.
        blind: Whether the text screened was redacted.
        total: The weighted total of the verified scores, 0 to 3, when it finished.
        flags: What a reviewer should know, such as `injection_suspected`.
        screened_text_sha256: The digest of the text the model saw.
        total_years: The years of experience code worked out, if any.
        model: The model that screened it.
        prompt_id: The prompt.
        prompt_version: Its version.
        request_sha256: The request's digest, the key of its recording.
        source: Who answered a recorded or replayed call: the providers or the fake.
        cassette: How the recordings were used: `none`, `hit` or `recorded`.
        screened_at: When it was screened.
        error_code: Why it failed, when it did.
    """

    __tablename__ = "screenings"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.screening_batches.id"))
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.applications.id"))
    requisition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.requisitions.id"))
    rubric_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.job_rubrics.id"))
    rubric_revision: Mapped[int]
    resume_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.resumes.id"))
    resume_version: Mapped[int]
    status: Mapped[ScreeningStatus] = mapped_column(TextEnum(ScreeningStatus))
    blind: Mapped[bool]
    total: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    flags: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    screened_text_sha256: Mapped[str] = mapped_column(CHAR(64))
    total_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    model: Mapped[str | None]
    prompt_id: Mapped[str]
    prompt_version: Mapped[int]
    request_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    source: Mapped[RecordSource | None] = mapped_column(TextEnum(RecordSource))
    cassette: Mapped[str | None]
    screened_at: Mapped[datetime]
    error_code: Mapped[str | None]


class ScreeningScoreRow(Base):
    """One criterion's score in a screening; never changed.

    Attributes:
        screening_id: The screening.
        criterion_id: The criterion, `c1` to `c8`.
        ordinal: Its place in the rubric, from 1.
        name: Its name.
        weight: Its weight.
        must_have: Whether it is a must-have.
        model_score: The score the model gave, 0 to 3.
        score: The score that counts: the model's with a verified quote, else 0.
        no_evidence: Whether no quote was verified.
        rationale: The model's rationale, or why it was withheld.
    """

    __tablename__ = "screening_scores"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    screening_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.screenings.id", ondelete="CASCADE"), primary_key=True
    )
    criterion_id: Mapped[str] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(SmallInteger)
    name: Mapped[str]
    weight: Mapped[int] = mapped_column(SmallInteger)
    must_have: Mapped[bool]
    model_score: Mapped[int] = mapped_column(SmallInteger)
    score: Mapped[int] = mapped_column(SmallInteger)
    no_evidence: Mapped[bool]
    rationale: Mapped[str]


class ScreeningEvidenceRow(Base):
    """One quote the model gave for a criterion, with what checking it found; never changed.

    Attributes:
        screening_id: The screening.
        criterion_id: The criterion.
        ordinal: Its place among the criterion's quotes, 1 to 3.
        quote: The quote as given.
        verified: Whether it counts as evidence.
        match: How it was found.
        similarity: Its similarity, for a fuzzy match.
        span_start: Where it starts in the screened text, when found.
        span_end: Where it ends, when found.
        rejected_because: Why it does not count, when it does not.
    """

    __tablename__ = "screening_evidence"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    screening_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.screenings.id", ondelete="CASCADE"), primary_key=True
    )
    criterion_id: Mapped[str] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    quote: Mapped[str]
    verified: Mapped[bool]
    match: Mapped[QuoteMatch] = mapped_column(TextEnum(QuoteMatch))
    similarity: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    span_start: Mapped[int | None]
    span_end: Mapped[int | None]
    rejected_because: Mapped[QuoteRejection | None] = mapped_column(TextEnum(QuoteRejection))
