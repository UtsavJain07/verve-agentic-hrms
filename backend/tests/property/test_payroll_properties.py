"""The payroll engine's promises, over random months, people, pay and rules.

Months are drawn from the financial year 2026-27 with random holidays (sometimes every weekday),
people with random joining and leaving dates, attendance, unpaid and paid leave, one or two pay
revisions, salary structures and years so far. Rules start from the test fixture or the shipped
rules file and vary every choice a rules file leaves open (rounding steps and modes, the PF
ceilings and their dates, the PF cap, which wages ESI eligibility tests, the professional-tax
gross, which end of a slab holds a boundary, a state with no professional tax, whether it
reduces taxable pay, absence without leave), within what the loader accepts. The share of the
CTC basic pay must reach stays below every drawn structure's, and a structure is drawn only where
its basic pay, HRA and the employer's PF leave room for a special allowance, so no drawn pay is
refused.

The default profile runs a quick sample; `HYPOTHESIS_PROFILE=gate` runs a thousand of each.
"""

import itertools
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

from hypothesis import assume, given
from hypothesis import strategies as st

from verve.core.workdays import dates_between, is_weekend
from verve.modules.payroll.engine.anomalies import detect_anomalies
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.payslip import compute_payslip
from verve.modules.payroll.engine.split import pay_segments
from verve.modules.payroll.engine.statutory import (
    ceiling_on,
    ceiling_parts,
    contribution_period,
    pf_wage,
    wages_of,
)
from verve.modules.payroll.engine.summary import summarise_run
from verve.modules.payroll.engine.tax import EarlierPayslip, annual_tax, project_tax, tax_to_date
from verve.modules.payroll.engine.types import (
    AttendanceSummary,
    EmployeeFacts,
    LineCode,
    PayRevision,
    Payslip,
    Period,
    PreviousPayslip,
    Structure,
    TaxProjection,
    TaxToDate,
)
from verve.modules.payroll.rules import (
    Ceiling,
    Rounding,
    Rules,
    StateProfessionalTax,
    default_rules_dir,
    read_rules_file,
)
from verve.modules.time.models import AttendanceStatus

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
SHIPPED: Final = read_rules_file(default_rules_dir() / "FY2026-27.yaml")
MONTHS: Final = tuple(Period(2026, 4).shift(ahead) for ahead in range(12))
YEAR_DAYS: Final = tuple(dates_between(MONTHS[0].start, MONTHS[-1].end))
LONG_AGO: Final = date(2024, 1, 1)
STATES: Final = ("KA", "MH", "HR")
STEPS: Final = (Decimal("0.01"), Decimal(1), Decimal(10))
MODES: Final = st.sampled_from(["half_up", "half_even", "up", "down"])
ODD_DAYS: Final = st.sampled_from(
    [
        AttendanceStatus.ABSENT,
        AttendanceStatus.HALF_DAY,
        AttendanceStatus.NEEDS_REGULARISATION,
        AttendanceStatus.ON_LEAVE,
        None,
    ]
)
ZERO: Final = Decimal(0)
CENT: Final = Decimal("0.01")


@dataclass(frozen=True)
class Month:
    """One person's month, ready for the engine."""

    rules: Rules
    period: Period
    employee: EmployeeFacts
    revisions: tuple[PayRevision, ...]
    summary: AttendanceSummary
    tax_to_date: TaxToDate

    def payslip(self) -> Payslip:
        segments = pay_segments(self.revisions, self.period)
        return compute_payslip(
            self.employee,
            segments,
            self.period,
            self.summary,
            self.rules,
            tax_to_date=self.tax_to_date,
        )


@st.composite
def ceilings(draw: st.DrawFn, source: str) -> tuple[Ceiling, ...]:
    """One to three PF wage ceilings, the first from 1 April, the others on drawn days."""
    later = sorted(draw(st.sets(st.sampled_from(YEAR_DAYS[1:]), max_size=2)))
    return tuple(
        Ceiling.model_validate(
            {
                "from": day,
                "amount": draw(st.integers(min_value=5000, max_value=60000)),
                "source": source,
            }
        )
        for day in [YEAR_DAYS[0], *later]
    )


def state_variant(draw: st.DrawFn, state: StateProfessionalTax) -> StateProfessionalTax:
    """A state's professional tax with its boundary rule drawn, or sometimes not levied."""
    if draw(st.integers(min_value=0, max_value=5)) == 0:
        return state.model_copy(update={"levied": False, "includes": None, "slabs": ()})
    if not state.levied:
        return state
    return state.model_copy(update={"includes": draw(st.sampled_from(["from", "to"]))})


@st.composite
def rule_sets(draw: st.DrawFn, *, cap_for_all: bool | None = None) -> Rules:
    """The fixture's or the shipped rules with every open choice drawn, as the loader allows."""
    base = draw(st.sampled_from([RULES, SHIPPED]))
    earnings_step = draw(st.sampled_from(STEPS[:2]))
    coarser = st.sampled_from([step for step in STEPS if step >= earnings_step])

    def rounding(step: st.SearchStrategy[Decimal]) -> Rounding:
        return Rounding(step=draw(step), mode=draw(MODES))

    code_wages = base.code_wages.model_copy(
        update={"min_basic_share": draw(st.sampled_from([Decimal(0), Decimal("0.30")]))}
    )
    pf = base.pf.model_copy(
        update={
            "wages": draw(st.sampled_from([("BASIC",), ("BASIC", "HRA")])),
            "wage_ceiling": draw(
                st.one_of(st.just(base.pf.wage_ceiling), ceilings(base.pf.source))
            ),
            "cap_for_all": draw(st.booleans()) if cap_for_all is None else cap_for_all,
            "rounding": rounding(coarser),
        }
    )
    esi = base.esi.model_copy(
        update={
            "wages": draw(
                st.sampled_from([("BASIC",), ("BASIC", "HRA", "SPECIAL"), ("BASIC", "HRA")])
            ),
            "eligibility": draw(st.sampled_from(["contractual", "earned"])),
            "covered_to_period_end": draw(st.booleans()),
            "employee_rounding": rounding(st.sampled_from(STEPS[:2])),
            "employer_rounding": rounding(st.sampled_from(STEPS[:2])),
        }
    )
    professional_tax = base.professional_tax.model_copy(
        update={
            "basis": draw(st.sampled_from(["earned", "contractual"])),
            "rounding": rounding(st.sampled_from(STEPS[:2])),
            "states": {
                code: state_variant(draw, state)
                for code, state in base.professional_tax.states.items()
            },
        }
    )
    income_tax = base.income_tax.model_copy(
        update={
            "pt_deductible": draw(st.booleans()),
            "income_rounding": rounding(st.sampled_from(STEPS)),
            "tax_rounding": rounding(st.sampled_from(STEPS)),
            "tds": base.income_tax.tds.model_copy(
                update={"rounding": rounding(st.sampled_from(STEPS[:2]))}
            ),
        }
    )
    pay_rounding = base.rounding.model_copy(
        update={
            "earnings": Rounding(step=earnings_step, mode=draw(MODES)),
            "monthly_ctc": rounding(coarser),
        }
    )
    lop = base.lop.model_copy(update={"absent_without_leave": draw(st.booleans())})
    return base.model_copy(
        update={
            "code_wages": code_wages,
            "pf": pf,
            "esi": esi,
            "professional_tax": professional_tax,
            "income_tax": income_tax,
            "rounding": pay_rounding,
            "lop": lop,
        }
    )


STRUCTURES: Final = st.builds(
    Structure,
    id=st.just(uuid.UUID(int=1)),
    name=st.just("Drawn"),
    basic_pct=st.decimals(min_value="0.30", max_value="0.60", places=2),
    hra_pct_of_basic=st.decimals(min_value="0", max_value="0.50", places=2),
    employer_pf_in_ctc=st.booleans(),
)
# From 1,20,000 a year (inside the state insurance ceiling) to 3 crore (deep in the surcharge).
ANNUAL_CTC: Final = st.decimals(min_value=120000, max_value=30000000, places=2)
# Rounding moves basic pay, HRA and the employer's PF by a few rupees each: well under a percent
# of the lowest monthly CTC drawn (8,000, after a 20% cut from 1,20,000 a year).
SPARE: Final = Decimal("0.01")


def leaves_room(structure: Structure, rules: Rules) -> bool:
    """Whether a structure leaves a special allowance in every CTC, under `rules`.

    Basic pay, HRA and the employer's PF inside the CTC are shares of it, and the PF is at its
    largest when no ceiling caps it: its rate on the whole PF wage. Where those shares fill the
    CTC, the engine refuses the pay, as it should (`full_month`), at any amount. A rules file
    whose PF wage counts HRA does that to a structure with basic pay at 60% and HRA at half of
    it, so every draw of a structure goes through this check.
    """
    basic = structure.basic_pct
    hra = basic * structure.hra_pct_of_basic
    pf_wage_share = wages_of({LineCode.BASIC: basic, LineCode.HRA: hra}, rules.pf.wages)
    employer_pf = rules.pf.employer.rate * pf_wage_share if structure.employer_pf_in_ctc else ZERO
    return basic + hra + employer_pf <= 1 - SPARE


def working_dates(draw: st.DrawFn, period: Period) -> tuple[date, ...]:
    weekdays = [day for day in dates_between(period.start, period.end) if not is_weekend(day)]
    if draw(st.integers(min_value=0, max_value=19)) == 0:
        return ()
    holidays = draw(st.sets(st.sampled_from(weekdays), max_size=3))
    return tuple(day for day in weekdays if day not in holidays)


@st.composite
def months(draw: st.DrawFn, *, full: bool = False, cap_for_all: bool | None = None) -> Month:
    """A person's month; `full` gives a whole month at one pay, without loss of pay."""
    rules = draw(rule_sets(cap_for_all=cap_for_all))
    period = draw(st.sampled_from(MONTHS))
    days = list(dates_between(period.start, period.end))
    working = working_dates(draw, period)
    join = LONG_AGO if full else draw(st.sampled_from([LONG_AGO, *days]))
    exit_on = (
        None
        if full
        else draw(
            st.one_of(
                st.none(), st.sampled_from(days[days.index(join) :] if join in days else days)
            )
        )
    )
    after = [period.end + timedelta(days=1), period.end + timedelta(days=15)]
    as_of = period.end + timedelta(days=1) if full else draw(st.sampled_from(days + after))
    attendance: dict[date, AttendanceStatus] = {
        day: AttendanceStatus.PRESENT for day in working if day < as_of
    }
    unpaid: dict[date, Decimal] = {}
    leave: set[date] = set()
    if not full and working:
        for day, status in draw(
            st.dictionaries(st.sampled_from(working), ODD_DAYS, max_size=6)
        ).items():
            if status is None:
                attendance.pop(day, None)
            else:
                attendance[day] = status
        unpaid = draw(
            st.dictionaries(
                st.sampled_from(days), st.sampled_from([Decimal("0.5"), Decimal(1)]), max_size=6
            )
        )
        leave = draw(st.sets(st.sampled_from(days), max_size=4))
    summary = summarise_attendance(
        period=period,
        as_of=as_of,
        join_date=join,
        exit_date=exit_on,
        working_dates=working,
        attendance=attendance,
        unpaid_leave=unpaid,
        leave_dates=leave | set(unpaid),
        rules=rules,
    )
    annual = draw(ANNUAL_CTC)
    structures = STRUCTURES.filter(lambda structure: leaves_room(structure, rules))
    revisions = [PayRevision(join, annual, draw(structures))]
    later = [day for day in days if day > join]
    if not full and later and draw(st.booleans()):
        raise_by = draw(st.decimals(min_value="0.80", max_value="1.50", places=2))
        revisions.append(
            PayRevision(draw(st.sampled_from(later)), annual * raise_by, draw(structures))
        )
    months_before = period.fy_first.months_left(period) - 1
    paid_so_far = draw(st.decimals(min_value=0, max_value=annual * months_before / 12, places=2))
    previous = draw(
        st.one_of(
            st.none(),
            st.builds(
                PreviousPayslip,
                period=st.just(period.previous()),
                net=st.decimals(min_value=0, max_value=annual / 6, places=2),
                tds=st.decimals(min_value=0, max_value=annual / 24, places=2),
                esi_eligible=st.booleans(),
            ),
        )
    )
    tax_to_date = TaxToDate(
        taxable_paid=paid_so_far,
        tds_paid=draw(st.decimals(min_value=0, max_value=paid_so_far / 4, places=0)),
        previous=previous,
        esi_period_eligible=draw(st.sampled_from([None, True, False])),
    )
    employee = EmployeeFacts(
        id=uuid.UUID(int=draw(st.integers(min_value=1, max_value=2**64))),
        department_id=uuid.UUID(int=draw(st.integers(min_value=1, max_value=4))),
        state=draw(st.sampled_from(STATES)),
        join_date=join,
        exit_date=exit_on,
        has_bank=draw(st.booleans()),
    )
    return Month(rules, period, employee, tuple(revisions), summary, tax_to_date)


def total(amounts: Iterable[Decimal]) -> Decimal:
    return sum(amounts, ZERO)


@given(months())
def test_net_is_gross_less_deductions_and_every_total_adds_up(month: Month) -> None:
    payslip = month.payslip()

    assert payslip.gross == total(line.amount for line in payslip.earnings)
    assert payslip.total_deductions == total(line.amount for line in payslip.deductions)
    assert payslip.employer_total == total(line.amount for line in payslip.employer)
    assert payslip.net == payslip.gross - payslip.total_deductions


@given(months())
def test_nothing_is_negative_and_every_amount_is_to_the_paisa(month: Month) -> None:
    payslip = month.payslip()
    amounts = [line.amount for line in payslip.lines]
    totals = [payslip.gross, payslip.total_deductions, payslip.net, payslip.employer_total]

    assert all(amount >= ZERO for amount in [*amounts, *totals])
    assert all(amount == amount.quantize(CENT) for amount in [*amounts, *totals])


def day_weighted(period: Period, rules: Rules) -> Decimal:
    """The month's ceilings weighted by the calendar days each covers, not yet divided."""
    return total(part.ceiling * part.days for part in ceiling_parts(period, rules))


@given(months(cap_for_all=True))
def test_provident_fund_never_exceeds_its_rate_on_the_ceiling(month: Month) -> None:
    payslip = month.payslip()
    pf = month.rules.pf
    weighted = day_weighted(month.period, month.rules)
    days = month.period.end.day

    assert payslip.amount(LineCode.PF_EE) <= pf.rounding.apply(pf.employee_rate * weighted / days)
    assert payslip.amount(LineCode.PF_ER) <= pf.rounding.apply(pf.employer.rate * weighted / days)


@given(rule_sets(cap_for_all=True), st.sampled_from(MONTHS), st.decimals(0, 200000, places=2))
def test_the_capped_pf_wage_never_exceeds_the_day_weighted_ceiling(
    rules: Rules, period: Period, wage: Decimal
) -> None:
    capped = pf_wage(wage, period, rules)
    parts = ceiling_parts(period, rules)

    assert sum(part.days for part in parts) == period.end.day
    assert capped.cap is not None
    assert capped.base <= capped.cap
    assert capped.base <= wage
    # The cap is the ceilings weighted by their days. Both sides divide the same sum by the same
    # days; multiplying the quotient back would bring its last digit's rounding in.
    assert capped.cap == day_weighted(period, rules) / period.end.day


@given(months(full=True))
def test_a_full_month_without_loss_of_pay_splits_the_ctc_exactly(month: Month) -> None:
    payslip = month.payslip()
    (revision,) = month.revisions
    inside = payslip.amount(LineCode.PF_ER) if revision.structure.employer_pf_in_ctc else ZERO

    assert payslip.lop_days == ZERO
    assert payslip.monthly_ctc == month.rules.rounding.monthly_ctc.apply(revision.annual_ctc / 12)
    assert payslip.ctc == payslip.gross + inside == payslip.monthly_ctc


@given(st.lists(months(), min_size=1, max_size=3))
def test_a_run_s_flows_balance(drawn: list[Month]) -> None:
    payslips = [month.payslip() for month in drawn]
    departments = {month.employee.id: month.employee.department_id for month in drawn}
    summary = summarise_run(payslips, departments)
    on_top = total(
        line.amount for payslip in payslips for line in payslip.employer if not line.in_ctc
    )

    assert summary.gross == summary.deductions + summary.net
    assert summary.ctc + on_top == summary.gross + summary.employer
    assert summary.gross <= summary.ctc <= summary.gross + summary.employer
    assert summary.ctc == total(department.ctc for department in summary.by_department)
    assert all(line.in_ctc is False for payslip in payslips for line in payslip.deductions)


@given(months())
def test_paid_days_lie_within_eligible_days_within_working_days(month: Month) -> None:
    summary = month.summary

    assert ZERO <= summary.paid_days <= summary.eligible_days <= summary.working_days
    assert ZERO <= summary.lop_days <= summary.raw_lop_days


@given(months())
def test_computing_again_gives_the_same_results(month: Month) -> None:
    first, second = month.payslip(), month.payslip()

    def checked(payslip: Payslip) -> object:
        return detect_anomalies(
            payslip,
            error=None,
            previous=month.tax_to_date.previous,
            comp_changed=len(month.revisions) > 1,
            attendance=month.summary,
            has_bank=month.employee.has_bank,
            rules=month.rules,
        )

    departments = {month.employee.id: month.employee.department_id}

    assert first == second
    assert checked(first) == checked(second)
    assert summarise_run([first], departments) == summarise_run([second], departments)


def steady_year(
    rules: Rules, structure: Structure, annual: Decimal, state: str
) -> dict[Period, Payslip]:
    """A year at one pay with every working day present, each month after the ones before."""
    employee = EmployeeFacts(uuid.UUID(int=1), uuid.UUID(int=2), state, LONG_AGO, None, True)
    revisions = [PayRevision(LONG_AGO, annual, structure)]
    earlier: list[EarlierPayslip] = []
    payslips: dict[Period, Payslip] = {}
    for period in MONTHS:
        working = [day for day in dates_between(period.start, period.end) if not is_weekend(day)]
        summary = summarise_attendance(
            period=period,
            as_of=period.end + timedelta(days=1),
            join_date=LONG_AGO,
            exit_date=None,
            working_dates=working,
            attendance=dict.fromkeys(working, AttendanceStatus.PRESENT),
            unpaid_leave={},
            leave_dates=set(),
            rules=rules,
        )
        payslip = compute_payslip(
            employee,
            pay_segments(revisions, period),
            period,
            summary,
            rules,
            tax_to_date=tax_to_date(period, earlier, rules),
        )
        payslips[period] = payslip
        earlier.append(
            EarlierPayslip(
                period=period,
                gross=payslip.gross,
                professional_tax=payslip.amount(LineCode.PT),
                tds=payslip.amount(LineCode.TDS),
                net=payslip.net,
                esi_eligible=payslip.esi_eligible,
            )
        )
    return payslips


@given(rule_sets(), STRUCTURES, ANNUAL_CTC, st.sampled_from(STATES))
def test_a_steady_month_projects_the_year_as_the_month_before_it_did(
    rules: Rules, structure: Structure, annual: Decimal, state: str
) -> None:
    assume(leaves_room(structure, rules))
    # The months to come are projected under the rules in force on the month's last day, so the
    # month after a ceiling change finds the year as the month of the change projected it.
    payslips = steady_year(rules, structure, annual, state)

    for before, after in itertools.pairwise(MONTHS):
        parts = ceiling_parts(after, rules)
        unchanged = len(parts) == 1 and parts[0].ceiling == ceiling_on(before.end, rules).ceiling
        if unchanged or not rules.pf.cap_for_all:
            projected = payslips[before].tax.projected_income
            assert payslips[after].tax.projected_income == projected, after
            assert payslips[after].tax.annual_tax == payslips[before].tax.annual_tax, after


SALARIES: Final = st.decimals(min_value=0, max_value=30000000, places=2)
RISES: Final = st.decimals(min_value=0, max_value=200000, places=2)


@given(rule_sets(), SALARIES, RISES)
def test_annual_tax_never_falls_and_never_jumps_as_salary_rises(
    rules: Rules, salary: Decimal, rise: Decimal
) -> None:
    lower = annual_tax(salary, rules).annual_tax
    higher = annual_tax(salary + rise, rules).annual_tax
    # Tax and surcharge rise by at most the income above a threshold (marginal relief), cess
    # adds its rate, and rounding taxable income and tax adds at most a step of each.
    steps = rules.income_tax.income_rounding.step + rules.income_tax.tax_rounding.step
    slope = 1 + rules.income_tax.cess_rate

    assert lower <= higher <= lower + slope * (rise + steps) + steps


def before_cess(projection: TaxProjection) -> Decimal:
    return (
        projection.slab_tax - projection.rebate - projection.marginal_relief + projection.surcharge
    )


@given(rule_sets(), st.integers(min_value=1, max_value=100000), st.data())
def test_tax_just_above_a_threshold_exceeds_tax_at_it_by_at_most_the_income_above_it(
    rules: Rules, steps: int, data: st.DataObject
) -> None:
    tax = rules.income_tax
    starts = [band.from_ for band in tax.surcharge.bands[1:]]
    threshold = data.draw(st.sampled_from([tax.rebate.income_limit, *starts]))
    above = threshold + steps * tax.income_rounding.step

    def at(income: Decimal) -> Decimal:
        projection = annual_tax(income + tax.standard_deduction, rules)
        assert projection.taxable_income == income
        return before_cess(projection)

    assert at(threshold) <= at(above) <= at(threshold) + (above - threshold)


@given(rule_sets(), st.decimals(min_value=-100000, max_value=100000, places=2), RISES)
def test_annual_tax_is_continuous_across_the_rebate_limit(
    rules: Rules, offset: Decimal, rise: Decimal
) -> None:
    tax = rules.income_tax
    limit = tax.rebate.income_limit + tax.standard_deduction
    lower = annual_tax(limit + offset, rules).annual_tax
    higher = annual_tax(limit + offset + rise, rules).annual_tax
    steps = tax.income_rounding.step + tax.tax_rounding.step

    assert lower <= higher <= lower + (1 + tax.cess_rate) * (rise + steps) + steps


@given(
    rule_sets(),
    st.sampled_from(MONTHS),
    st.sampled_from(STATES),
    st.decimals(min_value=0, max_value=3000000, places=2),
    st.decimals(min_value=0, max_value=300000, places=2),
    RISES,
)
def test_tds_never_falls_as_taxable_pay_rises(
    rules: Rules, period: Period, state: str, contractual: Decimal, now: Decimal, rise: Decimal
) -> None:
    year_so_far = TaxToDate(Decimal("600000.00"), Decimal("30000.00"), None, None)

    def tds(taxable: Decimal) -> Decimal:
        projection = project_tax(
            month=period,
            taxable_this_month=taxable,
            contractual_gross=contractual,
            state=state,
            exit_date=None,
            tax_to_date=year_so_far,
            rules=rules,
        )
        return projection.tds

    assert tds(now) <= tds(now + rise)


@given(
    rule_sets(),
    STRUCTURES,
    st.decimals(min_value=150000, max_value=900000, places=2),
    st.dictionaries(
        st.sampled_from(YEAR_DAYS),
        st.decimals(min_value="0.70", max_value="1.40", places=2),
        max_size=4,
    ),
    st.sampled_from(STATES),
)
def test_state_insurance_cover_never_ends_inside_a_contribution_period(
    rules: Rules,
    structure: Structure,
    annual: Decimal,
    changes: dict[date, Decimal],
    state: str,
) -> None:
    assume(leaves_room(structure, rules))
    rules = rules.model_copy(
        update={"esi": rules.esi.model_copy(update={"covered_to_period_end": True})}
    )
    revisions = [PayRevision(LONG_AGO, annual, structure)] + [
        PayRevision(day, annual * factor, structure) for day, factor in changes.items()
    ]
    employee = EmployeeFacts(uuid.UUID(int=1), uuid.UUID(int=2), state, LONG_AGO, None, True)
    earlier: list[EarlierPayslip] = []
    for period in MONTHS:
        working = [day for day in dates_between(period.start, period.end) if not is_weekend(day)]
        summary = summarise_attendance(
            period=period,
            as_of=period.end + timedelta(days=1),
            join_date=LONG_AGO,
            exit_date=None,
            working_dates=working,
            attendance=dict.fromkeys(working, AttendanceStatus.PRESENT),
            unpaid_leave={},
            leave_dates=set(),
            rules=rules,
        )
        payslip = compute_payslip(
            employee,
            pay_segments(revisions, period),
            period,
            summary,
            rules,
            tax_to_date=tax_to_date(period, earlier, rules),
        )
        earlier.append(
            EarlierPayslip(
                period=period,
                gross=payslip.gross,
                professional_tax=payslip.amount(LineCode.PT),
                tds=payslip.amount(LineCode.TDS),
                net=payslip.net,
                esi_eligible=payslip.esi_eligible,
            )
        )
    covered = {item.period: item.esi_eligible for item in earlier}

    for period, eligible in covered.items():
        _, last = contribution_period(period, rules)
        if eligible:
            assert all(covered[later] for later in MONTHS if period < later <= last)
