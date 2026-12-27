"""Request and response bodies of the approvals inbox."""

import datetime as dt
import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from verve.ai.recruiting.rubric import RubricCriterion
from verve.core.schemas import Instant
from verve.core.workdays import Half
from verve.modules.approvals.mcp_actions import McpActionStatus
from verve.modules.approvals.models import (
    ApprovalKind,
    ApprovalStatus,
    ApproverRule,
    Decision,
    SubjectType,
)
from verve.modules.leave.schemas import Absence
from verve.modules.org.models import EmploymentType
from verve.modules.org.schemas import DepartmentRef, EmployeeCard, LocationRef
from verve.modules.payroll.models import BankChangeStatus, PayrollRunStatus
from verve.modules.payroll.schemas import AnomalyCounts, UserRef
from verve.modules.time.models import WorkMode

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
MAX_BULK_ITEMS = 50


class LeaveSubject(BaseModel):
    """The leave request an approval decides.

    Attributes:
        code: Its code, such as `LV-0042`.
        leave_type_code: The leave type's code.
        leave_type_name: The leave type's name.
        start_date: The first date.
        end_date: The last date.
        start_half: The half the leave starts with.
        end_half: The half the leave ends with.
        days: Working days.
        reason: Why.
    """

    code: str
    leave_type_code: str
    leave_type_name: str
    start_date: dt.date
    end_date: dt.date
    start_half: Half
    end_half: Half
    days: Decimal
    reason: str


class RegularisationSubject(BaseModel):
    """The attendance correction an approval decides.

    Attributes:
        work_date: The day.
        check_in: The asked-for clock-in time, local `HH:MM`.
        check_out: The asked-for clock-out time, local `HH:MM`.
        mode: Office or home.
        reason: Why.
    """

    work_date: dt.date
    check_in: str
    check_out: str
    mode: WorkMode
    reason: str


class PayrollRunSubject(BaseModel):
    """The payroll run an approval finalizes; no pay figures, since admins see approvals too.

    Attributes:
        period: The month, such as `2026-10`.
        fy: Its financial year, such as `FY2026-27`.
        status: Where the run stands.
        people: How many payslips it holds.
        open_anomalies: Its open anomalies, by severity, for the finalizer to weigh.
        computed_by: Who computed it; they may not finalize it.
        submitted_by: Who sent it for review; they may not finalize it either.
    """

    period: str
    fy: str
    status: PayrollRunStatus
    people: int
    open_anomalies: AnomalyCounts
    computed_by: UserRef | None
    submitted_by: UserRef | None


class BankChangeSubject(BaseModel):
    """The bank-account change an approval decides.

    Attributes:
        account_masked: The new account number, all but its last four digits masked.
        reason: Why the person asks.
        status: Where the request stands.
    """

    account_masked: str
    reason: str | None
    status: BankChangeStatus


class RequisitionSubject(BaseModel):
    """The job opening an approval decides.

    Attributes:
        id: The requisition's id.
        title: The job's title.
        department: The department.
        location: The office.
        employment_type: Full time, part time, contract or intern.
        openings: How many people it hires.
        grade_from: The lowest grade of its band; `null` without a band.
        grade_to: The highest grade of its band; `null` without a band.
        hiring_manager_name: The name of the person hiring.
    """

    id: uuid.UUID
    title: str
    department: DepartmentRef
    location: LocationRef
    employment_type: EmploymentType
    openings: int
    grade_from: str | None
    grade_to: str | None
    hiring_manager_name: str


class RubricSubject(BaseModel):
    """The rubric revision an approval decides: the criteria a job's applications are screened on.

    Attributes:
        id: The rubric revision's id.
        requisition_id: The job.
        job_title: The job's title.
        revision: The revision's number.
        drafted_by_ai: Whether a model drafted it (HR may have edited it since).
        criteria: Its criteria, in order, with their weights and must-haves.
    """

    id: uuid.UUID
    requisition_id: uuid.UUID
    job_title: str
    revision: int
    drafted_by_ai: bool
    criteria: list[RubricCriterion]


class AgentActionPreviewRow(BaseModel):
    """One value a proposed action changes.

    Attributes:
        label: What changes, such as `Balance`.
        before: The value before, when there is one.
        after: The value after.
    """

    label: str
    before: str | None = None
    after: str


class AgentActionPreview(BaseModel):
    """What a proposed action changes, as its asker reads it before deciding.

    Attributes:
        title: One line saying what the action does.
        rows: The values it changes, before and after.
        flags: Warnings, such as an overlap or a negative balance.
        notes: Anything else worth knowing.
    """

    title: str
    rows: list[AgentActionPreviewRow] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class AgentActionSubject(BaseModel):
    """The action an approval of kind `agent_action` decides: proposed by Vera at your request.

    The preview is its brief; the asker decides it here or on the chat's card, never anyone else.

    Attributes:
        tool: The change it makes, such as `request_leave`.
        summary: One line saying what it does.
        preview: What it changes.
        preview_sha256: The preview's digest.
        risk: How much could go wrong.
        run_id: The run that proposed it.
        thread_id: The conversation it was proposed in.
        expires_at: When it expires if nobody decides.
    """

    tool: str
    summary: str
    preview: AgentActionPreview
    preview_sha256: str
    risk: Literal["low", "medium", "high"]
    run_id: uuid.UUID
    thread_id: uuid.UUID
    expires_at: Instant


class McpActionSubject(BaseModel):
    """The change an approval of subject `mcp_action` decides: proposed by an MCP client.

    An editor's agent, acting with one of your access tokens, proposed it; its client could not
    show a confirmation form, so it waits here for you, and nobody else.

    Attributes:
        tool: The change it makes, such as `request_leave`.
        summary: One line saying what it does.
        preview: What it changes.
        preview_sha256: The preview's digest.
        risk: How much could go wrong.
        status: Where the change stands.
        token_id: The access token the client used.
        token_name: That token's name, such as "VS Code".
        client_name: The name the client gave itself, when it gave one.
        expires_at: When it expires if nobody decides.
    """

    tool: str
    summary: str
    preview: AgentActionPreview
    preview_sha256: str
    risk: Literal["low", "medium", "high"]
    status: McpActionStatus
    token_id: uuid.UUID
    token_name: str
    client_name: str | None
    expires_at: Instant


class Approval(BaseModel):
    """One approval in the inbox.

    Attributes:
        id: Its id.
        subject_type: What is decided.
        subject_id: The request's id.
        kind: Whose request it is.
        requested_by: The person the request is for.
        approver_rule: How the approver was chosen: `manager`, `skip_level`, `hr`, or
            `requester` for a change proposed for its asker by the assistant or an MCP client
            (its asker confirms it).
        approver: The approver; `null` when HR decides as a group.
        status: Where it stands.
        decision_note: The decider's note.
        decided_by: The user who decided.
        decided_at: When.
        due_at: When a decision is expected.
        created_at: When it was opened.
        leave: The leave request, for leave approvals.
        regularisation: The correction, for attendance corrections.
        payroll_run: The run, for payroll approvals.
        bank_change: The change, for bank-account changes.
        requisition: The job opening, for requisition approvals.
        rubric: The screening rubric, for rubric approvals.
        agent_action: The proposed action, for approvals of subject `agent_action`.
        mcp_action: The proposed change, for approvals of subject `mcp_action`.
        version: For `If-Match`.
    """

    id: uuid.UUID
    subject_type: SubjectType
    subject_id: uuid.UUID
    kind: ApprovalKind
    requested_by: EmployeeCard
    approver_rule: ApproverRule
    approver: EmployeeCard | None
    status: ApprovalStatus
    decision_note: str | None
    decided_by: uuid.UUID | None
    decided_at: Instant | None
    due_at: Instant
    created_at: Instant
    leave: LeaveSubject | None = None
    regularisation: RegularisationSubject | None = None
    payroll_run: PayrollRunSubject | None = None
    bank_change: BankChangeSubject | None = None
    requisition: RequisitionSubject | None = None
    rubric: RubricSubject | None = None
    agent_action: AgentActionSubject | None = None
    mcp_action: McpActionSubject | None = None
    version: int


class ImpactFlag(StrEnum):
    """A policy point an approver should weigh."""

    OVER_MAX_CONSECUTIVE = "over_max_consecutive"
    DOCUMENT_NEEDED = "document_needed"
    NEGATIVE_BALANCE = "negative_balance"


class DayCoverage(BaseModel):
    """How much of the team is in on one working day of the leave.

    Attributes:
        date: The day.
        out: Team members out that day, the requester included.
        present: Team members in.
        coverage: The share of the team in, as a whole percentage.
    """

    date: dt.date
    out: int
    present: int
    coverage: int


class ImpactBrief(BaseModel):
    """What approving a leave request would mean for the team; the same data gives the same brief.

    Attributes:
        team_size: The requester's team: their manager's direct reports, the requester included.
        team_out: Teammates who are out (pending or approved) on any of the dates.
        days: Coverage on each working day of the leave.
        coverage: The lowest coverage over those days, as a whole percentage.
        balance_before: The requester's balance of the leave type now.
        pending_days: Days of their other requests of the type waiting for a decision.
        balance_after: What would be left after this and their other pending requests.
        flags: Policy points to weigh.
    """

    team_size: int
    team_out: list[Absence]
    days: list[DayCoverage]
    coverage: int
    balance_before: Decimal
    pending_days: Decimal
    balance_after: Decimal
    flags: list[ImpactFlag]


class ApprovalDetail(Approval):
    """One approval with its impact brief (leave approvals only).

    Attributes:
        impact: The impact brief; `null` for every other subject (a proposed action's preview is
            its brief).
    """

    impact: ImpactBrief | None = None


class DecisionRequest(BaseModel):
    """A decision on one approval.

    Attributes:
        decision: `approve` or `reject`.
        note: A note for the requester.
    """

    decision: Decision
    note: Note | None = None


class BulkItem(BaseModel):
    """One approval of a bulk decision, with the version the decider saw.

    Attributes:
        id: The approval.
        version: Its version when it was read (its `ETag`).
    """

    id: uuid.UUID
    version: int = Field(ge=1)


class BulkDecisionRequest(BaseModel):
    """The same decision on several approvals; each is decided on its own.

    Attributes:
        items: The approvals, with the versions the decider saw.
        decision: `approve` or `reject`.
        note: A note for every requester.
    """

    items: list[BulkItem] = Field(min_length=1, max_length=MAX_BULK_ITEMS)
    decision: Decision
    note: Note | None = None


class BulkItemResult(BaseModel):
    """What happened to one approval of a bulk decision.

    Attributes:
        id: The approval.
        status: The HTTP status the same decision alone would have had.
        approval: The decided approval, when it succeeded.
        problem_type: The problem type, when it failed, such as
            `urn:verve:problem:approval-decided`.
        detail: What went wrong, when it failed.
    """

    id: uuid.UUID
    status: int
    approval: Approval | None = None
    problem_type: str | None = None
    detail: str | None = None


class BulkDecisionResult(BaseModel):
    """The results of a bulk decision, in the order of the request.

    Attributes:
        results: One result per item.
        succeeded: How many items were decided.
        failed: How many were not.
    """

    results: list[BulkItemResult]
    succeeded: int
    failed: int
