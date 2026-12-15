"""The approval tools: the asker's inbox, a leave request's impact brief, and a decision.

The inbox lists business approvals only: confirmations of the assistant's own proposals are
answered in the chat, not here. A decision is a proposal the approver approves; it decides leave
requests and attendance corrections only.
"""

import datetime as dt
from typing import Final

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.tools.base import (
    NOTE_MAX,
    ActionPreview,
    Effect,
    PreviewRow,
    ProposedAction,
    Risk,
    Scope,
    Specialist,
    ToolArgs,
    ToolContext,
    ToolOutput,
    ToolValue,
)
from verve.ai.tools.leave import leave_dates
from verve.ai.tools.previews import blocked, propose
from verve.ai.tools.references import correction_code, resolve_approval
from verve.ai.tools.registry import tool
from verve.ai.tools.render import DASH, days, human_date, number, person
from verve.ai.tools.shapes import AbsenceLine, absence_line
from verve.core.permissions import Permission
from verve.modules.approvals import service as approvals_service
from verve.modules.approvals.models import ApprovalKind, ApprovalStatus, Decision, SubjectType
from verve.modules.approvals.schemas import Approval, ApprovalDetail, ImpactBrief, ImpactFlag

INBOX_LIMIT: Final = 50
APPROVAL_DESCRIPTION: Final = (
    "Which approval: the request's code (LV-0042, or RG-EMP-0042-20261020 for an attendance "
    "correction), or the name or code of the person who asked."
)
DECIDABLE: Final = frozenset({SubjectType.LEAVE_REQUEST, SubjectType.REGULARISATION})
SUBJECT_WORDS: Final = {
    SubjectType.LEAVE_REQUEST: "leave request",
    SubjectType.REGULARISATION: "attendance correction",
    SubjectType.PAYROLL_RUN: "payroll run",
    SubjectType.BANK_CHANGE: "bank account change",
    SubjectType.REQUISITION: "job opening",
}
IMPACT_WORDS: Final = {
    ImpactFlag.OVER_MAX_CONSECUTIVE: "longer than the leave type allows in a row",
    ImpactFlag.DOCUMENT_NEEDED: "a document is needed for leave this long",
    ImpactFlag.NEGATIVE_BALANCE: "the balance would go below zero",
}
DECISION_LABEL: Final = "Decision"


def reference_of(approval: Approval) -> str:
    """Return the reference the model uses for an approval: its request's code."""
    if approval.leave is not None:
        return approval.leave.code
    if approval.regularisation is not None:
        return correction_code(approval.requested_by.code, approval.regularisation.work_date)
    return approval.subject_type.value


def subject_of(approval: Approval) -> str:
    """Return what an approval decides, in a few words."""
    if approval.leave is not None:
        leave = approval.leave
        span = leave_dates(leave.start_date, leave.end_date, leave.start_half, leave.end_half)
        return f"{leave.leave_type_name} ({leave.leave_type_code}), {span}, {days(leave.days)}"
    if approval.regularisation is not None:
        fix = approval.regularisation
        return f"{human_date(fix.work_date)}, {fix.check_in}{DASH}{fix.check_out}, {fix.mode.value}"
    if approval.payroll_run is not None:
        return f"payroll of {approval.payroll_run.period}"
    if approval.requisition is not None:
        opening = approval.requisition
        return f"{opening.title} ({opening.location.city})"
    return SUBJECT_WORDS[approval.subject_type]


def reason_of(approval: Approval) -> str | None:
    """Return the requester's reason, marked as data, if the subject has one."""
    if approval.leave is not None:
        return mark_untrusted(approval.leave.reason, DataKind.LEAVE_REASON)
    if approval.regularisation is not None:
        return mark_untrusted(approval.regularisation.reason, DataKind.LEAVE_REASON)
    return None


class ApprovalLine(ToolValue):
    """One approval.

    Attributes:
        reference: The request's code, to name it in another call.
        kind: What is decided, in words.
        requester: Who asked, as "Name (EMP-0042)".
        requester_code: Their code.
        subject: What they asked for.
        status: Where it stands.
        due: When a decision is expected.
    """

    reference: str
    kind: str
    requester: str
    requester_code: str
    subject: str
    status: str
    due: str

    def line(self) -> str:
        """Return the approval on one line."""
        return (
            f"{self.reference}: {self.kind} of {self.requester}, {self.subject}; "
            f"{self.status}, due {self.due}."
        )


def approval_line(approval: Approval) -> ApprovalLine:
    """Return an approval as a line."""
    return ApprovalLine(
        reference=reference_of(approval),
        kind=SUBJECT_WORDS[approval.subject_type],
        requester=person(approval.requested_by.name, approval.requested_by.code),
        requester_code=approval.requested_by.code,
        subject=subject_of(approval),
        status=approval.status.value,
        due=human_date(approval.due_at.date()),
    )


# list_my_approvals


class ApprovalsArgs(ToolArgs):
    """The arguments of `list_my_approvals`."""

    status: ApprovalStatus = Field(
        default=ApprovalStatus.PENDING,
        description="Only approvals in this state; pending by default.",
    )


class MyApprovals(ToolOutput):
    """The approvals waiting for the asker's decision, or decided by them.

    Attributes:
        status: The state listed.
        approvals: The approvals; pending ones oldest first.
    """

    status: str
    approvals: list[ApprovalLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per approval."""
        count = len(self.approvals)
        head = f"You have {count} {self.status} {'approval' if count == 1 else 'approvals'}."
        return [head, *(item.line() for item in self.approvals)]

    def named_codes(self) -> list[str]:
        """The requesters."""
        return [item.requester_code for item in self.approvals]

    def private_codes(self) -> list[str]:
        """Their requests are shown to their approver."""
        return [item.requester_code for item in self.approvals]


@tool(
    name="list_my_approvals",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPROVE,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_my_approvals(ctx: ToolContext, args: ApprovalsArgs) -> MyApprovals:
    """List the approvals waiting for your decision (or, by status, those already decided)."""
    async with ctx.transaction() as session:
        found, _ = await approvals_service.list_approvals(
            session, ctx.principal, status=args.status, mine=True, cursor=None, limit=INBOX_LIMIT
        )
    business = [item for item in found if item.kind is ApprovalKind.BUSINESS]
    return MyApprovals(status=args.status.value, approvals=[approval_line(a) for a in business])


# get_impact_brief


class ApprovalArgs(ToolArgs):
    """The arguments of `get_impact_brief`."""

    approval: str = Field(min_length=2, max_length=120, description=APPROVAL_DESCRIPTION)


class CoverageLine(ToolValue):
    """How much of the team is in on one working day.

    Attributes:
        date: The day.
        out: Team members out, the requester included.
        present: Team members in.
        coverage: The share of the team in, as a whole percentage.
    """

    date: dt.date
    out: int
    present: int
    coverage: int

    def line(self) -> str:
        """Return the day's coverage on one line."""
        return (
            f"{human_date(self.date)}: {self.present} in, {self.out} out, "
            f"{self.coverage}% coverage."
        )


class Impact(ToolValue):
    """What approving a leave request would mean for the team.

    Attributes:
        team_size: The requester's team, the requester included.
        lowest_coverage: The lowest coverage over the leave's working days, in percent.
        days: Coverage on each working day.
        team_out: Teammates out on any of the dates.
        balance_before: The requester's balance of the type now.
        pending_days: Days of their other requests of the type still waiting.
        balance_after: What would be left after this and their other pending requests.
        flags: Policy points to weigh, in words.
    """

    team_size: int
    lowest_coverage: int
    days: list[CoverageLine]
    team_out: list[AbsenceLine]
    balance_before: str
    pending_days: str
    balance_after: str
    flags: list[str]


def impact_of(brief: ImpactBrief) -> Impact:
    """Return the domain's impact brief in the tools' terms."""
    return Impact(
        team_size=brief.team_size,
        lowest_coverage=brief.coverage,
        days=[
            CoverageLine(date=day.date, out=day.out, present=day.present, coverage=day.coverage)
            for day in brief.days
        ],
        team_out=[absence_line(absence) for absence in brief.team_out],
        balance_before=number(brief.balance_before),
        pending_days=number(brief.pending_days),
        balance_after=number(brief.balance_after),
        flags=[IMPACT_WORDS[flag] for flag in brief.flags],
    )


class ImpactReport(ToolOutput):
    """An approval with its impact brief (leave requests only).

    Attributes:
        approval: The approval.
        reason: The requester's reason, marked as data.
        impact: The impact brief; `None` for anything but a leave request the asker decides.
    """

    approval: ApprovalLine
    reason: str | None
    impact: Impact | None

    def fact_lines(self) -> list[str]:
        """The approval, the team's coverage, the balance, the flags, then the reason."""
        lines = [self.approval.line()]
        brief = self.impact
        if brief is not None:
            lines.append(
                f"Team of {brief.team_size}; the lowest coverage is {brief.lowest_coverage}%."
            )
            lines += [day.line() for day in brief.days]
            lines += [f"Also out: {absence.line()}" for absence in brief.team_out]
            lines.append(
                f"Balance of the type: {brief.balance_before} days now, {brief.pending_days} "
                f"days pending, {brief.balance_after} days after approval."
            )
            lines += [f"Warning: {flag}" for flag in brief.flags]
        if self.reason is not None:
            lines.append(f"Reason: {self.reason}")
        return lines

    def named_codes(self) -> list[str]:
        """The requester and their teammates who are out."""
        out = [absence.code for absence in self.impact.team_out] if self.impact else []
        return [self.approval.requester_code, *out]

    def private_codes(self) -> list[str]:
        """The request, its reason and balance are the requester's."""
        return [self.approval.requester_code]


@tool(
    name="get_impact_brief",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPROVE,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def get_impact_brief(ctx: ToolContext, args: ApprovalArgs) -> ImpactReport:
    """Show an approval in full: for leave, team coverage per day, the balance and policy flags."""
    async with ctx.transaction() as session:
        detail = await _detail(session, ctx, args.approval)
    return ImpactReport(
        approval=approval_line(detail),
        reason=reason_of(detail),
        impact=impact_of(detail.impact) if detail.impact is not None else None,
    )


async def _detail(session: AsyncSession, ctx: ToolContext, ref: str) -> ApprovalDetail:
    row = await resolve_approval(session, ctx, ref)
    return await approvals_service.get_approval(session, ctx.principal, row.id)


# decide_approval


class DecideArgs(ToolArgs):
    """The arguments of `decide_approval`."""

    approval: str = Field(min_length=2, max_length=120, description=APPROVAL_DESCRIPTION)
    decision: Decision = Field(description="approve or reject.")
    note: str | None = Field(
        default=None, max_length=NOTE_MAX, description="A note for the person who asked."
    )


async def preview_decide_approval(ctx: ToolContext, args: DecideArgs) -> ActionPreview:
    """Return what the decision would change: the request's status, and for leave the impact."""
    async with ctx.transaction() as session:
        row = await resolve_approval(session, ctx, args.approval)
        detail = await approvals_service.get_approval(session, ctx.principal, row.id)
        may = await approvals_service.may_decide(session, ctx.principal, row)
    line = approval_line(detail)
    after = (
        ApprovalStatus.APPROVED if args.decision is Decision.APPROVE else ApprovalStatus.REJECTED
    )
    verb = "Approve" if args.decision is Decision.APPROVE else "Reject"
    rows = [
        PreviewRow(label="Request", after=f"{line.reference}: {line.kind} of {line.requester}"),
        PreviewRow(label="What", after=line.subject),
        PreviewRow(label=DECISION_LABEL, after=args.decision.value),
        PreviewRow(label="Status", before=detail.status.value, after=after.value),
    ]
    notes = []
    if detail.impact is not None:
        impact = impact_of(detail.impact)
        rows.append(PreviewRow(label="Lowest team coverage", after=f"{impact.lowest_coverage}%"))
        rows.append(
            PreviewRow(
                label="Balance of the type",
                before=days(detail.impact.balance_before),
                after=days(detail.impact.balance_after),
            )
        )
        notes += [f"Also out: {absence.line()}" for absence in impact.team_out]
    if args.note:
        notes.append(f"Note: {args.note}")
    return ActionPreview(
        title=f"{verb} {line.reference}: {line.kind} of {line.requester}",
        rows=rows,
        flags=_decision_flags(detail, may=may),
        notes=notes,
    )


def _decision_flags(detail: ApprovalDetail, *, may: bool) -> list[str]:
    """Return what to weigh, and what stops the decision."""
    flags = []
    if detail.subject_type not in DECIDABLE:
        flags.append(blocked("only leave requests and attendance corrections are decided here"))
    if detail.status is not ApprovalStatus.PENDING:
        flags.append(blocked(f"it is already {detail.status.value}"))
    if not may:
        flags.append(blocked("it waits for someone else's decision"))
    if detail.impact is not None:
        flags += [IMPACT_WORDS[flag] for flag in detail.impact.flags]
    return flags


def decide_approval_risk(preview: ActionPreview) -> Risk:
    """Medium; high for a rejection, which the requester cannot undo."""
    for row in preview.rows:
        if row.label == DECISION_LABEL and row.after == Decision.REJECT.value:
            return Risk.HIGH
    return Risk.MEDIUM


@tool(
    name="decide_approval",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPROVE,
    effect=Effect.WRITE,
    scope=Scope.HR_WRITE,
    preview=preview_decide_approval,
    risk=decide_approval_risk,
)
async def decide_approval(ctx: ToolContext, args: DecideArgs) -> ProposedAction:
    """Propose approving or rejecting a leave request or attendance correction you decide."""
    return await propose(ctx, "decide_approval", args)
