"""Payroll rules as data: the schema of a financial year's rules file, its loader and its checks.

Each financial year has one file, such as `FY2026-27.yaml`, in a rules folder: the package's
`rules` folder unless `PAYROLL_RULES_DIR` names another. It holds every statutory number the
engine uses, and each statutory section cites an official source, so a new year needs a new file
and no code. The API and the worker load the folder at startup and refuse to start on an invalid
file; a missing or empty folder is an empty book. `verve payroll check-rules` lists every
problem, one line each. A run records the file's `rules_version`.

Numbers are quoted decimals (`"0.12"`) or integers (`15000`): the loader refuses YAML floats,
which cannot hold money exactly. Every problem names the file, the line and the field.

Sections of a rules file:
- `fy`, `effective_from`, `effective_to`: the financial year, April to March; it must match the
  file name.
- `currency`, `regime`, `disclaimer`: INR, the new tax regime, and the words payslips show.
- `sources`: the official sources, each with an id, a title, an https URL and the date it was
  checked. The statutory sections name one by id.
- `labels`: the wording of each payslip line code.
- `rounding`: how the monthly CTC (annual / 12) and the earned components are rounded.
- `code_wages`: the share of the CTC basic pay must reach. Provident fund and state insurance
  are charged on wages as the social-security code defines them; below that share the code
  would count allowances as wages too, which the engine does not work out, so it refuses the pay.
- `pf`: provident fund. `wages` lists the earnings that count as PF wages; `wage_ceiling` lists
  the monthly ceilings by the date each starts, and caps the wage for everyone when
  `cap_for_all` is true (a month whose ceiling changes is split by calendar days); then the
  employee's rate, the employer's rate (one `PF_ER` line, with an optional `split` recorded in
  the line's basis, and an optional `note` on what it covers) and the rounding of both.
- `esi`: employees' state insurance. `wages` lists the earnings that count; someone is covered
  in a month when the `eligibility` wages (the full-month wages of any pay in the month, or the
  month's earned wages) are at most `wage_ceiling`, and, with `covered_to_period_end`, for the
  rest of a contribution period they were covered in. `contribution_period_starts` are the
  months the periods begin. Each share has its rate and its rounding. The employer's share is
  outside the CTC.
- `professional_tax`: whether slabs look at `earned` or `contractual` gross, the rounding, and per
  state whether it is `levied`, which end of a slab a monthly gross on the boundary belongs to
  (`includes`), and the slabs: a monthly `amount` per band of gross, with a `february` amount
  where the state has one.
- `income_tax`: the standard deduction, the rounding of taxable income, the slabs, the rebate
  (income limit, maximum, marginal relief), the surcharge bands with their marginal relief, the
  cess rate, the rounding of the tax, whether professional tax reduces taxable salary
  (`pt_deductible`) and TDS (its provision and rounding).
- `lop`, `proration`: how loss of pay and proration count days.
- `anomalies`: the thresholds and severities of the checks on a computed month.

Slabs and bands run from `from` to `to`; the first starts at 0 and holds it, each next one
starts where the one before ends, and only the last is open-ended (no `to`). Income-tax slabs and
surcharge bands hold their `to` and not their `from`, as the statutes word them ("exceeds X but
does not exceed Y"); each state's professional-tax slabs say which end they hold.
"""

import hashlib
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Final, Literal

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    ValidationError,
)
from pydantic_core import ErrorDetails

from verve.modules.payroll.engine.money import (
    ROUNDING_STEPS,
    decimal_text,
    round_to,
    tax_on_slabs,
)
from verve.modules.payroll.engine.types import AnomalyRule, Json, LineCode, Severity

RULES_FILES: Final = "FY*.yaml"
# Patterns match whole texts (`fullmatch`), so a trailing line break never slips through.
FILE_NAME: Final = re.compile(r"FY(\d{4})-(\d{2})\.yaml")
# A quoted number: digits, then optionally a point and more digits; no exponent, no spaces.
DECIMAL_TEXT: Final = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?")
# YAML 1.1 also reads 0o17, 0x1f, 1_000 and 1:30 as integers; a rules file writes plain digits.
PLAIN_INTEGER: Final = re.compile(r"[-+]?(0|[1-9]\d*)")
ISO_DATE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
HTTPS_URL: Final = re.compile(r"https://[^\s/]+\.\S+")
APRIL: Final = 4
MARCH: Final = 3
LAST_DAY_OF_MARCH: Final = 31
YAML_TAG: Final = "tag:yaml.org,2002:"
TRUE_WORDS: Final = frozenset({"true", "yes", "on"})

type FieldPath = tuple[str | int, ...]


class RulesError(Exception):
    """A rules folder holds an invalid file; each problem names the file, the line and the field.

    Args:
        problems: The problems, one line each.
    """

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = tuple(problems)


def _to_decimal(value: object) -> object:
    """Read a number written as a quoted decimal or an integer; refuse anything else."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value)
    if isinstance(value, str) and DECIMAL_TEXT.fullmatch(value):
        return Decimal(value)
    raise ValueError('write a number as a quoted decimal such as "0.12", or as an integer')


def _rounding_step(value: Decimal) -> Decimal:
    if value not in ROUNDING_STEPS:
        raise ValueError("a rounding step is 0.01, 1 or 10")
    return value


def _https(value: str) -> str:
    if not HTTPS_URL.fullmatch(value):
        raise ValueError("a source needs an https URL")
    return value


def _matching(pattern: str, message: str) -> AfterValidator:
    """Refuse text that is not all of `pattern`, with `message`."""
    compiled = re.compile(pattern)

    def check(value: str) -> str:
        if not compiled.fullmatch(value):
            raise ValueError(message)
        return value

    return AfterValidator(check)


Rate = Annotated[Decimal, BeforeValidator(_to_decimal), Field(ge=0, le=1)]
Amount = Annotated[Decimal, BeforeValidator(_to_decimal), Field(ge=0)]
Positive = Annotated[Decimal, BeforeValidator(_to_decimal), Field(gt=0)]
Step = Annotated[Decimal, BeforeValidator(_to_decimal), AfterValidator(_rounding_step)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Name = Annotated[
    str,
    _matching(
        r"[a-z][a-z0-9_]{0,31}",
        "write an id in lowercase letters, digits and underscores, starting with a letter",
    ),
]
StateCode = Annotated[str, _matching(r"[A-Z]{2}", "a state is a two-letter code, such as KA")]
Url = Annotated[str, AfterValidator(_https)]
Month = Annotated[int, Strict(), Field(ge=1, le=12)]
EarningCode = Literal["BASIC", "HRA", "SPECIAL"]
RoundingMode = Literal["half_up", "half_even", "up", "down"]


class _Section(BaseModel):
    """A part of a rules file: immutable, and no field it does not define."""

    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True)


class Source(_Section):
    """An official source the rules cite.

    Attributes:
        id: How sections refer to it, such as `epf`.
        title: Its title.
        url: Where to read it, over https.
        checked_on: When the numbers were last checked against it.
    """

    id: Name
    title: Text
    url: Url
    checked_on: date


class Rounding(_Section):
    """How an amount is rounded.

    Attributes:
        step: The multiple to round to: 0.01 (the paisa), 1 (the rupee) or 10.
        mode: `half_up`, `half_even`, `up` (to the larger amount) or `down`.
    """

    step: Step
    mode: RoundingMode

    def apply(self, amount: Decimal) -> Decimal:
        """Return `amount` rounded by this rule, with two decimal places."""
        return round_to(amount, self.step, self.mode)

    def basis(self) -> dict[str, Json]:
        """Return the rule as JSON values, for a payslip line's basis."""
        return {"step": decimal_text(self.step), "mode": self.mode}


class PayRounding(_Section):
    """Rounding of the monthly CTC and of the earned components.

    Attributes:
        monthly_ctc: The annual CTC divided by 12.
        earnings: Each earned component (basic, house rent allowance, special allowance).
    """

    monthly_ctc: Rounding
    earnings: Rounding


class SplitPart(_Section):
    """A named part of the employer's provident-fund rate, such as the pension share.

    Attributes:
        name: Its name, such as `pension`.
        rate: Its share of the PF wage.
    """

    name: Name
    rate: Rate


class EmployerPf(_Section):
    """The employer's provident-fund contribution.

    Attributes:
        rate: The total rate on the PF wage.
        split: How that rate divides, if the payslip records it; the rates add up to `rate`.
        note: What the line's basis says about the contribution, such as what it covers.
    """

    rate: Rate
    split: tuple[SplitPart, ...] = ()
    note: Text | None = None


class Ceiling(_Section):
    """A monthly PF wage ceiling, from the day it starts until the next one does.

    Attributes:
        from_: The first day it applies (written `from`).
        amount: The ceiling.
        source: The source id of the notification that set it.
    """

    from_: date = Field(alias="from")
    amount: Positive
    source: Name


class ProvidentFund(_Section):
    """Provident fund.

    Attributes:
        source: The source id.
        wages: The earnings that count as PF wages, such as `[BASIC]`.
        wage_ceiling: The monthly wage ceilings, in date order; the first starts on the first
            day of the year. A month in which the ceiling changes spreads its PF wage evenly
            over its calendar days and caps each part at its own ceiling.
        cap_for_all: Whether contributions are on the PF wage up to the ceiling for everyone;
            when false, on the whole PF wage.
        employee_rate: The employee's rate.
        employer: The employer's contribution.
        rounding: Rounding of both contributions.
    """

    source: Name
    wages: tuple[EarningCode, ...]
    wage_ceiling: tuple[Ceiling, ...]
    cap_for_all: bool
    employee_rate: Rate
    employer: EmployerPf
    rounding: Rounding


class CodeWages(_Section):
    """Wages under the social-security code, on which provident fund and ESI are charged.

    Attributes:
        source: The source id.
        min_basic_share: The least share of the CTC that basic pay may be. PF and ESI wages are
            the earnings their sections list (basic pay); with basic below this share, the code
            would count allowances as wages too, which the engine does not work out, so it
            refuses that pay.
    """

    source: Name
    min_basic_share: Rate


class StateInsurance(_Section):
    """Employees' state insurance.

    Attributes:
        source: The source id.
        wages: The earnings that count as ESI wages.
        wage_ceiling: Someone is covered when their eligibility wages are at most this.
        eligibility: Whether coverage looks at `contractual` or `earned` wages.
        contribution_period_starts: The months contribution periods begin, such as `[4, 10]`;
            each runs to the month before the next begins.
        covered_to_period_end: Whether someone covered in a contribution period stays covered
            to its end, whatever their wages do.
        employee_rate: The employee's rate on ESI wages.
        employer_rate: The employer's rate on ESI wages; paid outside the CTC.
        employee_rounding: Rounding of the employee's share.
        employer_rounding: Rounding of the employer's share.
    """

    source: Name
    wages: tuple[EarningCode, ...]
    wage_ceiling: Amount
    eligibility: Literal["contractual", "earned"]
    contribution_period_starts: tuple[Month, ...]
    covered_to_period_end: bool
    employee_rate: Rate
    employer_rate: Rate
    employee_rounding: Rounding
    employer_rounding: Rounding


class PtSlab(_Section):
    """A band of monthly gross and the professional tax it pays.

    Attributes:
        from_: Where the band starts (written `from`), the top of the band before.
        to: Where the band ends; `None` for the last.
        amount: The monthly tax.
        february: The tax in February, where the state has a different February amount.
    """

    from_: Amount = Field(alias="from")
    to: Amount | None = None
    amount: Amount
    february: Amount | None = None


class StateProfessionalTax(_Section):
    """One state's professional tax.

    Attributes:
        source: The source id.
        levied: Whether the state taxes salaries; when it does not, payslips have no PT line.
        includes: Which end of a slab a gross on the boundary belongs to: `from` (a slab runs
            from `from` up to but not including `to`, as "X and above" words it) or `to` (above
            `from` up to and including `to`, as "exceeds X but does not exceed Y" does). The
            first slab also holds 0. Given exactly when the state levies the tax.
        slabs: The bands of monthly gross; given exactly when the state levies the tax.
    """

    source: Name
    levied: bool
    includes: Literal["from", "to"] | None = None
    slabs: tuple[PtSlab, ...] = ()


class ProfessionalTax(_Section):
    """Professional tax, by the state of a person's office.

    Attributes:
        basis: Whether the slabs look at the month's `earned` gross or the `contractual` one.
        rounding: Rounding of the amount.
        states: Each state's slabs, by two-letter code.
    """

    basis: Literal["earned", "contractual"]
    rounding: Rounding
    states: dict[StateCode, StateProfessionalTax]


class RateSlab(_Section):
    """A band of income taxed at one rate.

    Attributes:
        from_: Where the band starts (written `from`), the top of the band before; excluded,
            except 0 in the first band.
        to: The top of the band, included; `None` for the last.
        rate: The rate.
    """

    from_: Amount = Field(alias="from")
    to: Amount | None = None
    rate: Rate


class Rebate(_Section):
    """The rebate of tax at low incomes.

    Attributes:
        section: The provision that grants it, as payslips name it.
        income_limit: The highest taxable income that gets it.
        max_rebate: The most it takes off.
        marginal_relief: Whether, just above the limit, tax is capped at the income above it.
    """

    section: Text
    income_limit: Amount
    max_rebate: Amount
    marginal_relief: bool


class Surcharge(_Section):
    """The surcharge on the tax of high incomes.

    Attributes:
        marginal_relief: Whether tax and surcharge just above a band's start are capped at
            what they are at its start plus the income above it.
        bands: Bands of taxable income and their rate on the tax; empty for no surcharge.
    """

    marginal_relief: bool
    bands: tuple[RateSlab, ...]


class Tds(_Section):
    """Tax deducted at source from salary.

    Attributes:
        section: The provision, as payslips name it.
        rounding: Rounding of a month's deduction.
    """

    section: Text
    rounding: Rounding


class IncomeTax(_Section):
    """Income tax on salary under the new regime.

    Attributes:
        source: The source id.
        standard_deduction: Taken off the year's salary.
        income_rounding: Rounding of taxable income.
        slabs: The slabs of taxable income.
        rebate: The rebate at low incomes.
        surcharge: The surcharge at high incomes.
        cess_rate: The cess on tax plus surcharge.
        tax_rounding: Rounding of the year's tax.
        pt_deductible: Whether professional tax reduces taxable salary.
        tds: The monthly deduction.
    """

    source: Name
    standard_deduction: Amount
    income_rounding: Rounding
    slabs: tuple[RateSlab, ...]
    rebate: Rebate
    surcharge: Surcharge
    cess_rate: Rate
    tax_rounding: Rounding
    pt_deductible: bool
    tds: Tds


class LossOfPay(_Section):
    """How loss of pay is counted.

    Attributes:
        basis: Days counted are working days.
        absent_without_leave: Whether a past working day with no attendance (or an absent
            one) and no approved leave counts, besides approved unpaid leave.
    """

    basis: Literal["working_days"]
    absent_without_leave: bool


class Proration(_Section):
    """How pay is prorated.

    Attributes:
        basis: Pay is prorated over the month's working days.
        zero_working_days: In a month with no working day at the office, over calendar days,
            with no loss of pay.
    """

    basis: Literal["working_days"]
    zero_working_days: Literal["calendar_days"]


class Check(_Section):
    """A check with no threshold.

    Attributes:
        severity: How much it matters.
    """

    severity: Severity


class ThresholdCheck(Check):
    """A check that fires above a relative change.

    Attributes:
        threshold: The change, as a fraction, such as 0.20.
    """

    threshold: Positive


class DaysCheck(Check):
    """A check that fires above a number of days.

    Attributes:
        days: The days.
    """

    days: Positive


class AnomalyChecks(_Section):
    """The checks run on every computed month, with their thresholds and severities."""

    net_change: ThresholdCheck
    net_not_positive: Check
    lop_over: DaysCheck
    tds_jump: ThresholdCheck
    esi_flip: Check
    missing_bank: Check
    proration_mismatch: Check
    compute_error: Check

    def severity(self, rule: AnomalyRule) -> Severity:
        """Return the severity of `rule`."""
        check: Check = getattr(self, rule.value)
        return check.severity


class Rules(_Section):
    """A financial year's validated rules (see the module's description of each section).

    Attributes:
        fy: The financial year, such as `2026-27`.
        effective_from: 1 April of its first year.
        effective_to: 31 March of its second year.
        currency: Always `INR`.
        regime: Always `new`.
        disclaimer: What payslips say about the figures.
        sources: The official sources.
        labels: The wording of each payslip line, by code.
        rounding: Rounding of the monthly CTC and the earnings.
        code_wages: The share of the CTC basic pay must reach for PF and ESI wages.
        pf: Provident fund.
        esi: Employees' state insurance.
        professional_tax: Professional tax by state.
        income_tax: Income tax and TDS.
        lop: Counting loss of pay.
        proration: Prorating pay.
        anomalies: The checks on a computed month.
        version: `FY2026-27+` and the first 12 hex digits of the file's SHA-256, recorded on
            every run and payslip; worked out by the loader, never written in the file.
    """

    fy: Annotated[
        str, _matching(r"\d{4}-\d{2}", "write the year as in the file name, such as 2026-27")
    ]
    effective_from: date
    effective_to: date
    currency: Literal["INR"]
    regime: Literal["new"]
    disclaimer: Text
    sources: tuple[Source, ...]
    labels: dict[LineCode, Text]
    rounding: PayRounding
    code_wages: CodeWages
    pf: ProvidentFund
    esi: StateInsurance
    professional_tax: ProfessionalTax
    income_tax: IncomeTax
    lop: LossOfPay
    proration: Proration
    anomalies: AnomalyChecks
    version: Annotated[str, StringConstraints(pattern=r"^FY\d{4}-\d{2}\+[0-9a-f]{12}$")]


class RulesBook:
    """Every valid rules file of a folder, by financial year.

    Args:
        rules: The rules, one per financial year.
    """

    def __init__(self, rules: Iterable[Rules] = ()) -> None:
        self._by_fy = {item.fy: item for item in rules}

    def __repr__(self) -> str:
        return f"RulesBook(years={self.years})"

    def get(self, fy: str) -> Rules | None:
        """Return the rules of the financial year `fy`, such as `2026-27`; `None` if none."""
        return self._by_fy.get(fy)

    @property
    def years(self) -> tuple[str, ...]:
        """The financial years covered, in order."""
        return tuple(sorted(self._by_fy))


def default_rules_dir() -> Path:
    """Return the package's rules folder, which ships with the application."""
    return Path(__file__).resolve().parent / "rules"


def load_rules_dir(path: Path) -> RulesBook:
    """Load and validate every rules file (`FY*.yaml`) of a folder.

    Args:
        path: The folder.

    Returns:
        The rules by financial year; empty for an empty or missing folder.

    Raises:
        RulesError: If any file is invalid, or `path` is a file; it lists every problem.
    """
    rules, problems = _read_folder(path)
    if problems:
        raise RulesError(problems)
    return RulesBook(rules)


def check_rules_dir(path: Path) -> list[str]:
    """Return every problem of the rules files of a folder, one line each; `[]` if all valid.

    A missing or empty folder has no problem: it loads as an empty book.
    """
    return _read_folder(path)[1]


def read_rules_file(path: Path) -> Rules:
    """Load and validate one rules file.

    Raises:
        RulesError: If the file is invalid; it lists every problem.
    """
    rules, problems = _read_file(path)
    if rules is None:
        raise RulesError(problems)
    return rules


def _read_folder(path: Path) -> tuple[list[Rules], list[str]]:
    if not path.exists():
        return [], []
    if not path.is_dir():
        return [], [_one_line(f"{path}: is a file; give the folder that holds the rules files")]
    found: list[Rules] = []
    problems: list[str] = []
    for file in sorted(path.glob(RULES_FILES)):
        rules, file_problems = _read_file(file)
        problems.extend(file_problems)
        if rules is not None:
            found.append(rules)
    return found, problems


def _one_line(problem: str) -> str:
    """Return `problem` on one line: a name or a value from the file may hold a line break."""
    return " ".join(problem.splitlines())


@dataclass
class _Reader:
    """Turns a YAML node tree into plain values, noting each field's line and every problem."""

    file: str
    lines: dict[FieldPath, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    refused: set[FieldPath] = field(default_factory=set)
    seen: set[int] = field(default_factory=set)

    def report(self, at: FieldPath, message: str, *, line: int | None = None) -> None:
        """Note a problem with the field at `at`, on its line unless `line` says otherwise."""
        where = self.line_of(at) if line is None else line
        self.problems.append(f"{self.file}:{where}: {field_name(at)}: {message}")

    def refuse(self, at: FieldPath, message: str) -> None:
        """Note a value the reader cannot pass on; later checks of that field stay quiet."""
        self.report(at, message)
        self.refused.add(at)

    def covers(self, at: FieldPath) -> bool:
        """Whether a problem with the field at `at` was already noted for its value."""
        return any(at[: len(refused)] == refused for refused in self.refused)

    def line_of(self, at: FieldPath) -> int:
        """Return the line of the field at `at`, or of the nearest section holding it."""
        while at and at not in self.lines:
            at = at[:-1]
        return self.lines.get(at, 1)

    def build(self, node: yaml.Node, at: FieldPath) -> object:
        """Return the plain value of `node`, the field at `at`."""
        self.lines.setdefault(at, node.start_mark.line + 1)
        if id(node) in self.seen:
            self.refuse(at, "anchors and aliases are not allowed; write the value out")
            return None
        self.seen.add(id(node))
        if isinstance(node, yaml.MappingNode):
            return self._mapping(node, at)
        if isinstance(node, yaml.SequenceNode):
            return [self.build(item, (*at, index)) for index, item in enumerate(node.value)]
        return self._scalar(node, at)

    def _mapping(self, node: yaml.MappingNode, at: FieldPath) -> dict[str, object]:
        values: dict[str, object] = {}
        for key_node, value_node in node.value:
            line = key_node.start_mark.line + 1
            if not (isinstance(key_node, yaml.ScalarNode) and key_node.tag == f"{YAML_TAG}str"):
                shown = (
                    f"the key {key_node.value}"
                    if isinstance(key_node, yaml.ScalarNode)
                    else "a key"
                )
                self.report(at, f"{shown} is not a plain name", line=line)
                continue
            key = str(key_node.value)
            if key in values:
                self.report((*at, key), "appears twice", line=line)
                continue
            self.lines.setdefault((*at, key), line)
            values[key] = self.build(value_node, (*at, key))
        return values

    def _scalar(self, node: yaml.Node, at: FieldPath) -> object:
        text = str(node.value)
        kind = node.tag.removeprefix(YAML_TAG)
        if kind == "str":
            return text
        if kind == "int":
            if PLAIN_INTEGER.fullmatch(text):
                return int(text)
            self.refuse(at, f"write integers in plain digits, not {text}")
        elif kind == "float":
            self.refuse(
                at,
                f'write numbers as quoted decimals such as "{text}", or as integers; '
                f"YAML reads {text} as a float, which cannot hold money exactly",
            )
        elif kind == "bool":
            return text.lower() in TRUE_WORDS
        elif kind == "null":
            return None
        elif kind == "timestamp":
            return self._date(text, at)
        else:
            self.refuse(at, f"{text} is not a value a rules file can hold")
        return text

    def _date(self, text: str, at: FieldPath) -> object:
        if not ISO_DATE.fullmatch(text):
            self.refuse(at, f"write dates as YYYY-MM-DD, not {text}")
            return text
        try:
            return date.fromisoformat(text)
        except ValueError:
            self.refuse(at, f"{text} is not a date")
            return text


def field_name(at: FieldPath) -> str:
    """Return a field path as text, such as `income_tax.slabs[2].from`."""
    name = ""
    for part in at:
        name += f"[{part}]" if isinstance(part, int) else f".{part}" if name else str(part)
    return name or "(file)"


def _read_file(path: Path) -> tuple[Rules | None, list[str]]:
    """Read one rules file; return the rules (`None` if invalid) and its problems, one line each."""
    rules, problems = _validate_file(path)
    return rules, [_one_line(problem) for problem in problems]


def _validate_file(path: Path) -> tuple[Rules | None, list[str]]:
    name = FILE_NAME.fullmatch(path.name)
    if name is None or int(name[2]) != (int(name[1]) + 1) % 100:
        return None, [f"{path}: name a rules file after its year, such as FY2026-27.yaml"]
    parsed = _parse(path)
    if isinstance(parsed, str):
        return None, [parsed]
    raw, node = parsed
    reader = _Reader(str(path))
    data = reader.build(node, ())
    if not isinstance(data, dict):
        reader.report((), "a rules file holds sections such as fy, sources and pf")
        return None, reader.problems
    if "version" in data:
        reader.report(("version",), "is worked out from the file; leave it out")
    fy = f"{name[1]}-{name[2]}"
    version = f"FY{fy}+{hashlib.sha256(raw).hexdigest()[:12]}"
    try:
        rules = Rules.model_validate({**data, "version": version})
    except ValidationError as error:
        for item in error.errors():
            at = _error_path(item)
            if not reader.covers(at):
                reader.report(at, _error_message(item))
        return None, reader.problems
    for check in _checks(rules, fy):
        reader.report(*check)
    return (None if reader.problems else rules), reader.problems


def _parse(path: Path) -> tuple[bytes, yaml.Node] | str:
    """Return the file's bytes and YAML node tree, or the problem that stops reading it."""
    try:
        raw = path.read_bytes()
        node = yaml.compose(raw.decode("utf-8"), Loader=yaml.CSafeLoader)
    except OSError as error:
        return f"{path}: cannot be read ({error.strerror})"
    except UnicodeDecodeError:
        return f"{path}: is not UTF-8 text"
    except yaml.MarkedYAMLError as error:
        line = error.problem_mark.line + 1 if error.problem_mark else 1
        return f"{path}:{line}: not valid YAML: {error.problem}"
    except yaml.YAMLError as error:
        return f"{path}: not valid YAML: {' '.join(str(error).split())}"
    if node is None:
        return f"{path}:1: the file is empty"
    return raw, node


def _error_path(error: ErrorDetails) -> FieldPath:
    # A bad mapping key is reported as (..., key, "[key]"); the key itself is the field.
    return tuple(part for part in error["loc"] if part != "[key]")


def _error_message(error: ErrorDetails) -> str:
    if error["type"] == "missing":
        return "is required"
    if error["type"] == "extra_forbidden":
        return "is not a field of this section"
    return error["msg"].removeprefix("Value error, ")


def _checks(rules: Rules, fy: str) -> Iterator[tuple[FieldPath, str]]:
    """Yield the problems no single field shows: dates, sources, slabs and consistency."""
    yield from _check_year(rules, fy)
    yield from _check_sources(rules)
    yield from _check_labels(rules)
    yield from _check_rounding(rules)
    yield from _check_provident_fund(rules, fy)
    yield from _check_state_insurance(rules)
    yield from _check_professional_tax(rules)
    yield from _check_income_tax(rules)


def _year_dates(fy: str) -> tuple[date, date]:
    """Return the first and the last day of the financial year `fy`, such as `2026-27`."""
    first_year = int(fy[:4])
    return date(first_year, APRIL, 1), date(first_year + 1, MARCH, LAST_DAY_OF_MARCH)


def _check_year(rules: Rules, fy: str) -> Iterator[tuple[FieldPath, str]]:
    if rules.fy != fy:
        yield ("fy",), f"is {rules.fy} but the file name says {fy}"
    starts, ends = _year_dates(fy)
    if rules.effective_from != starts:
        yield ("effective_from",), f"must be {starts}, the first day of FY{fy}"
    if rules.effective_to != ends:
        yield ("effective_to",), f"must be {ends}, the last day of FY{fy}"


def _check_sources(rules: Rules) -> Iterator[tuple[FieldPath, str]]:
    known: set[str] = set()
    for index, source in enumerate(rules.sources):
        if source.id in known:
            yield ("sources", index, "id"), f"{source.id} appears twice"
        known.add(source.id)
    cited: list[tuple[FieldPath, str]] = [
        (("code_wages", "source"), rules.code_wages.source),
        (("pf", "source"), rules.pf.source),
        (("esi", "source"), rules.esi.source),
        (("income_tax", "source"), rules.income_tax.source),
    ]
    cited.extend(
        (("pf", "wage_ceiling", index, "source"), ceiling.source)
        for index, ceiling in enumerate(rules.pf.wage_ceiling)
    )
    cited.extend(
        (("professional_tax", "states", state, "source"), tax.source)
        for state, tax in rules.professional_tax.states.items()
    )
    for at, source_id in cited:
        if source_id not in known:
            yield at, f"names the source {source_id}, which sources does not list"


def _check_labels(rules: Rules) -> Iterator[tuple[FieldPath, str]]:
    missing = [code.value for code in LineCode if code not in rules.labels]
    if missing:
        yield ("labels",), f"needs a label for {', '.join(missing)}"


def _check_rounding(rules: Rules) -> Iterator[tuple[FieldPath, str]]:
    # A full month splits the CTC exactly only if the special allowance, which balances the
    # monthly CTC after basic, HRA and the employer's PF, already sits on the earnings' step.
    step = rules.rounding.earnings.step
    for at, other in (
        (("rounding", "monthly_ctc", "step"), rules.rounding.monthly_ctc.step),
        (("pf", "rounding", "step"), rules.pf.rounding.step),
    ):
        if step > other:
            yield (
                ("rounding", "earnings", "step"),
                f"must not be coarser than {field_name(at)} ({other}), or a full month "
                "could not split the CTC exactly",
            )


def _check_wages(at: FieldPath, wages: Sequence[str]) -> Iterator[tuple[FieldPath, str]]:
    if not wages:
        yield at, "needs at least one earning code"
    if len(set(wages)) != len(wages):
        yield at, "lists an earning code twice"


def _check_provident_fund(rules: Rules, fy: str) -> Iterator[tuple[FieldPath, str]]:
    pf = rules.pf
    yield from _check_wages(("pf", "wages"), pf.wages)
    if "SPECIAL" in pf.wages:
        yield (
            ("pf", "wages"),
            "cannot include SPECIAL: the special allowance is what the CTC leaves after the "
            "employer's provident fund, so it cannot also decide that contribution",
        )
    yield from _check_ceilings(pf.wage_ceiling, fy)
    split = pf.employer.split
    if not split:
        return
    at: FieldPath = ("pf", "employer", "split")
    if len(split) == 1:
        yield at, "needs two parts or more, or none"
    if len({part.name for part in split}) != len(split):
        yield at, "names a part twice"
    total = sum((part.rate for part in split), Decimal(0))
    if total != pf.employer.rate:
        yield at, f"rates add up to {total}, not the employer's rate {pf.employer.rate}"


def _check_ceilings(ceilings: Sequence[Ceiling], fy: str) -> Iterator[tuple[FieldPath, str]]:
    """Check the PF wage ceilings start on the year's first day, in order, inside the year."""
    at: FieldPath = ("pf", "wage_ceiling")
    if not ceilings:
        yield at, "needs at least one ceiling"
    starts, ends = _year_dates(fy)
    for index, ceiling in enumerate(ceilings):
        day = ceiling.from_
        if index == 0 and day != starts:
            yield (*at, 0, "from"), f"must be {starts}: the first ceiling starts with the year"
        elif index and day <= ceilings[index - 1].from_:
            yield (
                (*at, index, "from"),
                f"must be after {ceilings[index - 1].from_}, when the ceiling before starts",
            )
        elif not starts <= day <= ends:
            yield (*at, index, "from"), f"must fall inside FY{fy}, {starts} to {ends}"


def _check_state_insurance(rules: Rules) -> Iterator[tuple[FieldPath, str]]:
    esi = rules.esi
    yield from _check_wages(("esi", "wages"), esi.wages)
    starts = esi.contribution_period_starts
    if not starts:
        yield ("esi", "contribution_period_starts"), "needs at least one month"
    if len(set(starts)) != len(starts):
        yield ("esi", "contribution_period_starts"), "lists a month twice"


def _check_professional_tax(rules: Rules) -> Iterator[tuple[FieldPath, str]]:
    states = rules.professional_tax.states
    if not states:
        yield ("professional_tax", "states"), "needs at least one state"
    for state, tax in states.items():
        within: FieldPath = ("professional_tax", "states", state)
        if not tax.levied:
            if tax.includes is not None:
                yield (*within, "includes"), "leave it out: the state levies no professional tax"
            if tax.slabs:
                yield (*within, "slabs"), "leave them out: the state levies no professional tax"
            continue
        if tax.includes is None:
            yield (
                (*within, "includes"),
                "is required where the state levies professional tax: from or to",
            )
        at: FieldPath = (*within, "slabs")
        yield from _check_bands(at, tax.slabs, [slab.amount for slab in tax.slabs], "amount")
        for index, slab in enumerate(tax.slabs):
            if slab.february is not None and slab.february == slab.amount:
                yield (
                    (*at, index, "february"),
                    "repeats the monthly amount; give one only where February differs",
                )


def _check_income_tax(rules: Rules) -> Iterator[tuple[FieldPath, str]]:
    tax = rules.income_tax
    yield from _check_bands(
        ("income_tax", "slabs"), tax.slabs, [slab.rate for slab in tax.slabs], "rate"
    )
    bands = tax.surcharge.bands
    if bands:
        yield from _check_bands(
            ("income_tax", "surcharge", "bands"), bands, [band.rate for band in bands], "rate"
        )
    rebate = tax.rebate
    at_limit = tax_on_slabs(rebate.income_limit, tax.slabs)
    if rebate.marginal_relief and rebate.max_rebate < at_limit:
        yield (
            ("income_tax", "rebate", "max_rebate"),
            f"must be at least {at_limit}, the slab tax at the income limit, or tax would "
            "fall just above the limit",
        )


def _check_bands(
    at: FieldPath, bands: Sequence[PtSlab | RateSlab], levels: Sequence[Decimal], level: str
) -> Iterator[tuple[FieldPath, str]]:
    """Check slabs start at 0, leave no gap, end open, and never step down in `level`."""
    if not bands:
        yield at, "needs at least one slab"
        return
    if bands[0].from_ != 0:
        yield (*at, 0, "from"), "the first slab starts at 0"
    last = len(bands) - 1
    for index, band in enumerate(bands):
        if band.to is None and index < last:
            yield (*at, index, "to"), "only the last slab may be open-ended"
        if band.to is not None and index == last:
            yield (*at, index, "to"), "the last slab is open-ended: leave out to"
        if band.to is not None and band.to <= band.from_:
            yield (*at, index, "to"), "must be above from"
        before = bands[index - 1] if index else None
        if before is not None and before.to is not None and band.from_ != before.to:
            yield (
                (*at, index, "from"),
                f"must be {before.to}, where the slab before ends: slabs leave no gap and "
                "do not overlap",
            )
        if index and levels[index] < levels[index - 1]:
            yield (
                (*at, index, level),
                f"must not be lower than the slab before's ({levels[index - 1]})",
            )
