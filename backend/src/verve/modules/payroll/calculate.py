"""The pay engine's side of a compute: each person's payslip and anomalies, and the run's totals.

This is the only module of the compute job that calls the pay engine. It hands the engine each
person's month as the demo seed does, and returns the results as the payroll tables store them,
through the engine's `records`, so computed runs and seeded runs hold the same shapes:

- their pay revisions, clipped to the month (`split.pay_segments`), each split by its own salary
  structure, or by the default one when it names none;
- their month in days (`attendance.summarise_attendance`): their office's working dates, their
  attendance and approved leave, with no day from the compute date on counted as an absence;
- their year so far (`tax.tax_to_date`), from their payslips of final runs;
- their payslip (`payslip.compute_payslip`) and its checks (`anomalies.detect_anomalies`); the
  engine refuses some inputs (`PayrollInputError`), and that person then gets a `compute_error`
  anomaly and no payslip, while everyone else is paid;
- the run's totals (`summary.summarise_run`), per department by name and per payslip line.
"""

from collections.abc import Sequence
from typing import Final

from verve.modules.payroll.engine.anomalies import detect_anomalies
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.payslip import compute_payslip
from verve.modules.payroll.engine.records import (
    basis_record,
    component_records,
    department_records,
    tax_record,
)
from verve.modules.payroll.engine.split import pay_changed, pay_segments
from verve.modules.payroll.engine.statutory import contribution_period
from verve.modules.payroll.engine.summary import summarise_run
from verve.modules.payroll.engine.tax import EarlierPayslip, tax_to_date
from verve.modules.payroll.engine.types import (
    Anomaly,
    EmployeeFacts,
    Line,
    PayRevision,
    PayrollInputError,
    Payslip,
    Period,
    Structure,
)
from verve.modules.payroll.inputs import EarlierPay, Person, Revision, RunInputs
from verve.modules.payroll.models import AnomalyRule, AnomalySeverity, LineKind
from verve.modules.payroll.periods import Month
from verve.modules.payroll.results import (
    AnomalyResult,
    Calculator,
    ComputeDataError,
    LineResult,
    PayslipResult,
    PersonPay,
    TotalsResult,
)
from verve.modules.payroll.rules import Rules

NO_DEFAULT_STRUCTURE: Final = (
    "No salary structure is the default, so the pay revisions that name none cannot be split. "
    "Make a structure the default, then compute again."
)


def history_start(month: Month, rules: Rules) -> Month:
    """Return the first month whose final payslips a compute of `month` reads.

    The engine needs the financial year so far (taxable pay and TDS), last month's payslip, which
    the checks compare with, and the earlier months of the ESI contribution period.
    """
    period = _period(month)
    first, _ = contribution_period(period, rules)
    earliest = min(period.fy_first, period.previous(), first)
    return Month(earliest.year, earliest.month)


def prepare(inputs: RunInputs, rules: Rules) -> Calculator:
    """Return what pays the people of `inputs` under `rules`.

    Raises:
        ComputeDataError: If a pay revision names no structure and no structure is the default.
    """
    if inputs.default_structure is None and any(
        revision.structure_id is None
        for revisions in inputs.revisions.values()
        for revision in revisions
    ):
        raise ComputeDataError(NO_DEFAULT_STRUCTURE)
    return EngineCalculator(inputs, rules)


class EngineCalculator:
    """Pays one month's people with the pay engine, one person at a time.

    Args:
        inputs: The month's inputs.
        rules: The rules of the month's financial year.
    """

    def __init__(self, inputs: RunInputs, rules: Rules) -> None:
        self._inputs = inputs
        self._rules = rules
        self._period = _period(inputs.month)
        self._structures = {
            structure.id: Structure(
                structure.id,
                structure.name,
                structure.basic_pct,
                structure.hra_pct_of_basic,
                structure.employer_pf_in_ctc,
            )
            for structure in inputs.structures.values()
        }
        self._paid: list[Payslip] = []

    @property
    def rules_version(self) -> str:
        """The version of the rules it pays by."""
        return self._rules.version

    def pay(self, person: Person) -> PersonPay:
        """Return one person's payslip, as the tables store it, and their anomalies."""
        inputs, rules, period = self._inputs, self._rules, self._period
        facts = EmployeeFacts(
            person.id,
            person.department_id,
            person.state,
            person.join_date,
            person.exit_date,
            has_bank=person.bank_masked is not None,
        )
        days = summarise_attendance(
            period=period,
            as_of=inputs.as_of,
            join_date=person.join_date,
            exit_date=person.exit_date,
            working_dates=inputs.working_dates.get(person.location_id, ()),
            attendance=inputs.attendance.get(person.id, {}),
            unpaid_leave=inputs.unpaid_leave.get(person.id, {}),
            leave_dates=inputs.leave_dates.get(person.id, frozenset()),
            rules=rules,
        )
        so_far = tax_to_date(period, map(_earlier, inputs.earlier.get(person.id, ())), rules)
        revisions: tuple[PayRevision, ...] = ()
        payslip: Payslip | None = None
        structure: Structure | None = None
        error: PayrollInputError | None = None
        try:
            revisions = tuple(self._revision(item) for item in inputs.revisions.get(person.id, ()))
            segments = pay_segments(revisions, period)
            payslip = compute_payslip(facts, segments, period, days, rules, tax_to_date=so_far)
            # The engine pays nobody without a segment, so the last one is the month-end pay.
            structure = segments[-1].structure
        except PayrollInputError as refused:
            refused.employee_id = person.id
            error = refused
        anomalies = tuple(
            _anomaly(anomaly)
            for anomaly in detect_anomalies(
                payslip,
                error=error,
                previous=so_far.previous,
                comp_changed=pay_changed(revisions, period),
                attendance=days,
                has_bank=facts.has_bank,
                rules=rules,
            )
        )
        if payslip is None or structure is None:
            return PersonPay(None, anomalies)
        self._paid.append(payslip)
        return PersonPay(self._payslip(person, payslip, structure), anomalies)

    def totals(self) -> TotalsResult:
        """Return the totals of every payslip made so far, as the totals row stores them."""
        people = self._inputs.people
        summary = summarise_run(self._paid, {person.id: person.department_id for person in people})
        names = {person.department_id: person.department_name for person in people}
        return TotalsResult(
            employees=summary.employees,
            gross=summary.gross,
            deductions=summary.deductions,
            net=summary.net,
            employer=summary.employer,
            ctc=summary.ctc,
            lop_days=summary.lop_days,
            by_department=list(department_records(summary, names)),
            by_component=list(component_records(summary)),
        )

    def _revision(self, revision: Revision) -> PayRevision:
        """A pay revision as the engine takes it, with its structure or the default one."""
        structure_id = revision.structure_id
        if structure_id is None:
            default = self._inputs.default_structure
            structure_id = default.id if default is not None else None
        structure = self._structures.get(structure_id) if structure_id is not None else None
        if structure is None:
            raise PayrollInputError(
                "no-structure",
                f"The pay revision from {revision.effective_from} has no salary structure.",
            )
        return PayRevision(revision.effective_from, revision.annual_ctc, structure)

    def _payslip(self, person: Person, payslip: Payslip, structure: Structure) -> PayslipResult:
        return PayslipResult(
            person=person,
            structure=self._inputs.structures.get(structure.id),
            working_days=payslip.working_days,
            eligible_days=payslip.eligible_days,
            lop_days=payslip.lop_days,
            paid_days=payslip.paid_days,
            monthly_ctc=payslip.monthly_ctc,
            gross=payslip.gross,
            deductions=payslip.total_deductions,
            net=payslip.net,
            employer=payslip.employer_total,
            esi_eligible=payslip.esi_eligible,
            tax=tax_record(payslip.tax),
            lines=_lines((payslip.earnings, payslip.deductions, payslip.employer)),
        )


def _period(month: Month) -> Period:
    return Period(month.year, month.month)


def _earlier(pay: EarlierPay) -> EarlierPayslip:
    return EarlierPayslip(
        period=Period.parse(pay.period),
        gross=pay.gross,
        professional_tax=pay.professional_tax,
        tds=pay.tds,
        net=pay.net,
        esi_eligible=pay.esi_eligible,
    )


def _lines(groups: Sequence[Sequence[Line]]) -> tuple[LineResult, ...]:
    """Every line, each kind numbered from 1 in payslip order, its basis flattened to text."""
    return tuple(
        LineResult(
            kind=LineKind(line.kind.value),
            code=line.code.value,
            label=line.label,
            amount=line.amount,
            basis=basis_record(line.basis),
            sort_order=place,
        )
        for group in groups
        for place, line in enumerate(group, start=1)
    )


def _anomaly(anomaly: Anomaly) -> AnomalyResult:
    return AnomalyResult(
        employee_id=anomaly.employee_id,
        rule=AnomalyRule(anomaly.rule.value),
        severity=AnomalySeverity(anomaly.severity.value),
        details=dict(anomaly.details),
    )
