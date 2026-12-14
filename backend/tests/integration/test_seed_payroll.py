"""The payroll part of the demo data: which months it seeds, the history it computes, its rows.

A small company is paid from April to September 2026 on the test fixture's made-up rules, as
the part does for an anchor of 26 October 2026. Then people are paid on the rules the package
ships: state insurance for the lowest grade's pay, and September's PF ceiling change. The
database tests read what the part wrote for the seeded demo company, and write it into a company
that has only the parts before it. The last ones seed a small company at other anchors, as the
stack and the end-to-end journeys do with today's date, and compute the anchor's own month.
"""

import asyncio
import json
import re
import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final, LiteralString

import psycopg
import pytest
from sqlalchemy import select

from testkit.ai import fake_gateway
from testkit.databases import (
    Database,
    Roles,
    copy_database,
    create_database,
    drop_database,
    execute,
    fetch_all,
)
from testkit.rls import sessions_on
from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME, FrozenClock, load_anchor_date
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.core.workdays import dates_between, is_weekend
from verve.modules.approvals.engine import APPROVAL_SLA
from verve.modules.audit import service as audit
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.payroll import schemas
from verve.modules.payroll.engine.types import (
    AnomalyRule,
    EmployeeFacts,
    LineCode,
    PayRevision,
    Payslip,
    Period,
    Severity,
)
from verve.modules.payroll.models import SalaryStructure
from verve.modules.payroll.rules import RulesBook, default_rules_dir, load_rules_dir
from verve.modules.time.models import AttendanceStatus
from verve.ops.migrations import run_migrations
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE
from verve.seed.payroll import (
    ACCEPT_NOTES,
    SeededMonth,
    SeedPerson,
    attendance_window_start,
    computed_on,
    person_month,
    seeded_history,
    seeded_periods,
    standard_structure,
    store_payroll,
    stored_people,
    working_dates,
)
from verve.seed.store import SEEDED_TABLES, SeedPart, seed_database
from verve.seed.timeoff import ATTENDANCE_DAYS, HOLIDAYS, TimeOffSeed

BOOK: Final = load_rules_dir(Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules")
RULES: Final = BOOK.get("2026-27")
ANCHOR: Final = date(2026, 10, 26)
WINDOW: Final = attendance_window_start(ANCHOR)
PERIODS: Final = seeded_periods(ANCHOR, BOOK)
STANDARD: Final = standard_structure(uuid.UUID(int=1))
LONG_AGO: Final = date(2024, 1, 1)
MISSED: Final = date(2026, 9, 15)  # a working day in the window with no attendance record


def holidays(state: str) -> frozenset[date]:
    return frozenset(day.day for day in HOLIDAYS if day.applies_to(state) and not day.optional)


def person(
    number: int,
    state: str,
    annual_ctc: str,
    *,
    join: date = LONG_AGO,
    exit_on: date | None = None,
    missed: Collection[date] = (),
    raise_on: date | None = None,
    raise_to: str | None = None,
    anchor: date = ANCHOR,
) -> SeedPerson:
    facts = EmployeeFacts(
        uuid.UUID(int=number), uuid.UUID(int=number % 2 + 100), state, join, exit_on, True
    )
    revisions = [PayRevision(join, Decimal(annual_ctc), STANDARD)]
    if raise_on is not None:
        raised = Decimal(annual_ctc) * Decimal("1.1") if raise_to is None else Decimal(raise_to)
        revisions.append(PayRevision(raise_on, raised, STANDARD))
    days_off = holidays(state) if state in {"KA", "MH", "HR"} else frozenset()
    attendance = {
        day: AttendanceStatus.PRESENT
        for day in dates_between(attendance_window_start(anchor), anchor - timedelta(days=1))
        if not is_weekend(day) and day not in days_off and day not in missed
    }
    return SeedPerson(
        facts=facts,
        code=f"EMP-{1000 + number}",
        revisions=tuple(revisions),
        attendance=attendance,
        unpaid_leave={},
        leave_dates=frozenset(),
        holidays=days_off,
    )


# Bengaluru, paid all six months, a raise on 1 April and a missed day in September.
STAYER: Final = person(1, "KA", "1500000", missed=[MISSED], raise_on=date(2026, 4, 1))
# Pune, leaves on 15 June.
LEAVER: Final = person(2, "MH", "900000", exit_on=date(2026, 6, 15))
# Gurugram, joins on 13 July.
JOINER: Final = person(3, "HR", "3000000", join=date(2026, 7, 13))
# An office in a state the rules do not cover: refused every month.
STRANGER: Final = person(4, "TN", "1200000")
COMPANY: Final = (JOINER, STRANGER, LEAVER, STAYER)


def payslips_of(someone: SeedPerson) -> list[Payslip]:
    history = seeded_history(COMPANY, PERIODS, BOOK, window_start=WINDOW)
    return [
        payslip
        for month in history
        for payslip in month.payslips
        if payslip.employee_id == someone.facts.id
    ]


# Which months


def test_the_months_from_april_to_the_one_before_the_anchor_are_seeded() -> None:
    assert tuple(Period(2026, month) for month in range(4, 10)) == PERIODS


@pytest.mark.parametrize(
    ("anchor", "months"),
    [
        (date(2026, 4, 10), ()),
        (date(2026, 5, 2), (Period(2026, 4),)),
        (date(2027, 3, 31), tuple(Period(2026, 4).shift(ahead) for ahead in range(11))),
        # No rules file covers 2027-28.
        (date(2027, 6, 1), ()),
    ],
)
def test_seeded_months_need_a_rules_file_for_the_anchor_s_year(
    anchor: date, months: tuple[Period, ...]
) -> None:
    assert seeded_periods(anchor, BOOK) == months


def test_nothing_is_seeded_without_rules() -> None:
    assert seeded_periods(ANCHOR, RulesBook()) == ()


# A person's month


def test_the_attendance_window_is_the_one_the_time_and_leave_part_seeds() -> None:
    assert TimeOffSeed._weekdays_before(ANCHOR, ATTENDANCE_DAYS)[0] == WINDOW


def test_a_run_is_computed_the_day_after_its_month() -> None:
    assert computed_on(Period(2026, 9)) == date(2026, 10, 1)
    assert computed_on(Period(2026, 12)) == date(2027, 1, 1)


def test_working_dates_leave_out_weekends_and_the_office_s_holidays() -> None:
    days = working_dates(Period(2026, 5), holidays("KA"))

    assert date(2026, 5, 1) not in days  # May Day in Karnataka
    assert date(2026, 5, 4) in days
    assert all(not is_weekend(day) for day in days)
    assert date(2026, 5, 1) in working_dates(Period(2026, 5), holidays("HR"))


def test_the_standard_structure_is_half_basic_and_forty_percent_hra() -> None:
    # As text, at the four places the table stores: the line bases carry the shares as text.
    assert (STANDARD.name, str(STANDARD.basic_pct), str(STANDARD.hra_pct_of_basic)) == (
        "Standard",
        "0.5000",
        "0.4000",
    )
    assert STANDARD.employer_pf_in_ctc is True


def test_days_before_the_attendance_window_read_as_present() -> None:
    assert RULES is not None
    april = person_month(STAYER, Period(2026, 4), window_start=WINDOW, rules=RULES)
    september = person_month(STAYER, Period(2026, 9), window_start=WINDOW, rules=RULES)

    assert april.lop_days == Decimal(0)
    assert april.paid_days == april.working_days
    assert september.lop_by_date == ((MISSED, Decimal(1)),)


# The history


def test_each_month_pays_who_was_employed_in_it_under_the_fixture_rules() -> None:
    assert RULES is not None
    history = seeded_history(COMPANY, PERIODS, BOOK, window_start=WINDOW)
    paid = {
        month.period.month: [payslip.employee_id for payslip in month.payslips] for month in history
    }

    assert [month.period for month in history] == list(PERIODS)
    assert all(month.rules_version == RULES.version for month in history)
    # In code order: EMP-1001 first.
    assert paid == {
        4: [STAYER.facts.id, LEAVER.facts.id],
        5: [STAYER.facts.id, LEAVER.facts.id],
        6: [STAYER.facts.id, LEAVER.facts.id],
        7: [STAYER.facts.id, JOINER.facts.id],
        8: [STAYER.facts.id, JOINER.facts.id],
        9: [STAYER.facts.id, JOINER.facts.id],
    }
    assert all(month.summary.employees == 2 for month in history)


def test_a_person_the_engine_refuses_gets_a_compute_error_every_month() -> None:
    history = seeded_history(COMPANY, PERIODS, BOOK, window_start=WINDOW)

    for month in history:
        refused = [a for a in month.anomalies if a.employee_id == STRANGER.facts.id]
        assert [anomaly.rule for anomaly in refused] == [AnomalyRule.COMPUTE_ERROR]
        assert refused[0].details["code"] == "unknown-state"


def test_tax_builds_month_on_month() -> None:
    payslips = payslips_of(STAYER)

    for number, payslip in enumerate(payslips):
        before = payslips[:number]
        assert payslip.tax.tds_to_date == sum(
            (earlier.amount(LineCode.TDS) for earlier in before), Decimal("0.00")
        )
        # Taxable pay so far, this month's, and the full month's gross for the months to come.
        later = 11 - number
        assert payslip.tax.projected_income == (
            sum((earlier.gross for earlier in before), Decimal(0))
            + payslip.gross
            + (payslip.monthly_ctc - payslip.amount(LineCode.PF_ER)) * later
        )


def test_loss_of_pay_comes_only_from_the_attendance_window() -> None:
    lop = [payslip.lop_days for payslip in payslips_of(STAYER)]

    assert lop == [0, 0, 0, 0, 0, 1]


def test_a_joiner_s_first_month_is_partial_and_the_next_rise_is_no_anomaly() -> None:
    history = seeded_history(COMPANY, PERIODS, BOOK, window_start=WINDOW)
    july, august = payslips_of(JOINER)[:2]
    flagged = [
        anomaly.rule
        for month in history
        for anomaly in month.anomalies
        if anomaly.employee_id == JOINER.facts.id
    ]

    assert july.paid_days == july.eligible_days < july.working_days
    assert august.net > july.net
    assert flagged == []


def test_a_leaver_s_short_last_month_is_flagged_for_review() -> None:
    history = seeded_history(COMPANY, PERIODS, BOOK, window_start=WINDOW)
    june = next(month for month in history if month.period == Period(2026, 6))

    flagged = [a.rule for a in june.anomalies if a.employee_id == LEAVER.facts.id]

    assert flagged == [AnomalyRule.NET_CHANGE]


def test_the_history_is_the_same_every_time() -> None:
    first = seeded_history(COMPANY, PERIODS, BOOK, window_start=WINDOW)
    second = seeded_history(tuple(reversed(COMPANY)), PERIODS, BOOK, window_start=WINDOW)

    assert first == second


def test_a_month_without_rules_is_refused() -> None:
    with pytest.raises(ValueError, match="No payroll rules cover 2027-04"):
        seeded_history(COMPANY, (Period(2027, 4),), BOOK, window_start=WINDOW)


# Under the rules the package ships

SHIPPED: Final = load_rules_dir(default_rules_dir())
# An anchor in January 2027: the history runs into the October-March contribution period.
LATER: Final = date(2027, 1, 15)


def shipped_history(people: tuple[SeedPerson, ...], anchor: date) -> tuple[SeededMonth, ...]:
    return seeded_history(
        people,
        seeded_periods(anchor, SHIPPED),
        SHIPPED,
        window_start=attendance_window_start(anchor),
    )


def covered(history: tuple[SeededMonth, ...]) -> list[tuple[int, bool]]:
    return [
        (payslip.period.month, payslip.esi_eligible)
        for month in history
        for payslip in month.payslips
    ]


def test_the_shipped_rules_pay_the_months_from_april() -> None:
    rules = SHIPPED.get("2026-27")
    history = shipped_history((person(10, "KA", "1800000"),), ANCHOR)

    assert rules is not None
    assert [month.period for month in history] == list(PERIODS)
    assert all(month.rules_version == rules.version for month in history)


@pytest.mark.parametrize(("annual_ctc", "insurance"), [("396000", "124.00"), ("504000", "158.00")])
def test_the_lowest_grade_s_offers_are_covered_by_state_insurance(
    annual_ctc: str, insurance: str
) -> None:
    # Basic of 16,500 and 21,000 a month, both within the 21,000 ceiling: 0.75% rounded up.
    history = shipped_history((person(11, "KA", annual_ctc),), ANCHOR)
    payslips = [payslip for month in history for payslip in month.payslips]

    assert covered(history) == [(month, True) for month in range(4, 10)]
    assert {str(payslip.amount(LineCode.ESI_EE)) for payslip in payslips} == {insurance}


def test_a_raise_mid_period_keeps_state_insurance_to_the_period_s_end_then_it_stops() -> None:
    # Basic 21,000 a month, then 22,500 from 1 July: covered to September, not from October.
    raised = person(12, "KA", "504000", raise_on=date(2026, 7, 1), raise_to="540000", anchor=LATER)
    history = shipped_history((raised,), LATER)
    flagged = [(anomaly.rule, anomaly.details) for month in history for anomaly in month.anomalies]

    assert covered(history) == [(month, month <= 9) for month in range(4, 13)]
    assert flagged == [
        (
            AnomalyRule.ESI_FLIP,
            {
                "esi_eligible": "false",
                "previous_esi_eligible": "true",
                "previous_period": "2026-09",
            },
        )
    ]


def test_an_april_raise_above_the_ceiling_ends_state_insurance_at_once() -> None:
    # Basic 20,000 a month, then 22,000 from 1 April, the first month of a period.
    raised = person(13, "KA", "480000", raise_on=date(2026, 4, 1), raise_to="528000")

    assert covered(shipped_history((raised,), ANCHOR)) == [(month, False) for month in range(4, 10)]


def test_september_s_provident_fund_follows_the_ceiling_s_day_split() -> None:
    history = shipped_history((person(14, "KA", "1800000", anchor=LATER),), LATER)
    by_month = {month.period.month: month.payslips[0] for month in history}

    # 12% of 15,000; of (16 x 15,000 + 14 x 25,000) / 30 = 19,666.67; of 25,000.
    assert [str(by_month[month].amount(LineCode.PF_EE)) for month in (8, 9, 10)] == [
        "1800.00",
        "2360.00",
        "3000.00",
    ]
    assert [str(by_month[month].amount(LineCode.PF_ER)) for month in (8, 9, 10)] == [
        "1800.00",
        "2360.00",
        "3000.00",
    ]
    assert [str(by_month[month].amount(LineCode.SPECIAL)) for month in (8, 9, 10)] == [
        "43200.00",
        "42640.00",
        "42000.00",
    ]


def test_september_projects_the_months_to_come_at_the_new_ceiling() -> None:
    # Gross is the CTC of 1,50,000 less the employer's PF: 1,48,200 to August, 1,47,640 in
    # September's day split, and 1,47,000 at the 25,000 ceiling from October. September projects
    # October to March at that ceiling, so October's tax needs no correction.
    history = shipped_history((person(14, "KA", "1800000", anchor=LATER),), LATER)
    by_month = {month.period.month: month.payslips[0] for month in history}
    september, october = by_month[9], by_month[10]

    assert september.tax.projected_income == (
        5 * Decimal(148200) + Decimal(147640) + 6 * Decimal(147000)
    )
    assert october.tax.annual_tax == september.tax.annual_tax
    assert [str(by_month[month].amount(LineCode.TDS)) for month in (8, 9, 10, 11)] == [
        "12193.00",
        "11961.00",
        "11961.00",
        "11961.00",
    ]
    assert {payslip.ctc for payslip in by_month.values()} == {Decimal("150000.00")}


# In a database. The demo company is seeded for the anchor every test uses.

SEEDED_ANCHOR: Final = load_anchor_date(
    Path(__file__).resolve().parents[3] / "evals" / "anchor.yaml"
)
SEEDED_RULES: Final = SHIPPED.get(Period.of(SEEDED_ANCHOR).fy)
SEEDED_MONTHS: Final = [period.key for period in seeded_periods(SEEDED_ANCHOR, SHIPPED)]
ANCHOR_MORNING: Final = datetime.combine(SEEDED_ANCHOR, FROZEN_START_TIME, tzinfo=COMPANY_TZ)
PAYROLL_TABLES: Final = (
    "app.salary_structures",
    "app.payroll_runs",
    "app.payroll_run_totals",
    "app.payslips",
    "app.payslip_lines",
    "app.payroll_anomalies",
    "app.bank_change_requests",
)
MASKED_ACCOUNT: Final = re.compile(r"^X{8}[0-9]{4}$")

type Rows = dict[str, list[str]]


def table_rows(database: Database) -> Rows:
    """Every seeded table's rows as JSON text, in a stable order."""
    rows: Rows = {}
    with psycopg.connect(libpq_url(database.owner_url)) as conn:
        for table in SEEDED_TABLES:
            # The table names are the seed module's constants.
            query = f"SELECT to_jsonb(t)::text FROM {table} t ORDER BY 1"  # noqa: S608
            rows[table] = [row for (row,) in conn.execute(query)]
    return rows


def persona_ids(database: Database, persona: Persona) -> tuple[uuid.UUID, uuid.UUID]:
    """A persona's user id and employee id."""
    ((user_id, employee_id),) = fetch_all(
        database.owner_url,
        "SELECT id, employee_id FROM app.users WHERE email = %s",
        (PERSONA_EMAILS[persona],),
    )
    return user_id, employee_id


async def store_payroll_in(database: Database, *, seed: int = DEFAULT_SEED) -> int:
    """Write the payroll part as the seed does: as the owner, in a `system` block, at the anchor."""
    async with (
        sessions_on(database.owner_url, FrozenClock(SEEDED_ANCHOR)) as sessions,
        transaction(sessions, system_context("seed")) as session,
    ):
        return await store_payroll(session, seed=seed, anchor=SEEDED_ANCHOR)


async def seed_earlier_parts(database: Database) -> None:
    # A seed event that names the later parts leaves the seed only the parts before them.
    async with (
        sessions_on(database.app_url) as sessions,
        transaction(sessions, system_context("seed")) as session,
    ):
        await audit.record(
            session,
            action="seed.generated",
            entity_type="seed",
            entity_id=None,
            after={
                "seed": DEFAULT_SEED,
                "anchor_date": SEEDED_ANCHOR.isoformat(),
                "people": 0,
                "parts": [
                    part.value
                    for part in SeedPart
                    if part not in {SeedPart.COMPANY, SeedPart.TIME_AND_LEAVE}
                ],
            },
        )
    result = await seed_database(
        database.owner_url,
        seed=DEFAULT_SEED,
        size=DEFAULT_SIZE,
        anchor=SEEDED_ANCHOR,
        gateway=fake_gateway(),
        if_empty=True,
    )
    assert result.parts == (SeedPart.COMPANY, SeedPart.TIME_AND_LEAVE)


@pytest.fixture(scope="module")
def earlier_parts(admin_url: str, roles: Roles) -> Iterator[Database]:
    """The demo company with only the parts before payroll. Tests use copies, never this."""
    database = create_database(admin_url, roles)
    try:
        run_migrations(database.owner_url)
        asyncio.run(seed_earlier_parts(database))
        yield database
    finally:
        drop_database(admin_url, database.name)


def test_the_seeded_months_are_april_to_september_under_the_shipped_rules() -> None:
    assert SEEDED_RULES is not None
    assert [f"2026-{month:02d}" for month in range(4, 10)] == SEEDED_MONTHS


async def test_the_part_adds_payroll_and_clears_one_bank_account_only(
    admin_url: str, roles: Roles, earlier_parts: Database
) -> None:
    database = copy_database(admin_url, roles, earlier_parts.name)
    try:
        before = table_rows(database)
        written = await store_payroll_in(database)
        after = table_rows(database)
    finally:
        drop_database(admin_url, database.name)

    changed = {table for table in SEEDED_TABLES if after[table] != before[table]}
    assert changed == {*PAYROLL_TABLES, "app.approvals", "app.employee_private"}
    assert all(before[table] == [] for table in PAYROLL_TABLES)
    # Approvals are only added; one private record lost its bank account and nothing else.
    assert set(before["app.approvals"]) < set(after["app.approvals"])
    (was,) = [
        json.loads(row)
        for row in set(before["app.employee_private"]) - set(after["app.employee_private"])
    ]
    (now,) = [
        json.loads(row)
        for row in set(after["app.employee_private"]) - set(before["app.employee_private"])
    ]
    assert was["bank_masked"] is not None
    assert now == was | {
        "bank_masked": None,
        "updated_at": now["updated_at"],
        "version": was["version"] + 1,
    }
    added = sum(len(after[table]) - len(before[table]) for table in changed)
    assert written == added + 1


async def test_the_same_seed_and_anchor_give_identical_payroll_rows(
    admin_url: str, roles: Roles, earlier_parts: Database
) -> None:
    copies = [copy_database(admin_url, roles, earlier_parts.name) for _ in range(3)]
    try:
        for database, seed in zip(
            copies, (DEFAULT_SEED, DEFAULT_SEED, DEFAULT_SEED + 1), strict=True
        ):
            await store_payroll_in(database, seed=seed)
        first, second, other = [table_rows(database) for database in copies]
    finally:
        for database in copies:
            drop_database(admin_url, database.name)

    assert first == second
    assert all(other[table] != first[table] for table in PAYROLL_TABLES)


async def test_the_part_leaves_a_company_whose_payroll_is_in_use_alone(company: Database) -> None:
    before = table_rows(company)

    written = await store_payroll_in(company)

    assert written == 0
    assert table_rows(company) == before


@pytest.mark.parametrize(
    "in_use",
    [
        "INSERT INTO app.salary_structures (name, basic_pct, hra_pct_of_basic, "
        "employer_pf_in_ctc, is_default, active, created_at, updated_at, version) "
        "VALUES ('Consultants', 0.6, 0.3, false, false, true, now(), now(), 1)",
        "INSERT INTO app.payroll_runs (period, fy, status, created_by, created_at, updated_at, "
        "version) SELECT '2026-10', 'FY2026-27', 'draft', id, now(), now(), 1 FROM app.users "
        "WHERE role = 'hr' ORDER BY email LIMIT 1",
    ],
    ids=["a structure", "a draft run"],
)
async def test_a_structure_or_a_run_alone_means_payroll_is_in_use(
    admin_url: str, roles: Roles, earlier_parts: Database, in_use: LiteralString
) -> None:
    database = copy_database(admin_url, roles, earlier_parts.name)
    try:
        execute(database.owner_url, in_use)
        before = table_rows(database)
        written = await store_payroll_in(database)
        after = table_rows(database)
    finally:
        drop_database(admin_url, database.name)

    assert written == 0
    assert after == before


def test_the_standard_structure_is_the_default(company: Database) -> None:
    assert fetch_all(
        company.owner_url,
        "SELECT name, basic_pct, hra_pct_of_basic, employer_pf_in_ctc, is_default, active "
        "FROM app.salary_structures",
    ) == [("Standard", Decimal("0.5000"), Decimal("0.4000"), True, True, True)]


def test_basic_and_hra_rates_are_the_structure_s_shares_as_its_table_stores_them(
    company: Database,
) -> None:
    rates = fetch_all(
        company.owner_url,
        "SELECT DISTINCT l.code, b.value, CASE l.code WHEN 'BASIC' THEN s.basic_pct::text "
        "ELSE s.hra_pct_of_basic::text END FROM app.payslip_lines l "
        "JOIN app.payslips p ON p.id = l.payslip_id "
        "JOIN app.salary_structures s ON s.id = p.structure_id "
        "CROSS JOIN LATERAL jsonb_each_text(l.basis) b "
        "WHERE l.code IN ('BASIC', 'HRA') AND (b.key = 'rate' OR b.key LIKE 'segments.%%.rate') "
        "ORDER BY 1",
    )

    # A compute reads the shares from the table: the seeded bases carry the same text.
    assert rates == [("BASIC", "0.5000", "0.5000"), ("HRA", "0.4000", "0.4000")]


def test_each_month_has_a_run_paid_but_the_latest_which_is_finalized(company: Database) -> None:
    meera, _ = persona_ids(company, Persona.MEERA)
    rohan, _ = persona_ids(company, Persona.ROHAN)
    assert SEEDED_RULES is not None
    runs = fetch_all(
        company.owner_url,
        "SELECT r.period, r.fy, r.status, r.rules_version, r.created_by, r.computed_by, "
        "r.submitted_by, r.finalized_by, r.paid_by, r.version, r.progress_done, r.progress_total, "
        "(SELECT count(*) FROM app.payslips p WHERE p.run_id = r.id) + (SELECT count(*) FROM "
        "app.payroll_anomalies a WHERE a.run_id = r.id AND a.rule = 'compute_error') "
        "FROM app.payroll_runs r ORDER BY r.period",
    )

    assert [run[0] for run in runs] == SEEDED_MONTHS
    assert [run[2] for run in runs] == ["paid"] * (len(runs) - 1) + ["finalized"]
    for (
        _,
        fy,
        status,
        rules_version,
        created,
        computed,
        submitted,
        finalized,
        paid,
        version,
        done,
        total,
        people,
    ) in runs:
        assert (fy, rules_version) == (f"FY{SEEDED_RULES.fy}", SEEDED_RULES.version)
        assert (created, computed, submitted, finalized) == (meera, meera, meera, rohan)
        assert paid == (rohan if status == "paid" else None)
        assert version == (3 if status == "paid" else 2)
        assert done == total == people > 0


def test_each_run_s_steps_follow_each_other_before_the_anchor(company: Database) -> None:
    runs = fetch_all(
        company.owner_url,
        "SELECT period, created_at, compute_requested_at, computed_at, submitted_at, "
        "finalized_at, paid_at, updated_at FROM app.payroll_runs ORDER BY period",
    )

    for period, created, requested, computed, submitted, finalized, paid, updated in runs:
        month = Period(int(period[:4]), int(period[5:]))
        steps = [created, requested, computed, submitted, finalized]
        assert steps == sorted(steps)
        assert created.astimezone(COMPANY_TZ).date() == computed_on(month)
        assert finalized < ANCHOR_MORNING
        assert paid is None or finalized < paid < ANCHOR_MORNING
        assert updated == (paid or finalized)


def test_each_run_was_approved_by_someone_who_neither_computed_nor_submitted_it(
    company: Database,
) -> None:
    _, meera = persona_ids(company, Persona.MEERA)
    approvals = fetch_all(
        company.owner_url,
        "SELECT r.computed_by, r.submitted_by, r.finalized_by, r.submitted_at, r.finalized_at, "
        "a.kind, a.status, a.approver_rule, a.approver_id, a.requested_by, a.decided_by, "
        "a.decided_at, a.created_at, a.due_at FROM app.payroll_runs r JOIN app.approvals a "
        "ON a.subject_type = 'payroll_run' AND a.subject_id = r.id ORDER BY r.period",
    )

    assert len(approvals) == len(SEEDED_MONTHS)
    for row in approvals:
        computed_by, submitted_by, finalized_by, submitted_at, finalized_at, *approval = row
        assert finalized_by not in {computed_by, submitted_by}
        assert approval == [
            "business",
            "approved",
            "hr",
            None,
            meera,
            finalized_by,
            finalized_at,
            submitted_at,
            submitted_at + APPROVAL_SLA,
        ]


def test_every_anomaly_was_accepted_with_a_note_before_the_review(company: Database) -> None:
    meera, _ = persona_ids(company, Persona.MEERA)
    anomalies = fetch_all(
        company.owner_url,
        "SELECT a.rule, a.status, a.note, a.decided_by, a.decided_at, r.computed_at, "
        "r.submitted_at, a.details FROM app.payroll_anomalies a JOIN app.payroll_runs r "
        "ON r.id = a.run_id",
    )

    assert anomalies
    for rule, status, note, decided_by, decided_at, computed_at, submitted_at, details in anomalies:
        assert (status, note, decided_by) == ("accepted", ACCEPT_NOTES[AnomalyRule(rule)], meera)
        assert computed_at < decided_at < submitted_at
        assert all(isinstance(value, str) for value in details.values())


def test_payslips_add_up_and_each_run_s_flows_balance(company: Database) -> None:
    payslips = fetch_all(
        company.owner_url,
        "SELECT p.gross, p.deductions, p.net, p.employer, "
        "sum(l.amount) FILTER (WHERE l.kind = 'earning'), "
        "coalesce(sum(l.amount) FILTER (WHERE l.kind = 'deduction'), 0), "
        "sum(l.amount) FILTER (WHERE l.kind = 'employer') "
        "FROM app.payslips p JOIN app.payslip_lines l ON l.payslip_id = p.id GROUP BY p.id",
    )
    runs = fetch_all(
        company.owner_url,
        "SELECT t.employees, t.gross, t.deductions, t.net, t.employer, t.ctc, t.lop_days, "
        "(SELECT count(*) FROM app.payslips p WHERE p.run_id = r.id), "
        "(SELECT sum(p.gross) FROM app.payslips p WHERE p.run_id = r.id), "
        "(SELECT sum(p.deductions) FROM app.payslips p WHERE p.run_id = r.id), "
        "(SELECT sum(p.employer) FROM app.payslips p WHERE p.run_id = r.id), "
        "(SELECT sum(p.lop_days) FROM app.payslips p WHERE p.run_id = r.id), "
        "(SELECT coalesce(sum(l.amount), 0) FROM app.payslip_lines l WHERE l.run_id = r.id "
        "AND l.kind = 'employer' AND l.basis ->> 'in_ctc' = 'true'), "
        "(SELECT coalesce(sum(l.amount), 0) FROM app.payslip_lines l WHERE l.run_id = r.id "
        "AND l.code = 'ESI_ER') "
        "FROM app.payroll_runs r JOIN app.payroll_run_totals t ON t.run_id = r.id "
        "ORDER BY r.period",
    )

    for gross, deductions, net, employer, earnings, taken, contributed in payslips:
        assert (gross, deductions, employer) == (earnings, taken, contributed)
        assert net == gross - deductions
    assert len(runs) == len(SEEDED_MONTHS)
    for employees, gross, deductions, net, employer, ctc, lop, *paid in runs:
        count, gross_paid, deducted, contributed, lost, inside, esi = paid
        assert (employees, gross, deductions, employer, lop) == (
            count,
            gross_paid,
            deducted,
            contributed,
            lost,
        )
        assert net == gross - deductions
        # The CTC pays gross pay and the employer's PF; the employer's ESI comes on top.
        assert ctc == gross + inside
        assert gross + employer - ctc == esi


def test_results_are_stored_in_the_shapes_the_api_reads(company: Database) -> None:
    totals = fetch_all(
        company.owner_url, "SELECT by_department, by_component FROM app.payroll_run_totals"
    )
    taxes = fetch_all(company.owner_url, "SELECT tax FROM app.payslips")
    lines = fetch_all(
        company.owner_url, "SELECT kind, code, label, amount, basis FROM app.payslip_lines"
    )
    names = dict(fetch_all(company.owner_url, "SELECT id::text, name FROM app.departments"))

    for by_department, by_component in totals:
        departments = [schemas.DepartmentPay.model_validate(item) for item in by_department]
        assert [item.department_name for item in departments] == sorted(
            item.department_name for item in departments
        )
        assert all(names[str(item.department_id)] == item.department_name for item in departments)
        assert all(set(item) == set(schemas.DepartmentPay.model_fields) for item in by_department)
        assert all(set(item) == set(schemas.ComponentTotal.model_fields) for item in by_component)
        components = [schemas.ComponentTotal.model_validate(item) for item in by_component]
        assert [item.kind.value for item in components] == sorted(
            (item.kind.value for item in components),
            key=["earning", "deduction", "employer"].index,
        )
    for (tax,) in taxes:
        assert set(tax) == set(schemas.TaxProjection.model_fields)
        schemas.TaxProjection.model_validate(tax)
    for kind, code, label, amount, basis in lines:
        line = schemas.PayslipLine.model_validate(
            {"kind": kind, "code": code, "label": label, "amount": amount, "basis": basis}
        )
        assert all(isinstance(value, str) for value in line.basis.values())
        if code in {"PF_ER", "ESI_ER"}:
            assert basis["in_ctc"] == ("true" if code == "PF_ER" else "false")


def test_payslips_record_the_person_as_they_were(company: Database) -> None:
    mismatched = fetch_all(
        company.owner_url,
        "SELECT p.period, e.code FROM app.payslips p "
        "JOIN app.employees e ON e.id = p.employee_id "
        "JOIN app.departments d ON d.id = e.department_id "
        "JOIN app.locations l ON l.id = e.location_id "
        "JOIN app.salary_structures s ON s.id = p.structure_id "
        "LEFT JOIN app.employee_private v ON v.employee_id = e.id "
        "WHERE (p.employee_code, p.employee_name, p.department_id, p.department_name, "
        "p.location_id, p.location_name, p.state, p.structure_name, p.pan_masked) "
        "IS DISTINCT FROM (e.code, e.first_name || ' ' || e.last_name, e.department_id, d.name, "
        "e.location_id, l.name, l.state_code, s.name, v.pan_masked) "
        "OR (v.bank_masked IS NOT NULL AND p.bank_masked IS DISTINCT FROM v.bank_masked) "
        "OR p.bank_masked IS NULL OR NOT s.is_default",
    )
    promoted = fetch_all(
        company.owner_url,
        "SELECT p.title, p.grade, j.title, j.grade FROM app.payslips p "
        "JOIN LATERAL (SELECT title, grade FROM app.job_history h WHERE h.employee_id = "
        "p.employee_id AND h.effective_from <= (to_date(p.period, 'YYYY-MM') "
        "+ interval '1 month' - interval '1 day') ORDER BY h.effective_from DESC LIMIT 1) j "
        "ON true WHERE (p.title, p.grade) IS DISTINCT FROM (j.title, j.grade)",
    )

    assert mismatched == []
    assert promoted == []


def test_state_insurance_covers_the_lowest_grade(company: Database) -> None:
    covered = fetch_all(
        company.owner_url,
        "SELECT p.grade, p.esi_eligible, count(*) FROM app.payslips p JOIN app.payslip_lines l "
        "ON l.payslip_id = p.id AND l.code = 'ESI_EE' GROUP BY p.grade, p.esi_eligible",
    )
    lowest = fetch_all(
        company.owner_url,
        "SELECT p.esi_eligible, count(*) FROM app.payslips p WHERE p.grade = 'L1' "
        "AND p.monthly_ctc <= 42000 GROUP BY p.esi_eligible",
    )

    assert {grade for grade, _, _ in covered} == {"L1"}
    assert all(eligible for _, eligible, _ in covered)
    assert lowest == [(True, sum(count for _, _, count in covered))]


def waiting_bank_change(database: Database, anchor: date) -> tuple[uuid.UUID, int]:
    """Check the seeded bank change and its approval; return whose it is and their payslips."""
    ((change_id, employee_id, account, reason, status, decided_at, asked, *who),) = fetch_all(
        database.owner_url,
        "SELECT c.id, c.employee_id, c.account_masked, c.reason, c.status, c.decided_at, "
        "c.created_at, l.city, e.status, e.join_date, v.bank_masked, u.email::text "
        "FROM app.bank_change_requests c JOIN app.employees e ON e.id = c.employee_id "
        "JOIN app.locations l ON l.id = e.location_id "
        "JOIN app.employee_private v ON v.employee_id = e.id "
        "LEFT JOIN app.users u ON u.employee_id = e.id",
    )
    approvals = fetch_all(
        database.owner_url,
        "SELECT status, approver_rule, approver_id, requested_by, created_at, due_at "
        "FROM app.approvals WHERE subject_type = 'bank_change' AND subject_id = %s",
        (change_id,),
    )
    ((paid, into_an_account, flagged),) = fetch_all(
        database.owner_url,
        "SELECT count(*), count(p.bank_masked), (SELECT count(*) FROM app.payroll_anomalies a "
        "WHERE a.employee_id = %s AND a.rule = 'missing_bank') FROM app.payslips p "
        "WHERE p.employee_id = %s",
        (employee_id, employee_id),
    )
    ((closed,),) = fetch_all(database.owner_url, "SELECT max(finalized_at) FROM app.payroll_runs")
    city, employee_status, joined, bank_masked, email = who

    assert MASKED_ACCOUNT.match(account)
    assert reason
    assert (status, decided_at) == ("pending", None)
    # After the latest run was finalized, and before "now".
    assert closed is None or closed < asked
    assert asked < datetime.combine(anchor, FROZEN_START_TIME, tzinfo=COMPANY_TZ)
    assert (city, employee_status, bank_masked) == ("Pune", "active", None)
    assert joined < Period.of(anchor).start
    assert email not in PERSONA_EMAILS.values()
    assert approvals == [("pending", "hr", None, employee_id, asked, asked + APPROVAL_SLA)]
    # Paid into the old account every seeded month they were paid.
    assert paid == into_an_account
    assert flagged == 0
    return employee_id, paid


async def compute_anchor_month(database: Database, anchor: date) -> SeededMonth:
    """Compute the anchor's own month as the compute job would: after the seeded months, today."""
    months = (*seeded_periods(anchor, SHIPPED), Period.of(anchor))
    async with (
        sessions_on(database.owner_url, FrozenClock(anchor)) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        structure_id = await session.scalar(
            select(SalaryStructure.id).where(SalaryStructure.is_default)
        )
        assert structure_id is not None
        people = await stored_people(session, standard_structure(structure_id), months)
    *_, current = seeded_history(
        [stored.person for stored in people.values()],
        months,
        SHIPPED,
        window_start=attendance_window_start(anchor),
        today=anchor,
    )
    return current


def missing_banks(month: SeededMonth) -> list[tuple[uuid.UUID, Severity]]:
    """Who the month finds without a bank account, and how severe that is."""
    return [
        (anomaly.employee_id, anomaly.severity)
        for anomaly in month.anomalies
        if anomaly.rule is AnomalyRule.MISSING_BANK
    ]


async def test_someone_in_pune_waits_for_hr_to_pay_them_into_a_new_account(
    company: Database,
) -> None:
    employee_id, paid = waiting_bank_change(company, SEEDED_ANCHOR)

    current = await compute_anchor_month(company, SEEDED_ANCHOR)

    assert paid == len(SEEDED_MONTHS)
    # The anchor month's run will find no account to pay them into.
    assert missing_banks(current) == [(employee_id, Severity.HIGH)]


# Any anchor: the stack and the end-to-end journeys seed with today as the anchor, and the
# journeys run today's month.

SMALL_SEED: Final = 7
# Twenty people put no one in Pune but Rohan; at 22, two others in Pune could ask for a bank change.
SMALL_SIZE: Final = 22
NO_RULES_ANCHOR: Final = date(2027, 4, 1)  # FY 2027-28, which no rules file covers yet
RESULT_TABLES: Final = (
    "app.payroll_runs",
    "app.payroll_run_totals",
    "app.payslips",
    "app.payslip_lines",
    "app.payroll_anomalies",
)


@contextmanager
def small_company_at(admin_url: str, roles: Roles, anchor: date) -> Iterator[Database]:
    """A small demo company, every part seeded at `anchor`; dropped afterwards."""
    database = create_database(admin_url, roles)
    try:
        run_migrations(database.owner_url)
        result = asyncio.run(
            seed_database(
                database.owner_url,
                seed=SMALL_SEED,
                size=SMALL_SIZE,
                anchor=anchor,
                gateway=fake_gateway(),
            )
        )
        assert result.parts == tuple(SeedPart)
        yield database
    finally:
        drop_database(admin_url, database.name)


@pytest.mark.parametrize(
    ("anchor", "seeded"),
    [
        # The year's first month: no month before it to run, nothing to carry.
        (date(2026, 4, 6), 0),
        (date(2026, 10, 26), 6),
        # The first of a month: October was run and finalized this morning.
        (date(2026, 11, 1), 7),
        (date(2026, 12, 10), 8),
        # The year's last day: April to February, and March left to run.
        (date(2027, 3, 31), 11),
    ],
    ids=str,
)
def test_at_any_anchor_with_rules_the_anchor_s_month_is_left_to_run(
    admin_url: str, roles: Roles, anchor: date, seeded: int
) -> None:
    months = [Period(2026, 4).shift(ahead).key for ahead in range(seeded)]

    with small_company_at(admin_url, roles, anchor) as database:
        runs = fetch_all(
            database.owner_url, "SELECT period, status FROM app.payroll_runs ORDER BY period"
        )
        employee_id, _ = waiting_bank_change(database, anchor)
        _, priya = persona_ids(database, Persona.PRIYA)
        deducted = dict(
            fetch_all(
                database.owner_url,
                "SELECT p.employee_id, sum(l.amount) FROM app.payslips p "
                "JOIN app.payslip_lines l ON l.payslip_id = p.id AND l.code = 'TDS' "
                "GROUP BY p.employee_id",
            )
        )
        current = asyncio.run(compute_anchor_month(database, anchor))

    # April to the month before the anchor's: the latest finalized, the rest paid.
    assert [period for period, _ in runs] == months
    assert [status for _, status in runs] == (
        ["paid"] * (len(months) - 1) + ["finalized"] if months else []
    )
    # The anchor's month: exactly one person without a bank account, and Priya paid.
    assert current.period == Period.of(anchor)
    assert missing_banks(current) == [(employee_id, Severity.HIGH)]
    assert priya in {payslip.employee_id for payslip in current.payslips}
    # The year's tax so far is what the seeded runs deducted.
    assert {payslip.employee_id: payslip.tax.tds_to_date for payslip in current.payslips} == {
        payslip.employee_id: deducted.get(payslip.employee_id, Decimal(0))
        for payslip in current.payslips
    }


def test_an_anchor_without_rules_gets_the_default_structure_and_no_runs(
    admin_url: str, roles: Roles
) -> None:
    assert SHIPPED.get(Period.of(NO_RULES_ANCHOR).fy) is None

    with small_company_at(admin_url, roles, NO_RULES_ANCHOR) as database:
        structures = fetch_all(
            database.owner_url, "SELECT name, is_default, active FROM app.salary_structures"
        )
        counts = {
            table: fetch_all(database.owner_url, f"SELECT count(*) FROM {table}")[0][0]  # noqa: S608
            for table in RESULT_TABLES
        }
        # The bank change needs no run: it waits for HR all the same.
        waiting_bank_change(database, NO_RULES_ANCHOR)

    assert structures == [("Standard", True, True)]
    assert counts == dict.fromkeys(RESULT_TABLES, 0)
