"""A run's totals: the whole company, each department, and each payslip line.

`ctc` is what the month's pay took out of the CTC: gross pay plus the employer's contributions
inside the CTC (its provident fund, where the structure puts it there). `employer` holds all the
employer's contributions, those paid on top of the CTC (its ESI) included. So a run's flows
balance: ctc + what is paid on top = gross + employer, and gross = deductions + net.
"""

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from verve.modules.payroll.engine.money import NO_MONEY, ZERO, exact
from verve.modules.payroll.engine.types import (
    ComponentTotals,
    DepartmentTotals,
    LineCode,
    LineKind,
    Payslip,
    RunSummary,
)

KIND_ORDER = tuple(LineKind)
CODE_ORDER = tuple(LineCode)


@dataclass
class _Sums:
    """Running totals of some payslips."""

    employees: int = 0
    gross: Decimal = NO_MONEY
    deductions: Decimal = NO_MONEY
    net: Decimal = NO_MONEY
    employer: Decimal = NO_MONEY
    ctc: Decimal = NO_MONEY
    lop_days: Decimal = ZERO

    def add(self, payslip: Payslip) -> None:
        self.employees += 1
        self.gross += payslip.gross
        self.deductions += payslip.total_deductions
        self.net += payslip.net
        self.employer += payslip.employer_total
        self.ctc += payslip.ctc
        self.lop_days += payslip.lop_days

    def department(self, department_id: uuid.UUID) -> DepartmentTotals:
        return DepartmentTotals(
            department_id=department_id,
            employees=self.employees,
            gross=self.gross,
            deductions=self.deductions,
            net=self.net,
            employer=self.employer,
            ctc=self.ctc,
        )


@exact
def summarise_run(
    payslips: Iterable[Payslip], departments: Mapping[uuid.UUID, uuid.UUID]
) -> RunSummary:
    """Total a run's payslips.

    Args:
        payslips: The run's payslips.
        departments: Each person's department, by employee id.

    Returns:
        The totals; departments in id order, components in payslip order.

    Raises:
        ValueError: If a payslip's person has no department.
    """
    total = _Sums()
    by_department: dict[uuid.UUID, _Sums] = {}
    components: dict[tuple[LineKind, LineCode], ComponentTotals] = {}
    for payslip in payslips:
        department = departments.get(payslip.employee_id)
        if department is None:
            raise ValueError(f"No department given for employee {payslip.employee_id}.")
        total.add(payslip)
        by_department.setdefault(department, _Sums()).add(payslip)
        for line in payslip.lines:
            key = (line.kind, line.code)
            before = components.get(key)
            components[key] = ComponentTotals(
                kind=line.kind,
                code=line.code,
                label=line.label,
                amount=line.amount + (before.amount if before else NO_MONEY),
                employees=1 + (before.employees if before else 0),
            )
    ordered = sorted(
        components.values(),
        key=lambda item: (KIND_ORDER.index(item.kind), CODE_ORDER.index(item.code)),
    )
    return RunSummary(
        employees=total.employees,
        gross=total.gross,
        deductions=total.deductions,
        net=total.net,
        employer=total.employer,
        ctc=total.ctc,
        lop_days=total.lop_days,
        by_department=tuple(
            sums.department(department) for department, sums in sorted(by_department.items())
        ),
        by_component=tuple(ordered),
    )
