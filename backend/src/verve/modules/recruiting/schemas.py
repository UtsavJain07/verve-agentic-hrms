"""Request and response bodies of recruiting: requisitions, applications, interviews and offers.

Partial updates (`RequisitionUpdate`, `CandidateUpdate`, `InterviewUpdate`, `OfferUpdate`) change
only the fields the request sends, and refuse `null` for a field that cannot be empty. Who may do
what, the stage moves and the states are the services' rules; these bodies check shapes only.
"""

import datetime as dt
import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Final, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    Field,
    StringConstraints,
    model_validator,
)

from verve.core.schemas import Email, Instant, UserRef
from verve.modules.org.models import EmploymentType
from verve.modules.org.schemas import DepartmentRef, Grade, LocationRef, ManagerRef, Name, Reason
from verve.modules.org.schemas import Title as OfferTitle
from verve.modules.recruiting.models import (
    ApplicationSource,
    ApplicationStage,
    ClosedReason,
    Competency,
    DeclineReason,
    InterviewKind,
    InterviewMode,
    InterviewStatus,
    OfferStatus,
    Recommendation,
    RejectionReason,
    RequisitionStatus,
    WithdrawalReason,
)

MAX_DESCRIPTION_LENGTH: Final = 20_000
MAX_COVER_NOTE_LENGTH: Final = 2000
MAX_NOTES_LENGTH: Final = 4000
MAX_OPENINGS: Final = 50

# Fields of partial updates that `null` may clear.
CLEARABLE_REQUISITION_FIELDS: Final = frozenset({"grade_from", "grade_to"})
CLEARABLE_CANDIDATE_FIELDS: Final = frozenset({"location"})
CLEARABLE_INTERVIEW_FIELDS: Final = frozenset({"location_id"})
CLEARABLE_OFFER_FIELDS: Final = frozenset({"manager_id"})


def _not_blank(text: str) -> str:
    # Markdown keeps its own spacing, so the text is not trimmed, but it must say something.
    if not text.strip():
        raise ValueError("must not be blank")
    return text


def _refuse_nulls(model: BaseModel, clearable: frozenset[str]) -> None:
    for field in sorted(model.model_fields_set - clearable):
        if getattr(model, field) is None:
            raise ValueError(f"{field} cannot be null; leave it out to keep the current value")


RequisitionTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)
]
Description = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_DESCRIPTION_LENGTH),
    AfterValidator(_not_blank),
]
Openings = Annotated[int, Field(ge=1, le=MAX_OPENINGS, description="How many people, 1-50.")]
Place = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
CoverNote = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_COVER_NOTE_LENGTH)
]
Rating = Annotated[int, Field(ge=1, le=4, description="1 (weak) to 4 (strong).")]
ScorecardNotes = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NOTES_LENGTH)
]
AnnualCtc = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
LetterText = Annotated[str, Field(description="Markdown; render it without raw HTML.")]
AddedSource = Literal["referral", "sourced", "agency"]
"""How HR found a candidate they add; `careers` belongs to the careers form."""
ParseStatusValue = Literal["pending", "parsed", "empty", "encrypted", "unreadable", "timed_out"]
"""Where the extraction of a resume's text stands."""
InterviewScope = Literal["mine", "all"]
"""Whose interviews: those you sit on, or all you may see (needs `recruiting.read`)."""
MoveVia = Literal["move", "hire"]
"""How a target stage is reached: the move route, or the hire for Hired."""
SeatState = Literal["open", "submitted"]
"""Whether a panelist has submitted their scorecard."""
TimelineKind = Literal[
    "moved",
    "interview_scheduled",
    "interview_cancelled",
    "scorecard_submitted",
    "offer_created",
    "offer_sent",
    "offer_accepted",
    "offer_declined",
    "offer_withdrawn",
]
"""What happened to an application."""


class RequisitionAction(StrEnum):
    """Something the caller may do to a requisition now; the page offers only these."""

    UPDATE = "update"
    SUBMIT = "submit"
    WITHDRAW = "withdraw"
    HOLD = "hold"
    REOPEN = "reopen"
    CLOSE = "close"
    DELETE = "delete"
    ADD_APPLICATION = "add_application"


class StageCounts(BaseModel):
    """How many of a requisition's applications the caller may see are at each stage.

    Attributes:
        applied: At Applied.
        screening: At Screening.
        interview: At Interview.
        offer: At Offer.
        hired: Hired.
        rejected: Rejected.
        withdrawn: Withdrawn.
    """

    applied: int
    screening: int
    interview: int
    offer: int
    hired: int
    rejected: int
    withdrawn: int


class RequisitionCard(BaseModel):
    """A requisition as the list and the pipeline show it.

    Attributes:
        id: Its id.
        title: The job's title.
        department: The department.
        location: The office.
        employment_type: Full time, part time, contract or intern.
        status: Where it stands.
        hiring_manager: The person hiring.
        openings: How many people it hires.
        hired_count: How many it has hired.
        opened_at: When HR approved it.
        stage_counts: Its applications at each stage, of those the caller may see.
        allowed_actions: What the caller may do to it now.
        version: For `If-Match`.
    """

    id: uuid.UUID
    title: str
    department: DepartmentRef
    location: LocationRef
    employment_type: EmploymentType
    status: RequisitionStatus
    hiring_manager: ManagerRef
    openings: int
    hired_count: int
    opened_at: Instant | None
    stage_counts: StageCounts
    allowed_actions: list[RequisitionAction]
    version: int


class Requisition(RequisitionCard):
    """A requisition with its description and history.

    Attributes:
        grade_from: The lowest grade of its band; `null` without a band.
        grade_to: The highest grade of its band; `null` without a band.
        description_md: The job description, in Markdown.
        closed_reason: Why it closed, once it is closed.
        submitted_at: When it was sent to HR, while it waits for HR.
        closed_at: When it closed.
        created_by: Who drafted it.
        created_at: When.
    """

    grade_from: str | None
    grade_to: str | None
    description_md: str
    closed_reason: ClosedReason | None
    submitted_at: Instant | None
    closed_at: Instant | None
    created_by: UserRef
    created_at: Instant


class RequisitionCreate(BaseModel):
    """A new requisition; it starts as a draft.

    Attributes:
        title: The job's title, 3-120 characters.
        department_id: The department.
        location_id: The office.
        employment_type: Full time, part time, contract or intern.
        grade_from: The lowest grade of its band; send both ends or neither.
        grade_to: The highest grade of its band.
        openings: How many people it hires, 1-50.
        hiring_manager_id: The employee who hires: a manager, HR or an admin who is active. A
            manager names themselves.
        description_md: The job description, in Markdown, up to 20,000 characters.
    """

    title: RequisitionTitle
    department_id: uuid.UUID
    location_id: uuid.UUID
    employment_type: EmploymentType
    grade_from: Grade | None = None
    grade_to: Grade | None = None
    openings: Openings
    hiring_manager_id: uuid.UUID
    description_md: Description

    @model_validator(mode="after")
    def _both_ends_or_neither(self) -> Self:
        if (self.grade_from is None) != (self.grade_to is None):
            raise ValueError("send both ends of the grade band, or neither")
        return self


class RequisitionUpdate(BaseModel):
    """Changes to a requisition; only the fields sent change.

    The hiring manager changes a draft only, and never names someone else; HR and admins change
    any field of a requisition that is not closed. `null` clears the grade band (both ends).

    Attributes:
        title: The job's title.
        department_id: The department.
        location_id: The office.
        employment_type: Full time, part time, contract or intern.
        grade_from: The lowest grade of its band.
        grade_to: The highest grade of its band.
        openings: How many people it hires; never fewer than it has hired.
        hiring_manager_id: The employee who hires.
        description_md: The job description, in Markdown.
    """

    title: RequisitionTitle | None = None
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    employment_type: EmploymentType | None = None
    grade_from: Grade | None = None
    grade_to: Grade | None = None
    openings: Openings | None = None
    hiring_manager_id: uuid.UUID | None = None
    description_md: Description | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        _refuse_nulls(self, CLEARABLE_REQUISITION_FIELDS)
        return self


class RequisitionClose(BaseModel):
    """Closing a requisition.

    Attributes:
        reason: `filled` or `cancelled`.
        reject_remaining: Reject every open application (as `position_filled`) with it;
            without it, a requisition with open applications does not close.
    """

    reason: ClosedReason
    reject_remaining: bool = False


class AllowedMove(BaseModel):
    """A stage the caller may move an application to now.

    Attributes:
        stage: The target stage.
        needs_reason: Whether the move needs a reason (closing it as rejected or withdrawn).
        via: `move`, or `hire` for Hired, which only the hire reaches.
    """

    stage: ApplicationStage
    needs_reason: bool
    via: MoveVia


class ApplicationCard(BaseModel):
    """An application as the pipeline board shows it.

    Attributes:
        id: Its id.
        candidate_id: The candidate.
        candidate_name: Their full name.
        initials: Their initials, for the avatar.
        stage: Where it stands.
        stage_entered_at: When it reached its stage.
        source: How it arrived.
        closed_from_stage: The stage it was closed from, while it is closed.
        resume_status: Where the extraction of its resume stands; `null` without a resume.
        next_interview_at: When its next scheduled interview starts.
        scorecards: How many of its scorecards the caller may see.
        offer_status: Its latest offer's status; HR only, `null` for everyone else.
        allowed_moves: The stages the caller may move it to now.
        version: For `If-Match`.
    """

    id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    initials: str
    stage: ApplicationStage
    stage_entered_at: Instant
    source: ApplicationSource
    closed_from_stage: ApplicationStage | None
    resume_status: ParseStatusValue | None
    next_interview_at: Instant | None
    scorecards: int
    offer_status: OfferStatus | None
    allowed_moves: list[AllowedMove]
    version: int


class PipelineColumn(BaseModel):
    """One open stage of the board, or Hired, with its applications.

    Attributes:
        stage: The stage.
        applications: Its applications, longest in the stage first.
    """

    stage: ApplicationStage
    applications: list[ApplicationCard]


class Pipeline(BaseModel):
    """A requisition's board: every application of the job the caller may see.

    Attributes:
        requisition: The requisition.
        columns: Applied, Screening, Interview, Offer and Hired, in that order.
        closed: The rejected and withdrawn applications.
    """

    requisition: RequisitionCard
    columns: list[PipelineColumn]
    closed: list[ApplicationCard]


class Candidate(BaseModel):
    """A candidate's details.

    Attributes:
        id: Their id.
        first_name: Their first name.
        last_name: Their last name.
        email: Their email address; it tells candidates apart.
        location: Where they live.
        version: For `If-Match`.
    """

    id: uuid.UUID
    first_name: str
    last_name: str
    email: str
    location: str | None
    version: int


class CandidateUpdate(BaseModel):
    """Changes to a candidate's details; only the fields sent change. `null` clears the location.

    Attributes:
        first_name: Their first name.
        last_name: Their last name.
        email: Their email address; not one another candidate has.
        location: Where they live.
    """

    first_name: Name | None = None
    last_name: Name | None = None
    email: Email | None = None
    location: Place | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        _refuse_nulls(self, CLEARABLE_CANDIDATE_FIELDS)
        return self


class ApplicationRef(BaseModel):
    """Another application of the same candidate, as the drawer lists it.

    Attributes:
        id: Its id.
        requisition_id: Its job.
        job_title: The job's title.
        stage: Where it stands.
        applied_at: When it arrived.
    """

    id: uuid.UUID
    requisition_id: uuid.UUID
    job_title: str
    stage: ApplicationStage
    applied_at: Instant


class Application(BaseModel):
    """One application, as the candidate drawer shows it.

    Attributes:
        id: Its id.
        requisition_id: The job.
        job_title: The job's title.
        candidate: The candidate.
        stage: Where it stands.
        stage_entered_at: When it reached its stage.
        source: How it arrived.
        referred_by: The employee who referred the candidate.
        referrer_name: Their name.
        cover_note: The candidate's note.
        rejection_reason: Why it was rejected, while it is rejected.
        withdrawal_reason: Why the candidate withdrew, while it is withdrawn.
        closed_note: More about the reason it was closed.
        closed_from_stage: The stage it was closed from; it reopens there.
        employee_id: The employee the candidate became, once hired.
        hired_at: When.
        applied_at: When it arrived.
        created_by: Who added it; `null` for the careers form.
        allowed_moves: The stages the caller may move it to now.
        other_applications: The candidate's other applications the caller may see, newest
            first.
        version: For `If-Match`.
    """

    id: uuid.UUID
    requisition_id: uuid.UUID
    job_title: str
    candidate: Candidate
    stage: ApplicationStage
    stage_entered_at: Instant
    source: ApplicationSource
    referred_by: uuid.UUID | None
    referrer_name: str | None
    cover_note: str | None
    rejection_reason: RejectionReason | None
    withdrawal_reason: WithdrawalReason | None
    closed_note: str | None
    closed_from_stage: ApplicationStage | None
    employee_id: uuid.UUID | None
    hired_at: Instant | None
    applied_at: Instant
    created_by: UserRef | None
    allowed_moves: list[AllowedMove]
    other_applications: list[ApplicationRef]
    version: int


class MoveRequest(BaseModel):
    """A move of an application to another stage.

    Attributes:
        to_stage: The target stage; Hired is reached only by the hire.
        reason: Closing it needs a reason of the target's kind: a rejection reason for
            `rejected`, a withdrawal reason for `withdrawn`.
        note: A note; the reason `other` needs one.
    """

    to_stage: ApplicationStage
    reason: RejectionReason | WithdrawalReason | None = None
    note: Reason | None = None


class TimelineEntry(BaseModel):
    """Something that happened to an application, as its timeline shows it.

    Attributes:
        at: When.
        kind: What happened.
        actor: Who did it; `null` for the careers form and the system.
        from_stage: The stage a move left; `null` for the move that created the application.
        to_stage: The stage a move reached.
        reason: The reason a move closed it with.
        note: The note given.
        interview_id: The interview, for interview and scorecard entries.
        offer_id: The offer, for offer entries; HR only.
    """

    at: Instant
    kind: TimelineKind
    actor: UserRef | None
    from_stage: ApplicationStage | None
    to_stage: ApplicationStage | None
    reason: RejectionReason | WithdrawalReason | None
    note: str | None
    interview_id: uuid.UUID | None
    offer_id: uuid.UUID | None


class PanelSeat(BaseModel):
    """One panelist of an interview.

    Attributes:
        employee_id: The panelist.
        name: Their name.
        title: Their job title.
        submitted_at: When they submitted their scorecard; `null` while their seat is open, and
            for a seat the caller may not see.
    """

    employee_id: uuid.UUID
    name: str
    title: str
    submitted_at: Instant | None


class Interview(BaseModel):
    """An interview of an application.

    Attributes:
        id: Its id.
        application_id: The application.
        requisition_id: Its job.
        candidate_id: The candidate.
        candidate_name: Their name.
        job_title: The job's title.
        kind: What the interview is for.
        starts_at: When it starts.
        ends_at: When it ends.
        mode: Video or onsite.
        location: The office, for an onsite interview.
        meeting_link: The video link, for a video interview.
        status: Scheduled, completed or cancelled.
        cancel_reason: Why it was cancelled.
        panel: The panelists.
        my_seat: The caller's seat: `open`, `submitted`, or `null` when they sit on no seat.
        scheduled_by: Who scheduled it.
        created_at: When.
        version: For `If-Match`.
    """

    id: uuid.UUID
    application_id: uuid.UUID
    requisition_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    job_title: str
    kind: InterviewKind
    starts_at: Instant
    ends_at: Instant
    mode: InterviewMode
    location: LocationRef | None
    meeting_link: str | None
    status: InterviewStatus
    cancel_reason: str | None
    panel: list[PanelSeat]
    my_seat: SeatState | None
    scheduled_by: UserRef
    created_at: Instant
    version: int


def _check_place(mode: InterviewMode | None, location_id: uuid.UUID | None) -> None:
    if mode is InterviewMode.ONSITE and location_id is None:
        raise ValueError("an onsite interview needs location_id")
    if mode is InterviewMode.VIDEO and location_id is not None:
        raise ValueError("a video interview has a link, not an office")


class InterviewCreate(BaseModel):
    """A new interview of an application at Screening or Interview.

    Attributes:
        kind: What the interview is for.
        starts_at: When it starts, in the future.
        ends_at: When it ends, after it starts and at most four hours later.
        mode: `video` (it gets a link) or `onsite`.
        location_id: The office, for an onsite interview only.
        panel: The panelists' employee ids: one to five different people who are active or on
            notice.
    """

    kind: InterviewKind
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    mode: InterviewMode
    location_id: uuid.UUID | None = None
    panel: list[uuid.UUID]

    @model_validator(mode="after")
    def _place(self) -> Self:
        _check_place(self.mode, self.location_id)
        return self


class InterviewUpdate(BaseModel):
    """A reschedule: only the fields sent change. A panelist who submitted stays on the panel.

    Attributes:
        starts_at: When it starts, in the future.
        ends_at: When it ends, after it starts and at most four hours later.
        mode: `video` or `onsite`.
        location_id: The office, for an onsite interview; `null` clears it.
        panel: The panelists' employee ids.
    """

    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    mode: InterviewMode | None = None
    location_id: uuid.UUID | None = None
    panel: list[uuid.UUID] | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        _refuse_nulls(self, CLEARABLE_INTERVIEW_FIELDS)
        if "mode" in self.model_fields_set and "location_id" in self.model_fields_set:
            _check_place(self.mode, self.location_id)
        return self


class InterviewCancel(BaseModel):
    """Cancelling an interview.

    Attributes:
        reason: Why, for the panel and the candidate.
    """

    reason: Reason


class CompetencyRatings(BaseModel):
    """A rating of each competency, 1 (weak) to 4 (strong).

    Attributes:
        role_skills: The skills of the role.
        problem_solving: Problem solving.
        communication: Communication.
        collaboration: Collaboration.
        ownership: Ownership.
    """

    role_skills: Rating
    problem_solving: Rating
    communication: Rating
    collaboration: Rating
    ownership: Rating


class ScorecardCreate(BaseModel):
    """A panelist's scorecard; final once submitted.

    Attributes:
        ratings: All five ratings.
        recommendation: The overall call.
        notes: What the panelist saw, 1-4,000 characters.
    """

    ratings: CompetencyRatings
    recommendation: Recommendation
    notes: ScorecardNotes


class Scorecard(BaseModel):
    """A submitted scorecard.

    Attributes:
        id: Its id.
        interview_id: The interview.
        interview_kind: What the interview was for.
        interviewer_id: The panelist who wrote it.
        interviewer_name: Their name.
        recommendation: The overall call.
        ratings: The five ratings.
        notes: What the panelist saw.
        submitted_at: When.
    """

    id: uuid.UUID
    interview_id: uuid.UUID
    interview_kind: InterviewKind
    interviewer_id: uuid.UUID
    interviewer_name: str
    recommendation: Recommendation
    ratings: CompetencyRatings
    notes: str
    submitted_at: Instant


class ScorecardAggregate(BaseModel):
    """What the scorecards the caller may see say together.

    Attributes:
        count: How many scorecards.
        means: The mean rating of each competency, to one decimal.
        recommendations: How many scorecards made each recommendation.
    """

    count: int
    means: dict[Competency, Decimal]
    recommendations: dict[Recommendation, int]


class ScorecardSummary(BaseModel):
    """An application's scorecards, as far as the caller may see them.

    Attributes:
        scorecards: The scorecards the caller may see.
        aggregate: What they say together; `null` while the caller's own seat is open.
        hidden_until_submitted: Whether the caller holds an open seat on an interview of the
            application that is not cancelled: until they submit, they see only their own.
        awaiting: The names of the panelists whose seats are still open.
    """

    scorecards: list[Scorecard]
    aggregate: ScorecardAggregate | None
    hidden_until_submitted: bool
    awaiting: list[str]


class OfferTemplate(BaseModel):
    """An offer letter template.

    Attributes:
        id: Its id.
        name: Its name.
        employment_type: The type of employment it is for; `null` for any.
        body_md: The letter, in Markdown, with merge fields such as `{{candidate_name}}`.
        active: Whether new offers may use it.
    """

    id: uuid.UUID
    name: str
    employment_type: EmploymentType | None
    body_md: str
    active: bool


class Offer(BaseModel):
    """An offer to a candidate.

    Attributes:
        id: Its id.
        application_id: The application.
        requisition_id: Its job.
        candidate_name: The candidate's name.
        template_id: The template its letter came from.
        status: Draft, sent, accepted, declined or withdrawn.
        title: The job title offered.
        grade: The grade offered.
        department: The department.
        location: The office.
        manager: The manager the new employee reports to.
        employment_type: Full time, part time, contract or intern.
        start_date: The first working day.
        annual_ctc: The annual cost to company.
        currency: Always `INR`.
        expires_on: The last day to accept.
        expired: Whether it is sent, unanswered and past `expires_on`.
        letter_md: The letter as the candidate gets it, in Markdown.
        sent_at: When it was sent.
        sent_by: Who sent it.
        decided_at: When the candidate's answer was recorded; an accepted offer that is withdrawn
            keeps it.
        decided_by: Who recorded it.
        decline_reason: Why the candidate declined.
        decline_note: What the candidate said when declining.
        withdraw_reason: Why it was withdrawn.
        created_by: Who drafted it.
        created_at: When.
        version: For `If-Match`.
    """

    id: uuid.UUID
    application_id: uuid.UUID
    requisition_id: uuid.UUID
    candidate_name: str
    template_id: uuid.UUID
    status: OfferStatus
    title: str
    grade: str
    department: DepartmentRef
    location: LocationRef
    manager: ManagerRef | None
    employment_type: EmploymentType
    start_date: dt.date
    annual_ctc: Decimal
    currency: str
    expires_on: dt.date
    expired: bool
    letter_md: LetterText
    sent_at: Instant | None
    sent_by: UserRef | None
    decided_at: Instant | None
    decided_by: UserRef | None
    decline_reason: DeclineReason | None
    decline_note: str | None
    withdraw_reason: str | None
    created_by: UserRef
    created_at: Instant
    version: int


class OfferCreate(BaseModel):
    """A new offer for an application at Offer; the terms left out come from the requisition.

    Attributes:
        application_id: The application.
        template_id: An active template.
        title: The job title; the requisition's when left out.
        grade: The grade, within the requisition's band; its lowest grade when left out.
        department_id: The department; the requisition's when left out.
        location_id: The office; the requisition's when left out.
        manager_id: The manager; the hiring manager when left out, nobody when `null`.
        employment_type: The type of employment; the requisition's when left out.
        start_date: The first working day, today or later.
        annual_ctc: The annual cost to company, in rupees.
        expires_on: The last day to accept: today or later, and not after `start_date`.
    """

    application_id: uuid.UUID
    template_id: uuid.UUID
    title: OfferTitle | None = None
    grade: Grade | None = None
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    employment_type: EmploymentType | None = None
    start_date: dt.date
    annual_ctc: AnnualCtc
    expires_on: dt.date


class OfferUpdate(BaseModel):
    """Changes to a draft offer; only the fields sent change, and the letter is rendered again.

    Attributes:
        template_id: An active template.
        title: The job title.
        grade: The grade, within the requisition's band.
        department_id: The department.
        location_id: The office.
        manager_id: The manager; `null` for nobody.
        employment_type: The type of employment.
        start_date: The first working day, today or later.
        annual_ctc: The annual cost to company, in rupees.
        expires_on: The last day to accept: today or later, and not after `start_date`.
    """

    template_id: uuid.UUID | None = None
    title: OfferTitle | None = None
    grade: Grade | None = None
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    employment_type: EmploymentType | None = None
    start_date: dt.date | None = None
    annual_ctc: AnnualCtc | None = None
    expires_on: dt.date | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        _refuse_nulls(self, CLEARABLE_OFFER_FIELDS)
        return self


class OfferDecline(BaseModel):
    """The candidate's no to a sent offer, as HR records it.

    Attributes:
        reason: Why the candidate declined.
        note: What the candidate said, as the offer's `decline_note`; kept out of the audit log.
    """

    reason: DeclineReason
    note: Reason | None = None


class OfferWithdraw(BaseModel):
    """Withdrawing a draft, sent or accepted offer, before the hire.

    Attributes:
        reason: Why.
    """

    reason: Reason
