"""The recruiting tools: job openings, one opening's pipeline, and the asker's interviews.

Openings and pipelines are for the people who work on them (the hiring manager, HR and
admins); the services decide which. Interviews are those the asker sits on.
"""

import datetime as dt
import uuid
from typing import Final, Self

from pydantic import Field, model_validator

from verve.ai.tools.base import (
    Effect,
    Scope,
    Specialist,
    ToolArgs,
    ToolContext,
    ToolOutput,
    ToolValue,
)
from verve.ai.tools.references import requisition_label, resolve_requisition
from verve.ai.tools.registry import tool
from verve.ai.tools.render import DASH, human_date, person
from verve.core.clock import COMPANY_TZ
from verve.core.permissions import Permission
from verve.modules.recruiting import interviews as interview_service
from verve.modules.recruiting import pipeline as pipeline_service
from verve.modules.recruiting import requisitions as requisition_service
from verve.modules.recruiting.models import RequisitionStatus
from verve.modules.recruiting.schemas import ApplicationCard, Interview, RequisitionCard

LISTING_LIMIT: Final = 50
INTERVIEW_LIMIT: Final = 20
STAGES: Final = ("applied", "screening", "interview", "offer", "hired")


def stage_word(stage: str) -> str:
    """Return a stage or status in words."""
    return stage.replace("_", " ")


# list_requisitions


class RequisitionsArgs(ToolArgs):
    """The arguments of `list_requisitions`."""

    status: RequisitionStatus | None = Field(
        default=None, description="Only openings in this state."
    )


class RequisitionLine(ToolValue):
    """One job opening.

    Attributes:
        label: How to name it in another call: "Title (City)".
        department: Its department.
        status: Where it stands.
        hiring_manager: Who hires, as "Name (EMP-0003)".
        hiring_manager_code: Their code.
        openings: How many people it hires.
        hired: How many it has hired.
        stages: Its applications per open stage.
    """

    label: str
    department: str
    status: str
    hiring_manager: str
    hiring_manager_code: str
    openings: int
    hired: int
    stages: dict[str, int]

    def line(self) -> str:
        """Return the opening on one line."""
        counts = ", ".join(f"{stage} {count}" for stage, count in self.stages.items())
        return (
            f"{self.label}, {self.department}: {stage_word(self.status)}; hiring manager "
            f"{self.hiring_manager}; {self.hired} of {self.openings} hired; {counts}."
        )


def requisition_line(card: RequisitionCard) -> RequisitionLine:
    """Return an opening as a line."""
    counts = card.stage_counts.model_dump()
    return RequisitionLine(
        label=requisition_label(card),
        department=card.department.name,
        status=card.status.value,
        hiring_manager=person(card.hiring_manager.name, card.hiring_manager.code),
        hiring_manager_code=card.hiring_manager.code,
        openings=card.openings,
        hired=card.hired_count,
        stages={stage: counts[stage] for stage in STAGES},
    )


class Requisitions(ToolOutput):
    """The job openings the asker works on.

    Attributes:
        requisitions: The openings, newest first.
    """

    requisitions: list[RequisitionLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per opening."""
        count = len(self.requisitions)
        head = f"{count} job {'opening' if count == 1 else 'openings'}."
        return [head, *(item.line() for item in self.requisitions)]

    def named_codes(self) -> list[str]:
        """The hiring managers."""
        return [item.hiring_manager_code for item in self.requisitions]


@tool(
    name="list_requisitions",
    specialist=Specialist.RECRUITING,
    permission=Permission.RECRUITING_READ,
    effect=Effect.READ,
    scope=Scope.RECRUITING_READ,
)
async def list_requisitions(ctx: ToolContext, args: RequisitionsArgs) -> Requisitions:
    """List the job openings you work on, with their status and applications per stage."""
    async with ctx.transaction() as session:
        cards, _ = await requisition_service.list_requisitions(
            session,
            ctx.principal,
            status=args.status,
            department_id=None,
            cursor=None,
            limit=LISTING_LIMIT,
        )
    return Requisitions(requisitions=[requisition_line(card) for card in cards])


# get_pipeline


class PipelineArgs(ToolArgs):
    """The arguments of `get_pipeline`."""

    requisition: str = Field(
        min_length=2,
        max_length=150,
        description='The job opening: its title, or "Title (City)" when titles repeat.',
    )


class ApplicationLine(ToolValue):
    """One application on the board.

    Attributes:
        candidate: The candidate's name.
        stage: Where it stands.
        since: When it reached its stage.
        next_interview: When its next interview starts, if one is scheduled.
        scorecards: Scorecards the asker may see.
    """

    candidate: str
    stage: str
    since: str
    next_interview: str | None
    scorecards: int

    def line(self) -> str:
        """Return the application on one line."""
        upcoming = f"; next interview {self.next_interview}" if self.next_interview else ""
        return (
            f"{self.candidate}: {stage_word(self.stage)} since {self.since}{upcoming}; "
            f"{self.scorecards} scorecards."
        )


def application_line(card: ApplicationCard) -> ApplicationLine:
    """Return an application as a line."""
    upcoming = card.next_interview_at
    return ApplicationLine(
        candidate=card.candidate_name,
        stage=card.stage.value,
        since=human_date(card.stage_entered_at.astimezone(COMPANY_TZ).date()),
        next_interview=_moment(upcoming) if upcoming else None,
        scorecards=card.scorecards,
    )


def _moment(instant: dt.datetime) -> str:
    """Return a moment as "Thu 29 Oct 2026, 14:00" in company time."""
    local = instant.astimezone(COMPANY_TZ)
    return f"{human_date(local.date())}, {local:%H:%M}"


class PipelineBoard(ToolOutput):
    """A job opening's board.

    Attributes:
        requisition: The opening.
        applications: Its open applications and hires, by stage.
        closed: How many applications were rejected or withdrawn.
    """

    requisition: RequisitionLine
    applications: list[ApplicationLine]
    closed: int

    def fact_lines(self) -> list[str]:
        """The opening, then one line per application."""
        lines = [self.requisition.line(), *(item.line() for item in self.applications)]
        lines.append(f"{self.closed} applications were rejected or withdrawn.")
        return lines

    def named_codes(self) -> list[str]:
        """The hiring manager."""
        return [self.requisition.hiring_manager_code]


@tool(
    name="get_pipeline",
    specialist=Specialist.RECRUITING,
    permission=Permission.RECRUITING_READ,
    effect=Effect.READ,
    scope=Scope.RECRUITING_READ,
)
async def get_pipeline(ctx: ToolContext, args: PipelineArgs) -> PipelineBoard:
    """Show one job opening's pipeline: each candidate's stage, since when, and next interview."""
    async with ctx.transaction() as session:
        card = await resolve_requisition(session, ctx, args.requisition)
        board = await pipeline_service.get_pipeline(session, ctx.principal, card.id)
    return PipelineBoard(
        requisition=requisition_line(board.requisition),
        applications=[
            application_line(application)
            for column in board.columns
            for application in column.applications
        ],
        closed=len(board.closed),
    )


# list_my_interviews


class InterviewsArgs(ToolArgs):
    """The arguments of `list_my_interviews`."""

    first_day: dt.date | None = Field(
        default=None,
        description="Only interviews on or after this date, YYYY-MM-DD; today by default.",
    )
    last_day: dt.date | None = Field(
        default=None, description="Only interviews on or before this date, YYYY-MM-DD."
    )

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.first_day and self.last_day and self.last_day < self.first_day:
            raise ValueError("last_day must not be before first_day")
        return self


class InterviewLine(ToolValue):
    """One interview the asker sits on.

    Attributes:
        candidate: The candidate's name.
        job: The job's title.
        kind: What the interview is for.
        when: When: the day, then the start and end times in company time.
        mode: Video or onsite.
        place: The office, for an onsite interview.
        status: Scheduled, completed or cancelled.
        my_scorecard: The asker's scorecard: open or submitted.
        panel: The other panelists.
    """

    candidate: str
    job: str
    kind: str
    when: str
    mode: str
    place: str | None
    status: str
    my_scorecard: str | None
    panel: list[str]

    def line(self) -> str:
        """Return the interview on one line."""
        where = f" at {self.place}" if self.place else ""
        card = f"; your scorecard is {self.my_scorecard}" if self.my_scorecard else ""
        others = f"; with {', '.join(self.panel)}" if self.panel else ""
        return (
            f"{self.when}: {stage_word(self.kind)} interview of {self.candidate} for "
            f"{self.job}, {self.mode}{where}, {self.status}{card}{others}."
        )


def interview_line(interview: Interview, asker: uuid.UUID | None) -> InterviewLine:
    """Return an interview as a line; the asker is left out of the panel."""
    end = interview.ends_at.astimezone(COMPANY_TZ)
    return InterviewLine(
        candidate=interview.candidate_name,
        job=interview.job_title,
        kind=interview.kind.value,
        when=f"{_moment(interview.starts_at)}{DASH}{end:%H:%M}",
        mode=interview.mode.value,
        place=interview.location.name if interview.location else None,
        status=interview.status.value,
        my_scorecard=interview.my_seat,
        panel=[seat.name for seat in interview.panel if seat.employee_id != asker],
    )


class MyInterviews(ToolOutput):
    """The interviews the asker sits on, earliest first.

    Attributes:
        interviews: The interviews.
    """

    interviews: list[InterviewLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per interview."""
        count = len(self.interviews)
        head = f"You sit on {count} {'interview' if count == 1 else 'interviews'}."
        return [head, *(item.line() for item in self.interviews)]


@tool(
    name="list_my_interviews",
    specialist=Specialist.RECRUITING,
    permission=None,
    effect=Effect.READ,
    scope=Scope.RECRUITING_READ,
)
async def list_my_interviews(ctx: ToolContext, args: InterviewsArgs) -> MyInterviews:
    """List the interviews you sit on, earliest first, from today unless dates are given."""
    first = args.first_day or ctx.today
    async with ctx.transaction() as session:
        found, _ = await interview_service.list_interviews(
            session,
            ctx.principal,
            scope="mine",
            first_day=first,
            last_day=args.last_day,
            cursor=None,
            limit=INTERVIEW_LIMIT,
        )
    me = ctx.principal.employee_id
    return MyInterviews(interviews=[interview_line(item, me) for item in found])
