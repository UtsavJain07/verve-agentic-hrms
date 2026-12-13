"""Tables of the recruiting module (migrations 0015 and 0017), and the values their columns take."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final

from sqlalchemy import CHAR, ForeignKey, ForeignKeyConstraint, Numeric, SmallInteger, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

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
