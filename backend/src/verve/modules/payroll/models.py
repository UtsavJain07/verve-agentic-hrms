"""Tables of the payroll module (migrations 0010 and 0011)."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import CHAR, ForeignKey, ForeignKeyConstraint, Numeric, SmallInteger
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum

PERCENT: Final = Numeric(5, 4)
MONEY: Final = Numeric(12, 2)
TOTAL: Final = Numeric(14, 2)
DAYS: Final = Numeric(4, 1)
PERIOD: Final = CHAR(7)


class PayrollRunStatus(StrEnum):
    """Where a payroll run stands; `finalized` and `paid` are final."""

    DRAFT = "draft"
    COMPUTING = "computing"
    COMPUTED = "computed"
    IN_REVIEW = "in_review"
    FINALIZED = "finalized"
    PAID = "paid"


FINAL_STATUSES: Final = frozenset({PayrollRunStatus.FINALIZED, PayrollRunStatus.PAID})


class LineKind(StrEnum):
    """What a payslip line is: pay earned, an amount deducted, or the employer's contribution."""

    EARNING = "earning"
    DEDUCTION = "deduction"
    EMPLOYER = "employer"


class AnomalyRule(StrEnum):
    """Why a person's payslip of a run looks unusual."""

    NET_CHANGE = "net_change"
    NET_NOT_POSITIVE = "net_not_positive"
    LOP_OVER = "lop_over"
    TDS_JUMP = "tds_jump"
    ESI_FLIP = "esi_flip"
    MISSING_BANK = "missing_bank"
    PRORATION_MISMATCH = "proration_mismatch"
    COMPUTE_ERROR = "compute_error"


class AnomalySeverity(StrEnum):
    """How much an anomaly matters; an open `high` one blocks sending the run for review."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class AnomalyStatus(StrEnum):
    """Where an anomaly stands: still to look at, accepted with a note, or gone on a recompute."""

    OPEN = "open"
    ACCEPTED = "accepted"
    FIXED = "fixed"


class BankChangeStatus(StrEnum):
    """Where a bank-account change request stands."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class SalaryStructure(Entity, Base):
    """How an annual CTC splits into basic, HRA, the special allowance and the employer's PF.

    Attributes:
        name: Its unique name, 3-60 characters.
        basic_pct: Basic as a share of CTC, such as `0.5000`.
        hra_pct_of_basic: HRA as a share of basic, such as `0.4000`.
        employer_pf_in_ctc: Whether the employer's provident fund is paid out of the CTC.
        is_default: Whether pay revisions without a structure use it; at most one is.
        active: Whether new pay revisions may name it; the default always is.
    """

    __tablename__ = "salary_structures"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    name: Mapped[str] = mapped_column(unique=True)
    basic_pct: Mapped[Decimal] = mapped_column(PERCENT)
    hra_pct_of_basic: Mapped[Decimal] = mapped_column(PERCENT)
    employer_pf_in_ctc: Mapped[bool]
    is_default: Mapped[bool]
    active: Mapped[bool]


class PayrollRun(Entity, Base):
    """One month's payroll: its state, and who did what to it, when.

    Attributes:
        period: The month, such as `2026-10`.
        fy: Its financial year, such as `FY2026-27`.
        status: Where it stands.
        rules_version: The rules version of its latest results.
        created_by: The HR user who created it.
        compute_requested_at: When the latest compute was asked for.
        compute_token: The latest compute request's token; an older job's results are dropped.
        computed_by: The HR user who asked for the latest compute.
        computed_at: When the latest results were written.
        progress_done: People computed so far by the running compute.
        progress_total: People the running compute covers.
        last_error: Why the latest compute failed, if it did.
        submitted_by: The HR user who sent it for review.
        submitted_at: When.
        finalized_by: The HR user who finalized it; never the one who computed or submitted it.
        finalized_at: When.
        paid_by: The HR user who marked it paid.
        paid_at: When.
    """

    __tablename__ = "payroll_runs"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    period: Mapped[str] = mapped_column(PERIOD, unique=True)
    fy: Mapped[str]
    status: Mapped[PayrollRunStatus] = mapped_column(TextEnum(PayrollRunStatus))
    rules_version: Mapped[str | None]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    compute_requested_at: Mapped[datetime | None]
    compute_token: Mapped[uuid.UUID | None]
    computed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    computed_at: Mapped[datetime | None]
    progress_done: Mapped[int]
    progress_total: Mapped[int]
    last_error: Mapped[str | None]
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    submitted_at: Mapped[datetime | None]
    finalized_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    finalized_at: Mapped[datetime | None]
    paid_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    paid_at: Mapped[datetime | None]


class PayrollRunTotals(Base):
    """A run's totals, replaced by every compute: a projection, without an id or a version.

    Attributes:
        run_id: The run.
        employees: How many payslips the run has.
        gross: The sum of gross pay.
        deductions: The sum of deductions.
        net: The sum of net pay; always `gross - deductions`.
        employer: The sum of the employer's contributions.
        ctc: The month's cost within CTC: gross pay plus the employer contributions inside CTC
            (the employer's ESI share is paid on top).
        lop_days: The sum of loss-of-pay days.
        by_department: The same sums per department, as a list of objects.
        by_component: The sum of each payslip line code, as a list of objects.
        rules_version: The rules version they were computed with.
        created_at: When they were written.
    """

    __tablename__ = "payroll_run_totals"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.payroll_runs.id"), primary_key=True)
    employees: Mapped[int]
    gross: Mapped[Decimal] = mapped_column(TOTAL)
    deductions: Mapped[Decimal] = mapped_column(TOTAL)
    net: Mapped[Decimal] = mapped_column(TOTAL)
    employer: Mapped[Decimal] = mapped_column(TOTAL)
    ctc: Mapped[Decimal] = mapped_column(TOTAL)
    lop_days: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    by_department: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    by_component: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    rules_version: Mapped[str]
    created_at: Mapped[datetime]


class Payslip(Entity, Base):
    """One person's pay for a run's month, with a snapshot of the person as they were then.

    Attributes:
        run_id: The run.
        employee_id: The person.
        period: The month, such as `2026-10`.
        employee_code: Their code then.
        employee_name: Their name then.
        title: Their title then.
        grade: Their grade then.
        department_id: Their department then.
        department_name: Its name then.
        location_id: Their office then.
        location_name: Its name then.
        state: The office's state code, which decided professional tax.
        structure_id: The salary structure used; `None` when none could be named.
        structure_name: Its name then.
        pan_masked: Their masked PAN then.
        bank_masked: Their masked bank account then.
        working_days: Working days of the month at their office.
        eligible_days: Working days within their employment.
        lop_days: Loss-of-pay days.
        paid_days: `eligible_days - lop_days`.
        monthly_ctc: A twelfth of their annual CTC.
        gross: Earnings.
        deductions: Everything deducted.
        net: Take-home pay; always `gross - deductions`.
        employer: The employer's contributions.
        esi_eligible: Whether ESI applied.
        tax: The income-tax projection behind the month's TDS.
        rules_version: The rules version used.
    """

    __tablename__ = "payslips"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.payroll_runs.id"))
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    period: Mapped[str] = mapped_column(PERIOD)
    employee_code: Mapped[str]
    employee_name: Mapped[str]
    title: Mapped[str]
    grade: Mapped[str]
    department_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.departments.id"))
    department_name: Mapped[str]
    location_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.locations.id"))
    location_name: Mapped[str]
    state: Mapped[str] = mapped_column(CHAR(2))
    structure_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.salary_structures.id"))
    structure_name: Mapped[str]
    pan_masked: Mapped[str | None]
    bank_masked: Mapped[str | None]
    working_days: Mapped[Decimal] = mapped_column(DAYS)
    eligible_days: Mapped[Decimal] = mapped_column(DAYS)
    lop_days: Mapped[Decimal] = mapped_column(DAYS)
    paid_days: Mapped[Decimal] = mapped_column(DAYS)
    monthly_ctc: Mapped[Decimal] = mapped_column(MONEY)
    gross: Mapped[Decimal] = mapped_column(MONEY)
    deductions: Mapped[Decimal] = mapped_column(MONEY)
    net: Mapped[Decimal] = mapped_column(MONEY)
    employer: Mapped[Decimal] = mapped_column(MONEY)
    esi_eligible: Mapped[bool]
    tax: Mapped[dict[str, Any]] = mapped_column(JSONB)
    rules_version: Mapped[str]


class PayslipLine(Entity, Base):
    """One line of a payslip: an earning, a deduction or an employer contribution.

    Attributes:
        run_id: The run; always the payslip's run.
        payslip_id: The payslip.
        kind: Earning, deduction or employer contribution.
        code: A fixed code, such as `BASIC` or `PF_EE`.
        label: What the payslip shows.
        amount: The amount, never negative.
        basis: How it was worked out: rate, base, cap, rounding and the rule's source.
        sort_order: Its place among the payslip's lines of its kind.
    """

    __tablename__ = "payslip_lines"
    # A line belongs to its payslip's run: the reference names both, so a line can never sit
    # on a payslip of another run, and the guard trigger's check of the run covers it.
    __table_args__ = (
        ForeignKeyConstraint(
            ["payslip_id", "run_id"], ["app.payslips.id", "app.payslips.run_id"], ondelete="CASCADE"
        ),
        {"schema": "app"},
    )

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.payroll_runs.id"))
    payslip_id: Mapped[uuid.UUID]
    kind: Mapped[LineKind] = mapped_column(TextEnum(LineKind))
    code: Mapped[str]
    label: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(MONEY)
    basis: Mapped[dict[str, Any]] = mapped_column(JSONB)
    sort_order: Mapped[int] = mapped_column(SmallInteger)


class PayrollAnomaly(Entity, Base):
    """Something unusual about a person's pay in a run, for HR to look at.

    Attributes:
        run_id: The run.
        employee_id: The person.
        rule: The rule that found it.
        severity: How much it matters.
        details: The numbers behind it, as strings.
        status: Open, accepted with a note, or fixed by a recompute.
        note: Why HR accepted it.
        decided_by: The HR user who accepted it.
        decided_at: When.
    """

    __tablename__ = "payroll_anomalies"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.payroll_runs.id"))
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    rule: Mapped[AnomalyRule] = mapped_column(TextEnum(AnomalyRule))
    severity: Mapped[AnomalySeverity] = mapped_column(TextEnum(AnomalySeverity))
    details: Mapped[dict[str, str]] = mapped_column(JSONB)
    status: Mapped[AnomalyStatus] = mapped_column(TextEnum(AnomalyStatus))
    note: Mapped[str | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    decided_at: Mapped[datetime | None]


class BankChangeRequest(Entity, Base):
    """A person's request to be paid into another bank account, which HR decides.

    Attributes:
        employee_id: The person.
        account_masked: The new account number, all but its last four digits masked.
        reason: Why, for HR.
        status: Where it stands.
        decided_at: When it was approved, rejected or cancelled.
    """

    __tablename__ = "bank_change_requests"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    account_masked: Mapped[str]
    reason: Mapped[str | None]
    status: Mapped[BankChangeStatus] = mapped_column(TextEnum(BankChangeStatus))
    decided_at: Mapped[datetime | None]
