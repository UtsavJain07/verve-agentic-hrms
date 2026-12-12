"""The payroll engine's inputs and outputs: frozen value objects that hold exact decimals.

Money is a `Decimal` with two places, rupees and paise; days are decimals too, because leave
comes in half days. Every object is immutable, so the same inputs always give equal payslips. A
line's `basis` holds JSON-ready values and an anomaly's `details` text, with numbers as decimal
strings so nothing is lost on the way to the database.
"""

import calendar
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import MAXYEAR, MINYEAR, date
from decimal import Decimal
from enum import StrEnum
from typing import Final, Self

type Json = str | int | bool | Sequence[Json] | Mapping[str, Json] | None
"""A JSON value: what a line's basis is made of."""

MONTHS_PER_YEAR: Final = 12
# The financial year runs from April to March.
FIRST_MONTH_OF_YEAR: Final = 4
PERIOD_KEY: Final = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


class LineKind(StrEnum):
    """Where a payslip line belongs."""

    EARNING = "earning"
    DEDUCTION = "deduction"
    EMPLOYER = "employer"


class LineCode(StrEnum):
    """The fixed codes of payslip lines."""

    BASIC = "BASIC"
    HRA = "HRA"
    SPECIAL = "SPECIAL"
    PF_EE = "PF_EE"
    ESI_EE = "ESI_EE"
    PT = "PT"
    TDS = "TDS"
    PF_ER = "PF_ER"
    ESI_ER = "ESI_ER"


# The earnings, in payslip order; the special allowance is what the CTC has left.
EARNING_CODES: Final = (LineCode.BASIC, LineCode.HRA, LineCode.SPECIAL)


class AnomalyRule(StrEnum):
    """The checks run on every computed month."""

    NET_CHANGE = "net_change"
    NET_NOT_POSITIVE = "net_not_positive"
    LOP_OVER = "lop_over"
    TDS_JUMP = "tds_jump"
    ESI_FLIP = "esi_flip"
    MISSING_BANK = "missing_bank"
    PRORATION_MISMATCH = "proration_mismatch"
    COMPUTE_ERROR = "compute_error"


class Severity(StrEnum):
    """How much an anomaly matters: an open `high` one blocks sending a run for review."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class PayrollInputError(Exception):
    """The engine cannot compute a person's month from the inputs it was given.

    The compute job records it as a `compute_error` anomaly for that person and carries on with
    everyone else.

    Args:
        code: A short machine-readable reason, such as `no-pay`.
        message: What is wrong, in words HR can act on.
        employee_id: Whose inputs they were; `compute_payslip` fills it in.
    """

    def __init__(self, code: str, message: str, *, employee_id: uuid.UUID | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.employee_id = employee_id


@dataclass(frozen=True, slots=True, order=True)
class Period:
    """A payroll period: one calendar month, in a financial year that runs April to March.

    Attributes:
        year: The calendar year.
        month: The month, 1 to 12.
    """

    year: int
    month: int

    def __post_init__(self) -> None:
        if not 1 <= self.month <= MONTHS_PER_YEAR:
            raise ValueError(f"A month is 1 to 12, not {self.month}.")
        if not MINYEAR <= self.year <= MAXYEAR:
            raise ValueError(f"The year {self.year} is out of range.")

    @classmethod
    def of(cls, day: date) -> Self:
        """Return the period `day` falls in."""
        return cls(day.year, day.month)

    @classmethod
    def parse(cls, key: str) -> Self:
        """Return the period of a key such as `2026-10`.

        Raises:
            ValueError: If the key is not a year and month.
        """
        match = PERIOD_KEY.match(key)
        if match is None:
            raise ValueError(f"A period looks like 2026-10, not {key!r}.")
        return cls(int(match[1]), int(match[2]))

    def __str__(self) -> str:
        return self.key

    @property
    def start(self) -> date:
        """The first day of the month."""
        return date(self.year, self.month, 1)

    @property
    def end(self) -> date:
        """The last day of the month."""
        return date(self.year, self.month, calendar.monthrange(self.year, self.month)[1])

    @property
    def key(self) -> str:
        """The period as text, such as `2026-10`."""
        return f"{self.year:04d}-{self.month:02d}"

    @property
    def fy(self) -> str:
        """The financial year it belongs to, such as `2026-27`."""
        first = self.fy_first.year
        return f"{first:04d}-{(first + 1) % 100:02d}"

    @property
    def fy_first(self) -> "Period":
        """April of its financial year."""
        year = self.year if self.month >= FIRST_MONTH_OF_YEAR else self.year - 1
        return Period(year, FIRST_MONTH_OF_YEAR)

    @property
    def fy_last(self) -> "Period":
        """March of its financial year."""
        return self.fy_first.shift(MONTHS_PER_YEAR - 1)

    def shift(self, months: int) -> "Period":
        """Return the period `months` later, or earlier when `months` is negative."""
        index = self.year * MONTHS_PER_YEAR + self.month - 1 + months
        return Period(index // MONTHS_PER_YEAR, index % MONTHS_PER_YEAR + 1)

    def next(self) -> "Period":
        """Return the following month."""
        return self.shift(1)

    def previous(self) -> "Period":
        """Return the month before."""
        return self.shift(-1)

    def months_left(self, until: "Period") -> int:
        """Count the months from this one to `until`, both included; 0 when `until` is earlier."""
        count = (until.year - self.year) * MONTHS_PER_YEAR + until.month - self.month + 1
        return max(count, 0)

    def contains(self, day: date) -> bool:
        """Return whether `day` falls in this month."""
        return day.year == self.year and day.month == self.month


@dataclass(frozen=True, slots=True)
class Structure:
    """How a CTC splits into components.

    Attributes:
        id: The salary structure's id.
        name: Its name, such as `Standard`.
        basic_pct: Basic pay as a share of the monthly CTC, above 0 and at most 1.
        hra_pct_of_basic: House rent allowance as a share of basic pay, 0 to 1.
        employer_pf_in_ctc: Whether the employer's provident fund is paid out of the CTC.
    """

    id: uuid.UUID
    name: str
    basic_pct: Decimal
    hra_pct_of_basic: Decimal
    employer_pf_in_ctc: bool


@dataclass(frozen=True, slots=True)
class PayRevision:
    """One effective-dated pay revision, with the structure it uses.

    Attributes:
        effective_from: The first day it applies.
        annual_ctc: The annual cost to company.
        structure: The structure that splits it.
    """

    effective_from: date
    annual_ctc: Decimal
    structure: Structure


@dataclass(frozen=True, slots=True)
class PaySegment:
    """One pay revision clipped to a period.

    Attributes:
        start: Its first day in the period.
        end: Its last day in the period.
        annual_ctc: The annual cost to company.
        structure: The structure that splits it.
    """

    start: date
    end: date
    annual_ctc: Decimal
    structure: Structure


@dataclass(frozen=True, slots=True)
class EmployeeFacts:
    """What the engine needs to know about a person, apart from pay and attendance.

    Attributes:
        id: The employee's id.
        department_id: Their department, for the run's breakdown.
        state: The two-letter state of their office, which decides professional tax.
        join_date: Their first working day.
        exit_date: Their last working day, once known.
        has_bank: Whether a bank account is on record.
    """

    id: uuid.UUID
    department_id: uuid.UUID
    state: str
    join_date: date
    exit_date: date | None
    has_bank: bool


@dataclass(frozen=True, slots=True)
class AttendanceSummary:
    """A person's month in days: what counts for pay, and the loss of pay behind it.

    Attributes:
        working_dates: The dates pay is prorated over: the period's working days at their
            office, or every calendar day when the office has none that month.
        eligible_dates: The working dates within their employment.
        lop_by_date: Loss of pay per eligible date, 0.5 or 1, in date order.
        lop_days: Days of loss of pay, never more than the eligible days.
        raw_lop_days: Days of loss of pay as counted, before that limit.
        paid_days: Eligible days less loss of pay.
        outside_employment_records: Dates in the period, outside their employment, that have an
            attendance or leave record.
        zero_working_days: Whether the office had no working day that month.
    """

    working_dates: tuple[date, ...]
    eligible_dates: tuple[date, ...]
    lop_by_date: tuple[tuple[date, Decimal], ...]
    lop_days: Decimal
    raw_lop_days: Decimal
    paid_days: Decimal
    outside_employment_records: int
    zero_working_days: bool

    @property
    def working_days(self) -> Decimal:
        """The number of working dates."""
        return Decimal(len(self.working_dates))

    @property
    def eligible_days(self) -> Decimal:
        """The number of eligible dates."""
        return Decimal(len(self.eligible_dates))


@dataclass(frozen=True, slots=True)
class PreviousPayslip:
    """The parts of last month's final payslip that this month's checks compare with.

    Attributes:
        period: Its month.
        net: Its net pay.
        tds: Its income tax deducted.
        esi_eligible: Whether ESI applied.
    """

    period: Period
    net: Decimal
    tds: Decimal
    esi_eligible: bool


@dataclass(frozen=True, slots=True)
class TaxToDate:
    """What earlier months of the financial year paid and deducted, from final runs.

    Attributes:
        taxable_paid: The taxable pay of earlier months this financial year: the sum of
            `tax.taxable_pay(gross, professional_tax, rules)` over their payslips.
        tds_paid: Income tax deducted in those months.
        previous: Last month's final payslip, if there is one.
        esi_period_eligible: Whether ESI applied in an earlier month of the ESI contribution
            period that holds this month (see `statutory.contribution_period`); `None` when no
            earlier final payslip falls in that period.
    """

    taxable_paid: Decimal
    tds_paid: Decimal
    previous: PreviousPayslip | None
    esi_period_eligible: bool | None


@dataclass(frozen=True, slots=True)
class Line:
    """One line of a payslip.

    Attributes:
        kind: Earning, deduction or employer contribution.
        code: Its fixed code, such as `PF_EE`.
        label: Its wording, from the rules file.
        amount: The amount, never negative.
        basis: How it was worked out: rate, base, cap, rounding and source, as JSON values. An
            employer contribution's basis also says whether the CTC pays it (`in_ctc`).
    """

    kind: LineKind
    code: LineCode
    label: str
    amount: Decimal
    basis: Mapping[str, Json]

    @property
    def in_ctc(self) -> bool:
        """Whether the CTC pays it: every earning, and an employer contribution whose basis says so.

        The employer's ESI is paid on top of the CTC; deductions come out of gross pay.
        """
        if self.kind is LineKind.EARNING:
            return True
        return self.kind is LineKind.EMPLOYER and self.basis.get("in_ctc") is True


@dataclass(frozen=True, slots=True)
class TaxProjection:
    """The year's income tax as projected this month, and this month's share of it.

    Attributes:
        projected_income: The year's salary as projected now: pay so far, this month's pay and
            the contractual pay of the months to come (the pay and rules in force on this
            month's last day), less professional tax where the rules let it reduce taxable
            salary.
        standard_deduction: The standard deduction applied.
        taxable_income: Projected income less the standard deduction, rounded by the rules.
        slab_tax: Tax on the taxable income by the slabs.
        rebate: The rebate at or below its income limit.
        marginal_relief: The relief just above the rebate's income limit, so the tax never
            exceeds the income above that limit.
        surcharge: The surcharge, after its own marginal relief.
        cess: The cess on tax and surcharge.
        annual_tax: The year's tax, rounded by the rules.
        tds_to_date: Tax already deducted this financial year.
        months_left: Months over which the rest is spread, this one included.
        tds: This month's tax deduction.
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


@dataclass(frozen=True, slots=True)
class Payslip:
    """One person's computed month.

    Attributes:
        employee_id: Whose it is.
        period: The month.
        working_days: Days pay is prorated over.
        eligible_days: Working days within their employment.
        lop_days: Days of loss of pay.
        paid_days: Eligible days less loss of pay.
        monthly_ctc: The monthly CTC of the pay in force at the end of the month.
        earnings: Basic pay, house rent allowance and the special allowance.
        deductions: Provident fund, ESI when it applies, professional tax and income tax.
        employer: The employer's provident fund, and ESI when it applies.
        gross: The sum of the earnings.
        total_deductions: The sum of the deductions.
        net: Gross less deductions.
        employer_total: The sum of the employer's contributions.
        esi_eligible: Whether ESI applied this month.
        tax: The income-tax projection behind this month's deduction.
        rules_version: The version of the rules file it was computed with.
    """

    employee_id: uuid.UUID
    period: Period
    working_days: Decimal
    eligible_days: Decimal
    lop_days: Decimal
    paid_days: Decimal
    monthly_ctc: Decimal
    earnings: tuple[Line, ...]
    deductions: tuple[Line, ...]
    employer: tuple[Line, ...]
    gross: Decimal
    total_deductions: Decimal
    net: Decimal
    employer_total: Decimal
    esi_eligible: bool
    tax: TaxProjection
    rules_version: str

    @property
    def lines(self) -> tuple[Line, ...]:
        """Every line: earnings, then deductions, then the employer's contributions."""
        return self.earnings + self.deductions + self.employer

    @property
    def ctc(self) -> Decimal:
        """What the month's pay takes out of the CTC: gross pay and the contributions it pays.

        The employer's contributions count when the CTC pays them (see `Line.in_ctc`). A month
        paid in full comes to the monthly CTC. What the employer pays on top of the CTC
        (its ESI) is the rest of `employer_total`, so gross + employer_total is the company's
        whole cost of the month.
        """
        return sum((line.amount for line in self.lines if line.in_ctc), Decimal("0.00"))

    def amount(self, code: LineCode) -> Decimal:
        """Return the amount of the line with `code`, or 0 when the payslip has none."""
        return next((line.amount for line in self.lines if line.code == code), Decimal("0.00"))


@dataclass(frozen=True, slots=True)
class Anomaly:
    """Something in a computed month that HR should look at.

    Attributes:
        employee_id: Whose month.
        rule: The check that raised it.
        severity: How much it matters.
        details: The numbers behind it, as text by sorted key: decimal strings, `true` or
            `false`, integer counts and months such as `2026-09`.
    """

    employee_id: uuid.UUID
    rule: AnomalyRule
    severity: Severity
    details: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class DepartmentTotals:
    """One department's share of a run.

    Attributes:
        department_id: The department.
        employees: How many payslips.
        gross: Their gross pay.
        deductions: Their deductions.
        net: Their net pay.
        employer: The employer's contributions for them, inside the CTC and on top of it.
        ctc: What their pay took out of the CTC: the sum of their payslips' `ctc`.
    """

    department_id: uuid.UUID
    employees: int
    gross: Decimal
    deductions: Decimal
    net: Decimal
    employer: Decimal
    ctc: Decimal


@dataclass(frozen=True, slots=True)
class ComponentTotals:
    """One payslip line summed over a run.

    Attributes:
        kind: Earning, deduction or employer contribution.
        code: The line's code.
        label: The line's wording.
        amount: The sum over every payslip.
        employees: How many payslips have the line.
    """

    kind: LineKind
    code: LineCode
    label: str
    amount: Decimal
    employees: int


@dataclass(frozen=True, slots=True)
class RunSummary:
    """A run's totals.

    Attributes:
        employees: How many payslips.
        gross: Gross pay.
        deductions: Deductions.
        net: Net pay.
        employer: The employer's contributions, inside the CTC and on top of it.
        ctc: What the month's pay took out of the CTC: gross pay plus the employer's
            contributions inside it (see `Payslip.ctc`). What the employer pays on top of the
            CTC is gross + employer - ctc, so the run's flows balance.
        lop_days: Days of loss of pay.
        by_department: Each department's totals, by department id.
        by_component: Each line's total, in payslip order.
    """

    employees: int
    gross: Decimal
    deductions: Decimal
    net: Decimal
    employer: Decimal
    ctc: Decimal
    lop_days: Decimal
    by_department: tuple[DepartmentTotals, ...]
    by_component: tuple[ComponentTotals, ...]
