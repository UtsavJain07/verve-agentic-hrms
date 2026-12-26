"""The recruiting part of the demo data: jobs, candidates, applications, interviews and offers.

Ten job openings: six open, Senior Backend Engineer among them, one draft, one waiting for HR
(Arjun's, with its pending approval), one on hold and one closed as filled. Arjun hires for the
Engineering jobs and a second manager, outside Engineering, for two Design jobs; the heads of the
other departments hire for theirs, and Meera drafted several. About 80 fictional candidates, at
`first.last@mail.example.com`, send about 95 applications, some of them to two jobs, in every stage
of the pipeline; the closed ones carry their reasons.

People who joined in the 30 days up to the anchor appear as hired applications when an open job
of their department has their title, and up to two earlier joiners filled the closed job. Each
hire applied with their personal email address, as the hire would have recorded it, and joined on
an accepted offer whose pay is their first pay revision. Interviews lie in the past, completed, with
scorecards and ratings (one still waits for Priya's scorecard), and in the next working days, with
Arjun and Priya on panels; one was cancelled when its candidate withdrew. Besides the hires' offers
there is one draft, one sent, one accepted whose start date is after the anchor, and one declined,
each letter rendered from one of the two templates, "Standard offer" and "Internship offer".

Every application has a resume built by `seed.documents`: about 65 PDFs and 15 Word documents, one
a scan without text and one locked with a password. The seed stores the text the extractor reads
from each, and a candidate's two applications share one stored file.

It follows the talent part with its own random and id streams, and reads the people already
stored, so `verve seed --if-empty` adds it to a company seeded before it. Rows are written as the
services would have written them, without the events and audit entries of their history.
"""

import hashlib
import random
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME
from verve.core.config import Settings
from verve.core.db import session_clock
from verve.core.ids import IdFactory
from verve.core.security import Role
from verve.core.storage import FileKind
from verve.core.workdays import is_weekend
from verve.modules.approvals.engine import APPROVAL_SLA
from verve.modules.approvals.models import (
    Approval,
    ApprovalKind,
    ApprovalStatus,
    ApproverRule,
    SubjectType,
)
from verve.modules.files.models import StoredFileRow
from verve.modules.identity.models import User
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.org.models import (
    Compensation,
    Department,
    Employee,
    EmployeePrivate,
    EmployeeStatus,
    EmploymentType,
    Location,
)
from verve.modules.recruiting.models import (
    ApplicationMoveRow,
    ApplicationRow,
    ApplicationSource,
    ApplicationStage,
    CandidateRow,
    ClosedReason,
    DeclineReason,
    InterviewKind,
    InterviewMode,
    InterviewPanelistRow,
    InterviewRow,
    InterviewStatus,
    OfferRow,
    OfferStatus,
    OfferTemplateRow,
    Recommendation,
    RejectionReason,
    RequisitionRow,
    RequisitionStatus,
    ScorecardRatingRow,
    ScorecardRow,
    WithdrawalReason,
)
from verve.modules.recruiting.resumes import ResumeRow
from verve.modules.time.models import Holiday
from verve.seed.company import BASE_CTC, DEPARTMENTS
from verve.seed.documents import ResumeSubject, SeedResume, locked_resume, resume, scanned_resume
from verve.seed.names import NameSource, email_local_part

ENGINEERING: Final = "ENG"
# The second manager's department, outside Engineering.
DESIGN: Final = "DSN"
SYNTHETIC_DOMAIN: Final = "mail.example.com"
MEETING_LINK: Final = "https://meet.example.com/{}"
CANCELLED_REASON: Final = "The application was closed."
# People count as recent joiners for this many days up to the anchor.
RECENT_JOINER_DAYS: Final = 30
# The closed job was filled by people who joined this many days before the anchor.
EARLIER_JOINER_DAYS: Final = (45, 400)
FILLED_OPENINGS: Final = 2
POSITION_FILLED_REJECTIONS: Final = 2
# A hire happened this many days before the person's first day.
DAYS_BEFORE_JOINING: Final = (7, 21)
# Shares of the synthetic applications and candidates.
REPEAT_SHARE: Final = 0.15
DOCX_SHARE: Final = 15 / 80
NO_CITY_SHARE: Final = 0.1
COVER_NOTE_SHARE: Final = 0.7
SCREENED_BY_HR_SHARE: Final = 0.5
SCREENING_CALL_SHARE: Final = 0.35
UPCOMING_SHARE: Final = 0.5
ONSITE_SHARE: Final = 0.2
PRIYA_ON_PANEL_SHARE: Final = 0.35
SKILLS_ON_RESUME: Final = 3
# Interviews are planned on the next few working days after the anchor.
UPCOMING_DAYS: Final = 4
INTERVIEW_LENGTH: Final = timedelta(minutes=60)
SCREENING_CALL_LENGTH: Final = timedelta(minutes=30)
# A panelist submits a scorecard this many minutes after the interview ends.
SUBMITTED_AFTER_MINUTES: Final = (20, 300)
ONE_DAY: Final = timedelta(days=1)
OFFER_EXPIRES_AFTER: Final = timedelta(days=7)
DECLINED_START_AFTER: Final = timedelta(days=30)
CTC_SPREAD: Final = (0.95, 1.15)
CTC_ROUNDING: Final = Decimal(1000)
DEFAULT_GRADE: Final = "L3"
ESCAPED: Final = frozenset("\\`*_{}[]()#+-.!|<>~")
MERGE_FIELD: Final = re.compile(r"\{\{\s*(\w+)\s*\}\}")
RUPEE: Final = chr(0x20B9)
MONTHS: Final = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
# The letters name the company as a deployment does unless it sets its own name.
COMPANY_NAME: Final = str(Settings.model_fields["company_name"].default)

OPEN_PATH: Final = (
    ApplicationStage.APPLIED,
    ApplicationStage.SCREENING,
    ApplicationStage.INTERVIEW,
    ApplicationStage.OFFER,
    ApplicationStage.HIRED,
)
CLOSED_STAGES: Final = (ApplicationStage.REJECTED, ApplicationStage.WITHDRAWN)
# How many applications each open job and the job on hold hold in a stage, at least and at most.
OPEN_COUNTS: Final = {
    ApplicationStage.APPLIED: (3, 4),
    ApplicationStage.SCREENING: (2, 3),
    ApplicationStage.INTERVIEW: (2, 3),
    ApplicationStage.REJECTED: (1, 3),
    ApplicationStage.WITHDRAWN: (1, 2),
}
ON_HOLD_COUNTS: Final = {
    ApplicationStage.APPLIED: (2, 2),
    ApplicationStage.SCREENING: (1, 1),
    ApplicationStage.INTERVIEW: (1, 1),
    ApplicationStage.REJECTED: (1, 1),
    ApplicationStage.WITHDRAWN: (1, 1),
}
# The offers the open jobs hold, by job, besides those their hires accepted.
OFFERS: Final = {
    "backend": OfferStatus.ACCEPTED,
    "designer": OfferStatus.SENT,
    "account": OfferStatus.DRAFT,
    "success": OfferStatus.DECLINED,
}
# The job with the interview still waiting for Priya's scorecard, and the one whose withdrawn
# candidate had an interview cancelled.
UNSCORED_JOB: Final = "backend"
CANCELLED_JOB: Final = "designer"
# How many working days an application spends in a stage before its next move.
STAGE_DAYS: Final = {
    ApplicationStage.APPLIED: (2, 5),
    ApplicationStage.SCREENING: (2, 5),
    ApplicationStage.INTERVIEW: (4, 8),
    ApplicationStage.OFFER: (4, 7),
}
# How many working days before the anchor (or the hold) an application made its last move.
LAST_MOVE_DAYS: Final = {
    ApplicationStage.APPLIED: (1, 8),
    ApplicationStage.SCREENING: (1, 10),
    ApplicationStage.INTERVIEW: (2, 12),
    ApplicationStage.REJECTED: (2, 30),
    ApplicationStage.WITHDRAWN: (2, 30),
}
OFFER_MOVE_DAYS: Final = {
    OfferStatus.DRAFT: (2, 3),
    OfferStatus.SENT: (3, 5),
    OfferStatus.ACCEPTED: (6, 9),
    OfferStatus.DECLINED: (10, 14),
}
UNSCORED_MOVE_DAYS: Final = (4, 6)
HELD_DAYS: Final = (6, 12)
FILLED_WITHDRAWAL_DAYS: Final = (5, 20)
# Offers are answered this many working days after they are sent.
ANSWER_DAYS: Final = {OfferStatus.ACCEPTED: 2, OfferStatus.DECLINED: 3}
# Start dates of the offers not yet hired, in days after the anchor.
START_DAYS: Final = {
    OfferStatus.DRAFT: (30, 45),
    OfferStatus.SENT: (25, 40),
    OfferStatus.ACCEPTED: (14, 30),
}
EXPIRY_DAYS: Final = {OfferStatus.DRAFT: (7, 12), OfferStatus.SENT: (3, 7)}

SOURCES: Final = {
    ApplicationSource.CAREERS: 45,
    ApplicationSource.SOURCED: 30,
    ApplicationSource.REFERRAL: 15,
    ApplicationSource.AGENCY: 10,
}
HIRE_SOURCES: Final = (ApplicationSource.REFERRAL, ApplicationSource.SOURCED)
# Where closed applications were closed from.
REJECTED_FROM: Final = {
    ApplicationStage.APPLIED: 35,
    ApplicationStage.SCREENING: 35,
    ApplicationStage.INTERVIEW: 30,
}
WITHDRAWN_FROM: Final = {
    ApplicationStage.APPLIED: 20,
    ApplicationStage.SCREENING: 40,
    ApplicationStage.INTERVIEW: 40,
}
EARLY_REJECTIONS: Final = {
    RejectionReason.SKILLS_MISMATCH: 45,
    RejectionReason.EXPERIENCE_MISMATCH: 35,
    RejectionReason.LOCATION_MISMATCH: 10,
    RejectionReason.OTHER: 10,
}
INTERVIEW_REJECTIONS: Final = {
    RejectionReason.INTERVIEW_FEEDBACK: 60,
    RejectionReason.NO_SHOW: 15,
    RejectionReason.COMPENSATION_MISMATCH: 15,
    RejectionReason.OTHER: 10,
}
WITHDRAWALS: Final = {
    WithdrawalReason.ACCEPTED_OTHER_OFFER: 30,
    WithdrawalReason.COMPENSATION: 15,
    WithdrawalReason.LOCATION: 15,
    WithdrawalReason.ROLE_FIT: 15,
    WithdrawalReason.PERSONAL: 10,
    WithdrawalReason.NO_RESPONSE: 10,
    WithdrawalReason.OTHER: 5,
}
# What the reason "other" was.
OTHER_NOTES: Final = {
    ApplicationStage.REJECTED: "Applied for a role in another team by mistake.",
    ApplicationStage.WITHDRAWN: "Chose to finish a degree first.",
}
DECLINE_REASONS: Final = (
    DeclineReason.COMPENSATION,
    DeclineReason.ACCEPTED_OTHER_OFFER,
    DeclineReason.START_DATE,
)
DECLINE_NOTE: Final = "Thanked the team, and asked to stay in touch for later roles."
CITIES: Final = (
    "Bengaluru",
    "Pune",
    "Gurugram",
    "Hyderabad",
    "Chennai",
    "Mumbai",
    "Kochi",
    "Jaipur",
    "Ahmedabad",
    "Noida",
    "Kolkata",
    "Indore",
)
COVER_NOTES: Final = (
    "I have used your product for a while and would love to help build what comes next.",
    "My last role was close to this one, and I am looking for a team that ships often.",
    "I am moving to the city soon and would like to work from your office.",
    "The role matches what I want to do next, and I enjoy working with customers.",
)

# The interviews a department's candidates meet first, and the one after it.
FIRST_INTERVIEWS: Final = {
    ENGINEERING: InterviewKind.TECHNICAL,
    DESIGN: InterviewKind.CASE_STUDY,
    "PRD": InterviewKind.CASE_STUDY,
}
# What the panel thinks of the candidates, by how far they went.
VERDICTS: Final = {
    "strong": {Recommendation.STRONG_YES: 40, Recommendation.YES: 60},
    "open": {Recommendation.STRONG_YES: 20, Recommendation.YES: 50, Recommendation.NO: 30},
    "weak": {Recommendation.NO: 60, Recommendation.STRONG_NO: 40},
}
RATINGS: Final = {
    Recommendation.STRONG_YES: (3, 4),
    Recommendation.YES: (2, 4),
    Recommendation.NO: (1, 3),
    Recommendation.STRONG_NO: (1, 2),
}
SCORECARD_NOTES: Final = {
    Recommendation.STRONG_YES: (
        "Excellent depth, and explained every trade-off clearly.",
        "Strong on every competency; would raise the bar of the team.",
    ),
    Recommendation.YES: (
        "Solid answers and good questions; the gaps are ones we can coach.",
        "Clear communicator with relevant experience.",
    ),
    Recommendation.NO: (
        "Needed many hints on the core exercise.",
        "The experience does not yet match what the role needs.",
    ),
    Recommendation.STRONG_NO: ("Could not complete the exercise, and the answers stayed vague.",),
}
COMPETENCIES: Final = (
    "role_skills",
    "problem_solving",
    "communication",
    "collaboration",
    "ownership",
)

STANDARD_OFFER: Final = "Standard offer"
INTERNSHIP_OFFER: Final = "Internship offer"
STANDARD_LETTER: Final = """Dear {{candidate_first_name}},

We are pleased to offer you the role of **{{job_title}}** in the {{department}} team at \
{{company_name}}, based at {{location}}.

- **Employment:** {{employment_type}}, grade {{grade}}
- **Start date:** {{start_date}}
- **Annual cost to company:** {{annual_ctc}}
- **Reporting to:** {{manager_name}}

This offer is open until {{offer_expires_on}}. We look forward to working with you.

The {{company_name}} hiring team"""
INTERNSHIP_LETTER: Final = """Dear {{candidate_first_name}},

We are pleased to offer you an internship as **{{job_title}}** in the {{department}} team at \
{{company_name}}, based at {{location}}.

- **Start date:** {{start_date}}
- **Stipend:** {{annual_ctc}} a year
- **Mentor:** {{manager_name}}

This offer is open until {{offer_expires_on}}. We look forward to learning with you.

The {{company_name}} hiring team"""
EMPLOYMENT_LABELS: Final = {
    EmploymentType.FULL_TIME: "Full time",
    EmploymentType.PART_TIME: "Part time",
    EmploymentType.CONTRACT: "Contract",
    EmploymentType.INTERN: "Internship",
}
TEMPLATE_AGE_DAYS: Final = (200, 400)
HIRING_ROLES: Final = frozenset({Role.MANAGER, Role.HR, Role.ADMIN})


class Manager(StrEnum):
    """Who hires for a job: Arjun, the second manager, or the department's head."""

    ARJUN = "arjun"
    SECOND = "second"
    DEPARTMENT = "department"


class Author(StrEnum):
    """Who drafted a job: Meera, Rohan, or its hiring manager."""

    MEERA = "meera"
    ROHAN = "rohan"
    MANAGER = "manager"


@dataclass(frozen=True, slots=True)
class JobSpec:
    """A job opening of the demo company.

    Attributes:
        key: How the code refers to it.
        title: Its title; the closed job takes the title of the people who filled it.
        department: Its department's code; the closed job's follows its hires too.
        employment_type: Full time, or an internship.
        grades: Its grade band.
        status: Where it stands at the anchor.
        manager: Who hires for it.
        author: Who drafted it.
        openings: How many more people it hires, besides those it hired already.
        opened_days_ago: How many days before the anchor it opened, at the latest.
        headline: The job its applicants hold now, as their resumes say.
        summary: The first paragraph of its description.
        duties: What the person will do.
        needs: What the person brings.
    """

    key: str
    title: str
    department: str
    employment_type: EmploymentType
    grades: tuple[str, str]
    status: RequisitionStatus
    manager: Manager
    author: Author
    openings: int
    opened_days_ago: int
    headline: str
    summary: str
    duties: tuple[str, ...]
    needs: tuple[str, ...]


JOBS: Final = (
    JobSpec(
        key="backend",
        title="Senior Backend Engineer",
        department=ENGINEERING,
        employment_type=EmploymentType.FULL_TIME,
        grades=("L4", "L5"),
        status=RequisitionStatus.OPEN,
        manager=Manager.ARJUN,
        author=Author.MEERA,
        openings=2,
        opened_days_ago=40,
        headline="Backend Engineer",
        summary="Build and run the services behind payroll, leave and hiring, in a small team "
        "that owns its work from the first design to production.",
        duties=(
            "Design APIs and data models in Python and PostgreSQL.",
            "Keep the services fast and observable, and take part in the on-call rotation.",
            "Review code, and mentor engineers earlier in their careers.",
        ),
        needs=(
            "Five or more years of building backend services.",
            "Comfort with SQL, queues and caching.",
            "Clear writing, in design documents and in reviews.",
        ),
    ),
    JobSpec(
        key="intern",
        title="Software Engineering Intern",
        department=ENGINEERING,
        employment_type=EmploymentType.INTERN,
        grades=("L1", "L1"),
        status=RequisitionStatus.OPEN,
        manager=Manager.ARJUN,
        author=Author.MANAGER,
        openings=2,
        opened_days_ago=50,
        headline="Associate Software Engineer",
        summary="Spend six months shipping real features with a mentor, in a team that reviews "
        "every change and releases every week.",
        duties=(
            "Pick up small features and fixes, and see them through to release.",
            "Pair with your mentor, and join design reviews.",
        ),
        needs=(
            "Some programming in any language, from coursework or your own projects.",
            "Curiosity, and the habit of asking when stuck.",
        ),
    ),
    JobSpec(
        key="designer",
        title="Product Designer",
        department=DESIGN,
        employment_type=EmploymentType.FULL_TIME,
        grades=("L3", "L4"),
        status=RequisitionStatus.OPEN,
        manager=Manager.SECOND,
        author=Author.MEERA,
        openings=2,
        opened_days_ago=45,
        headline="Product Designer",
        summary="Shape how people request leave, review payslips and welcome new colleagues, from "
        "research to the final pixels.",
        duties=(
            "Run interviews and usability tests with the people who use the product.",
            "Design flows and screens in our design system, and help it grow.",
            "Work every day with engineers and product managers.",
        ),
        needs=(
            "A portfolio of shipped product work.",
            "Care for accessibility and plain language.",
        ),
    ),
    JobSpec(
        key="account",
        title="Account Executive",
        department="SAL",
        employment_type=EmploymentType.FULL_TIME,
        grades=("L3", "L4"),
        status=RequisitionStatus.OPEN,
        manager=Manager.DEPARTMENT,
        author=Author.ROHAN,
        openings=2,
        opened_days_ago=30,
        headline="Account Executive",
        summary="Help growing companies replace spreadsheets with a calmer way to run HR, from the "
        "first call to the signed contract.",
        duties=(
            "Run discovery calls and product demos.",
            "Keep an honest forecast of your pipeline.",
        ),
        needs=(
            "Two or more years of selling software to businesses.",
            "Comfort with a CRM and with numbers.",
        ),
    ),
    JobSpec(
        key="success",
        title="Customer Success Manager",
        department="CS",
        employment_type=EmploymentType.FULL_TIME,
        grades=("L3", "L3"),
        status=RequisitionStatus.OPEN,
        manager=Manager.DEPARTMENT,
        author=Author.MEERA,
        openings=1,
        opened_days_ago=55,
        headline="Customer Success Manager",
        summary="Look after a group of customers from onboarding onwards, so that every one of "
        "them gets the value they signed up for.",
        duties=(
            "Plan onboarding with new customers, and train their teams.",
            "Run quarterly reviews, and bring what customers ask for back to the product team.",
        ),
        needs=(
            "Experience in customer success, account management or consulting.",
            "Patience, and clear writing.",
        ),
    ),
    JobSpec(
        key="analyst",
        title="Product Analyst",
        department="PRD",
        employment_type=EmploymentType.FULL_TIME,
        grades=("L3", "L3"),
        status=RequisitionStatus.OPEN,
        manager=Manager.DEPARTMENT,
        author=Author.MANAGER,
        openings=1,
        opened_days_ago=35,
        headline="Product Analyst",
        summary="Turn how people use the product into decisions the product team can act on.",
        duties=(
            "Build dashboards and answer questions with SQL.",
            "Design experiments, and explain what they show.",
        ),
        needs=(
            "Strong SQL, and a feel for statistics.",
            "The habit of writing down what the numbers mean.",
        ),
    ),
    JobSpec(
        key="researcher",
        title="UX Researcher",
        department=DESIGN,
        employment_type=EmploymentType.FULL_TIME,
        grades=("L3", "L3"),
        status=RequisitionStatus.ON_HOLD,
        manager=Manager.SECOND,
        author=Author.MANAGER,
        openings=1,
        opened_days_ago=70,
        headline="UX Researcher",
        summary="Lead the research that tells us what to build next, with methods that fit the "
        "question.",
        duties=(
            "Plan and run interviews, surveys and usability studies.",
            "Share findings that teams remember and use.",
        ),
        needs=(
            "Experience planning and running research studies.",
            "Clear storytelling with evidence.",
        ),
    ),
    JobSpec(
        key="data",
        title="Data Engineer",
        department=ENGINEERING,
        employment_type=EmploymentType.FULL_TIME,
        grades=("L4", "L4"),
        status=RequisitionStatus.DRAFT,
        manager=Manager.ARJUN,
        author=Author.MANAGER,
        openings=1,
        opened_days_ago=0,
        headline="Data Engineer",
        summary="Build the pipelines that feed reporting and analytics, reliably and on time.",
        duties=(
            "Design and run batch and streaming pipelines.",
            "Keep the data documented, tested and easy to find.",
        ),
        needs=(
            "Experience with SQL, Python and a workflow scheduler.",
            "Care for data quality.",
        ),
    ),
    JobSpec(
        key="reliability",
        title="Site Reliability Engineer",
        department=ENGINEERING,
        employment_type=EmploymentType.FULL_TIME,
        grades=("L4", "L5"),
        status=RequisitionStatus.PENDING_APPROVAL,
        manager=Manager.ARJUN,
        author=Author.MANAGER,
        openings=1,
        opened_days_ago=0,
        headline="Site Reliability Engineer",
        summary="Keep the platform fast and available while the company grows, and make on-call "
        "calm.",
        duties=(
            "Run the infrastructure as code, and improve how we deploy.",
            "Set service levels with the teams, and help them meet them.",
        ),
        needs=(
            "Experience running production systems on Kubernetes or similar.",
            "A calm approach to incidents, and blameless reviews afterwards.",
        ),
    ),
    JobSpec(
        key="filled",
        title="Support Engineer",
        department="CS",
        employment_type=EmploymentType.FULL_TIME,
        grades=("L3", "L3"),
        status=RequisitionStatus.CLOSED,
        manager=Manager.DEPARTMENT,
        author=Author.MEERA,
        openings=0,
        opened_days_ago=160,
        headline="Support Engineer",
        summary="Join a team that answers customers quickly and fixes the cause, not only the "
        "symptom.",
        duties=("Answer customers' questions, and follow every problem through to its fix.",),
        needs=("Experience supporting customers of a software product.",),
    ),
)


@dataclass(frozen=True, slots=True)
class Person:
    """A stored person, with what this part needs to know about them."""

    id: uuid.UUID
    code: str
    first_name: str
    last_name: str
    email: str
    title: str
    grade: str
    department: str
    location_id: uuid.UUID
    manager_id: uuid.UUID | None
    employment_type: EmploymentType
    status: EmployeeStatus
    join_date: date
    exit_date: date | None
    skills: tuple[str, ...]
    user_id: uuid.UUID | None
    role: Role | None
    user_active: bool

    @property
    def name(self) -> str:
        """Their full name."""
        return f"{self.first_name} {self.last_name}"

    @property
    def persona(self) -> bool:
        """Whether they are one of the demo personas."""
        return self.email in PERSONA_EMAILS.values()

    @property
    def can_hire(self) -> bool:
        """Whether they may be a job's hiring manager: active, and a manager, HR or an admin."""
        return (
            self.status is EmployeeStatus.ACTIVE and self.user_active and self.role in HIRING_ROLES
        )

    def employed_on(self, day: date) -> bool:
        """Whether `day` is within their employment."""
        return self.join_date <= day and (self.exit_date is None or day <= self.exit_date)


@dataclass(frozen=True, slots=True)
class DepartmentInfo:
    """A stored department: its id, name and head."""

    id: uuid.UUID
    name: str
    head_id: uuid.UUID | None


@dataclass(slots=True, eq=False)
class Job:
    """A job opening to write, with the people it hired and the times of its history."""

    spec: JobSpec
    id: uuid.UUID
    title: str
    department: str
    grades: tuple[str, str]
    manager: Person
    author: uuid.UUID
    hires: list[Person]
    created_at: datetime | None = None
    submitted_at: datetime | None = None
    opened_at: datetime | None = None
    held_at: datetime | None = None
    closed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Move:
    """An application's move into a stage, and who made it."""

    stage: ApplicationStage
    at: datetime
    by: uuid.UUID | None


@dataclass(slots=True, eq=False)
class Slot:
    """An application to write: planned first, then given its candidate, origin and moves."""

    job: Job
    stage: ApplicationStage
    closed_from: ApplicationStage | None = None
    reason: str | None = None
    note: str | None = None
    offer: OfferStatus | None = None
    hire: Person | None = None
    unscored: bool = False
    cancelled_interview: bool = False
    upcoming: bool = False
    with_priya: bool = False
    id: uuid.UUID | None = None
    candidate: "Candidate | None" = None
    source: ApplicationSource = ApplicationSource.SOURCED
    created_by: uuid.UUID | None = None
    referred_by: uuid.UUID | None = None
    cover_note: str | None = None
    moves: list[Move] = field(default_factory=list)

    @property
    def applied_at(self) -> datetime:
        """When it arrived."""
        return self.moves[0].at

    @property
    def last_move(self) -> Move:
        """Its move into the stage it is in."""
        return self.moves[-1]

    def moved_into(self, stage: ApplicationStage) -> datetime | None:
        """When it moved into `stage`, if it did."""
        return next((move.at for move in self.moves if move.stage is stage), None)

    def after(self, stage: ApplicationStage) -> datetime | None:
        """When it moved on from `stage`; `None` while it is still there."""
        moments = [move.at for move in self.moves]
        start = self.moved_into(stage)
        return next((moment for moment in moments if start is not None and moment > start), None)


@dataclass(slots=True, eq=False)
class Candidate:
    """A candidate to write: a synthetic person, or someone who was hired."""

    id: uuid.UUID
    first_name: str
    last_name: str
    email: str
    city: str | None
    hire: Person | None
    slots: list[Slot] = field(default_factory=list)


class RecruitingSeed:
    """Writes the recruiting part for the people in the session's database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.
    """

    def __init__(self, session: AsyncSession, *, seed: int, anchor: date) -> None:
        self._session = session
        self._anchor = anchor
        self._now = datetime.combine(anchor, FROZEN_START_TIME, tzinfo=COMPANY_TZ)
        # Generators of its own, so this part's rows do not depend on what was seeded before.
        self._rng = random.Random(f"{seed}:recruiting")  # noqa: S311 - reproducible on purpose
        self._ids = IdFactory(
            session_clock(session),
            random.Random(f"{seed}:recruiting:ids"),  # noqa: S311
            "seed",
        )
        self._names = NameSource(self._rng.randrange(1 << 30))
        self._people: list[Person] = []
        self._by_id: dict[uuid.UUID, Person] = {}
        self._departments: dict[str, DepartmentInfo] = {}
        self._offices: dict[uuid.UUID, tuple[str, str]] = {}
        self._first_pay: dict[uuid.UUID, Decimal] = {}
        self._personal_emails: dict[uuid.UUID, str] = {}
        self._holidays: set[date] = set()
        self._emails: set[str] = set()
        self._rows: dict[type[Any], list[dict[str, Any]]] = {}
        self._written = 0

    async def store(self) -> int:
        """Write the part; return how many rows it wrote."""
        await self._load()
        jobs = self._jobs()
        slots = self._slots(jobs)
        candidates = self._candidates(slots)
        self._plan_times(jobs, slots)
        templates = self._templates()
        for job in jobs:
            self._add(RequisitionRow, self._requisition(job))
        self._approvals(jobs)
        for candidate in candidates:
            self._add(CandidateRow, self._candidate(candidate))
        for slot in slots:
            self._application(slot)
        self._documents(candidates)
        upcoming = self._next_working_days(UPCOMING_DAYS)
        for slot in slots:
            self._interviews(slot, upcoming)
        for slot in slots:
            self._offer(slot, templates)
        for model in (
            OfferTemplateRow,
            RequisitionRow,
            Approval,
            CandidateRow,
            ApplicationRow,
            ApplicationMoveRow,
            StoredFileRow,
            ResumeRow,
            InterviewRow,
            InterviewPanelistRow,
            ScorecardRow,
            ScorecardRatingRow,
            OfferRow,
        ):
            await self._insert(model, self._rows.get(model, []))
        return self._written

    # What the database holds already

    async def _load(self) -> None:
        users = {
            row.employee_id: row
            for row in await self._session.execute(
                select(User.employee_id, User.id, User.role, User.is_active)
            )
            if row.employee_id is not None
        }
        codes: dict[uuid.UUID, str] = {}
        for row in await self._session.execute(
            select(Department.id, Department.code, Department.name, Department.head_employee_id)
        ):
            codes[row.id] = row.code
            self._departments[row.code] = DepartmentInfo(row.id, row.name, row.head_employee_id)
        for employee in await self._session.scalars(select(Employee).order_by(Employee.code)):
            user = users.get(employee.id)
            self._people.append(
                Person(
                    id=employee.id,
                    code=employee.code,
                    first_name=employee.first_name,
                    last_name=employee.last_name,
                    email=employee.work_email,
                    title=employee.title,
                    grade=employee.grade,
                    department=codes[employee.department_id],
                    location_id=employee.location_id,
                    manager_id=employee.manager_id,
                    employment_type=employee.employment_type,
                    status=employee.status,
                    join_date=employee.join_date,
                    exit_date=employee.exit_date,
                    skills=tuple(employee.skills or ()),
                    user_id=None if user is None else user.id,
                    role=None if user is None else Role(user.role),
                    user_active=user is not None and bool(user.is_active),
                )
            )
        self._by_id = {person.id: person for person in self._people}
        offices = await self._session.execute(select(Location.id, Location.city, Location.name))
        self._offices = {office.id: (office.city, office.name) for office in offices}
        pay = await self._session.execute(
            select(Compensation.employee_id, Compensation.annual_ctc).order_by(
                Compensation.employee_id, Compensation.effective_from, Compensation.id
            )
        )
        for employee_id, annual_ctc in pay:
            self._first_pay.setdefault(employee_id, annual_ctc)
        private = await self._session.execute(
            select(EmployeePrivate.employee_id, EmployeePrivate.personal_email)
        )
        self._personal_emails = {
            employee_id: email.lower() for employee_id, email in private if email
        }
        window = (self._anchor - timedelta(days=500), self._anchor + timedelta(days=60))
        self._holidays = set(
            await self._session.scalars(
                select(Holiday.date).where(
                    Holiday.optional.is_(False), Holiday.date.between(*window)
                )
            )
        )

    def _persona(self, persona: Persona) -> Person:
        """A persona, who the recruiting data needs.

        Raises:
            LookupError: If the company has no such persona.
        """
        email = PERSONA_EMAILS[persona]
        for person in self._people:
            if person.email == email:
                return person
        raise LookupError(f"The recruiting part needs {persona.value} in the company.")

    @staticmethod
    def _user(person: Person) -> uuid.UUID:
        """The user of someone who must sign in.

        Raises:
            LookupError: If they have no user.
        """
        if person.user_id is None:
            raise LookupError(f"The recruiting part needs a user for employee {person.code}.")
        return person.user_id

    def _hr_user(self) -> uuid.UUID:
        """Meera or Rohan, who run hiring for HR."""
        return self._user(
            self._rng.choice((self._persona(Persona.MEERA), self._persona(Persona.ROHAN)))
        )

    # Jobs and the people they hired

    def _jobs(self) -> list[Job]:
        second = self._second_manager()
        jobs = []
        for spec in JOBS:
            title, department, grades = spec.title, spec.department, spec.grades
            hires = self._earlier_joiners(spec) if spec.status is RequisitionStatus.CLOSED else []
            if hires:
                title, department = hires[0].title, hires[0].department
                grades = (hires[0].grade, hires[0].grade)
            manager = self._hiring_manager(spec.manager, department, second)
            jobs.append(
                Job(
                    spec=spec,
                    id=self._ids.new(),
                    title=title,
                    department=department,
                    grades=grades,
                    manager=manager,
                    author=self._author(spec.author, manager),
                    hires=hires,
                )
            )
        for joiner in self._recent_joiners():
            job = next((job for job in jobs if _takes(job, joiner)), None)
            if job is not None:
                job.hires.append(joiner)
        return jobs

    def _second_manager(self) -> Person:
        """The manager outside Engineering who hires for two jobs: Design's head, or another."""
        head = self._department_head(DESIGN)
        if head is not None and head.role is Role.MANAGER:
            return head
        managers = [
            person
            for person in self._people
            if person.department != ENGINEERING and person.role is Role.MANAGER and person.can_hire
        ]
        return managers[0] if managers else self._persona(Persona.ROHAN)

    def _department_head(self, code: str) -> Person | None:
        """Who hires for a department: its head, or else one of its managers."""
        info = self._departments.get(code)
        head = self._by_id.get(info.head_id) if info and info.head_id else None
        if head is not None and head.can_hire:
            return head
        managers = [
            person
            for person in self._people
            if person.department == code and person.role is Role.MANAGER and person.can_hire
        ]
        return managers[0] if managers else None

    def _hiring_manager(self, rule: Manager, department: str, second: Person) -> Person:
        if rule is Manager.ARJUN or department == ENGINEERING:
            return self._persona(Persona.ARJUN)
        if rule is Manager.SECOND:
            return second
        return self._department_head(department) or self._persona(Persona.MEERA)

    def _author(self, author: Author, manager: Person) -> uuid.UUID:
        if author is Author.MEERA:
            return self._user(self._persona(Persona.MEERA))
        if author is Author.ROHAN:
            return self._user(self._persona(Persona.ROHAN))
        return self._user(manager)

    def _recent_joiners(self) -> list[Person]:
        """The people who joined in the 30 days up to the anchor, earliest first."""
        start = self._anchor - timedelta(days=RECENT_JOINER_DAYS - 1)
        joiners = [
            person
            for person in self._people
            if start <= person.join_date <= self._anchor
            and person.status is EmployeeStatus.ACTIVE
            and not person.persona
        ]
        return sorted(joiners, key=lambda person: (person.join_date, person.code))

    def _earlier_joiners(self, spec: JobSpec) -> list[Person]:
        """The people who filled the closed job: up to two earlier joiners with one title."""
        newest, oldest = (self._anchor - timedelta(days=days) for days in EARLIER_JOINER_DAYS)
        staff = [
            person
            for person in self._people
            if person.join_date <= newest
            and person.status is not EmployeeStatus.EXITED
            and person.role is Role.EMPLOYEE
            and not person.persona
        ]
        pool = [person for person in staff if person.join_date >= oldest] or staff
        if not pool:
            return []
        pool.sort(key=lambda person: (person.join_date, person.code), reverse=True)
        preferred = [p for p in pool if (p.department, p.title) == (spec.department, spec.title)]
        first = preferred[0] if preferred else pool[0]
        same = [p for p in pool if (p.department, p.title) == (first.department, first.title)]
        return same[:FILLED_OPENINGS]

    # The applications, before their candidates and times

    def _slots(self, jobs: Sequence[Job]) -> list[Slot]:
        slots: list[Slot] = []
        for job in jobs:
            status = job.spec.status
            if status in (RequisitionStatus.DRAFT, RequisitionStatus.PENDING_APPROVAL):
                continue
            slots += [Slot(job, ApplicationStage.HIRED, hire=person) for person in job.hires]
            if status is RequisitionStatus.CLOSED:
                slots += self._closed_job_slots(job)
                continue
            counts = ON_HOLD_COUNTS if status is RequisitionStatus.ON_HOLD else OPEN_COUNTS
            for stage, (least, most) in counts.items():
                for _ in range(self._rng.randint(least, most)):
                    slots.append(
                        self._closed(job, stage) if stage in CLOSED_STAGES else Slot(job, stage)
                    )
            slots += self._special_slots(job)
        self._plan_upcoming(slots)
        return slots

    def _closed_job_slots(self, job: Job) -> list[Slot]:
        """The closed job's other applications: rejected as it closed, and one withdrawn earlier."""
        rejected = [
            self._closed(
                job,
                ApplicationStage.REJECTED,
                closed_from=self._rng.choice(
                    (ApplicationStage.SCREENING, ApplicationStage.INTERVIEW)
                ),
                reason=RejectionReason.POSITION_FILLED,
            )
            for _ in range(POSITION_FILLED_REJECTIONS)
        ]
        return [*rejected, self._closed(job, ApplicationStage.WITHDRAWN)]

    def _special_slots(self, job: Job) -> list[Slot]:
        """The applications an open job holds on purpose: an offer, the unscored candidate."""
        slots = []
        if (
            offer := OFFERS.get(job.spec.key)
        ) is not None and job.spec.status is RequisitionStatus.OPEN:
            slots.append(Slot(job, ApplicationStage.OFFER, offer=offer))
        if job.spec.key == UNSCORED_JOB:
            slots.append(Slot(job, ApplicationStage.INTERVIEW, unscored=True))
        if job.spec.key == CANCELLED_JOB:
            withdrawn = self._closed(
                job, ApplicationStage.WITHDRAWN, closed_from=ApplicationStage.INTERVIEW
            )
            withdrawn.cancelled_interview = True
            slots.append(withdrawn)
        return slots

    def _closed(
        self,
        job: Job,
        stage: ApplicationStage,
        *,
        closed_from: ApplicationStage | None = None,
        reason: str | None = None,
    ) -> Slot:
        """A rejected or withdrawn application, with where it was closed from and why."""
        weights = REJECTED_FROM if stage is ApplicationStage.REJECTED else WITHDRAWN_FROM
        closed_from = closed_from or self._weighted(weights)
        if reason is not None:
            chosen = reason
        elif stage is ApplicationStage.WITHDRAWN:
            chosen = self._weighted(WITHDRAWALS).value
        elif closed_from is ApplicationStage.INTERVIEW:
            chosen = self._weighted(INTERVIEW_REJECTIONS).value
        else:
            chosen = self._weighted(EARLY_REJECTIONS).value
        note = OTHER_NOTES[stage] if chosen == "other" else None
        return Slot(job, stage, closed_from=closed_from, reason=str(chosen), note=note)

    def _plan_upcoming(self, slots: Sequence[Slot]) -> None:
        """Decide which applications of the open jobs have an interview in the next working days.

        The first application waiting at `interview` for the backend job always has one, with
        Arjun and Priya on its panel.
        """
        for slot in slots:
            if slot.job.spec.status is not RequisitionStatus.OPEN or slot.unscored:
                continue
            if slot.stage is ApplicationStage.SCREENING:
                slot.upcoming = self._rng.random() < SCREENING_CALL_SHARE
            elif slot.stage is ApplicationStage.INTERVIEW:
                slot.upcoming = self._rng.random() < UPCOMING_SHARE
        with_priya = next(
            (
                slot
                for slot in slots
                if slot.job.spec.key == UNSCORED_JOB
                and slot.stage is ApplicationStage.INTERVIEW
                and not slot.unscored
            ),
            None,
        )
        if with_priya is not None:
            with_priya.upcoming = with_priya.with_priya = True

    # Candidates

    def _candidates(self, slots: Sequence[Slot]) -> list[Candidate]:
        # The hires first, so their own addresses are taken before any synthetic one.
        candidates = [
            self._attach(self._hired_candidate(slot.hire), slot)
            for slot in slots
            if slot.hire is not None
        ]
        synthetic = [slot for slot in slots if slot.hire is None]
        self._rng.shuffle(synthetic)
        repeats = round(len(synthetic) * REPEAT_SHARE)
        candidates.extend(
            self._attach(self._synthetic_candidate(), slot) for slot in synthetic[repeats:]
        )
        for slot in synthetic[:repeats]:
            once = [
                candidate
                for candidate in candidates
                if candidate.hire is None
                and len(candidate.slots) == 1
                and candidate.slots[0].job is not slot.job
            ]
            if once:
                self._attach(self._rng.choice(once), slot)
            else:
                candidates.append(self._attach(self._synthetic_candidate(), slot))
        return candidates

    @staticmethod
    def _attach(candidate: Candidate, slot: Slot) -> Candidate:
        candidate.slots.append(slot)
        slot.candidate = candidate
        return candidate

    def _hired_candidate(self, person: Person) -> Candidate:
        email = self._personal_emails.get(person.id)
        if email is None or email in self._emails:
            email = self._unique_email(email_local_part(person.first_name, person.last_name))
        self._emails.add(email)
        return Candidate(
            id=self._ids.new(),
            first_name=person.first_name,
            last_name=person.last_name,
            email=email,
            city=self._offices[person.location_id][0],
            hire=person,
        )

    def _synthetic_candidate(self) -> Candidate:
        first_name, last_name = self._names.person()
        email = self._unique_email(email_local_part(first_name, last_name))
        self._emails.add(email)
        city = None if self._rng.random() < NO_CITY_SHARE else self._rng.choice(CITIES)
        return Candidate(
            id=self._ids.new(),
            first_name=first_name,
            last_name=last_name,
            email=email,
            city=city,
            hire=None,
        )

    def _unique_email(self, local: str) -> str:
        """`local@mail.example.com`, numbered when another candidate has it already."""
        email, number = f"{local}@{SYNTHETIC_DOMAIN}", 1
        while email in self._emails:
            number += 1
            email = f"{local}{number}@{SYNTHETIC_DOMAIN}"
        return email

    # When things happened

    def _plan_times(self, jobs: Sequence[Job], slots: Sequence[Slot]) -> None:
        """Give every application its origin and moves, and every job its history."""
        for job in jobs:
            if job.spec.status is RequisitionStatus.ON_HOLD:
                day = self._working_days_before(self._anchor, self._rng.randint(*HELD_DAYS))
                job.held_at = self._at(day, time(15, 0))
        hired_first = sorted(slots, key=lambda slot: slot.hire is None)
        for slot in hired_first:
            if slot.hire is None and slot.job.spec.status is RequisitionStatus.CLOSED:
                self._close_filled_job(slot.job, slots)
            self._origin(slot)
            slot.moves = self._moves(slot)
            slot.referred_by = self._referrer(slot)
        for job in jobs:
            self._job_times(job, [slot for slot in slots if slot.job is job])

    def _close_filled_job(self, job: Job, slots: Sequence[Slot]) -> None:
        """Close the filled job a few days after its last hire, once."""
        if job.closed_at is not None:
            return
        hired = [slot.last_move.at for slot in slots if slot.job is job and slot.hire is not None]
        if hired:
            day = self._working_days_after(max(hired).date(), self._rng.randint(1, 3))
        else:
            day = self._working_days_before(self._anchor, RECENT_JOINER_DAYS)
        job.closed_at = self._at(day, time(16, 0))

    def _origin(self, slot: Slot) -> None:
        """Where the application came from, and who added it."""
        if slot.hire is not None:
            slot.source = self._rng.choice(HIRE_SOURCES)
        else:
            slot.source = self._weighted(SOURCES)
        careers = slot.source is ApplicationSource.CAREERS
        slot.id = self._ids.new()
        slot.created_by = None if careers else self._hr_user()
        if careers and self._rng.random() < COVER_NOTE_SHARE:
            slot.cover_note = self._rng.choice(COVER_NOTES)

    def _moves(self, slot: Slot) -> list[Move]:
        """The moves from the application's arrival to its stage, the last one first decided."""
        stages = _path(slot)
        times = [self._last_move_at(slot)]
        for stage in reversed(stages[:-1]):
            days = self._rng.randint(*STAGE_DAYS[stage])
            times.insert(
                0, self._at(self._working_days_before(times[0].date(), days), self._hours())
            )
        return [
            Move(stage, moment, self._mover(slot, stage))
            for stage, moment in zip(stages, times, strict=True)
        ]

    def _last_move_at(self, slot: Slot) -> datetime:
        """When the application moved into the stage it is in."""
        job = slot.job
        if slot.hire is not None:
            before = timedelta(days=self._rng.randint(*DAYS_BEFORE_JOINING))
            return self._at(self._working_on_or_before(slot.hire.join_date - before), self._hours())
        if job.closed_at is not None:
            if slot.reason == RejectionReason.POSITION_FILLED:
                return job.closed_at
            days = self._rng.randint(*FILLED_WITHDRAWAL_DAYS)
            return self._at(self._working_days_before(job.closed_at.date(), days), self._hours())
        if slot.offer is not None:
            least, most = OFFER_MOVE_DAYS[slot.offer]
        elif slot.unscored:
            least, most = UNSCORED_MOVE_DAYS
        else:
            least, most = LAST_MOVE_DAYS[slot.stage]
        latest = self._anchor if job.held_at is None else job.held_at.date()
        day = self._working_days_before(latest, self._rng.randint(least, most))
        return self._at(day, self._hours())

    def _mover(self, slot: Slot, stage: ApplicationStage) -> uuid.UUID | None:
        """Who moved the application into `stage`: whoever added it, HR or the hiring manager."""
        if stage is ApplicationStage.APPLIED:
            return slot.created_by
        if stage in (ApplicationStage.OFFER, ApplicationStage.HIRED):
            return self._hr_user()
        manager = slot.job.manager.user_id
        if manager is None or (
            stage is ApplicationStage.SCREENING and self._rng.random() < SCREENED_BY_HR_SHARE
        ):
            return self._hr_user()
        return manager

    def _referrer(self, slot: Slot) -> uuid.UUID | None:
        """The employee who referred the candidate, for a referral."""
        if slot.source is not ApplicationSource.REFERRAL:
            return None
        day = slot.applied_at.date()
        colleagues = [
            person
            for person in self._people
            if person.employed_on(day) and person is not slot.hire and not person.persona
        ]
        same_team = [person for person in colleagues if person.department == slot.job.department]
        return self._rng.choice(same_team or colleagues or [slot.job.manager]).id

    def _job_times(self, job: Job, slots: Sequence[Slot]) -> None:
        """When the job was drafted, sent to HR and opened."""
        status = job.spec.status
        if status is RequisitionStatus.DRAFT:
            day = self._working_days_before(self._anchor, self._rng.randint(1, 3))
            job.created_at = self._at(day, time(12, 0))
            return
        if status is RequisitionStatus.PENDING_APPROVAL:
            day = self._working_days_before(self._anchor, self._rng.randint(4, 6))
            job.created_at = self._at(day, time(11, 0))
            job.submitted_at = self._at(self._working_days_before(self._anchor, 1), time(16, 0))
            return
        latest = self._anchor - timedelta(days=job.spec.opened_days_ago)
        opened = self._at(self._working_on_or_before(latest), time(10, 0))
        if slots:
            first = min(slot.applied_at for slot in slots)
            before = self._working_days_before(first.date(), self._rng.randint(1, 3))
            opened = min(opened, self._at(before, time(10, 0)))
        job.opened_at = opened
        job.created_at = opened - timedelta(
            days=self._rng.randint(3, 8), hours=self._rng.randint(1, 5)
        )

    # Rows: jobs, candidates and applications

    def _templates(self) -> dict[str, uuid.UUID]:
        templates = {}
        for name, employment_type, body in (
            (STANDARD_OFFER, None, STANDARD_LETTER),
            (INTERNSHIP_OFFER, EmploymentType.INTERN, INTERNSHIP_LETTER),
        ):
            created = self._now - timedelta(days=self._rng.randint(*TEMPLATE_AGE_DAYS))
            templates[name] = self._ids.new()
            self._add(
                OfferTemplateRow,
                {
                    "id": templates[name],
                    "name": name,
                    "employment_type": employment_type,
                    "body_md": body,
                    "active": True,
                    "created_at": created,
                    "updated_at": created,
                    "version": 1,
                },
            )
        return templates

    def _requisition(self, job: Job) -> dict[str, Any]:
        status = job.spec.status
        closed = status is RequisitionStatus.CLOSED
        hired = len(job.hires)
        openings = max(hired, 1) if closed else hired + job.spec.openings
        changed = [
            moment
            for moment in (
                job.created_at,
                job.submitted_at,
                job.opened_at,
                job.held_at,
                job.closed_at,
            )
            if moment is not None
        ]
        return {
            "id": job.id,
            "title": job.title,
            "department_id": self._departments[job.department].id,
            "location_id": job.manager.location_id,
            "employment_type": job.spec.employment_type,
            "grade_from": job.grades[0],
            "grade_to": job.grades[1],
            "openings": openings,
            "hired_count": hired,
            "hiring_manager_id": job.manager.id,
            "description_md": self._description(job),
            "status": status,
            "closed_reason": (ClosedReason.FILLED if hired else ClosedReason.CANCELLED)
            if closed
            else None,
            "submitted_at": job.submitted_at,
            "opened_at": job.opened_at,
            "closed_at": job.closed_at,
            "created_by": job.author,
            "created_at": job.created_at,
            "updated_at": max(changed),
            "version": len(changed) + hired,
        }

    def _description(self, job: Job) -> str:
        spec = job.spec
        if (job.title, job.department) == (spec.title, spec.department):
            summary, duties, needs = spec.summary, spec.duties, spec.needs
        else:
            team = self._departments[job.department].name
            summary = f"Join the {team} team as a {job.title}, and help it serve the company well."
            duties = ("Own your work from the first plan to the result.",)
            needs = (f"Experience as a {job.title} or in a similar role.",)
        lines = [summary, "", "## What you will do", *(f"- {duty}" for duty in duties)]
        lines += ["", "## What you bring", *(f"- {need}" for need in needs)]
        return "\n".join(lines)

    def _approvals(self, jobs: Sequence[Job]) -> None:
        """The pending HR approval of the job waiting for HR."""
        for job in jobs:
            if job.submitted_at is None:
                continue
            self._add(
                Approval,
                {
                    "id": self._ids.new(),
                    "subject_type": SubjectType.REQUISITION,
                    "subject_id": job.id,
                    "kind": ApprovalKind.BUSINESS,
                    "requested_by": job.manager.id,
                    "approver_rule": ApproverRule.HR,
                    "approver_id": None,
                    "status": ApprovalStatus.PENDING,
                    "decision_note": None,
                    "decided_by": None,
                    "decided_at": None,
                    "due_at": job.submitted_at + APPROVAL_SLA,
                    "reminded_on": None,
                    "created_at": job.submitted_at,
                    "updated_at": job.submitted_at,
                    "version": 1,
                },
            )

    @staticmethod
    def _candidate(candidate: Candidate) -> dict[str, Any]:
        first = min(candidate.slots, key=lambda slot: slot.applied_at)
        return {
            "id": candidate.id,
            "first_name": candidate.first_name,
            "last_name": candidate.last_name,
            "email": candidate.email,
            "location": candidate.city,
            "created_by": first.created_by,
            "created_at": first.applied_at,
            "updated_at": first.applied_at,
            "version": 1,
        }

    def _application(self, slot: Slot) -> None:
        """The application and its moves."""
        if slot.candidate is None:
            raise LookupError("Every application is planned with its candidate.")
        closing = slot.stage in CLOSED_STAGES
        hired = slot.stage is ApplicationStage.HIRED
        self._add(
            ApplicationRow,
            {
                "id": slot.id,
                "requisition_id": slot.job.id,
                "candidate_id": slot.candidate.id,
                "stage": slot.stage,
                "stage_entered_at": slot.last_move.at,
                "source": slot.source,
                "referred_by": slot.referred_by,
                "cover_note": slot.cover_note,
                "rejection_reason": slot.reason
                if slot.stage is ApplicationStage.REJECTED
                else None,
                "withdrawal_reason": slot.reason
                if slot.stage is ApplicationStage.WITHDRAWN
                else None,
                "closed_note": slot.note,
                "closed_from_stage": slot.closed_from if closing else None,
                "employee_id": slot.hire.id if hired and slot.hire else None,
                "hired_at": slot.last_move.at if hired else None,
                "applied_at": slot.applied_at,
                "created_by": slot.created_by,
                "created_at": slot.applied_at,
                "updated_at": slot.last_move.at,
                "version": len(slot.moves),
            },
        )
        previous: ApplicationStage | None = None
        for move in slot.moves:
            last = move is slot.last_move
            self._add(
                ApplicationMoveRow,
                {
                    "id": self._ids.new(),
                    "application_id": slot.id,
                    "requisition_id": slot.job.id,
                    "from_stage": previous,
                    "to_stage": move.stage,
                    "reason": slot.reason if closing and last else None,
                    "note": slot.note if closing and last else None,
                    "moved_by": move.by,
                    "moved_at": move.at,
                },
            )
            previous = move.stage

    # Resumes and their files

    def _documents(self, candidates: Sequence[Candidate]) -> None:
        """One resume file per candidate, shared by their applications."""
        synthetic = [candidate for candidate in candidates if candidate.hire is None]
        early = [
            candidate
            for candidate in synthetic
            if all(
                slot.stage in (ApplicationStage.APPLIED, ApplicationStage.SCREENING)
                for slot in candidate.slots
            )
        ]
        early_ids = {candidate.id for candidate in early}
        ordered = [*early, *(candidate for candidate in synthetic if candidate.id not in early_ids)]
        scan, locked = ordered[:2]
        others = [
            candidate
            for candidate in candidates
            if candidate is not scan and candidate is not locked
        ]
        count = min(round(len(candidates) * DOCX_SHARE), len(others))
        words = {candidate.id for candidate in self._rng.sample(others, count)}
        files: dict[bytes, uuid.UUID] = {}
        for candidate in candidates:
            subject = self._subject(candidate)
            if candidate is scan:
                document = scanned_resume(subject)
            elif candidate is locked:
                document = locked_resume(subject, self._rng, self._anchor)
            else:
                kind = FileKind.DOCX if candidate.id in words else FileKind.PDF
                document = resume(subject, self._rng, kind=kind, today=self._anchor)
            file_id = self._file(candidate, document, files)
            for slot in candidate.slots:
                self._resume(slot, document, file_id)

    def _subject(self, candidate: Candidate) -> ResumeSubject:
        """Who a resume is about: the job they held when they applied, and their skills."""
        hire = candidate.hire
        job = candidate.slots[0].job
        department = hire.department if hire else job.department
        team = DEPARTMENT_SKILLS.get(department, ())
        if hire is not None and hire.skills:
            skills: tuple[str, ...] = hire.skills[:SKILLS_ON_RESUME]
        else:
            skills = tuple(self._rng.sample(team, min(SKILLS_ON_RESUME, len(team))))
        # A hire's resume shows the job they had before, as any applicant's does.
        if (job.title, job.department) == (job.spec.title, job.spec.department):
            headline = job.spec.headline
        else:
            headline = job.title
        return ResumeSubject(
            first_name=candidate.first_name,
            last_name=candidate.last_name,
            email=candidate.email,
            city=candidate.city,
            headline=headline,
            department=self._departments[department].name,
            skills=skills,
        )

    def _file(
        self, candidate: Candidate, document: SeedResume, files: dict[bytes, uuid.UUID]
    ) -> uuid.UUID:
        """The stored file of a document: identical bytes are stored once."""
        digest = hashlib.sha256(document.data).digest()
        if digest in files:
            return files[digest]
        first = min(candidate.slots, key=lambda slot: slot.applied_at)
        files[digest] = self._ids.new()
        self._add(
            StoredFileRow,
            {
                "id": files[digest],
                "sha256": digest,
                "content_type": document.kind,
                "size_bytes": len(document.data),
                "data": document.data,
                "filename": document.filename,
                "uploaded_by": first.created_by,
                "created_at": first.applied_at,
            },
        )
        return files[digest]

    def _resume(self, slot: Slot, document: SeedResume, file_id: uuid.UUID) -> None:
        parsed_at = slot.applied_at + timedelta(seconds=self._rng.randint(4, 40))
        self._add(
            ResumeRow,
            {
                "id": self._ids.new(),
                "application_id": slot.id,
                "file_id": file_id,
                "filename": document.filename,
                "content_type": document.kind,
                "size_bytes": len(document.data),
                "parse_status": document.parse_status,
                "parse_error": document.parse_error,
                "text": document.text,
                "text_truncated": False,
                "pages": document.pages,
                "parsed_at": parsed_at,
                "uploaded_by": slot.created_by,
                "created_at": slot.applied_at,
                "updated_at": parsed_at,
                "version": 1,
            },
        )

    # Interviews, panels and scorecards

    def _interviews(self, slot: Slot, upcoming: Sequence[date]) -> None:
        start = slot.moved_into(ApplicationStage.INTERVIEW)
        if start is not None:
            end = slot.after(ApplicationStage.INTERVIEW) or self._now
            if slot.unscored:
                self._unscored_interview(slot, start)
            else:
                self._past_interviews(slot, start, end)
            if slot.cancelled_interview:
                self._cancelled_interview(slot, start, end)
        if slot.upcoming:
            self._upcoming_interview(slot, upcoming)

    def _past_interviews(self, slot: Slot, start: datetime, end: datetime) -> None:
        """Completed interviews between the move into `interview` and the next move."""
        days = self._working_days_between(start.date(), end.date())
        wanted = 2 if slot.stage in (ApplicationStage.OFFER, ApplicationStage.HIRED) else 1
        chosen = sorted(self._rng.sample(days, min(wanted, len(days))))
        scheduled = start + timedelta(hours=1)
        kinds = _interview_kinds(slot.job.department)
        verdicts = VERDICTS[_outlook(slot)]
        for day, kind in zip(chosen, kinds, strict=False):
            starts_at = self._at(day, time(self._rng.randint(10, 16), self._rng.choice((0, 30))))
            panel = self._panel(slot, day)
            submitted = {
                person.id: starts_at + INTERVIEW_LENGTH + self._minutes(*SUBMITTED_AFTER_MINUTES)
                for person in panel
            }
            seats = self._interview(
                slot,
                kind=kind,
                starts_at=starts_at,
                panel=panel,
                scheduled=scheduled,
                status=InterviewStatus.COMPLETED,
                updated=max(submitted.values()),
            )
            self._scorecards(slot, seats, submitted, verdicts)
            scheduled = max(submitted.values()) + timedelta(hours=1)

    def _unscored_interview(self, slot: Slot, start: datetime) -> None:
        """Yesterday's interview, where Arjun submitted and Priya has yet to."""
        day = self._working_days_before(self._anchor, 1)
        starts_at = self._at(day, time(14, 0))
        arjun, priya = self._persona(Persona.ARJUN), self._persona(Persona.PRIYA)
        submitted = {arjun.id: starts_at + INTERVIEW_LENGTH + timedelta(minutes=45)}
        seats = self._interview(
            slot,
            kind=InterviewKind.TECHNICAL,
            starts_at=starts_at,
            panel=[arjun, priya],
            scheduled=start + timedelta(hours=1),
            status=InterviewStatus.SCHEDULED,
            updated=None,
        )
        self._scorecards(slot, seats, submitted, VERDICTS["open"])

    def _cancelled_interview(self, slot: Slot, start: datetime, closed: datetime) -> None:
        """The interview planned after the one that happened, cancelled when the candidate left."""
        day = self._working_days_after(closed.date(), 2)
        self._interview(
            slot,
            kind=InterviewKind.HIRING_MANAGER,
            starts_at=self._at(day, time(11, 0)),
            panel=self._panel(slot, closed.date()),
            scheduled=start + timedelta(hours=2),
            status=InterviewStatus.CANCELLED,
            updated=closed,
        )

    def _upcoming_interview(self, slot: Slot, upcoming: Sequence[date]) -> None:
        """An interview in the next working days, scheduled shortly before the anchor."""
        day = upcoming[0] if slot.with_priya else self._rng.choice(upcoming)
        starts_at = self._at(day, time(self._rng.randint(10, 16), self._rng.choice((0, 30))))
        since = slot.last_move.at + timedelta(hours=1)
        scheduled = max(since, self._now - timedelta(days=self._rng.randint(1, 3)))
        if slot.stage is ApplicationStage.SCREENING:
            hr = self._rng.choice((self._persona(Persona.MEERA), self._persona(Persona.ROHAN)))
            self._interview(
                slot,
                kind=InterviewKind.SCREENING_CALL,
                starts_at=starts_at,
                panel=[hr],
                scheduled=scheduled,
                status=InterviewStatus.SCHEDULED,
                updated=None,
                length=SCREENING_CALL_LENGTH,
            )
            return
        if slot.with_priya:
            panel = [self._persona(Persona.ARJUN), self._persona(Persona.PRIYA)]
        else:
            panel = self._panel(slot, day)
        self._interview(
            slot,
            kind=_interview_kinds(slot.job.department)[1],
            starts_at=starts_at,
            panel=panel,
            scheduled=scheduled,
            status=InterviewStatus.SCHEDULED,
            updated=None,
        )

    def _panel(self, slot: Slot, day: date) -> list[Person]:
        """The hiring manager and a colleague of the job's team, both working there on `day`."""
        manager = slot.job.manager
        panel = [manager] if manager.employed_on(day) else []
        team = [
            person
            for person in self._people
            if person.department == slot.job.department
            and person.employed_on(day)
            and person is not slot.hire
            and person not in panel
            and (not person.persona or person.email == PERSONA_EMAILS[Persona.PRIYA])
        ]
        priya = self._persona(Persona.PRIYA)
        if priya in team and self._rng.random() < PRIYA_ON_PANEL_SHARE:
            panel.append(priya)
        elif team:
            panel.append(self._rng.choice(team))
        return panel or [self._persona(Persona.MEERA)]

    def _interview(  # noqa: PLR0913 - an interview's fields, each by keyword
        self,
        slot: Slot,
        *,
        kind: InterviewKind,
        starts_at: datetime,
        panel: Sequence[Person],
        scheduled: datetime,
        status: InterviewStatus,
        updated: datetime | None,
        length: timedelta = INTERVIEW_LENGTH,
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Write an interview and its seats; return the seats, by panelist."""
        interview_id = self._ids.new()
        onsite = self._rng.random() < ONSITE_SHARE and kind is not InterviewKind.SCREENING_CALL
        scheduler = slot.job.manager.user_id or self._hr_user()
        self._add(
            InterviewRow,
            {
                "id": interview_id,
                "application_id": slot.id,
                "requisition_id": slot.job.id,
                "kind": kind,
                "starts_at": starts_at,
                "ends_at": starts_at + length,
                "mode": InterviewMode.ONSITE if onsite else InterviewMode.VIDEO,
                "location_id": slot.job.manager.location_id if onsite else None,
                "meeting_link": None if onsite else MEETING_LINK.format(interview_id),
                "panel_ids": [person.id for person in panel],
                "status": status,
                "cancel_reason": CANCELLED_REASON if status is InterviewStatus.CANCELLED else None,
                "scheduled_by": scheduler,
                "created_at": scheduled,
                "updated_at": updated or scheduled,
                "version": 1 if updated is None else 2,
            },
        )
        seats = {
            person.id: {
                "interview_id": interview_id,
                "employee_id": person.id,
                "application_id": slot.id,
                "requisition_id": slot.job.id,
                "submitted_at": None,
                "created_at": scheduled,
            }
            for person in panel
        }
        for seat in seats.values():
            self._add(InterviewPanelistRow, seat)
        return seats

    def _scorecards(
        self,
        slot: Slot,
        seats: Mapping[uuid.UUID, dict[str, Any]],
        submitted: Mapping[uuid.UUID, datetime],
        verdicts: Mapping[Recommendation, int],
    ) -> None:
        """The scorecards of the panelists who submitted one, and their seats' submission time."""
        for employee_id, moment in submitted.items():
            seat = seats[employee_id]
            seat["submitted_at"] = moment
            interview_id = seat["interview_id"]
            recommendation = self._weighted(verdicts)
            scorecard_id = self._ids.new()
            self._add(
                ScorecardRow,
                {
                    "id": scorecard_id,
                    "interview_id": interview_id,
                    "interviewer_id": employee_id,
                    "application_id": slot.id,
                    "requisition_id": slot.job.id,
                    "recommendation": recommendation,
                    "notes": self._rng.choice(SCORECARD_NOTES[recommendation]),
                    "submitted_at": moment,
                    "created_at": moment,
                },
            )
            least, most = RATINGS[recommendation]
            for competency in COMPETENCIES:
                self._add(
                    ScorecardRatingRow,
                    {
                        "scorecard_id": scorecard_id,
                        "competency": competency,
                        "rating": self._rng.randint(least, most),
                    },
                )

    # Offers

    def _offer(self, slot: Slot, templates: Mapping[str, uuid.UUID]) -> None:
        status = OfferStatus.ACCEPTED if slot.hire is not None else slot.offer
        moved = slot.moved_into(ApplicationStage.OFFER)
        if status is None or moved is None or slot.candidate is None:
            return
        created = moved + timedelta(hours=self._rng.randint(1, 3))
        sent = decided = None
        if status is not OfferStatus.DRAFT:
            sent = self._at(self._working_days_after(created.date(), 1), time(11, 0))
        if sent is not None and status in ANSWER_DAYS:
            decided = self._at(
                self._working_days_after(sent.date(), ANSWER_DAYS[status]), time(15, 0)
            )
        terms = self._terms(slot, status, sent or created)
        template = (
            INTERNSHIP_OFFER
            if terms["employment_type"] is EmploymentType.INTERN
            else STANDARD_OFFER
        )
        letter = INTERNSHIP_LETTER if template == INTERNSHIP_OFFER else STANDARD_LETTER
        hr = self._hr_user()
        declined = status is OfferStatus.DECLINED
        self._add(
            OfferRow,
            terms
            | {
                "id": self._ids.new(),
                "application_id": slot.id,
                "requisition_id": slot.job.id,
                "template_id": templates[template],
                "status": status,
                "currency": "INR",
                "letter_md": self._letter(letter, slot.candidate, terms),
                "sent_at": sent,
                "sent_by": hr if sent else None,
                "decided_at": decided,
                "decided_by": hr if decided else None,
                "decline_reason": self._rng.choice(DECLINE_REASONS) if declined else None,
                "decline_note": DECLINE_NOTE if declined else None,
                "withdraw_reason": None,
                "created_by": self._user(self._persona(Persona.MEERA)),
                "created_at": created,
                "updated_at": decided or sent or created,
                "version": 1 + (sent is not None) + (decided is not None),
            },
        )

    def _terms(self, slot: Slot, status: OfferStatus, sent: datetime) -> dict[str, Any]:
        """What the offer says: a hire's own terms, or the job's."""
        hire = slot.hire
        if hire is not None:
            return {
                "title": hire.title,
                "grade": hire.grade,
                "department_id": self._departments[hire.department].id,
                "location_id": hire.location_id,
                "manager_id": hire.manager_id,
                "employment_type": hire.employment_type,
                "start_date": hire.join_date,
                "annual_ctc": self._first_pay.get(hire.id) or self._ctc(hire.grade),
                "expires_on": min(sent.date() + OFFER_EXPIRES_AFTER, hire.join_date),
            }
        job = slot.job
        if status is OfferStatus.DECLINED:
            start = sent.date() + DECLINED_START_AFTER
            expires = sent.date() + OFFER_EXPIRES_AFTER
        else:
            start = self._anchor + timedelta(days=self._rng.randint(*START_DAYS[status]))
            start = self._working_on_or_after(start)
            if status is OfferStatus.ACCEPTED:
                expires = sent.date() + OFFER_EXPIRES_AFTER
            else:
                expires = self._anchor + timedelta(days=self._rng.randint(*EXPIRY_DAYS[status]))
        return {
            "title": job.title,
            "grade": job.grades[0],
            "department_id": self._departments[job.department].id,
            "location_id": job.manager.location_id,
            "manager_id": job.manager.id,
            "employment_type": job.spec.employment_type,
            "start_date": start,
            "annual_ctc": self._ctc(job.grades[0]),
            "expires_on": min(expires, start),
        }

    def _ctc(self, grade: str) -> Decimal:
        """A pay in line with the grade, rounded to a thousand rupees."""
        base = Decimal(BASE_CTC.get(grade, BASE_CTC[DEFAULT_GRADE]))
        spread = Decimal(str(round(self._rng.uniform(*CTC_SPREAD), 3)))
        return (base * spread / CTC_ROUNDING).quantize(Decimal(1)) * CTC_ROUNDING

    def _letter(self, template: str, candidate: Candidate, terms: Mapping[str, Any]) -> str:
        """The offer letter: the template with its merge fields filled in, as Markdown text."""
        manager = self._by_id.get(terms["manager_id"]) if terms["manager_id"] else None
        office = self._offices[terms["location_id"]][1]
        department = next(
            info.name for info in self._departments.values() if info.id == terms["department_id"]
        )
        values = {
            "candidate_name": f"{candidate.first_name} {candidate.last_name}",
            "candidate_first_name": candidate.first_name,
            "job_title": terms["title"],
            "department": department,
            "location": office,
            "employment_type": EMPLOYMENT_LABELS[terms["employment_type"]],
            "grade": terms["grade"],
            "start_date": _long_date(terms["start_date"]),
            "annual_ctc": _rupees(terms["annual_ctc"]),
            "manager_name": manager.name if manager else "your manager",
            "offer_expires_on": _long_date(terms["expires_on"]),
            "company_name": COMPANY_NAME,
        }
        return MERGE_FIELD.sub(lambda match: _markdown_text(values[match.group(1)]), template)

    # Small helpers

    def _add(self, model: type[Any], row: dict[str, Any]) -> None:
        self._rows.setdefault(model, []).append(row)

    async def _insert(self, model: type[Any], rows: list[dict[str, Any]]) -> None:
        if rows:
            await self._session.execute(insert(model), rows)
            self._written += len(rows)

    def _weighted[KeyT](self, weights: Mapping[KeyT, int]) -> KeyT:
        return self._rng.choices(list(weights), list(weights.values()))[0]

    def _hours(self) -> time:
        """A moment of the working day."""
        return time(self._rng.randint(9, 17), self._rng.randint(0, 59))

    def _minutes(self, least: int, most: int) -> timedelta:
        return timedelta(minutes=self._rng.randint(least, most))

    @staticmethod
    def _at(day: date, moment: time) -> datetime:
        """A company-time moment of `day`, as an instant in UTC."""
        return datetime.combine(day, moment, tzinfo=COMPANY_TZ).astimezone(UTC)

    def _working(self, day: date) -> bool:
        return not is_weekend(day) and day not in self._holidays

    def _working_on_or_before(self, day: date) -> date:
        while not self._working(day):
            day -= ONE_DAY
        return day

    def _working_on_or_after(self, day: date) -> date:
        while not self._working(day):
            day += ONE_DAY
        return day

    def _working_days_before(self, day: date, count: int) -> date:
        """The working day `count` working days before `day`."""
        for _ in range(count):
            day = self._working_on_or_before(day - ONE_DAY)
        return day

    def _working_days_after(self, day: date, count: int) -> date:
        """The working day `count` working days after `day`."""
        for _ in range(count):
            day = self._working_on_or_after(day + ONE_DAY)
        return day

    def _working_days_between(self, first: date, last: date) -> list[date]:
        """The working days after `first` and before `last`."""
        days: list[date] = []
        day = first + ONE_DAY
        while day < last:
            if self._working(day):
                days.append(day)
            day += ONE_DAY
        return days

    def _next_working_days(self, count: int) -> list[date]:
        days: list[date] = []
        day = self._anchor
        while len(days) < count:
            day = self._working_on_or_after(day + ONE_DAY)
            days.append(day)
        return days


DEPARTMENT_SKILLS: Final = {spec.code: spec.skills for spec in DEPARTMENTS}


def _takes(job: Job, joiner: Person) -> bool:
    """Whether an open job hired `joiner`: same team, title and type of employment."""
    return (
        job.spec.status is RequisitionStatus.OPEN
        and (job.department, job.title) == (joiner.department, joiner.title)
        and job.spec.employment_type is joiner.employment_type
    )


def _path(slot: Slot) -> list[ApplicationStage]:
    """The stages an application went through, from `applied` to the one it is in."""
    if slot.closed_from is not None:
        return [*OPEN_PATH[: OPEN_PATH.index(slot.closed_from) + 1], slot.stage]
    return list(OPEN_PATH[: OPEN_PATH.index(slot.stage) + 1])


def _interview_kinds(department: str) -> tuple[InterviewKind, InterviewKind]:
    """The kinds of a department's first and second interviews."""
    first = FIRST_INTERVIEWS.get(department, InterviewKind.HIRING_MANAGER)
    second = (
        InterviewKind.FINAL
        if first is InterviewKind.HIRING_MANAGER
        else InterviewKind.HIRING_MANAGER
    )
    return first, second


def _outlook(slot: Slot) -> str:
    """What the panel made of the candidate, by how far the application went."""
    if slot.stage in (ApplicationStage.OFFER, ApplicationStage.HIRED):
        return "strong"
    if slot.stage is ApplicationStage.REJECTED:
        return "weak"
    return "open"


def _long_date(day: date) -> str:
    """A date as letters write it: `15 January 2027`."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def _rupees(amount: Decimal) -> str:
    """Whole rupees with Indian digit grouping: 1850000 is 18,50,000."""
    digits = str(int(amount))
    head, groups = digits[:-3], [digits[-3:]]
    # The last three digits are a group; every group before them has two.
    while len(head) > 2:  # noqa: PLR2004
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return RUPEE + ",".join(groups)


def _markdown_text(value: str) -> str:
    """A value as Markdown text: punctuation Markdown gives meaning to escaped, one line."""
    single = " ".join(value.split())
    return "".join(f"\\{character}" if character in ESCAPED else character for character in single)


async def store_recruiting(session: AsyncSession, *, seed: int, anchor: date) -> int:
    """Write the recruiting part for the people already in the database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.

    Returns:
        How many rows it wrote.
    """
    return await RecruitingSeed(session, seed=seed, anchor=anchor).store()
