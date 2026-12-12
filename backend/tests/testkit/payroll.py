"""Payroll for tests: rows written as the schema owner, runs driven through the API, a stand-in
pay engine, and attempts that tell the guards apart.

The owner's rows use months of FY2025-26, so they never meet the runs the demo seed writes or the
runs tests make through the API (October and September 2026). Meera computes and submits every
run; Rohan finalizes and pays, as four-eyes requires. Results are written while a run is still
open, and only then is the run finalized: the guard triggers refuse results for a final run, even
from the owner.
"""

import dataclasses
import json
import random
import uuid
from collections.abc import AsyncIterator, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Final, LiteralString

import httpx
import psycopg
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from testkit.databases import fetch_all
from testkit.rls import CHANGED, INSUFFICIENT_PRIVILEGE, REFUSED, UNCHANGED, sqlstate
from verve.core.clock import FrozenClock
from verve.core.context import RequestContext
from verve.core.db import libpq_url, make_session_factory, sqlalchemy_url
from verve.core.ids import IdFactory
from verve.core.rls import CONTEXT_KEY, enable_break_glass
from verve.core.security import Principal
from verve.jobs.deps import JobDeps
from verve.modules.identity.schemas import Persona
from verve.modules.payroll import compute
from verve.modules.payroll.inputs import Person, RunInputs
from verve.modules.payroll.models import AnomalyRule, AnomalySeverity, LineKind
from verve.modules.payroll.results import (
    AnomalyResult,
    LineResult,
    PayslipResult,
    PersonPay,
    TotalsResult,
)
from verve.modules.payroll.rules import Rules, RulesBook

RECORD_FINAL: Final = "VR001"
CHECK_VIOLATION: Final = "23514"
# The outcome of an attempt a guard trigger refused: the run is final, or the writer cannot see it.
GUARDED: Final = "F"
RULES_VERSION: Final = "FY2025-26+0123456789ab"
STRUCTURE_NAME: Final = "Testkit structure"
# The people who get a payslip in every run with results.
PAID_PEOPLE: Final = (Persona.PRIYA, Persona.ARJUN, Persona.MEERA, Persona.ROHAN, Persona.KABIR)
COMPUTED_AT: Final = datetime(2026, 1, 1, tzinfo=UTC)
SUBMITTED_AT: Final = datetime(2026, 1, 2, tzinfo=UTC)
# A tax projection as the compute stores one: amounts as decimal strings.
TAX: Final = {
    "projected_income": "1140000.00",
    "standard_deduction": "75000.00",
    "taxable_income": "1065000.00",
    "slab_tax": "56500.00",
    "rebate": "0.00",
    "marginal_relief": "0.00",
    "surcharge": "0.00",
    "cess": "2260.00",
    "annual_tax": "58760.00",
    "tds_to_date": "29380.00",
    "months_left": 6,
    "tds": "4897.00",
}


@dataclass(frozen=True, slots=True)
class PayrollRows:
    """The payroll rows `add_payroll_rows` wrote.

    Attributes:
        structure: A salary structure, not the default.
        paid_run: A paid run with results (`2025-04`).
        finalized_run: A finalized run with results (`2025-05`).
        review_run: A run in review with results (`2025-06`).
        computed_run: A computed run with results (`2025-07`).
        draft_run: A draft run without results (`2025-08`).
        pending_change: Priya's bank-account change, waiting for HR.
        approved_change: Arjun's bank-account change, approved.
    """

    structure: uuid.UUID
    paid_run: uuid.UUID
    finalized_run: uuid.UUID
    review_run: uuid.UUID
    computed_run: uuid.UUID
    draft_run: uuid.UUID
    pending_change: uuid.UUID
    approved_change: uuid.UUID


def add_payroll_rows(owner_url: str, people: Mapping[Persona, Principal]) -> PayrollRows:
    """Write a structure, a run in each state and two bank-account changes, as the owner.

    Args:
        owner_url: The schema owner's URL of a seeded company.
        people: The personas, as principals.

    Returns:
        The ids of what was written.
    """
    meera, rohan = people[Persona.MEERA].user_id, people[Persona.ROHAN].user_id
    paid = [people[persona].employee_id for persona in PAID_PEOPLE]
    with psycopg.connect(libpq_url(owner_url)) as conn:
        structure = _one(
            conn,
            "INSERT INTO app.salary_structures (name, basic_pct, hra_pct_of_basic, "
            "employer_pf_in_ctc, is_default, active, created_at, updated_at, version) "
            "VALUES (%s, 0.5000, 0.4000, true, false, true, now(), now(), 1) RETURNING id",
            (STRUCTURE_NAME,),
        )
        runs = {
            period: _add_run(conn, period, status, meera)
            for period, status in (
                ("2025-04", "in_review"),
                ("2025-05", "in_review"),
                ("2025-06", "in_review"),
                ("2025-07", "computed"),
                ("2025-08", "draft"),
            )
        }
        for period in ("2025-04", "2025-05", "2025-06", "2025-07"):
            _add_results(conn, runs[period], period, structure, paid)
        for period in ("2025-04", "2025-05"):
            conn.execute(
                "UPDATE app.payroll_runs SET status = 'finalized', finalized_by = %s, "
                "finalized_at = now(), updated_at = now(), version = version + 1 WHERE id = %s",
                (rohan, runs[period]),
            )
        conn.execute(
            "UPDATE app.payroll_runs SET status = 'paid', paid_by = %s, paid_at = now(), "
            "updated_at = now(), version = version + 1 WHERE id = %s",
            (rohan, runs["2025-04"]),
        )
        pending = _add_change(conn, people[Persona.PRIYA].employee_id, "pending")
        approved = _add_change(conn, people[Persona.ARJUN].employee_id, "approved")
    return PayrollRows(
        structure=structure,
        paid_run=runs["2025-04"],
        finalized_run=runs["2025-05"],
        review_run=runs["2025-06"],
        computed_run=runs["2025-07"],
        draft_run=runs["2025-08"],
        pending_change=pending,
        approved_change=approved,
    )


def _one(conn: psycopg.Connection[Any], query: LiteralString, params: tuple[Any, ...]) -> uuid.UUID:
    row = conn.execute(query, params).fetchone()
    assert row is not None
    found: uuid.UUID = row[0]
    return found


def _add_run(conn: psycopg.Connection[Any], period: str, status: str, by: uuid.UUID) -> uuid.UUID:
    computed = status != "draft"
    submitted = status == "in_review"
    return _one(
        conn,
        "INSERT INTO app.payroll_runs (period, fy, status, rules_version, created_by, "
        "computed_by, computed_at, submitted_by, submitted_at, created_at, updated_at, version) "
        "VALUES (%s, 'FY2025-26', %s, %s, %s, %s, %s, %s, %s, now(), now(), 1) RETURNING id",
        (
            period,
            status,
            RULES_VERSION if computed else None,
            by,
            by if computed else None,
            COMPUTED_AT if computed else None,
            by if submitted else None,
            SUBMITTED_AT if submitted else None,
        ),
    )


def _add_results(
    conn: psycopg.Connection[Any],
    run_id: uuid.UUID,
    period: str,
    structure: uuid.UUID,
    employees: list[uuid.UUID],
) -> None:
    """Write a payslip with two lines and an open anomaly per person, and the run's totals."""
    conn.execute(
        "INSERT INTO app.payslips (run_id, employee_id, period, employee_code, employee_name, "
        "title, grade, department_id, department_name, location_id, location_name, state, "
        "structure_id, structure_name, pan_masked, bank_masked, working_days, eligible_days, "
        "lop_days, paid_days, monthly_ctc, gross, deductions, net, employer, esi_eligible, tax, "
        "rules_version, created_at, updated_at, version) "
        "SELECT %s, e.id, %s, e.code, e.first_name || ' ' || e.last_name, e.title, e.grade, "
        "e.department_id, d.name, e.location_id, l.name, l.state_code, %s, %s, NULL, "
        "'XXXXXX1234', 22, 22, 0, 22, 100000.00, 95000.00, 12000.00, 83000.00, 1800.00, false, "
        "%s::jsonb, %s, now(), now(), 1 "
        "FROM app.employees e JOIN app.departments d ON d.id = e.department_id "
        "JOIN app.locations l ON l.id = e.location_id WHERE e.id = ANY(%s)",
        (run_id, period, structure, STRUCTURE_NAME, json.dumps(TAX), RULES_VERSION, employees),
    )
    for kind, code, label, amount in (
        ("earning", "BASIC", "Basic", "50000.00"),
        ("deduction", "PF_EE", "Provident fund", "1800.00"),
    ):
        conn.execute(
            "INSERT INTO app.payslip_lines (run_id, payslip_id, kind, code, label, amount, basis, "
            "sort_order, created_at, updated_at, version) "
            "SELECT run_id, id, %s, %s, %s, %s, '{}'::jsonb, 1, now(), now(), 1 "
            "FROM app.payslips WHERE run_id = %s",
            (kind, code, label, amount, run_id),
        )
    conn.execute(
        "INSERT INTO app.payroll_anomalies (run_id, employee_id, rule, severity, details, status, "
        "created_at, updated_at, version) "
        "SELECT %s, id, 'lop_over', 'low', jsonb_build_object('lop_days', '6'), 'open', now(), "
        "now(), 1 FROM app.employees WHERE id = ANY(%s)",
        (run_id, employees),
    )
    count = len(employees)
    conn.execute(
        "INSERT INTO app.payroll_run_totals (run_id, employees, gross, deductions, net, "
        "employer, ctc, lop_days, by_department, by_component, rules_version, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, 0, '[]'::jsonb, '[]'::jsonb, %s, now())",
        (
            run_id,
            count,
            95000 * count,
            12000 * count,
            83000 * count,
            1800 * count,
            100000 * count,
            RULES_VERSION,
        ),
    )


def _add_change(conn: psycopg.Connection[Any], employee_id: uuid.UUID, status: str) -> uuid.UUID:
    return _one(
        conn,
        "INSERT INTO app.bank_change_requests (employee_id, account_masked, reason, status, "
        "decided_at, created_at, updated_at, version) "
        "VALUES (%s, 'XXXXXXXX9876', 'New salary account', %s, "
        "CASE WHEN %s = 'pending' THEN NULL ELSE now() END, now(), now(), 1) RETURNING id",
        (employee_id, status, status),
    )


@asynccontextmanager
async def one_connection(url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Yield the application's session factory on a pool of one connection, reused by all."""
    clock = FrozenClock(date(2026, 10, 26))
    engine = create_async_engine(sqlalchemy_url(url), pool_size=1, max_overflow=0)
    try:
        yield make_session_factory(
            engine, clock=clock, ids=IdFactory(clock, random.Random(0), "test")
        )
    finally:
        await engine.dispose()


async def attempt(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    statement: str,
    params: Mapping[str, Any],
    *,
    break_glass: bool = False,
) -> str:
    """Run one statement for `context` in a transaction that is rolled back.

    Args:
        sessions: The session factory.
        context: Who acts; `None` for no context.
        statement: The SQL.
        params: Its parameters.
        break_glass: Whether to turn on an admin's break-glass read first.

    Returns:
        `R` if it changed a row, `N` if it matched none, `D` if privileges or a policy refused
        it, `F` if a guard trigger refused it.
    """
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            if break_glass:
                await enable_break_glass(session)
            result = await session.execute(text(statement), params)
            changed = result.rowcount
        except DBAPIError as exc:
            code = sqlstate(exc)
            if code == INSUFFICIENT_PRIVILEGE:
                return REFUSED
            if code == RECORD_FINAL:
                return GUARDED
            raise
        finally:
            await session.rollback()
    return CHANGED if changed else UNCHANGED


async def visible_rows(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    table: str,
    *,
    break_glass: bool = False,
) -> int:
    """Count the rows of `table` that `context` sees, with break-glass on if asked."""
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            if break_glass:
                await enable_break_glass(session)
            query = text(f"SELECT count(*) FROM {table}")  # noqa: S608 - the tests' own names
            count: int = (await session.execute(query)).scalar_one()
        finally:
            await session.rollback()
    return count


async def owner_attempt(owner_url: str, statement: str, params: Mapping[str, Any]) -> str | None:
    """Run one statement as the schema owner in a transaction that is rolled back.

    The owner is not held by row-level security, but the guard triggers and the CHECKs hold it.

    Returns:
        The SQLSTATE it failed with, or `None` when it succeeded.
    """
    engine = create_async_engine(sqlalchemy_url(owner_url), pool_size=1, max_overflow=0)
    try:
        async with engine.connect() as conn:
            try:
                await conn.execute(text(statement), params)
            except DBAPIError as exc:
                return sqlstate(exc)
            finally:
                await conn.rollback()
    finally:
        await engine.dispose()
    return None


# Runs through the API

# Runs made through the API are of the anchor's month or the one before, both in FY2026-27.
THIS_MONTH: Final = "2026-10"
LAST_MONTH: Final = "2026-09"
BOOK_YEAR: Final = "2026-27"
API: Final = "/api/v1"

type Raised = Mapping[str, Sequence[tuple[AnomalyRule, AnomalySeverity, Mapping[str, str]]]]


def rules_book(app: FastAPI) -> RulesBook:
    """Return the rules the running API loaded: the package's own, which cover FY2026-27.

    Call it once the app's lifespan has started (after the `api` fixture), which loads them.
    """
    book: RulesBook = app.state.payroll_rules
    assert book.get(BOOK_YEAR) is not None, "the package's rules must cover FY2026-27"
    return book


def with_rules(deps: JobDeps, book: RulesBook) -> JobDeps:
    """Return the worker's dependencies with other payroll rules."""
    return dataclasses.replace(deps, payroll_rules=book)


async def new_run(
    api: httpx.AsyncClient, headers: dict[str, str], period: str = THIS_MONTH
) -> dict[str, Any]:
    """Create a run and return it."""
    response = await api.post(f"{API}/payroll/runs", json={"period": period}, headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def read_run(api: httpx.AsyncClient, headers: dict[str, str], run_id: str) -> dict[str, Any]:
    """Read a run as it is now."""
    response = await api.get(f"{API}/payroll/runs/{run_id}", headers=headers)
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def take_step(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    run: Mapping[str, Any],
    step: str,
    body: Mapping[str, Any] | None = None,
) -> httpx.Response:
    """Take one step on a run (`compute`, `submit-review`, ...) with the version last read."""
    return await api.post(
        f"{API}/payroll/runs/{run['id']}/{step}",
        json=dict(body) if body is not None else None,
        headers=headers | {"If-Match": f'"{run["version"]}"'},
    )


def compute_event(owner_url: str, run_id: str) -> uuid.UUID:
    """Return the id of the latest compute request of a run."""
    rows = fetch_all(
        owner_url,
        "SELECT id FROM app.domain_events WHERE topic = 'payroll.compute_requested' "
        "AND aggregate_id = %s ORDER BY occurred_at DESC, id DESC LIMIT 1",
        (run_id,),
    )
    assert rows, "the run has no compute request"
    event_id: uuid.UUID = rows[0][0]
    return event_id


async def computed(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    owner_url: str,
    deps: JobDeps,
    run: Mapping[str, Any],
) -> dict[str, Any]:
    """Ask for a run's compute, run the job at once and return the run as it then is."""
    response = await take_step(api, headers, run, "compute")
    assert response.status_code == 202, response.text
    await compute.run(deps, compute_event(owner_url, str(run["id"])))
    return await read_run(api, headers, str(run["id"]))


# A stand-in for the pay engine


@dataclass
class FakeCalculator:
    """Pays everyone a fixed payslip and raises the anomalies a test names.

    Attributes:
        inputs: The month's inputs.
        rules_version: The version of the rules it was given.
        raised: Anomalies to raise, by employee code.
        refused: Employee codes whose inputs it refuses, as the engine refuses missing pay.
        net: The net pay of every payslip.
        paid: The payslips made so far.
    """

    inputs: RunInputs
    rules_version: str
    raised: Raised
    refused: frozenset[str]
    net: Decimal
    paid: list[PayslipResult] = field(default_factory=list)

    def pay(self, person: Person) -> PersonPay:
        anomalies = tuple(
            AnomalyResult(person.id, rule, severity, details)
            for rule, severity, details in self.raised.get(person.code, ())
        )
        if person.code in self.refused:
            refusal = AnomalyResult(
                person.id,
                AnomalyRule.COMPUTE_ERROR,
                AnomalySeverity.HIGH,
                {"code": "no_pay_revision", "message": "No pay revision covers the month."},
            )
            return PersonPay(None, (refusal, *anomalies))
        days = Decimal(len(self.inputs.working_dates[person.location_id]))
        gross = Decimal("50000.00")
        payslip = PayslipResult(
            person=person,
            structure=self.inputs.default_structure,
            working_days=days,
            eligible_days=days,
            lop_days=Decimal(0),
            paid_days=days,
            monthly_ctc=Decimal("52000.00"),
            gross=gross,
            deductions=gross - self.net,
            net=self.net,
            employer=Decimal("1800.00"),
            esi_eligible=False,
            tax=TAX,
            lines=(
                LineResult(LineKind.EARNING, "BASIC", "Basic", gross, {"rate": "1"}, 1),
                LineResult(LineKind.DEDUCTION, "TDS", "Income tax", gross - self.net, {}, 1),
                LineResult(LineKind.EMPLOYER, "PF_ER", "Provident fund", Decimal("1800.00"), {}, 1),
            ),
        )
        self.paid.append(payslip)
        return PersonPay(payslip, anomalies)

    def totals(self) -> TotalsResult:
        count = len(self.paid)
        gross = sum((payslip.gross for payslip in self.paid), Decimal(0))
        net = sum((payslip.net for payslip in self.paid), Decimal(0))
        employer = sum((payslip.employer for payslip in self.paid), Decimal(0))
        ctc = sum((payslip.monthly_ctc for payslip in self.paid), Decimal(0))
        return TotalsResult(
            employees=count,
            gross=gross,
            deductions=gross - net,
            net=net,
            employer=employer,
            ctc=ctc,
            lop_days=Decimal(0),
            by_department=[],
            by_component=[
                {
                    "kind": "earning",
                    "code": "BASIC",
                    "label": "Basic",
                    "employees": count,
                    "amount": str(gross),
                }
            ],
        )


def fake_engine(
    *,
    raised: Raised | None = None,
    refused: Iterable[str] = (),
    net: Decimal = Decimal("45000.00"),
) -> Callable[[RunInputs, Rules], FakeCalculator]:
    """Return a stand-in for `calculate.prepare`, for `monkeypatch.setattr`."""

    def prepare(inputs: RunInputs, rules: Rules) -> FakeCalculator:
        return FakeCalculator(inputs, rules.version, raised or {}, frozenset(refused), net)

    return prepare
