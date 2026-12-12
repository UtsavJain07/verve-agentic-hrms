"""The compute job with the pay engine, on the seeded company.

The demo payroll paid April to September 2026 through the seed's own path. October's compute
must agree with it: for the same month the job stores the same payslips, lines, totals and
anomalies, in the same shapes, as the seed's functions compute. Someone in Pune has closed their
salary account, so October finds no account to pay them into. Last, a month of a thousand people
computes in under five seconds.
"""

import time
import uuid
from collections.abc import Callable
from datetime import date, timedelta
from typing import Final

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.payroll import compute_event, computed, new_run, read_run, rules_book, take_step
from testkit.rls import sessions_on
from testkit.timing import budget
from verve.core.clock import FrozenClock
from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.identity.schemas import Persona
from verve.modules.payroll import compute
from verve.modules.payroll.engine.records import (
    basis_record,
    component_records,
    department_records,
    tax_record,
)
from verve.modules.payroll.engine.types import Period
from verve.modules.payroll.models import SalaryStructure
from verve.modules.payroll.rules import RulesBook
from verve.seed.payroll import (
    SeededMonth,
    StoredPerson,
    attendance_window_start,
    seeded_history,
    standard_structure,
    stored_people,
)

type SignIn = Callable[[Persona], dict[str, str]]

ANCHOR: Final = date(2026, 10, 26)
OCTOBER: Final = Period(2026, 10)
# April to October: the seeded months, and October, which builds on them.
MONTHS: Final = tuple(Period(2026, month) for month in range(4, 11))
API: Final = "/api/v1"
THOUSAND: Final = 1000
COMPUTE_SECONDS: Final = 5.0


@pytest.fixture(autouse=True)
def book(api: httpx.AsyncClient, company_app: FastAPI) -> RulesBook:  # noqa: ARG001 - started
    """The rules the package ships, as the API loaded them."""
    return rules_book(company_app)


def employed_in_october(owner_url: str) -> int:
    ((count,),) = fetch_all(
        owner_url,
        "SELECT count(*) FROM app.employees WHERE join_date <= '2026-10-31' "
        "AND (exit_date IS NULL OR exit_date >= '2026-10-01')",
    )
    return int(count)


async def seeds_october(
    company: Database, book: RulesBook
) -> tuple[SeededMonth, dict[uuid.UUID, StoredPerson]]:
    """October as the seed's functions compute it, after the months it seeded."""
    async with (
        sessions_on(company.owner_url, FrozenClock(ANCHOR)) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        structure_id = await session.scalar(
            select(SalaryStructure.id).where(SalaryStructure.is_default)
        )
        assert structure_id is not None
        people = await stored_people(session, standard_structure(structure_id), MONTHS)
    history = seeded_history(
        [stored.person for stored in people.values()],
        MONTHS,
        book,
        window_start=attendance_window_start(ANCHOR),
    )
    return history[-1], people


async def test_october_finds_no_account_for_the_person_who_asked_for_a_new_one(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs, book: RulesBook
) -> None:
    meera, rohan = as_(Persona.MEERA), as_(Persona.ROHAN)

    run = await computed(api, meera, company.owner_url, jobs.deps, await new_run(api, meera))

    rules = book.get("2026-27")
    assert rules is not None
    assert (run["status"], run["rules_version"]) == ("computed", rules.version)
    assert run["people"] == employed_in_october(company.owner_url)
    ((asker,),) = fetch_all(
        company.owner_url,
        "SELECT employee_id FROM app.bank_change_requests WHERE status = 'pending'",
    )
    missing_bank = fetch_all(
        company.owner_url,
        "SELECT employee_id, severity, status FROM app.payroll_anomalies "
        "WHERE run_id = %s AND rule = 'missing_bank'",
        (run["id"],),
    )
    assert missing_bank == [(asker, "high", "open")]
    ((bank_on_payslip,),) = fetch_all(
        company.owner_url,
        "SELECT bank_masked FROM app.payslips WHERE run_id = %s AND employee_id = %s",
        (run["id"], asker),
    )
    assert bank_on_payslip is None
    # It is the only high one: once Meera accepts it, the run goes for review, and Rohan
    # finalizes it.
    listed = await api.get(f"{API}/payroll/runs/{run['id']}/anomalies", headers=meera)
    high = [item for item in listed.json() if item["severity"] == "high"]
    assert [(item["employee"]["id"], item["rule"]) for item in high] == [
        (str(asker), "missing_bank")
    ]
    accepted = await api.post(
        f"{API}/payroll/anomalies/accept",
        json={
            "items": [{"id": high[0]["id"], "version": high[0]["version"]}],
            "note": "Bank details are on their way.",
        },
        headers=meera,
    )
    assert accepted.status_code == 200, accepted.text
    submitted = await take_step(
        api, meera, await read_run(api, meera, run["id"]), "submit-review", {"note": "Ready."}
    )
    assert submitted.status_code == 200, submitted.text
    finalized = await take_step(api, rohan, submitted.json(), "finalize")
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()["status"] == "finalized"


async def test_a_computed_month_stores_what_the_seed_computes_for_it(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    company_app: FastAPI,
    jobs: Jobs,
    book: RulesBook,
) -> None:
    # On 2 November every day of October is past, as for a seeded month computed after it ended.
    company_app.state.clock.advance(timedelta(days=7))
    jobs.deps.clock.advance(timedelta(days=7))
    meera = as_(Persona.MEERA)
    run = await computed(
        api, meera, company.owner_url, jobs.deps, await new_run(api, meera, OCTOBER.key)
    )
    october, people = await seeds_october(company, book)

    payslips = fetch_all(
        company.owner_url,
        "SELECT employee_id, working_days, eligible_days, lop_days, paid_days, monthly_ctc, "
        "gross, deductions, net, employer, esi_eligible, tax, title, grade, structure_name, "
        "rules_version FROM app.payslips WHERE run_id = %s ORDER BY employee_code",
        (run["id"],),
    )
    assert payslips == [
        (
            payslip.employee_id,
            payslip.working_days,
            payslip.eligible_days,
            payslip.lop_days,
            payslip.paid_days,
            payslip.monthly_ctc,
            payslip.gross,
            payslip.total_deductions,
            payslip.net,
            payslip.employer_total,
            payslip.esi_eligible,
            tax_record(payslip.tax),
            *people[payslip.employee_id].job_on(OCTOBER.end),
            "Standard",
            payslip.rules_version,
        )
        for payslip in october.payslips
    ]
    lines = fetch_all(
        company.owner_url,
        "SELECT p.employee_id, l.code, l.kind, l.label, l.amount, l.basis, l.sort_order "
        "FROM app.payslip_lines l JOIN app.payslips p ON p.id = l.payslip_id "
        "WHERE l.run_id = %s",
        (run["id"],),
    )
    assert {
        (person, code): (kind, label, amount, basis, place)
        for person, code, kind, label, amount, basis, place in lines
    } == {
        (payslip.employee_id, line.code.value): (
            line.kind.value,
            line.label,
            line.amount,
            basis_record(line.basis),
            place,
        )
        for payslip in october.payslips
        for group in (payslip.earnings, payslip.deductions, payslip.employer)
        for place, line in enumerate(group, start=1)
    }
    anomalies = fetch_all(
        company.owner_url,
        "SELECT employee_id, rule, severity, details FROM app.payroll_anomalies WHERE run_id = %s",
        (run["id"],),
    )
    assert {(person, rule): rest for person, rule, *rest in anomalies} == {
        (anomaly.employee_id, anomaly.rule.value): [anomaly.severity.value, dict(anomaly.details)]
        for anomaly in october.anomalies
    }
    totals = fetch_all(
        company.owner_url,
        "SELECT employees, gross, deductions, net, employer, ctc, lop_days, by_department, "
        "by_component, rules_version FROM app.payroll_run_totals WHERE run_id = %s",
        (run["id"],),
    )
    summary = october.summary
    names = {
        stored.person.facts.department_id: stored.department_name for stored in people.values()
    }
    assert totals == [
        (
            summary.employees,
            summary.gross,
            summary.deductions,
            summary.net,
            summary.employer,
            summary.ctc,
            summary.lop_days,
            department_records(summary, names),
            component_records(summary),
            october.rules_version,
        )
    ]


async def test_a_thousand_people_compute_in_under_five_seconds(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    request: pytest.FixtureRequest,
) -> None:
    added = THOUSAND - employed_in_october(company.owner_url)
    # Copies of someone paid every month: their pay, bank account and October's attendance.
    fetch_all(
        company.owner_url,
        "INSERT INTO app.employees (id, code, first_name, last_name, preferred_name, work_email, "
        "title, grade, department_id, location_id, manager_id, employment_type, status, "
        "join_date, exit_date, exit_reason, skills, tile_color, created_at, updated_at, version) "
        "SELECT gen_random_uuid(), 'EMP-' || (5000 + g), 'Load', 'Person ' || g, NULL, "
        "'load.person.' || g || '@example.com', e.title, e.grade, e.department_id, "
        "e.location_id, e.manager_id, e.employment_type, 'active', e.join_date, NULL, NULL, "
        "e.skills, e.tile_color, e.created_at, e.updated_at, 1 "
        "FROM app.employees e, generate_series(1, %s) g WHERE e.code = 'EMP-1028' RETURNING id",
        (added,),
    )
    for statement in (
        "INSERT INTO app.compensations (id, employee_id, effective_from, annual_ctc, currency, "
        "reason, structure_id, created_at, updated_at, version) "
        "SELECT gen_random_uuid(), n.id, c.effective_from, c.annual_ctc, c.currency, c.reason, "
        "c.structure_id, c.created_at, c.updated_at, 1 FROM app.employees n, app.compensations c "
        "JOIN app.employees t ON t.id = c.employee_id "
        "WHERE n.first_name = 'Load' AND t.code = 'EMP-1028' RETURNING id",
        "INSERT INTO app.employee_private (employee_id, bank_masked, pan_masked, created_at, "
        "updated_at, version) SELECT n.id, p.bank_masked, p.pan_masked, p.created_at, "
        "p.updated_at, 1 FROM app.employees n, app.employee_private p "
        "JOIN app.employees t ON t.id = p.employee_id "
        "WHERE n.first_name = 'Load' AND t.code = 'EMP-1028' RETURNING employee_id",
        "INSERT INTO app.attendance (id, employee_id, work_date, status, check_in, check_out, "
        "minutes, mode, source, note, created_at, updated_at, version) "
        "SELECT gen_random_uuid(), n.id, a.work_date, a.status, a.check_in, a.check_out, "
        "a.minutes, a.mode, a.source, a.note, a.created_at, a.updated_at, 1 "
        "FROM app.employees n, app.attendance a JOIN app.employees t ON t.id = a.employee_id "
        "WHERE n.first_name = 'Load' AND t.code = 'EMP-1028' AND a.work_date >= '2026-10-01' "
        "RETURNING id",
    ):
        assert fetch_all(company.owner_url, statement)
    meera = as_(Persona.MEERA)
    run = await new_run(api, meera)
    asked = await take_step(api, meera, run, "compute")
    assert asked.status_code == 202, asked.text

    started = time.perf_counter()
    await compute.run(jobs.deps, compute_event(company.owner_url, run["id"]))
    elapsed = time.perf_counter() - started

    # A JUnit report shows the time as a property of the test.
    request.node.user_properties.append(("compute_seconds", round(elapsed, 3)))
    done = await read_run(api, meera, run["id"])
    assert (done["status"], done["people"]) == ("computed", THOUSAND)
    ((payslips, refused),) = fetch_all(
        company.owner_url,
        "SELECT (SELECT count(*) FROM app.payslips WHERE run_id = %s), "
        "(SELECT count(*) FROM app.payroll_anomalies WHERE run_id = %s "
        "AND rule = 'compute_error')",
        (run["id"], run["id"]),
    )
    assert payslips + refused == THOUSAND
    assert payslips >= THOUSAND - added
    assert elapsed < budget(COMPUTE_SECONDS)
