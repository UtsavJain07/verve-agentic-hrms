"""Payroll rules files: the loader, every check, the version, and the folder interface."""

import hashlib
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError

from verve.modules.payroll.engine.types import AnomalyRule, LineCode, Severity
from verve.modules.payroll.rules import (
    Rounding,
    RulesBook,
    RulesError,
    SplitPart,
    check_rules_dir,
    default_rules_dir,
    field_name,
    load_rules_dir,
    read_rules_file,
)

FIXTURES: Final = Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules"
VALID: Final = FIXTURES / "FY2026-27.yaml"
VALID_TEXT: Final = VALID.read_text()
BROKEN: Final = FIXTURES / "broken"
FILE: Final = "FY2026-27.yaml"
MARK: Final = "# broken here"

# Each broken fixture is the valid file with one change; the line marked "broken here" is the
# one its single problem names.
BROKEN_CASES: Final = {
    "alias": (
        "esi.employer_rounding",
        "anchors and aliases are not allowed; write the value out",
    ),
    "ceiling-first-date": (
        "pf.wage_ceiling[0].from",
        "must be 2026-04-01: the first ceiling starts with the year",
    ),
    "ceiling-not-positive": ("pf.wage_ceiling[0].amount", "Input should be greater than 0"),
    "ceiling-order": (
        "pf.wage_ceiling[2].from",
        "must be after 2026-10-01, when the ceiling before starts",
    ),
    "ceiling-outside-year": (
        "pf.wage_ceiling[1].from",
        "must fall inside FY2026-27, 2026-04-01 to 2027-03-31",
    ),
    "ceiling-source": (
        "pf.wage_ceiling[0].source",
        "names the source fixture_ceiling, which sources does not list",
    ),
    "ceilings-empty": ("pf.wage_ceiling", "needs at least one ceiling"),
    "code-wages-share": (
        "code_wages.min_basic_share",
        "Input should be less than or equal to 1",
    ),
    "currency": ("currency", "Input should be 'INR'"),
    "date-with-time": (
        "sources[0].checked_on",
        "write dates as YYYY-MM-DD, not 2026-12-10 09:30:00",
    ),
    "earnings-step": (
        "rounding.earnings.step",
        "must not be coarser than rounding.monthly_ctc.step (0.01), or a full month could not "
        "split the CTC exactly",
    ),
    "effective-from": ("effective_from", "must be 2026-04-01, the first day of FY2026-27"),
    "effective-to": ("effective_to", "must be 2027-03-31, the last day of FY2026-27"),
    "esi-periods-empty": ("esi.contribution_period_starts", "needs at least one month"),
    "esi-periods-twice": ("esi.contribution_period_starts", "lists a month twice"),
    "float-literal": (
        "pf.employee_rate",
        'write numbers as quoted decimals such as "0.10", or as integers; YAML reads 0.10 as a '
        "float, which cannot hold money exactly",
    ),
    "fy-mismatch": ("fy", "is 2025-26 but the file name says 2026-27"),
    "integer-format": (
        "income_tax.standard_deduction",
        "write integers in plain digits, not 0x9C40",
    ),
    "key-not-plain": ("labels", "the key 1 is not a plain name"),
    "label-missing": ("labels", "needs a label for ESI_ER"),
    "missing-field": ("income_tax.cess_rate", "is required"),
    "missing-source": ("pf.source", "names the source fixture_epf, which sources does not list"),
    "month-out-of-range": (
        "esi.contribution_period_starts[1]",
        "Input should be less than or equal to 12",
    ),
    "negative-amount": ("esi.wage_ceiling", "Input should be greater than or equal to 0"),
    "number-format": (
        "income_tax.rebate.max_rebate",
        'write a number as a quoted decimal such as "0.12", or as an integer',
    ),
    "pf-split-name-twice": ("pf.employer.split", "names a part twice"),
    "pf-split-one-part": ("pf.employer.split", "needs two parts or more, or none"),
    "pf-split-sum": ("pf.employer.split", "rates add up to 0.11, not the employer's rate 0.10"),
    "pf-wages-empty": ("pf.wages", "needs at least one earning code"),
    "pf-wages-special": (
        "pf.wages",
        "cannot include SPECIAL: the special allowance is what the CTC leaves after the "
        "employer's provident fund, so it cannot also decide that contribution",
    ),
    "pf-wages-twice": ("pf.wages", "lists an earning code twice"),
    "pt-amount-down": (
        "professional_tax.states.MH.slabs[2].amount",
        "must not be lower than the slab before's (100)",
    ),
    "pt-february-repeats": (
        "professional_tax.states.KA.slabs[1].february",
        "repeats the monthly amount; give one only where February differs",
    ),
    "pt-includes-missing": (
        "professional_tax.states.MH.includes",
        "is required where the state levies professional tax: from or to",
    ),
    "pt-includes-unknown": (
        "professional_tax.states.KA.includes",
        "Input should be 'from' or 'to'",
    ),
    "pt-levied-without-slabs": ("professional_tax.states.KA.slabs", "needs at least one slab"),
    "pt-no-states": ("professional_tax.states", "needs at least one state"),
    "pt-not-levied-with-slabs": (
        "professional_tax.states.HR.slabs",
        "leave them out: the state levies no professional tax",
    ),
    "rate-above-one": ("esi.employee_rate", "Input should be less than or equal to 1"),
    "rebate-too-small": (
        "income_tax.rebate.max_rebate",
        "must be at least 50000.00, the slab tax at the income limit, or tax would fall just "
        "above the limit",
    ),
    "rounding-step": ("income_tax.tax_rounding.step", "a rounding step is 0.01, 1 or 10"),
    "section-without-source": ("esi.source", "is required"),
    "slab-empty-band": ("professional_tax.states.MH.slabs[1].to", "must be above from"),
    "slab-first-not-zero": (
        "professional_tax.states.HR.slabs[0].from",
        "the first slab starts at 0",
    ),
    "slab-gap": (
        "income_tax.slabs[2].from",
        "must be 1000000, where the slab before ends: slabs leave no gap and do not overlap",
    ),
    "slab-last-closed": ("income_tax.slabs[3].to", "the last slab is open-ended: leave out to"),
    "slab-open-in-middle": ("income_tax.slabs[1].to", "only the last slab may be open-ended"),
    "slab-rate-down": (
        "income_tax.slabs[3].rate",
        "must not be lower than the slab before's (0.20)",
    ),
    "slabs-empty": ("income_tax.slabs", "needs at least one slab"),
    "source-id-twice": ("sources[7].id", "fixture_pf appears twice"),
    "source-not-https": ("sources[0].url", "a source needs an https URL"),
    "source-without-date": ("sources[1].checked_on", "is required"),
    "state-code": ("professional_tax.states.Hr", "a state is a two-letter code, such as KA"),
    "surcharge-gap": (
        "income_tax.surcharge.bands[1].from",
        "must be 4000000, where the slab before ends: slabs leave no gap and do not overlap",
    ),
    "tagged-value": ("disclaimer", "VGVzdCBmaXh0dXJl is not a value a rules file can hold"),
    "threshold-not-positive": (
        "anomalies.net_change.threshold",
        "Input should be greater than 0",
    ),
    "unknown-field": ("pf.admin_rate", "is not a field of this section"),
    "unknown-rounding-mode": (
        "pf.rounding.mode",
        "Input should be 'half_up', 'half_even', 'up' or 'down'",
    ),
    "version-key": ("version", "is worked out from the file; leave it out"),
}
# The cases the release gate names: they must stop the API and the worker at startup.
STARTUP_CASES: Final = ("float-literal", "slab-gap", "missing-source", "unknown-rounding-mode")


def marked_line(file: Path) -> int:
    lines = [n for n, text in enumerate(file.read_text().splitlines(), start=1) if MARK in text]
    assert len(lines) == 1, file
    return lines[0]


def line_of(text: str, needle: str, occurrence: int = 1) -> int:
    """The line number of the `occurrence`th line of `text` that holds `needle`."""
    found = [n for n, line in enumerate(text.splitlines(), start=1) if needle in line]
    return found[occurrence - 1]


def folder_with(tmp_path: Path, text: str | bytes, name: str = FILE) -> Path:
    folder = tmp_path / "rules"
    folder.mkdir()
    target = folder / name
    if isinstance(text, bytes):
        target.write_bytes(text)
    else:
        target.write_text(text)
    return folder


def edited(old: str, new: str) -> str:
    assert VALID_TEXT.count(old) == 1, old
    return VALID_TEXT.replace(old, new)


# The valid fixture


def test_the_fixture_loads_as_its_year_with_a_version_from_its_bytes() -> None:
    book = load_rules_dir(FIXTURES)
    rules = book.get("2026-27")

    assert book.years == ("2026-27",)
    assert rules is not None
    digest = hashlib.sha256(VALID.read_bytes()).hexdigest()[:12]
    assert rules.version == f"FY2026-27+{digest}"
    assert check_rules_dir(FIXTURES) == []


def test_the_fixture_covers_the_seeded_offices_states_and_labels_every_line() -> None:
    rules = read_rules_file(VALID)

    assert set(rules.professional_tax.states) == {"KA", "MH", "HR"}
    assert set(rules.labels) == set(LineCode)
    assert rules.labels[LineCode.PF_ER] == "Employer's provident fund"


def test_numbers_are_exact_decimals() -> None:
    rules = read_rules_file(VALID)

    assert rules.pf.employee_rate == Decimal("0.10")
    assert rules.pf.wage_ceiling[0].amount == Decimal("20000.00")
    assert rules.pf.wage_ceiling[0].from_ == date(2026, 4, 1)
    assert rules.income_tax.slabs[1].from_ == Decimal(500000)
    assert rules.income_tax.slabs[-1].to is None
    assert rules.professional_tax.states["MH"].slabs[2].february == Decimal(400)
    assert rules.professional_tax.states["KA"].slabs[1].february is None


def test_the_rules_are_immutable() -> None:
    rules = read_rules_file(VALID)

    with pytest.raises(ValidationError):
        rules.fy = "2027-28"


def test_the_version_follows_every_byte_and_nothing_else(tmp_path: Path) -> None:
    again = read_rules_file(VALID)
    commented = folder_with(tmp_path, VALID_TEXT + "# One more comment.\n")

    changed = read_rules_file(commented / FILE)

    assert again.version == read_rules_file(VALID).version
    assert changed.version != again.version
    assert changed.version.startswith("FY2026-27+")
    assert changed.model_dump(exclude={"version"}) == again.model_dump(exclude={"version"})


def test_yes_and_off_read_as_true_and_false(tmp_path: Path) -> None:
    text = edited("  cap_for_all: true", "  cap_for_all: yes").replace(
        "  pt_deductible: false", "  pt_deductible: off"
    )

    rules = read_rules_file(folder_with(tmp_path, text) / FILE)

    assert rules.pf.cap_for_all is True
    assert rules.income_tax.pt_deductible is False


# Broken fixtures


def test_every_broken_fixture_has_a_case() -> None:
    assert sorted(path.name for path in BROKEN.iterdir()) == sorted(BROKEN_CASES)


@pytest.mark.parametrize("case", sorted(BROKEN_CASES))
def test_a_broken_fixture_gives_one_problem_naming_its_file_line_and_field(case: str) -> None:
    folder = BROKEN / case
    file = folder / FILE
    field, message = BROKEN_CASES[case]
    expected = f"{file}:{marked_line(file)}: {field}: {message}"

    assert check_rules_dir(folder) == [expected]
    with pytest.raises(RulesError) as raised:
        load_rules_dir(folder)
    assert raised.value.problems == (expected,)


@pytest.mark.parametrize("case", STARTUP_CASES)
def test_loading_a_folder_with_a_gate_case_raises_naming_the_file_and_the_field(case: str) -> None:
    field, _ = BROKEN_CASES[case]

    with pytest.raises(RulesError) as raised:
        load_rules_dir(BROKEN / case)

    assert str(BROKEN / case / FILE) in str(raised.value)
    assert f": {field}: " in str(raised.value)


# Problems only a file on disk shows


def test_a_key_given_twice_is_named_at_its_second_line(tmp_path: Path) -> None:
    text = edited("  cap_for_all: true\n", "  cap_for_all: true\n  cap_for_all: false\n")
    folder = folder_with(tmp_path, text)
    line = line_of(text, "cap_for_all", occurrence=2)

    assert check_rules_dir(folder) == [f"{folder / FILE}:{line}: pf.cap_for_all: appears twice"]


def test_a_date_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    text = edited("effective_to: 2027-03-31", "effective_to: 2027-02-30")
    folder = folder_with(tmp_path, text)
    line = line_of(text, "effective_to")

    assert check_rules_dir(folder) == [
        f"{folder / FILE}:{line}: effective_to: 2027-02-30 is not a date"
    ]


def test_a_float_inside_a_list_gives_one_problem(tmp_path: Path) -> None:
    text = edited(
        "  contribution_period_starts: [4, 10]", "  contribution_period_starts: [4, 10.0]"
    )
    folder = folder_with(tmp_path, text)
    line = line_of(text, "contribution_period_starts")

    assert check_rules_dir(folder) == [
        f"{folder / FILE}:{line}: esi.contribution_period_starts[1]: write numbers as quoted "
        'decimals such as "10.0", or as integers; YAML reads 10.0 as a float, which cannot hold '
        "money exactly"
    ]


def test_a_key_that_is_a_list_is_refused(tmp_path: Path) -> None:
    folder = folder_with(tmp_path, VALID_TEXT + "? [a, b]\n: c\n")
    line = len(VALID_TEXT.splitlines()) + 1

    assert check_rules_dir(folder) == [f"{folder / FILE}:{line}: (file): a key is not a plain name"]


def test_a_value_of_another_yaml_type_is_refused(tmp_path: Path) -> None:
    line = next(text for text in VALID_TEXT.splitlines() if text.startswith("disclaimer:"))
    folder = folder_with(tmp_path, edited(line, "disclaimer: !!binary aGVsbG8="))

    assert check_rules_dir(folder) == [
        f"{folder / FILE}:{line_of(VALID_TEXT, 'disclaimer:')}: disclaimer: aGVsbG8= is not a "
        "value a rules file can hold"
    ]


def test_professional_tax_needs_a_state(tmp_path: Path) -> None:
    start = VALID_TEXT.index("  states:\n", VALID_TEXT.index("professional_tax:"))
    end = VALID_TEXT.index("income_tax:")
    folder = folder_with(tmp_path, VALID_TEXT[:start] + "  states: {}\n\n" + VALID_TEXT[end:])
    line = VALID_TEXT[:start].count("\n") + 1

    assert check_rules_dir(folder) == [
        f"{folder / FILE}:{line}: professional_tax.states: needs at least one state"
    ]


def test_a_null_reads_as_no_value(tmp_path: Path) -> None:
    text = edited('    rate: "0.10"\n    split:', '    rate: "0.10"\n    note: null\n    split:')
    folder = folder_with(tmp_path, text)

    assert check_rules_dir(folder) == []
    assert read_rules_file(folder / FILE).pf.employer.note is None


def test_a_state_without_professional_tax_says_nothing_of_its_slabs(tmp_path: Path) -> None:
    hr = (
        "    HR:\n      source: fixture_pt_hr\n      levied: true\n      includes: to\n"
        '      slabs:\n        - {from: "0", to: "40000", amount: "0"}\n'
        '        - {from: "40000", amount: "50"}\n'
    )
    not_levied = "    HR:\n      source: fixture_pt_hr\n      levied: false\n      includes: to\n"
    folder = folder_with(tmp_path, edited(hr, not_levied))
    line = line_of(VALID_TEXT, "includes: to", 3)

    assert check_rules_dir(folder) == [
        f"{folder / FILE}:{line}: professional_tax.states.HR.includes: leave it out: the state "
        "levies no professional tax"
    ]


def test_invalid_yaml_is_reported_with_its_line(tmp_path: Path) -> None:
    text = edited("labels:\n", "labels: [\n")
    folder = folder_with(tmp_path, text)

    (problem,) = check_rules_dir(folder)

    assert problem.startswith(f"{folder / FILE}:")
    assert "not valid YAML" in problem


def test_a_name_with_a_line_break_is_reported_on_one_line(tmp_path: Path) -> None:
    folder = folder_with(tmp_path, VALID_TEXT + '"odd\\nkey": 1\n')
    line = len(VALID_TEXT.splitlines()) + 1

    assert check_rules_dir(folder) == [
        f"{folder / FILE}:{line}: odd key: is not a field of this section"
    ]


def test_a_control_character_is_reported_on_one_line(tmp_path: Path) -> None:
    folder = folder_with(tmp_path, b"fy: \x07\n")

    (problem,) = check_rules_dir(folder)

    assert problem.startswith(f"{folder / FILE}: not valid YAML: unacceptable character #x0007")
    assert "\n" not in problem


@pytest.mark.parametrize("text", ["", "# Only a comment.\n"])
def test_an_empty_file_is_refused(tmp_path: Path, text: str) -> None:
    folder = folder_with(tmp_path, text)

    assert check_rules_dir(folder) == [f"{folder / FILE}:1: the file is empty"]


def test_a_file_that_is_not_utf8_is_refused(tmp_path: Path) -> None:
    folder = folder_with(tmp_path, b"fy: \xff\n")

    assert check_rules_dir(folder) == [f"{folder / FILE}: is not UTF-8 text"]


def test_a_file_that_is_not_a_mapping_is_refused(tmp_path: Path) -> None:
    folder = folder_with(tmp_path, "- fy\n- pf\n")

    assert check_rules_dir(folder) == [
        f"{folder / FILE}:1: (file): a rules file holds sections such as fy, sources and pf"
    ]


def test_a_file_that_cannot_be_read_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "rules"
    (folder / FILE).mkdir(parents=True)

    (problem,) = check_rules_dir(folder)

    assert problem.startswith(f"{folder / FILE}: cannot be read (")


@pytest.mark.parametrize("name", ["FY2026.yaml", "FY2026-28.yaml", "FY2026-27-draft.yaml"])
def test_a_file_named_for_no_year_is_refused(tmp_path: Path, name: str) -> None:
    folder = folder_with(tmp_path, VALID_TEXT, name=name)

    assert check_rules_dir(folder) == [
        f"{folder / name}: name a rules file after its year, such as FY2026-27.yaml"
    ]


def test_a_file_named_for_another_year_lists_every_mismatch(tmp_path: Path) -> None:
    folder = folder_with(tmp_path, VALID_TEXT, name="FY2027-28.yaml")
    file = folder / "FY2027-28.yaml"

    assert check_rules_dir(folder) == [
        f"{file}:{line_of(VALID_TEXT, 'fy:')}: fy: is 2026-27 but the file name says 2027-28",
        f"{file}:{line_of(VALID_TEXT, 'effective_from')}: effective_from: must be 2027-04-01, "
        "the first day of FY2027-28",
        f"{file}:{line_of(VALID_TEXT, 'effective_to')}: effective_to: must be 2028-03-31, the "
        "last day of FY2027-28",
        f"{file}:{line_of(VALID_TEXT, '{from: 2026-04-01')}: pf.wage_ceiling[0].from: must be "
        "2027-04-01: the first ceiling starts with the year",
    ]


def test_a_year_without_surcharge_has_no_bands(tmp_path: Path) -> None:
    start = VALID_TEXT.index("    bands:\n", VALID_TEXT.index("  surcharge:"))
    end = VALID_TEXT.index("  cess_rate:")
    folder = folder_with(tmp_path, VALID_TEXT[:start] + "    bands: []\n" + VALID_TEXT[end:])

    assert check_rules_dir(folder) == []
    assert read_rules_file(folder / FILE).income_tax.surcharge.bands == ()


# Folders


def test_a_folder_that_does_not_exist_gives_an_empty_book(tmp_path: Path) -> None:
    missing = tmp_path / "nowhere"

    assert load_rules_dir(missing).years == ()
    assert check_rules_dir(missing) == []


def test_a_file_given_as_the_folder_is_a_problem() -> None:
    assert check_rules_dir(VALID) == [
        f"{VALID}: is a file; give the folder that holds the rules files"
    ]
    with pytest.raises(RulesError):
        load_rules_dir(VALID)


def test_an_empty_folder_gives_an_empty_book(tmp_path: Path) -> None:
    book = load_rules_dir(tmp_path)

    assert book.years == ()
    assert book.get("2026-27") is None
    assert check_rules_dir(tmp_path) == []


def test_files_that_are_not_rules_files_are_left_alone(tmp_path: Path) -> None:
    folder = folder_with(tmp_path, VALID_TEXT)
    (folder / "notes.yaml").write_text("not: rules\n")
    (folder / "README.txt").write_text("Rules live here.\n")

    assert load_rules_dir(folder).years == ("2026-27",)


def test_a_book_holds_every_year_in_order(tmp_path: Path) -> None:
    folder = folder_with(tmp_path, VALID_TEXT)
    later = (
        VALID_TEXT.replace('fy: "2026-27"', 'fy: "2027-28"')
        .replace("effective_from: 2026-04-01", "effective_from: 2027-04-01")
        .replace("effective_to: 2027-03-31", "effective_to: 2028-03-31")
        .replace("{from: 2026-04-01, amount:", "{from: 2027-04-01, amount:")
    )
    (folder / "FY2027-28.yaml").write_text(later)

    book = load_rules_dir(folder)
    rules = book.get("2027-28")

    assert book.years == ("2026-27", "2027-28")
    assert rules is not None
    assert rules.version.startswith("FY2027-28+")
    assert repr(book) == "RulesBook(years=('2026-27', '2027-28'))"


def test_every_problem_of_every_file_is_listed_and_raised_together(tmp_path: Path) -> None:
    folder = tmp_path / "rules"
    folder.mkdir()
    shutil.copy(BROKEN / "slab-gap" / FILE, folder / FILE)
    (folder / "FY2027-28.yaml").write_text("")

    problems = check_rules_dir(folder)

    assert len(problems) == 2
    assert problems[0].startswith(f"{folder / FILE}:")
    assert problems[1] == f"{folder / 'FY2027-28.yaml'}:1: the file is empty"
    with pytest.raises(RulesError) as raised:
        load_rules_dir(folder)
    assert str(raised.value) == "\n".join(problems)


def test_reading_one_broken_file_raises_its_problems() -> None:
    with pytest.raises(RulesError) as raised:
        read_rules_file(BROKEN / "slab-gap" / FILE)

    assert len(raised.value.problems) == 1


def test_the_default_folder_is_the_package_rules_folder() -> None:
    folder = default_rules_dir()

    assert folder.name == "rules"
    assert folder.parent.name == "payroll"
    assert folder.is_absolute()


def test_an_empty_book_has_no_years() -> None:
    assert RulesBook().years == ()


# Pieces of the schema


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ((), "(file)"),
        (("fy",), "fy"),
        (("sources", 0), "sources[0]"),
        (("income_tax", "slabs", 2, "from"), "income_tax.slabs[2].from"),
    ],
)
def test_field_names_read_like_the_file(path: tuple[str | int, ...], name: str) -> None:
    assert field_name(path) == name


def test_a_rounding_rule_rounds_and_describes_itself() -> None:
    rule = Rounding.model_validate({"step": 1, "mode": "up"})

    assert rule.apply(Decimal("10.01")) == Decimal("11.00")
    assert rule.basis() == {"step": "1", "mode": "up"}


@pytest.mark.parametrize("rate", [True, 0.5, "1e-1", "", " 0.5"])
def test_numbers_must_be_decimal_text_or_integers(rate: object) -> None:
    with pytest.raises(ValidationError, match="write a number as a quoted decimal"):
        SplitPart.model_validate({"name": "pension", "rate": rate})


def test_a_decimal_or_an_integer_is_accepted_from_code() -> None:
    assert SplitPart.model_validate({"name": "pension", "rate": Decimal("0.5")}).rate == Decimal(
        "0.5"
    )
    assert SplitPart.model_validate({"name": "pension", "rate": 1}).rate == Decimal(1)


def test_each_check_has_its_severity() -> None:
    checks = read_rules_file(VALID).anomalies

    assert checks.severity(AnomalyRule.LOP_OVER) is Severity.LOW
    assert checks.severity(AnomalyRule.NET_CHANGE) is Severity.MEDIUM
    assert checks.severity(AnomalyRule.COMPUTE_ERROR) is Severity.HIGH


# The rules the package ships


def test_the_shipped_rules_load_without_a_problem() -> None:
    folder = default_rules_dir()
    rules = load_rules_dir(folder).get("2026-27")

    assert check_rules_dir(folder) == []
    assert load_rules_dir(folder).years == ("2026-27",)
    assert rules is not None
    assert rules.version.startswith("FY2026-27+")
    assert rules.disclaimer == "Simplified and illustrative; not tax advice."
    assert set(rules.labels) == set(LineCode)
    assert rules.labels[LineCode.TDS] == "Income tax (TDS u/s 392)"


def test_the_shipped_provident_fund_ceiling_rises_on_17_september_2026() -> None:
    pf = read_rules_file(default_rules_dir() / FILE).pf

    assert [(ceiling.from_, ceiling.amount, ceiling.source) for ceiling in pf.wage_ceiling] == [
        (date(2026, 4, 1), Decimal("15000.00"), "pf_ceiling_15k"),
        (date(2026, 9, 17), Decimal("25000.00"), "pf_ceiling_25k"),
    ]
    assert pf.wages == ("BASIC",)
    assert pf.employer.split == ()
    assert pf.employer.note == "EPF and EPS together; EPS membership is not recorded"


def test_the_shipped_wages_are_basic_pay_at_half_the_ctc_or_more() -> None:
    rules = read_rules_file(default_rules_dir() / FILE)

    assert rules.code_wages.min_basic_share == Decimal("0.50")
    assert rules.esi.wages == ("BASIC",)
    assert rules.esi.wage_ceiling == Decimal("21000.00")


def test_the_shipped_states_say_which_end_of_a_slab_they_include() -> None:
    states = read_rules_file(default_rules_dir() / FILE).professional_tax.states

    assert set(states) == {"KA", "MH", "HR"}
    assert (states["KA"].levied, states["KA"].includes) == (True, "from")
    assert (states["MH"].levied, states["MH"].includes) == (True, "to")
    assert (states["HR"].levied, states["HR"].includes, states["HR"].slabs) == (False, None, ())
