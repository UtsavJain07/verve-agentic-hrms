"""The work tools: your goals, reviews, onboarding tasks and the company's announcements.

Goals, reviews and their ratings are private: only the person, the people above them, HR and
admins see them, and row-level security decides. Announcements are the company's feed;
their text is untrusted and reaches the model marked as data.
"""

import uuid
from typing import Final

from pydantic import Field

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.tools.base import (
    Effect,
    NoArgs,
    Scope,
    Specialist,
    ToolArgs,
    ToolContext,
    ToolOutput,
    ToolValue,
)
from verve.ai.tools.references import own_card, resolve_cycle
from verve.ai.tools.registry import tool
from verve.ai.tools.render import human_date, number, person
from verve.modules.comms.models import AnnouncementStatus
from verve.modules.comms.service import list_announcements as announcement_feed
from verve.modules.onboarding.board import list_my_tasks
from verve.modules.onboarding.models import TaskStatus
from verve.modules.performance.goals import list_goals
from verve.modules.performance.schemas import Review, ReviewScope
from verve.modules.performance.service import list_reviews as cycle_reviews

LISTING_LIMIT: Final = 50
# The reviews a person is part of: their own, and the managers' reviews they write now.
OWN_REVIEW_SCOPES: Final[tuple[ReviewScope, ...]] = ("mine", "to_write")
MAX_ANNOUNCEMENTS: Final = 5
EXCERPT_MAX: Final = 240
CYCLE_DESCRIPTION: Final = (
    'A review cycle\'s name, such as "H2 2026"; the active one when left out.'
)


class CycleArgs(ToolArgs):
    """The arguments of a tool that reads one review cycle."""

    cycle: str | None = Field(default=None, max_length=40, description=CYCLE_DESCRIPTION)


# list_my_goals


class KeyResultLine(ToolValue):
    """One key result of a goal.

    Attributes:
        title: What is measured.
        current: Where it stands.
        target: Where it should get to.
        unit: The unit, if any.
    """

    title: str
    current: str
    target: str
    unit: str | None


class GoalLine(ToolValue):
    """One goal.

    Attributes:
        title: The goal.
        status: Active, done or dropped.
        progress: Percent done.
        due: When it is due, if it has a date.
        key_results: How it is measured.
    """

    title: str
    status: str
    progress: str
    due: str | None
    key_results: list[KeyResultLine]

    def line(self) -> str:
        """Return the goal and its key results on one line."""
        due = f", due {self.due}" if self.due else ""
        results = "; ".join(
            f"{result.title}: {result.current} of {result.target}"
            + (f" {result.unit}" if result.unit else "")
            for result in self.key_results
        )
        measured = f" Key results: {results}." if results else ""
        return f"Goal: {self.title}, {self.progress}% done, {self.status}{due}.{measured}"


class Goals(ToolOutput):
    """The asker's goals.

    Attributes:
        owner: Whose goals, as "Name (EMP-0042)".
        owner_code: Their code.
        cycle: The cycle, if one was named or active.
        goals: The goals, soonest due first.
    """

    owner: str
    owner_code: str
    cycle: str | None
    goals: list[GoalLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per goal."""
        within = f" in {self.cycle}" if self.cycle else ""
        head = f"{self.owner} has {len(self.goals)} goals{within}."
        return [head, *(goal.line() for goal in self.goals)]

    def named_codes(self) -> list[str]:
        """The owner."""
        return [self.owner_code]

    def private_codes(self) -> list[str]:
        """Goals are the owner's private data."""
        return [self.owner_code]


@tool(
    name="list_my_goals",
    specialist=Specialist.PEOPLE,
    permission=None,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_my_goals(ctx: ToolContext, args: CycleArgs) -> Goals:
    """List your goals and their key results, for a review cycle or the active one."""
    async with ctx.transaction() as session:
        me = await own_card(session, ctx)
        cycle = await resolve_cycle(session, args.cycle)
        goals, _ = await list_goals(
            session,
            ctx.principal,
            employee_id=me.id,
            cycle_id=cycle.id if cycle and args.cycle else None,
            scope="mine",
            cursor=None,
            limit=LISTING_LIMIT,
        )
    return Goals(
        owner=person(me.name, me.code),
        owner_code=me.code,
        cycle=cycle.name if cycle and args.cycle else None,
        goals=[
            GoalLine(
                title=goal.title,
                status=goal.status.value,
                progress=number(goal.progress),
                due=human_date(goal.due_on) if goal.due_on else None,
                key_results=[
                    KeyResultLine(
                        title=result.title,
                        current=number(result.current_value),
                        target=number(result.target_value),
                        unit=result.unit,
                    )
                    for result in goal.key_results
                ],
            )
            for goal in goals
        ],
    )


# list_reviews


class ReviewLine(ToolValue):
    """One performance review.

    Attributes:
        employee: Who is reviewed, as "Name (EMP-0042)".
        employee_code: Their code.
        reviewer: Who writes the manager's review, if anyone.
        status: Where it stands.
        self_rating: The self rating, 1 to 5, once submitted.
        manager_rating: The manager's rating, 1 to 5, once submitted.
        yours_to_write: Whether the asker may submit the manager's review now.
    """

    employee: str
    employee_code: str
    reviewer: str | None
    status: str
    self_rating: int | None
    manager_rating: int | None
    yours_to_write: bool

    def line(self) -> str:
        """Return the review on one line."""
        parts = [f"Review of {self.employee}: {self.status.replace('_', ' ')}"]
        if self.reviewer:
            parts.append(f"reviewer {self.reviewer}")
        if self.self_rating is not None:
            parts.append(f"self rating {self.self_rating} of 5")
        if self.manager_rating is not None:
            parts.append(f"manager rating {self.manager_rating} of 5")
        if self.yours_to_write:
            parts.append("waiting for your review")
        return ", ".join(parts) + "."


class Reviews(ToolOutput):
    """The reviews of a cycle the asker is part of: their own, and those they write.

    Attributes:
        cycle: The cycle's name.
        reviews: The reviews, by the reviewee's name.
    """

    cycle: str | None
    reviews: list[ReviewLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per review."""
        if self.cycle is None:
            return ["There is no review cycle yet."]
        return [
            f"{len(self.reviews)} {'review' if len(self.reviews) == 1 else 'reviews'} of "
            f"{self.cycle} {'involves' if len(self.reviews) == 1 else 'involve'} you.",
            *(review.line() for review in self.reviews),
        ]

    def named_codes(self) -> list[str]:
        """Everyone reviewed."""
        return [review.employee_code for review in self.reviews]

    def private_codes(self) -> list[str]:
        """Ratings are private to the people reviewed."""
        return [review.employee_code for review in self.reviews]


@tool(
    name="list_reviews",
    specialist=Specialist.PEOPLE,
    permission=None,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_reviews(ctx: ToolContext, args: CycleArgs) -> Reviews:
    """List the reviews of a cycle you are part of: your own, and those waiting for you."""
    async with ctx.transaction() as session:
        cycle = await resolve_cycle(session, args.cycle)
        if cycle is None:
            return Reviews(cycle=None, reviews=[])
        found: dict[uuid.UUID, Review] = {}
        for scope in OWN_REVIEW_SCOPES:
            page, _ = await cycle_reviews(
                session, ctx.principal, cycle.id, scope=scope, cursor=None, limit=LISTING_LIMIT
            )
            for review in page:
                found.setdefault(review.id, review)
    return Reviews(
        cycle=cycle.name,
        reviews=[
            ReviewLine(
                employee=person(review.employee.name, review.employee.code),
                employee_code=review.employee.code,
                reviewer=person(review.reviewer.name, review.reviewer.code)
                if review.reviewer
                else None,
                status=review.status.value,
                self_rating=review.self_rating,
                manager_rating=review.manager_rating,
                yours_to_write=review.can_submit_manager,
            )
            for review in found.values()
        ],
    )


# list_my_onboarding_tasks


class TaskLine(ToolValue):
    """One open onboarding or offboarding task.

    Attributes:
        title: The task.
        kind: Onboarding or offboarding.
        employee: Whom it is for, as "Name (EMP-0042)".
        employee_code: Their code.
        due: When it is due.
        overdue: Whether it is late.
    """

    title: str
    kind: str
    employee: str
    employee_code: str
    due: str
    overdue: bool

    def line(self) -> str:
        """Return the task on one line."""
        late = ", overdue" if self.overdue else ""
        return f"{self.title} ({self.kind} of {self.employee}), due {self.due}{late}."


class OnboardingTasks(ToolOutput):
    """The asker's open onboarding and offboarding tasks.

    Attributes:
        tasks: The tasks, earliest due first.
    """

    tasks: list[TaskLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per task."""
        if not self.tasks:
            return ["You have no open onboarding or offboarding tasks."]
        return [f"You have {len(self.tasks)} open tasks.", *(task.line() for task in self.tasks)]

    def named_codes(self) -> list[str]:
        """The people the tasks are for."""
        return [task.employee_code for task in self.tasks]


@tool(
    name="list_my_onboarding_tasks",
    specialist=Specialist.PEOPLE,
    permission=None,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_my_onboarding_tasks(ctx: ToolContext, args: NoArgs) -> OnboardingTasks:
    """List your open onboarding and offboarding tasks, earliest due first."""
    del args
    async with ctx.transaction() as session:
        tasks = await list_my_tasks(session, ctx.principal, status=TaskStatus.OPEN)
    return OnboardingTasks(
        tasks=[
            TaskLine(
                title=task.title,
                kind=task.kind.value,
                employee=person(task.employee.name, task.employee.code),
                employee_code=task.employee.code,
                due=human_date(task.due_on),
                overdue=task.overdue,
            )
            for task in tasks
        ]
    )


# list_announcements


class AnnouncementsArgs(ToolArgs):
    """The arguments of `list_announcements`."""

    limit: int = Field(
        default=MAX_ANNOUNCEMENTS,
        ge=1,
        le=MAX_ANNOUNCEMENTS,
        description="At most this many posts (1 to 5).",
    )


class AnnouncementLine(ToolValue):
    """One published announcement.

    Attributes:
        title: Its title.
        published: When it was published.
        pinned: Whether it is pinned to the top.
        priority: Its priority.
        excerpt: The start of its text, marked as data.
    """

    title: str
    published: str | None
    pinned: bool
    priority: str
    excerpt: str


class Announcements(ToolOutput):
    """The newest announcements, the pinned one first.

    Attributes:
        announcements: The posts.
    """

    announcements: list[AnnouncementLine]

    def fact_lines(self) -> list[str]:
        """One line per post, its excerpt marked as data."""
        if not self.announcements:
            return ["There are no announcements."]
        return [
            f"Announcement: {post.title}"
            + (f", published {post.published}" if post.published else "")
            + (", pinned" if post.pinned else "")
            + f". {post.excerpt}"
            for post in self.announcements
        ]


@tool(
    name="list_announcements",
    specialist=Specialist.PEOPLE,
    permission=None,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_announcements(ctx: ToolContext, args: AnnouncementsArgs) -> Announcements:
    """List the newest company announcements, the pinned one first."""
    async with ctx.transaction() as session:
        posts, _ = await announcement_feed(
            session,
            ctx.principal,
            status=AnnouncementStatus.PUBLISHED,
            cursor=None,
            limit=args.limit,
        )
    return Announcements(
        announcements=[
            AnnouncementLine(
                title=post.title,
                published=human_date(post.published_at.date()) if post.published_at else None,
                pinned=post.pinned,
                priority=post.priority.value,
                excerpt=mark_untrusted(_excerpt(post.body_md), DataKind.ANNOUNCEMENT),
            )
            for post in posts
        ]
    )


def _excerpt(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= EXCERPT_MAX else flat[: EXCERPT_MAX - 1].rstrip() + "…"
