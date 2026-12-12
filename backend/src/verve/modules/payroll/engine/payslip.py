"""One person's month: earnings, deductions, the employer's contributions and the totals.

`compute_payslip` runs the steps in a fixed order: (1) each pay segment's full-month split;
(2) the earned components, prorated by paid days and rounded once each, and gross pay;
(3) provident fund on the PF wage up to the month's ceiling; (4) employees' state insurance when
it applies; (5) professional tax from the state's slabs, February's amount in February, where
the state levies it; (6) TDS from the year's projected tax, spread over the months left; (7) the
lines and the totals, with net = gross - deductions. Deductions never take more than the pay
left after the ones before them (provident fund, then ESI, professional tax and TDS), so net pay
is never negative; the tax not deducted is spread over the months that follow.

The tax projection counts each month to come at the full-month gross of the pay in force at the
end of this month, under the rules in force on its last day, with no day split: in a month
whose PF ceiling changes, the months after it are projected at the new ceiling.

Each employer line's basis says whether the CTC pays it (`in_ctc`): the provident fund does when
the structure in force at the end of the month puts it inside the CTC; ESI never does, being
paid on top of the CTC. `Payslip.ctc` adds those inside it to gross pay.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from verve.modules.payroll.engine.money import ZERO, decimal_text, exact
from verve.modules.payroll.engine.split import Earned, FullMonth, earn, earning_basis, full_month
from verve.modules.payroll.engine.statutory import (
    Charge,
    line_basis,
    professional_tax,
    provident_fund,
    state_insurance,
    state_rules,
)
from verve.modules.payroll.engine.tax import project_tax, taxable_pay
from verve.modules.payroll.engine.types import (
    EARNING_CODES,
    AttendanceSummary,
    EmployeeFacts,
    Json,
    Line,
    LineCode,
    LineKind,
    PayrollInputError,
    PaySegment,
    Payslip,
    Period,
    TaxProjection,
    TaxToDate,
)
from verve.modules.payroll.rules import Rules


@dataclass
class _PayLeft:
    """The pay a month's deductions may still take."""

    left: Decimal

    def take(self, code: LineCode, charge: Charge, rules: Rules) -> Line:
        """Deduct `charge`, or what is left of the pay when that is less."""
        amount = min(charge.amount, self.left)
        basis = charge.basis
        if amount < charge.amount:
            basis = {**basis, "computed": decimal_text(charge.amount), "limited_by_pay": True}
        self.left -= amount
        return Line(LineKind.DEDUCTION, code, rules.labels[code], amount, basis)


@exact
def compute_payslip(  # noqa: PLR0913 - who, their pay, the month, its days and the rules
    employee: EmployeeFacts,
    comp: Sequence[PaySegment],
    month: Period,
    attendance_summary: AttendanceSummary,
    rules: Rules,
    *,
    tax_to_date: TaxToDate,
) -> Payslip:
    """Compute a person's payslip for a month.

    Args:
        employee: The person.
        comp: Their pay revisions clipped to the month (see `split.pay_segments`), in order.
        month: The month.
        attendance_summary: The month's days (see `attendance.summarise_attendance`).
        rules: The rules of the month's financial year.
        tax_to_date: What earlier months of the financial year paid and deducted.

    Returns:
        The payslip.

    Raises:
        PayrollInputError: If the rules are for another financial year, no pay revision covers
            an eligible day, a structure or a CTC cannot be split (a structure with basic pay
            below the rules' share for social-security wages included), or the rules have no
            professional tax for the person's state; its `employee_id` names the person.
    """
    try:
        return _compute(
            employee, tuple(comp), month, attendance_summary, rules, tax_to_date=tax_to_date
        )
    except PayrollInputError as error:
        error.employee_id = employee.id
        raise


def _compute(  # noqa: PLR0913 - compute_payslip's arguments, passed on
    employee: EmployeeFacts,
    comp: tuple[PaySegment, ...],
    month: Period,
    summary: AttendanceSummary,
    rules: Rules,
    *,
    tax_to_date: TaxToDate,
) -> Payslip:
    if month.fy != rules.fy:
        raise PayrollInputError(
            "rules-year", f"The payroll rules are for FY{rules.fy}, not for {month}."
        )
    state_rules(employee.state, rules)
    fulls = tuple(full_month(segment, rules) for segment in comp)
    earned = earn(fulls, summary, month, rules)
    latest = fulls[-1]
    pf_employee, pf_employer = provident_fund(earned.amounts, month, rules)
    contractual = [full.components for full in fulls]
    insurance = state_insurance(earned.amounts, contractual, tax_to_date, rules)
    pay = _PayLeft(earned.gross)
    deductions = [pay.take(LineCode.PF_EE, pf_employee, rules)]
    if insurance.employee is not None:
        deductions.append(pay.take(LineCode.ESI_EE, insurance.employee, rules))
    pt = professional_tax(earned.gross, latest.gross, employee.state, month, rules)
    pt_taken = ZERO
    if pt is not None:
        deductions.append(pay.take(LineCode.PT, pt, rules))
        pt_taken = deductions[-1].amount
    ahead = full_month(latest.segment, rules, ceiling_day=month.end)
    projection = project_tax(
        month=month,
        taxable_this_month=taxable_pay(earned.gross, pt_taken, rules),
        contractual_gross=ahead.gross,
        state=employee.state,
        exit_date=employee.exit_date,
        tax_to_date=tax_to_date,
        rules=rules,
    )
    tds = pay.take(LineCode.TDS, Charge(projection.tds, _tds_basis(projection, rules)), rules)
    deductions.append(tds)
    in_ctc = latest.segment.structure.employer_pf_in_ctc
    employer = [_employer(LineCode.PF_ER, pf_employer, rules, in_ctc=in_ctc)]
    if insurance.employer is not None:
        employer.append(_employer(LineCode.ESI_ER, insurance.employer, rules, in_ctc=False))
    return _payslip(
        employee,
        month,
        summary,
        latest,
        lines=(_earnings(fulls, earned, rules), tuple(deductions), tuple(employer)),
        esi_eligible=insurance.eligible,
        tax=projection if tds.amount == projection.tds else replace(projection, tds=tds.amount),
        rules=rules,
    )


def _line(kind: LineKind, code: LineCode, charge: Charge, rules: Rules) -> Line:
    return Line(kind, code, rules.labels[code], charge.amount, charge.basis)


def _employer(code: LineCode, charge: Charge, rules: Rules, *, in_ctc: bool) -> Line:
    """An employer contribution's line; its basis says whether the CTC pays it."""
    basis: dict[str, Json] = {**charge.basis, "in_ctc": in_ctc}
    return Line(LineKind.EMPLOYER, code, rules.labels[code], charge.amount, basis)


def _earnings(fulls: Sequence[FullMonth], earned: Earned, rules: Rules) -> tuple[Line, ...]:
    return tuple(
        _line(
            LineKind.EARNING,
            code,
            Charge(earned.amounts[code], earning_basis(code, fulls, earned, rules)),
            rules,
        )
        for code in EARNING_CODES
    )


def _tds_basis(projection: TaxProjection, rules: Rules) -> dict[str, Json]:
    """TDS's basis: the tax still to deduct this year, spread over the months left."""
    tax_rules = rules.income_tax
    return line_basis(
        rate=None,
        base=max(projection.annual_tax - projection.tds_to_date, ZERO),
        cap=None,
        rounding=tax_rules.tds.rounding,
        source=tax_rules.source,
        section=tax_rules.tds.section,
        annual_tax=decimal_text(projection.annual_tax),
        tds_to_date=decimal_text(projection.tds_to_date),
        months_left=projection.months_left,
    )


def _payslip(  # noqa: PLR0913 - the parts of a payslip, by keyword after the person and month
    employee: EmployeeFacts,
    month: Period,
    summary: AttendanceSummary,
    latest: FullMonth,
    *,
    lines: tuple[tuple[Line, ...], tuple[Line, ...], tuple[Line, ...]],
    esi_eligible: bool,
    tax: TaxProjection,
    rules: Rules,
) -> Payslip:
    earnings, deductions, employer = lines
    gross = sum((line.amount for line in earnings), ZERO)
    total_deductions = sum((line.amount for line in deductions), ZERO)
    return Payslip(
        employee_id=employee.id,
        period=month,
        working_days=summary.working_days,
        eligible_days=summary.eligible_days,
        lop_days=summary.lop_days,
        paid_days=summary.paid_days,
        monthly_ctc=latest.monthly_ctc,
        earnings=earnings,
        deductions=deductions,
        employer=employer,
        gross=gross,
        total_deductions=total_deductions,
        net=gross - total_deductions,
        employer_total=sum((line.amount for line in employer), ZERO),
        esi_eligible=esi_eligible,
        tax=tax,
        rules_version=rules.version,
    )
