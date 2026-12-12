"""Who hears of each payroll event, delivered by the notify consumer on the seeded company.

Rohan computes October's run and Meera sends it for review, so both prepared it; another HR user
of People Ops decides it. The compute job runs at once, with a stand-in for the pay engine that
pays everyone employed in October. Priya and Meera ask for new bank accounts.
"""

import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.payroll import computed, fake_engine, new_run, rules_book, take_step, with_rules
from testkit.people import someone
from verve.core.security import Principal
from verve.jobs import consumers
from verve.jobs.deps import JobDeps
from verve.modules.identity.schemas import Persona
from verve.modules.payroll import calculate
from verve.modules.payroll.rules import RulesBook

type SignIn = Callable[[Persona], dict[str, str]]

API: Final = "/api/v1"
OCTOBER: Final = "October 2026"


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


def event_of(owner_url: str, aggregate_id: str, topic: str) -> uuid.UUID:
    ((event_id,),) = fetch_all(
        owner_url,
        "SELECT id FROM app.domain_events WHERE aggregate_id = %s AND topic = %s",
        (aggregate_id, topic),
    )
    found: uuid.UUID = event_id
    return found


async def delivered(
    jobs: Jobs, owner_url: str, aggregate_id: str, topic: str
) -> dict[uuid.UUID, tuple[str, str, str]]:
    """Deliver an event's notifications; return each recipient's title, body and link."""
    event_id = event_of(owner_url, aggregate_id, topic)
    await consumers.notify(jobs.deps, event_id)
    rows = fetch_all(
        owner_url,
        "SELECT user_id, title, body, link FROM app.notifications WHERE event_id = %s",
        (event_id,),
    )
    return {user_id: (title, body, link) for user_id, title, body, link in rows}


def hr_users(owner_url: str) -> set[uuid.UUID]:
    rows = fetch_all(owner_url, "SELECT id FROM app.users WHERE role = 'hr' AND is_active")
    return {user_id for (user_id,) in rows}


def users_paid(owner_url: str, run_id: str) -> set[uuid.UUID]:
    rows = fetch_all(
        owner_url,
        "SELECT u.id FROM app.payslips p JOIN app.users u ON u.employee_id = p.employee_id "
        "WHERE p.run_id = %s AND u.is_active",
        (run_id,),
    )
    return {user_id for (user_id,) in rows}


def other_hr(owner_url: str, people: dict[Persona, Principal]) -> Principal:
    """An HR user of People Ops who is neither Meera nor Rohan."""
    return someone(
        owner_url,
        "u.role = 'hr' AND u.id <> %s AND u.id <> %s",
        (people[Persona.MEERA].user_id, people[Persona.ROHAN].user_id),
    )


async def in_review(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> dict[str, Any]:
    """October's run, computed by Rohan and sent for review by Meera."""
    rohan, meera = as_(Persona.ROHAN), as_(Persona.MEERA)
    run = await computed(api, rohan, company.owner_url, deps, await new_run(api, rohan))
    response = await take_step(api, meera, run, "submit-review", {"note": "Ready for review."})
    assert response.status_code == 200, response.text
    return dict(response.json())


async def test_whoever_asked_for_the_compute_hears_how_it_went(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    deps: JobDeps,
    people: dict[Persona, Principal],
) -> None:
    meera = as_(Persona.MEERA)
    run = await computed(api, meera, company.owner_url, deps, await new_run(api, meera))

    heard = await delivered(jobs, company.owner_url, run["id"], "payroll.computed")

    payslips = f"{run['people']:,} payslips, 0 open anomalies."
    assert heard == {
        people[Persona.MEERA].user_id: (
            f"Payroll for {OCTOBER} is computed",
            payslips,
            f"/app/payroll/runs/{run['id']}",
        )
    }


async def test_a_run_sent_for_review_reaches_only_the_hr_users_who_may_finalize_it(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    deps: JobDeps,
    people: dict[Persona, Principal],
) -> None:
    run = await in_review(api, as_, company, deps)

    heard = await delivered(jobs, company.owner_url, run["id"], "payroll.review_requested")

    preparers = {people[Persona.ROHAN].user_id, people[Persona.MEERA].user_id}
    assert set(heard) == hr_users(company.owner_url) - preparers
    assert set(heard)
    title, body, _ = next(iter(heard.values()))
    assert title == f"Meera Iyer sent payroll for {OCTOBER} for review"
    assert body.endswith("Note: Ready for review.")


async def test_a_decision_reaches_the_preparer_and_the_submitter(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    deps: JobDeps,
    people: dict[Persona, Principal],
) -> None:
    run = await in_review(api, as_, company, deps)
    decider = other_hr(company.owner_url, people)
    ((approval_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.approvals WHERE subject_id = %s AND status = 'pending'",
        (run["id"],),
    )
    current = await api.get(f"{API}/approvals/{approval_id}", headers=bearer(company_app, decider))
    rejected = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "reject", "note": "The arrears are missing."},
        headers=bearer(company_app, decider) | {"If-Match": current.headers["etag"]},
    )
    assert rejected.status_code == 200, rejected.text

    heard = await delivered(jobs, company.owner_url, run["id"], "payroll.decided")

    assert set(heard) == {people[Persona.ROHAN].user_id, people[Persona.MEERA].user_id}
    title, body, _ = heard[people[Persona.MEERA].user_id]
    assert title == f"Payroll for {OCTOBER} was returned to draft"
    assert body.endswith(
        "returned the run instead of finalizing it. Note: The arrears are missing."
    )


async def test_finalizing_releases_the_payslips_to_everyone_paid(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    deps: JobDeps,
    people: dict[Persona, Principal],
) -> None:
    run = await in_review(api, as_, company, deps)
    finalized = await take_step(
        api, bearer(company_app, other_hr(company.owner_url, people)), run, "finalize"
    )
    assert finalized.status_code == 200, finalized.text

    decided = await delivered(jobs, company.owner_url, run["id"], "payroll.decided")
    released = await delivered(jobs, company.owner_url, run["id"], "payslip.released")

    assert set(decided) == {people[Persona.ROHAN].user_id, people[Persona.MEERA].user_id}
    assert decided[people[Persona.ROHAN].user_id][0] == f"Payroll for {OCTOBER} was finalized"
    assert set(released) == users_paid(company.owner_url, run["id"])
    assert people[Persona.PRIYA].user_id in released
    assert released[people[Persona.PRIYA].user_id] == (
        f"Your payslip for {OCTOBER} is ready",
        "Open Payslips to see every line and the tax projection.",
        "/app/payslips",
    )


@pytest.mark.parametrize("asker", [Persona.PRIYA, Persona.MEERA])
async def test_a_bank_change_reaches_hr_but_never_the_asker_and_its_decision_the_asker(
    asker: Persona,
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    asked = await api.post(
        f"{API}/me/bank-account-changes",
        json={"account_number": "123456789012", "reason": "New salary account"},
        headers=as_(asker),
    )
    assert asked.status_code == 201, asked.text
    change_id = asked.json()["id"]
    ((approval_id,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.approvals WHERE subject_id = %s", (change_id,)
    )
    rohan = as_(Persona.ROHAN)
    current = await api.get(f"{API}/approvals/{approval_id}", headers=rohan)
    approved = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "approve", "note": None},
        headers=rohan | {"If-Match": current.headers["etag"]},
    )
    assert approved.status_code == 200, approved.text

    requested = await delivered(jobs, company.owner_url, change_id, "bank_change.requested")
    decided = await delivered(jobs, company.owner_url, change_id, "bank_change.decided")

    assert set(requested) == hr_users(company.owner_url) - {people[asker].user_id}
    assert set(decided) == {people[asker].user_id}
    assert decided[people[asker].user_id][:2] == (
        "Your bank account change was approved",
        "Pay goes to XXXXXXXX9012 from now on.",
    )
