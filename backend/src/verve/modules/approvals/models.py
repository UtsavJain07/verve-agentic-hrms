"""The approvals table (migration 0008, widened by 0024 for the assistant's proposals and 0029)."""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum


class SubjectType(StrEnum):
    """What an approval decides."""

    LEAVE_REQUEST = "leave_request"
    REGULARISATION = "regularisation"
    PAYROLL_RUN = "payroll_run"
    BANK_CHANGE = "bank_change"
    REQUISITION = "requisition"
    # An action the assistant proposed; its asker confirms it (`ApprovalKind.AGENT_ACTION`).
    AGENT_ACTION = "agent_action"
    # A job's screening rubric; HR decides it, never its author.
    RUBRIC = "rubric"


class ApprovalKind(StrEnum):
    """Who asked: a person's business request, or an action the assistant proposed for them."""

    BUSINESS = "business"
    AGENT_ACTION = "agent_action"


class ApproverRule(StrEnum):
    """How the approver was chosen."""

    MANAGER = "manager"
    SKIP_LEVEL = "skip_level"
    HR = "hr"
    # The asker confirms an action the assistant proposed for them.
    REQUESTER = "requester"


class ApprovalStatus(StrEnum):
    """Where an approval stands."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class Decision(StrEnum):
    """What an approver decides."""

    APPROVE = "approve"
    REJECT = "reject"


class Approval(Entity, Base):
    """A decision someone has to take on someone else's request.

    Attributes:
        subject_type: What is decided.
        subject_id: The id of the request decided.
        kind: Whose request it is.
        requested_by: The person the request is for.
        approver_rule: How the approver was chosen.
        approver_id: The approver; `None` when HR decides as a group.
        status: Where it stands.
        decision_note: The approver's note.
        decided_by: The user who decided.
        decided_at: When.
        due_at: When a decision is expected; reminders start a day before.
        reminded_on: The last day a reminder went out, so at most one goes out per day.
    """

    __tablename__ = "approvals"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    subject_type: Mapped[SubjectType] = mapped_column(TextEnum(SubjectType))
    subject_id: Mapped[uuid.UUID]
    kind: Mapped[ApprovalKind] = mapped_column(TextEnum(ApprovalKind))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    approver_rule: Mapped[ApproverRule] = mapped_column(TextEnum(ApproverRule))
    approver_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.employees.id"))
    status: Mapped[ApprovalStatus] = mapped_column(TextEnum(ApprovalStatus))
    decision_note: Mapped[str | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    decided_at: Mapped[datetime | None]
    due_at: Mapped[datetime]
    reminded_on: Mapped[date | None]
