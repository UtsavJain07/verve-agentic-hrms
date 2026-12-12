"""What a run's compute produces, and how it becomes the run's rows.

A compute's results replace the run's payslips, lines and totals. Its anomalies are merged with
the run's earlier ones instead, so HR's work survives a recompute:

- an accepted anomaly raised again with equal details stays accepted;
- one raised again with other details, or one that was fixed and is back, opens again;
- one no longer raised is fixed;
- a new one opens.

Everything here is plain data and pure functions; the compute job writes what they return.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from verve.modules.payroll.inputs import Person, StructureInput
from verve.modules.payroll.models import (
    AnomalyRule,
    AnomalySeverity,
    AnomalyStatus,
    LineKind,
    PayrollAnomaly,
)


class ComputeDataError(Exception):
    """A run's inputs cannot be computed at all; the message tells HR why."""


@dataclass(frozen=True, slots=True)
class LineResult:
    """One line of a computed payslip.

    Attributes:
        kind: Earning, deduction or employer contribution.
        code: Its fixed code, such as `BASIC`.
        label: What the payslip shows.
        amount: The amount.
        basis: How it was worked out, as strings.
        sort_order: Its place among the lines of its kind.
    """

    kind: LineKind
    code: str
    label: str
    amount: Decimal
    basis: Mapping[str, str]
    sort_order: int


@dataclass(frozen=True, slots=True)
class PayslipResult:
    """One person's computed payslip.

    Attributes:
        person: The person, as the run found them.
        structure: The salary structure of their latest pay in the month, if any.
        working_days: Working days of the month at their office.
        eligible_days: Working days within their employment.
        lop_days: Loss-of-pay days.
        paid_days: Eligible days less loss of pay.
        monthly_ctc: A twelfth of their annual CTC.
        gross: Earnings.
        deductions: Everything deducted.
        net: Take-home pay.
        employer: The employer's contributions.
        esi_eligible: Whether ESI applied.
        tax: The income-tax projection, as JSON.
        lines: Every line.
    """

    person: Person
    structure: StructureInput | None
    working_days: Decimal
    eligible_days: Decimal
    lop_days: Decimal
    paid_days: Decimal
    monthly_ctc: Decimal
    gross: Decimal
    deductions: Decimal
    net: Decimal
    employer: Decimal
    esi_eligible: bool
    tax: Mapping[str, Any]
    lines: tuple[LineResult, ...]


@dataclass(frozen=True, slots=True)
class AnomalyResult:
    """Something unusual a compute found about a person's pay.

    Attributes:
        employee_id: The person.
        rule: The rule that found it.
        severity: How much it matters.
        details: The numbers behind it, as strings.
    """

    employee_id: uuid.UUID
    rule: AnomalyRule
    severity: AnomalySeverity
    details: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class TotalsResult:
    """A run's totals.

    Attributes:
        employees: Payslips.
        gross: Gross pay.
        deductions: Deductions.
        net: Net pay.
        employer: The employer's contributions.
        ctc: The month's cost within CTC: gross pay plus the employer contributions inside CTC
            (the employer's ESI share is paid on top).
        lop_days: Loss-of-pay days.
        by_department: The same per department, as `DepartmentPay` JSON objects.
        by_component: The total of each line code, as `ComponentTotal` JSON objects.
    """

    employees: int
    gross: Decimal
    deductions: Decimal
    net: Decimal
    employer: Decimal
    ctc: Decimal
    lop_days: Decimal
    by_department: list[dict[str, Any]]
    by_component: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class PersonPay:
    """What a compute found for one person.

    Attributes:
        payslip: Their payslip; `None` when the engine refused their inputs.
        anomalies: Their anomalies; a refusal raises a `compute_error` one.
    """

    payslip: PayslipResult | None
    anomalies: tuple[AnomalyResult, ...]


class Calculator(Protocol):
    """Pays one month's people under one financial year's rules, one person at a time."""

    @property
    def rules_version(self) -> str:
        """The version of the rules it pays by."""
        ...

    def pay(self, person: Person) -> PersonPay:
        """Return one person's payslip and anomalies."""
        ...

    def totals(self) -> TotalsResult:
        """Return the totals of every payslip it has made."""
        ...


@dataclass(frozen=True, slots=True)
class RunResults:
    """Everything one compute of a run produced.

    Attributes:
        people: How many people it computed, with or without a payslip.
        payslips: The payslips, by employee code.
        anomalies: The anomalies raised.
        totals: The run's totals.
        rules_version: The rules version they were computed with.
    """

    people: int
    payslips: tuple[PayslipResult, ...]
    anomalies: tuple[AnomalyResult, ...]
    totals: TotalsResult
    rules_version: str


# Rows


def payslip_rows(
    results: RunResults,
    *,
    run_id: uuid.UUID,
    period: str,
    now: datetime,
    new_id: Callable[[], uuid.UUID],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return the payslip rows and line rows a run's results are written as.

    Rows are written in bulk, past the session's flush hook, so they carry their own ids,
    timestamps and first version.
    """
    payslips: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    for payslip in results.payslips:
        payslip_id = new_id()
        payslips.append(
            _payslip_row(payslip, payslip_id, run_id, period, results.rules_version) | _stamps(now)
        )
        lines.extend(
            {
                "id": new_id(),
                "run_id": run_id,
                "payslip_id": payslip_id,
                "kind": line.kind,
                "code": line.code,
                "label": line.label,
                "amount": line.amount,
                "basis": dict(line.basis),
                "sort_order": line.sort_order,
            }
            | _stamps(now)
            for line in payslip.lines
        )
    return payslips, lines


def _payslip_row(
    payslip: PayslipResult, payslip_id: uuid.UUID, run_id: uuid.UUID, period: str, version: str
) -> dict[str, Any]:
    person, structure = payslip.person, payslip.structure
    return {
        "id": payslip_id,
        "run_id": run_id,
        "employee_id": person.id,
        "period": period,
        "employee_code": person.code,
        "employee_name": person.name,
        "title": person.title,
        "grade": person.grade,
        "department_id": person.department_id,
        "department_name": person.department_name,
        "location_id": person.location_id,
        "location_name": person.location_name,
        "state": person.state,
        "structure_id": structure.id if structure is not None else None,
        "structure_name": structure.name if structure is not None else "",
        "pan_masked": person.pan_masked,
        "bank_masked": person.bank_masked,
        "working_days": payslip.working_days,
        "eligible_days": payslip.eligible_days,
        "lop_days": payslip.lop_days,
        "paid_days": payslip.paid_days,
        "monthly_ctc": payslip.monthly_ctc,
        "gross": payslip.gross,
        "deductions": payslip.deductions,
        "net": payslip.net,
        "employer": payslip.employer,
        "esi_eligible": payslip.esi_eligible,
        "tax": dict(payslip.tax),
        "rules_version": version,
    }


def totals_row(results: RunResults, *, run_id: uuid.UUID, now: datetime) -> dict[str, Any]:
    """Return the run's totals row."""
    totals = results.totals
    return {
        "run_id": run_id,
        "employees": totals.employees,
        "gross": totals.gross,
        "deductions": totals.deductions,
        "net": totals.net,
        "employer": totals.employer,
        "ctc": totals.ctc,
        "lop_days": totals.lop_days,
        "by_department": totals.by_department,
        "by_component": totals.by_component,
        "rules_version": results.rules_version,
        "created_at": now,
    }


def _stamps(now: datetime) -> dict[str, Any]:
    return {"created_at": now, "updated_at": now, "version": 1}


# Anomalies


def merge_anomalies(
    run_id: uuid.UUID, existing: Sequence[PayrollAnomaly], raised: Sequence[AnomalyResult]
) -> list[PayrollAnomaly]:
    """Bring a run's anomalies in line with a compute's, changing `existing` in place.

    Args:
        run_id: The run.
        existing: The run's anomalies before the compute, in any state.
        raised: What the compute found.

    Returns:
        The anomalies to add: those no earlier compute raised.
    """
    by_key = {(row.employee_id, row.rule): row for row in existing}
    added: list[PayrollAnomaly] = []
    for anomaly in raised:
        row = by_key.pop((anomaly.employee_id, anomaly.rule), None)
        if row is None:
            added.append(_new_anomaly(run_id, anomaly))
            continue
        details = dict(anomaly.details)
        if row.status is AnomalyStatus.ACCEPTED and row.details == details:
            _set(row, severity=anomaly.severity)
            continue
        if row.status is not AnomalyStatus.OPEN:
            _set(row, status=AnomalyStatus.OPEN, note=None, decided_by=None, decided_at=None)
        _set(row, severity=anomaly.severity, details=details)
    # What is left was not raised again.
    for row in by_key.values():
        if row.status is not AnomalyStatus.FIXED:
            _set(row, status=AnomalyStatus.FIXED, note=None, decided_by=None, decided_at=None)
    return added


def _new_anomaly(run_id: uuid.UUID, anomaly: AnomalyResult) -> PayrollAnomaly:
    return PayrollAnomaly(
        run_id=run_id,
        employee_id=anomaly.employee_id,
        rule=anomaly.rule,
        severity=anomaly.severity,
        details=dict(anomaly.details),
        status=AnomalyStatus.OPEN,
        note=None,
        decided_by=None,
        decided_at=None,
    )


def _set(row: PayrollAnomaly, **values: Any) -> None:
    """Change only what differs, so an anomaly that stays as it was keeps its version."""
    for field, value in values.items():
        if getattr(row, field) != value:
            setattr(row, field, value)
