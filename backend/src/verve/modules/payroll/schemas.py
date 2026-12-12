"""Request and response bodies of salary structures, payroll runs, payslips and bank changes.

The web client is generated from these schemas, so their class names are part of the API. Money,
days and percentages are decimals sent as strings, such as `"52083.33"`, like every other decimal
of the API. Every "who" of a payroll record is a `UserRef`: the user's id, which the client
compares with the signed-in user's, and their name.
"""

import datetime as dt
import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Final, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from verve.core.schemas import Instant
from verve.modules.org.schemas import EmployeeCard
from verve.modules.payroll.models import (
    AnomalyRule,
    AnomalySeverity,
    AnomalyStatus,
    BankChangeStatus,
    LineKind,
    PayrollRunStatus,
)

MAX_BULK_ANOMALIES: Final = 100

# A month, such as `2026-10`, and a financial year (April to March), such as `FY2026-27`.
Period = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
]
FinancialYear = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^FY[0-9]{4}-[0-9]{2}$")
]
StructureName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=60)
]
# Shares are stored with four decimal places, such as 0.5000 for half.
BasicShare = Annotated[Decimal, Field(gt=0, le=1, max_digits=5, decimal_places=4)]
HraShare = Annotated[Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4)]
RunNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
AnomalyNote = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)
]
AccountNumber = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{9,18}$")]
BankReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class UserRef(BaseModel):
    """A user who did something to a payroll record.

    Attributes:
        id: The user's id; equal to the signed-in user's id when it was them.
        name: Their name, from their employee record (their email when they have none).
    """

    id: uuid.UUID
    name: str


class PayrollAction(StrEnum):
    """A step on a run that the caller may take now."""

    COMPUTE = "compute"
    SUBMIT_REVIEW = "submit_review"
    FINALIZE = "finalize"
    REOPEN = "reopen"
    MARK_PAID = "mark_paid"


# Salary structures


class SalaryStructure(BaseModel):
    """How an annual CTC splits into basic, HRA, the special allowance and the employer's PF.

    Attributes:
        id: Its id.
        name: Its name.
        basic_pct: Basic as a share of CTC, such as `"0.5000"`.
        hra_pct_of_basic: HRA as a share of basic, such as `"0.4000"`.
        employer_pf_in_ctc: Whether the employer's provident fund is paid out of the CTC.
        is_default: Whether pay revisions without a structure use it.
        active: Whether new pay revisions may name it.
        version: For `If-Match`.
    """

    id: uuid.UUID
    name: str
    basic_pct: Decimal
    hra_pct_of_basic: Decimal
    employer_pf_in_ctc: bool
    is_default: bool
    active: bool
    version: int


class SalaryStructureCreate(BaseModel):
    """A new salary structure (HR).

    Basic plus HRA must leave room for the special allowance: `basic_pct * (1 +
    hra_pct_of_basic)` stays below 1. A new default replaces the old one.
    """

    name: StructureName
    basic_pct: BasicShare
    hra_pct_of_basic: HraShare
    employer_pf_in_ctc: bool = True
    is_default: bool = False


class SalaryStructureUpdate(BaseModel):
    """Changes to a salary structure (HR); only the fields sent change.

    Making a structure the default replaces the old default; the default cannot be deactivated
    or stop being the default until another one is made the default. Final payroll runs keep
    the figures they were computed with.
    """

    name: StructureName | None = None
    basic_pct: BasicShare | None = None
    hra_pct_of_basic: HraShare | None = None
    employer_pf_in_ctc: bool | None = None
    is_default: bool | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        for field in sorted(self.model_fields_set):
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null; leave it out to keep the current value")
        return self


# Runs


class AnomalyCounts(BaseModel):
    """Open anomalies of a run, by severity.

    Attributes:
        high: Open high-severity anomalies; while there are any the run cannot go to review.
        medium: Open medium-severity anomalies.
        low: Open low-severity anomalies.
    """

    high: int
    medium: int
    low: int


class PayrollRunCreate(BaseModel):
    """A new payroll run (HR): the current month or the previous one.

    Attributes:
        period: The month, such as `2026-10`.
    """

    period: Period


class PayrollRunSubmit(BaseModel):
    """Sending a computed run for review (HR).

    Attributes:
        note: A note for the reviewer.
    """

    note: RunNote | None = None


class PayrollRunReopen(BaseModel):
    """Taking a run back from review to draft (HR); the pending approval is cancelled.

    Attributes:
        note: Why, kept with the cancelled approval and in the audit log.
    """

    note: RunNote


class PayrollRun(BaseModel):
    """One month's payroll: where it stands, who did what and when, and what the caller may do.

    Attributes:
        id: Its id.
        period: The month, such as `2026-10`.
        fy: Its financial year, such as `FY2026-27`.
        status: Where it stands; `finalized` and `paid` are final.
        rules_version: The rules version of its latest results.
        people: How many payslips its latest results hold.
        progress_done: People computed so far while it is `computing`.
        progress_total: People the running compute covers.
        last_error: Why the latest compute failed, if it did.
        open_anomalies: Open anomalies of its latest results, by severity.
        allowed_actions: The steps the caller may take now. Data checks, such as open
            high-severity anomalies, are made when the step is taken.
        created_by: Who created it.
        created_at: When.
        compute_requested_at: When the latest compute was asked for.
        computed_by: Who asked for the latest compute.
        computed_at: When its results were written.
        submitted_by: Who sent it for review.
        submitted_at: When.
        finalized_by: Who finalized it; never who computed or submitted it.
        finalized_at: When; payslips are released to the people then.
        paid_by: Who marked it paid.
        paid_at: When.
        version: For `If-Match`.
    """

    id: uuid.UUID
    period: str
    fy: str
    status: PayrollRunStatus
    rules_version: str | None
    people: int
    progress_done: int
    progress_total: int
    last_error: str | None
    open_anomalies: AnomalyCounts
    allowed_actions: list[PayrollAction]
    created_by: UserRef
    created_at: Instant
    compute_requested_at: Instant | None
    computed_by: UserRef | None
    computed_at: Instant | None
    submitted_by: UserRef | None
    submitted_at: Instant | None
    finalized_by: UserRef | None
    finalized_at: Instant | None
    paid_by: UserRef | None
    paid_at: Instant | None
    version: int


class DepartmentPay(BaseModel):
    """A run's totals for one department.

    Attributes:
        department_id: The department, as it was on the payslips.
        department_name: Its name then.
        employees: Payslips.
        gross: Gross pay.
        deductions: Deductions.
        net: Net pay.
        employer: The employer's contributions.
        ctc: The month's cost within CTC: gross pay plus the employer contributions inside CTC
            (the employer's ESI share is paid on top).
    """

    department_id: uuid.UUID
    department_name: str
    employees: int
    gross: Decimal
    deductions: Decimal
    net: Decimal
    employer: Decimal
    ctc: Decimal


class ComponentTotal(BaseModel):
    """A run's total of one payslip line, such as `BASIC` or `PF_EE`.

    Attributes:
        kind: Earning, deduction or employer contribution.
        code: The line's code.
        label: Its label.
        employees: Payslips with the line.
        amount: The total.
    """

    kind: LineKind
    code: str
    label: str
    employees: int
    amount: Decimal


class RunSummary(BaseModel):
    """A run's totals, by department and by pay component (HR).

    Attributes:
        run_id: The run.
        period: Its month.
        employees: Payslips.
        gross: Gross pay.
        deductions: Deductions.
        net: Net pay; `gross - deductions`.
        employer: The employer's contributions.
        ctc: The month's cost within CTC: gross pay plus the employer contributions inside CTC
            (the employer's ESI share is paid on top).
        lop_days: Loss-of-pay days.
        by_department: The totals per department, by name.
        by_component: The totals per line: earnings, deductions, then employer contributions.
        rules_version: The rules version the results were computed with.
        computed_at: When the results were written.
    """

    run_id: uuid.UUID
    period: str
    employees: int
    gross: Decimal
    deductions: Decimal
    net: Decimal
    employer: Decimal
    ctc: Decimal
    lop_days: Decimal
    by_department: list[DepartmentPay]
    by_component: list[ComponentTotal]
    rules_version: str
    computed_at: Instant


# Payslips


class PayslipLine(BaseModel):
    """One line of a payslip.

    Attributes:
        kind: Earning, deduction or employer contribution.
        code: A fixed code: `BASIC`, `HRA`, `SPECIAL`, `PF_EE`, `ESI_EE`, `PT`, `TDS`, `PF_ER`,
            `ESI_ER`.
        label: What the payslip shows.
        amount: The amount.
        basis: How it was worked out (rate, base, cap, rounding, the rule's source), as strings.
    """

    kind: LineKind
    code: str
    label: str
    amount: Decimal
    basis: dict[str, str]


class TaxProjection(BaseModel):
    """The year's income-tax projection behind a month's TDS.

    Attributes:
        projected_income: Taxable pay paid this financial year, this month's gross, and the
            contractual gross of the months left.
        standard_deduction: The standard deduction.
        taxable_income: The projected income less the deduction, rounded as the rules say.
        slab_tax: Tax by the slabs.
        rebate: The rebate.
        marginal_relief: Marginal relief.
        surcharge: Surcharge.
        cess: Cess.
        annual_tax: The year's tax.
        tds_to_date: Tax deducted earlier this financial year.
        months_left: Months left to deduct the rest in, this one included.
        tds: This month's TDS.
    """

    projected_income: Decimal
    standard_deduction: Decimal
    taxable_income: Decimal
    slab_tax: Decimal
    rebate: Decimal
    marginal_relief: Decimal
    surcharge: Decimal
    cess: Decimal
    annual_tax: Decimal
    tds_to_date: Decimal
    months_left: int
    tds: Decimal


class RunPayslipRow(BaseModel):
    """One payslip of a run, as HR's run table shows it.

    Attributes:
        id: The payslip.
        employee_id: The person.
        employee_code: Their code then.
        employee_name: Their name then.
        title: Their title then.
        department_id: Their department then.
        department_name: Its name then.
        location_name: Their office then.
        paid_days: Paid days.
        lop_days: Loss-of-pay days.
        gross: Gross pay.
        deductions: Deductions.
        net: Net pay.
        employer: The employer's contributions.
        open_anomalies: The person's open anomalies in the run.
    """

    id: uuid.UUID
    employee_id: uuid.UUID
    employee_code: str
    employee_name: str
    title: str
    department_id: uuid.UUID
    department_name: str
    location_name: str
    paid_days: Decimal
    lop_days: Decimal
    gross: Decimal
    deductions: Decimal
    net: Decimal
    employer: Decimal
    open_anomalies: int


class PayslipListItem(BaseModel):
    """One payslip in a person's list of payslips.

    Attributes:
        id: The payslip.
        run_id: Its run.
        period: The month.
        fy: Its financial year.
        run_status: The run's status; people see only `finalized` and `paid` ones.
        released_at: When the run was finalized.
        employee_id: The person.
        employee_code: Their code then.
        employee_name: Their name then.
        paid_days: Paid days.
        lop_days: Loss-of-pay days.
        gross: Gross pay.
        deductions: Deductions.
        net: Net pay.
    """

    id: uuid.UUID
    run_id: uuid.UUID
    period: str
    fy: str
    run_status: PayrollRunStatus
    released_at: Instant | None
    employee_id: uuid.UUID
    employee_code: str
    employee_name: str
    paid_days: Decimal
    lop_days: Decimal
    gross: Decimal
    deductions: Decimal
    net: Decimal


class Payslip(PayslipListItem):
    """A payslip in full: the person as they were, every line and the tax projection.

    Attributes:
        title: The person's title then.
        grade: Their grade then.
        department_id: Their department then.
        department_name: Its name then.
        location_id: Their office then.
        location_name: Its name then.
        state: The office's state, which decided professional tax.
        pan_masked: Their masked PAN then.
        bank_masked: Their masked bank account then.
        structure_id: The salary structure used.
        structure_name: Its name then.
        working_days: Working days of the month at their office.
        eligible_days: Working days within their employment.
        monthly_ctc: A twelfth of their annual CTC.
        employer: The employer's contributions.
        esi_eligible: Whether ESI applied.
        lines: Earnings, deductions, then employer contributions, in payslip order.
        tax: The income-tax projection behind the month's TDS.
        rules_version: The rules version used.
    """

    title: str
    grade: str
    department_id: uuid.UUID
    department_name: str
    location_id: uuid.UUID
    location_name: str
    state: str
    pan_masked: str | None
    bank_masked: str | None
    structure_id: uuid.UUID | None
    structure_name: str
    working_days: Decimal
    eligible_days: Decimal
    monthly_ctc: Decimal
    employer: Decimal
    esi_eligible: bool
    lines: list[PayslipLine]
    tax: TaxProjection
    rules_version: str


# Anomalies


class PayrollAnomaly(BaseModel):
    """Something unusual about a person's pay in a run, for HR to look at.

    Attributes:
        id: Its id.
        run_id: The run.
        employee: The person.
        rule: The rule that found it.
        severity: How much it matters; an open `high` one keeps the run from review.
        details: The numbers behind it, as strings: decimals such as `"0.25"`, `"true"` or
            `"false"`, and whole numbers.
        status: Open, accepted with a note, or fixed by a recompute.
        note: Why it was accepted.
        accepted_by: Who accepted it.
        accepted_at: When.
        version: For `If-Match`.
    """

    id: uuid.UUID
    run_id: uuid.UUID
    employee: EmployeeCard
    rule: AnomalyRule
    severity: AnomalySeverity
    details: dict[str, str]
    status: AnomalyStatus
    note: str | None
    accepted_by: UserRef | None
    accepted_at: Instant | None
    version: int


class AnomalyAccept(BaseModel):
    """Accepting an open anomaly of a computed run (HR).

    Attributes:
        note: Why it is fine, 10-500 characters.
    """

    note: AnomalyNote


class BulkAnomalyItem(BaseModel):
    """One anomaly of a bulk accept, with the version that was read.

    Attributes:
        id: The anomaly.
        version: Its version when it was read.
    """

    id: uuid.UUID
    version: int = Field(ge=1)


class BulkAnomalyAccept(BaseModel):
    """Accepting several anomalies with one note; each is accepted, or fails, on its own.

    Attributes:
        items: The anomalies, with the versions that were read.
        note: Why they are fine, 10-500 characters.
    """

    items: list[BulkAnomalyItem] = Field(min_length=1, max_length=MAX_BULK_ANOMALIES)
    note: AnomalyNote


class BulkAnomalyItemResult(BaseModel):
    """What happened to one anomaly of a bulk accept.

    Attributes:
        id: The anomaly.
        status: The HTTP status the same accept alone would have had.
        anomaly: The accepted anomaly, when it succeeded.
        problem_type: The problem type, when it failed, such as
            `urn:verve:problem:anomaly-not-open`.
        detail: What went wrong, when it failed.
    """

    id: uuid.UUID
    status: int
    anomaly: PayrollAnomaly | None = None
    problem_type: str | None = None
    detail: str | None = None


class BulkAnomalyResult(BaseModel):
    """The results of a bulk accept, in the order of the request.

    Attributes:
        results: One result per item.
        succeeded: How many were accepted.
        failed: How many were not.
    """

    results: list[BulkAnomalyItemResult]
    succeeded: int
    failed: int


# Rules


class PayrollRuleSource(BaseModel):
    """An official source the rules cite.

    Attributes:
        id: The id rules name it by.
        title: Its title.
        url: Where it is published.
        checked_on: When it was last checked.
    """

    id: str
    title: str
    url: str
    checked_on: dt.date


class PayrollRules(BaseModel):
    """One financial year's payroll rules, as loaded from its rules file.

    Attributes:
        fy: The financial year, such as `FY2026-27`.
        version: The rules version payslips record.
        effective_from: Its first day.
        effective_to: Its last day.
        sources: The official sources the rules cite.
        rules: The whole parsed rules file.
    """

    fy: str
    version: str
    effective_from: dt.date
    effective_to: dt.date
    sources: list[PayrollRuleSource]
    rules: dict[str, Any]


# Bank-account changes


class BankChangeCreate(BaseModel):
    """A request to be paid into another bank account; HR decides it.

    Attributes:
        account_number: The new account number, 9-18 digits. Only its masked form is kept.
        reason: Why, for HR.
    """

    account_number: AccountNumber
    reason: BankReason | None = None


class BankChangeRequest(BaseModel):
    """A bank-account change request.

    Attributes:
        id: Its id.
        employee_id: The person.
        account_masked: The new account number, all but its last four digits masked.
        reason: Why.
        status: Where it stands.
        decided_by: Who approved or rejected it.
        decided_at: When it was approved, rejected or cancelled.
        created_at: When it was asked for.
        version: Its version.
    """

    id: uuid.UUID
    employee_id: uuid.UUID
    account_masked: str
    reason: str | None
    status: BankChangeStatus
    decided_by: UserRef | None
    decided_at: Instant | None
    created_at: Instant
    version: int
