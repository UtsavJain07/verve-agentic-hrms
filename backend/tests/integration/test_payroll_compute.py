"""The payroll compute job on the seeded company: loading a month, progress, the token rule,
recomputes, anomalies across recomputes, and failures.

The job is called directly, as the worker would call it for one `payroll.compute_requested`
event. A stand-in pays everyone the same, so these tests check what the job does with the pay
engine's answers; the engine's own arithmetic has tests of its own.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.payroll import (
    FakeCalculator,
    compute_event,
    computed,
    fake_engine,
    new_run,
    read_run,
    rules_book,
    take_step,
    with_rules,
)
from verve.core.broker import PAYROLL_PROGRESS_EVENT, BrokerEvent
from verve.core.context import system_context
from verve.core.db import transaction
from verve.core.security import Principal
from verve.jobs.deps import JobDeps
from verve.modules.identity.schemas import Persona
from verve.modules.payroll import calculate, compute
from verve.modules.payroll.inputs import RunInputs, load_inputs
from verve.modules.payroll.models import AnomalyRule, AnomalySeverity
from verve.modules.payroll.periods import Month
from verve.modules.payroll.results import ComputeDataError
from verve.modules.payroll.rules import Rules, RulesBook

type SignIn = Callable[[Persona], dict[str, str]]

API: Final = "/api/v1"
OCTOBER: Final = Month(2026, 10)
APRIL: Final = Month(2026, 4)
MISSING_BANK: Final = (AnomalyRule.MISSING_BANK, AnomalySeverity.HIGH, {"bank": "missing"})
LOP_SIX: Final = (AnomalyRule.LOP_OVER, AnomalySeverity.LOW, {"lop_days": "6.0"})
LOP_SEVEN: Final = (AnomalyRule.LOP_OVER, AnomalySeverity.LOW, {"lop_days": "7.0"})
NET_CHANGE: Final = (
    AnomalyRule.NET_CHANGE,
    AnomalySeverity.MEDIUM,
    {"net": "45000.00", "previous_net": "30000.00"},
)
ACCEPT_NOTE: Final = "Checked with the team lead."


@pytest.fixture(autouse=True)
def book(api: httpx.AsyncClient, company_app: FastAPI) -> RulesBook:  # noqa: ARG001 - started
    """The API's rules, covering FY2026-27; the app must have started to have loaded them."""
    return rules_book(company_app)


@pytest.fixture
def deps(jobs: Jobs, book: RulesBook) -> JobDeps:
    return with_rules(jobs.deps, book)


@pytest.fixture(autouse=True)
def stand_in_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calculate, "prepare", fake_engine())


def code_of(owner_url: str, person: Principal) -> str:
    ((code,),) = fetch_all(
        owner_url, "SELECT code FROM app.employees WHERE id = %s", (person.employee_id,)
    )
    return str(code)


def employed_in_october(owner_url: str) -> int:
    ((count,),) = fetch_all(
        owner_url,
        "SELECT count(*) FROM app.employees WHERE join_date <= '2026-10-31' "
        "AND (exit_date IS NULL OR exit_date >= '2026-10-01')",
    )
    return int(count)


def hr_users(owner_url: str) -> list[uuid.UUID]:
    rows = fetch_all(
        owner_url, "SELECT id FROM app.users WHERE role = 'hr' AND is_active ORDER BY id"
    )
    return [user_id for (user_id,) in rows]


def anomalies_of(owner_url: str, run_id: str) -> dict[tuple[str, str], tuple[Any, ...]]:
    """The run's anomalies by (employee code, rule): id, status, details, note, version."""
    rows = fetch_all(
        owner_url,
        "SELECT e.code, a.rule, a.id, a.status, a.details, a.note, a.version "
        "FROM app.payroll_anomalies a JOIN app.employees e ON e.id = a.employee_id "
        "WHERE a.run_id = %s",
        (run_id,),
    )
    return {(code, rule): tuple(rest) for code, rule, *rest in rows}


def payslips_of(owner_url: str, run_id: str) -> dict[str, tuple[Any, ...]]:
    rows = fetch_all(
        owner_url,
        "SELECT employee_code, id, gross, deductions, net, working_days, structure_name "
        "FROM app.payslips WHERE run_id = %s",
        (run_id,),
    )
    return {code: tuple(rest) for code, *rest in rows}


async def accept_all(api: httpx.AsyncClient, headers: dict[str, str], run_id: str) -> None:
    listed = await api.get(f"{API}/payroll/runs/{run_id}/anomalies", headers=headers)
    items = [{"id": item["id"], "version": item["version"]} for item in listed.json()]
    response = await api.post(
        f"{API}/payroll/anomalies/accept",
        json={"items": items, "note": ACCEPT_NOTE},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["failed"] == 0


# Loading


async def test_a_month_loads_in_one_query_per_table(jobs: Jobs, company: Database) -> None:
    statements: list[str] = []

    def count(*args: Any) -> None:
        statement = str(args[2])
        if statement.lstrip().upper().startswith("SELECT") and "set_config" not in statement:
            statements.append(statement)

    engine = jobs.deps.sessions.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        async with transaction(jobs.deps.sessions, system_context("test")) as session:
            inputs = await load_inputs(session, OCTOBER, date(2026, 10, 26), history_from=APRIL)
    finally:
        event.remove(engine, "before_cursor_execute", count)

    # People, their jobs, revisions, structures, days off, attendance, leave, and earlier
    # payslips and their lines.
    assert len(statements) == 9
    assert len(inputs.people) == employed_in_october(company.owner_url)
    codes = [person.code for person in inputs.people]
    assert codes == sorted(codes)


async def test_a_month_loads_who_is_paid_and_what_they_are_paid(
    jobs: Jobs, company: Database, people: dict[Persona, Principal]
) -> None:
    left_before = fetch_all(
        company.owner_url, "SELECT id FROM app.employees WHERE exit_date < '2026-10-01'"
    )
    joined_after = fetch_all(
        company.owner_url, "SELECT id FROM app.employees WHERE join_date > '2026-10-31'"
    )

    async with transaction(jobs.deps.sessions, system_context("test")) as session:
        inputs = await load_inputs(session, OCTOBER, date(2026, 10, 26), history_from=APRIL)

    paid = {person.id: person for person in inputs.people}
    assert left_before
    assert paid.keys().isdisjoint(row[0] for row in left_before + joined_after)
    priya = paid[people[Persona.PRIYA].employee_id]
    assert priya.name == "Priya Nair"
    assert priya.state == "KA"
    assert priya.bank_masked is not None
    assert priya.bank_masked.startswith("XXXX")
    revisions = inputs.revisions[priya.id]
    assert revisions
    assert all(revision.effective_from <= OCTOBER.end for revision in revisions)
    dates = inputs.working_dates[priya.location_id]
    assert all(day.weekday() < 5 for day in dates)
    assert all(OCTOBER.start <= day <= OCTOBER.end for day in dates)
    attended = inputs.attendance[priya.id]
    assert attended
    assert all(OCTOBER.start <= day < date(2026, 10, 27) for day in attended)
    # The demo payroll paid April to September, and finalized every run.
    earlier = inputs.earlier[priya.id]
    assert [pay.period for pay in earlier] == [f"2026-{month:02d}" for month in range(4, 10)]
    assert all(pay.tds >= 0 and pay.professional_tax > 0 for pay in earlier)


# A compute


async def test_progress_is_kept_without_a_new_version_and_heard_by_every_hr_user(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps, jobs: Jobs
) -> None:
    run = await new_run(api, as_(Persona.MEERA))
    asked = (await take_step(api, as_(Persona.MEERA), run, "compute")).json()

    await compute.run(deps, compute_event(company.owner_url, run["id"]))

    done = await read_run(api, as_(Persona.MEERA), run["id"])
    people = employed_in_october(company.owner_url)
    # The compute's progress never changes the version; only its end does.
    assert done["version"] == asked["version"] + 1
    assert done["progress_done"] == done["progress_total"] == people
    # The start, each fifty people but the last, and the end.
    rounds = 1 + (people - 1) // compute.PROGRESS_EVERY + 1
    hr = hr_users(company.owner_url)
    progress = BrokerEvent(PAYROLL_PROGRESS_EVENT, uuid.UUID(run["id"]))
    assert jobs.broker.published == [(user, progress) for _ in range(rounds) for user in hr]


async def test_a_compute_asked_for_again_meanwhile_wins(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    deps: JobDeps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = await new_run(api, as_(Persona.MEERA))
    await take_step(api, as_(Persona.MEERA), run, "compute")

    @dataclass
    class Interrupted(FakeCalculator):
        def pay(self, person: Any) -> Any:
            if len(self.paid) == compute.PROGRESS_EVERY + 1:
                # A newer request takes the run over between two progress updates.
                fetch_all(
                    company.owner_url,
                    "UPDATE app.payroll_runs SET compute_token = gen_random_uuid() "
                    "WHERE id = %s RETURNING id",
                    (run["id"],),
                )
            return super().pay(person)

    def prepare(inputs: RunInputs, rules: Rules) -> Interrupted:
        return Interrupted(inputs, rules.version, {}, frozenset(), Decimal("45000.00"))

    monkeypatch.setattr(calculate, "prepare", prepare)
    await compute.run(deps, compute_event(company.owner_url, run["id"]))

    after = await read_run(api, as_(Persona.MEERA), run["id"])
    assert after["status"] == "computing"
    assert after["progress_done"] == compute.PROGRESS_EVERY
    assert payslips_of(company.owner_url, run["id"]) == {}


async def test_an_event_that_is_gone_or_not_current_changes_nothing(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    run = await computed(
        api, as_(Persona.MEERA), company.owner_url, deps, await new_run(api, as_(Persona.MEERA))
    )
    used = compute_event(company.owner_url, run["id"])

    await compute.run(deps, uuid.uuid4())
    await compute.run(deps, used)

    after = await read_run(api, as_(Persona.MEERA), run["id"])
    assert (after["status"], after["version"]) == ("computed", run["version"])


async def test_a_recompute_gives_the_same_results(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    first = await computed(
        api, as_(Persona.MEERA), company.owner_url, deps, await new_run(api, as_(Persona.MEERA))
    )
    before = payslips_of(company.owner_url, first["id"])
    totals_before = fetch_all(
        company.owner_url,
        "SELECT employees, gross, deductions, net, employer, ctc, lop_days, by_component "
        "FROM app.payroll_run_totals WHERE run_id = %s",
        (first["id"],),
    )

    second = await computed(api, as_(Persona.ROHAN), company.owner_url, deps, first)

    after = payslips_of(company.owner_url, first["id"])
    totals_after = fetch_all(
        company.owner_url,
        "SELECT employees, gross, deductions, net, employer, ctc, lop_days, by_component "
        "FROM app.payroll_run_totals WHERE run_id = %s",
        (first["id"],),
    )
    assert second["status"] == "computed"
    assert second["computed_by"]["name"] == "Rohan Kulkarni"
    assert {code: row[1:] for code, row in after.items()} == {
        code: row[1:] for code, row in before.items()
    }
    assert {row[0] for row in after.values()}.isdisjoint(row[0] for row in before.values())
    assert totals_after == totals_before


async def test_anomalies_keep_what_hr_decided_across_recomputes(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    deps: JobDeps,
    people: dict[Persona, Principal],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priya, arjun, meera, rohan = (
        code_of(company.owner_url, people[persona])
        for persona in (Persona.PRIYA, Persona.ARJUN, Persona.MEERA, Persona.ROHAN)
    )
    headers = as_(Persona.MEERA)
    monkeypatch.setattr(
        calculate,
        "prepare",
        fake_engine(raised={priya: [MISSING_BANK], arjun: [LOP_SIX], meera: [NET_CHANGE]}),
    )
    run = await computed(api, headers, company.owner_url, deps, await new_run(api, headers))
    await accept_all(api, headers, run["id"])
    accepted = anomalies_of(company.owner_url, run["id"])

    # Priya's is raised as it was, Arjun's with other numbers, Meera's not at all; Rohan's is new.
    monkeypatch.setattr(
        calculate,
        "prepare",
        fake_engine(raised={priya: [MISSING_BANK], arjun: [LOP_SEVEN], rohan: [LOP_SIX]}),
    )
    run = await computed(
        api, headers, company.owner_url, deps, await read_run(api, headers, run["id"])
    )
    second = anomalies_of(company.owner_url, run["id"])

    # Meera's comes back.
    monkeypatch.setattr(calculate, "prepare", fake_engine(raised={meera: [NET_CHANGE]}))
    run = await computed(
        api, headers, company.owner_url, deps, await read_run(api, headers, run["id"])
    )
    third = anomalies_of(company.owner_url, run["id"])

    key = (priya, "missing_bank")
    assert second[key] == accepted[key]
    assert second[(arjun, "lop_over")][1:4] == ("open", {"lop_days": "7.0"}, None)
    assert second[(arjun, "lop_over")][0] == accepted[(arjun, "lop_over")][0]
    assert second[(meera, "net_change")][1:4] == ("fixed", NET_CHANGE[2], None)
    assert second[(rohan, "lop_over")][1] == "open"
    assert run["open_anomalies"] == {"high": 0, "medium": 1, "low": 0}
    assert third[(meera, "net_change")][1:4] == ("open", NET_CHANGE[2], None)
    assert third[key][1] == "fixed"
    assert {status for _, status, *_ in third.values()} == {"open", "fixed"}


async def test_a_person_the_engine_refuses_gets_no_payslip_and_an_anomaly(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    deps: JobDeps,
    people: dict[Persona, Principal],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priya = code_of(company.owner_url, people[Persona.PRIYA])
    monkeypatch.setattr(calculate, "prepare", fake_engine(refused=[priya]))

    run = await computed(
        api, as_(Persona.MEERA), company.owner_url, deps, await new_run(api, as_(Persona.MEERA))
    )

    paid = payslips_of(company.owner_url, run["id"])
    assert priya not in paid
    assert run["people"] == len(paid) == employed_in_october(company.owner_url) - 1
    assert run["open_anomalies"]["high"] == 1
    ((_, status, details, _, _),) = [
        row
        for (code, rule), row in anomalies_of(company.owner_url, run["id"]).items()
        if (code, rule) == (priya, "compute_error")
    ]
    assert status == "open"
    assert details["code"] == "no_pay_revision"


# Failures


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ComputeDataError("Two default structures."), "Two default structures."),
        (
            ValueError("the database's own words"),
            "The compute failed unexpectedly (ValueError); the worker's log has the details. "
            "Check the month's inputs and compute again.",
        ),
    ],
)
async def test_a_compute_that_fails_on_its_data_ends_in_draft_without_a_retry(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    deps: JobDeps,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    reason: str,
) -> None:
    def prepare(_inputs: RunInputs, _rules: Rules) -> FakeCalculator:
        raise error

    monkeypatch.setattr(calculate, "prepare", prepare)

    run = await computed(
        api, as_(Persona.MEERA), company.owner_url, deps, await new_run(api, as_(Persona.MEERA))
    )

    assert (run["status"], run["last_error"]) == ("draft", reason)
    assert run["progress_done"] == 0


async def test_a_database_outage_leaves_the_run_for_the_queue_to_retry(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    deps: JobDeps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def prepare(_inputs: RunInputs, _rules: Rules) -> FakeCalculator:
        raise OperationalError("SELECT 1", {}, ConnectionError("server closed the connection"))

    run = await new_run(api, as_(Persona.MEERA))
    await take_step(api, as_(Persona.MEERA), run, "compute")
    event_id = compute_event(company.owner_url, run["id"])
    monkeypatch.setattr(calculate, "prepare", prepare)

    with pytest.raises(OperationalError):
        await compute.run(deps, event_id)
    waiting = await read_run(api, as_(Persona.MEERA), run["id"])
    monkeypatch.setattr(calculate, "prepare", fake_engine())
    await compute.run(deps, event_id)
    retried = await read_run(api, as_(Persona.MEERA), run["id"])

    assert (waiting["status"], waiting["last_error"]) == ("computing", None)
    assert retried["status"] == "computed"
