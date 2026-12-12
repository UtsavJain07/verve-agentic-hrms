"""Payroll runs through the API: creating them, every step of their workflow, and four eyes.

Meera prepares the runs: Meera asks for the compute and sends the run for review. Rohan, the
other HR user, finalizes and pays them. The compute job runs at once, with a stand-in for the pay
engine that pays everyone the same, so these tests check the workflow rather than the pay.

The frozen clock reads Monday 26 October 2026, so runs are made for October: the demo payroll
has already finalized September. Tests that need two runs move the clock to 2 November first,
so that October and November are open and neither has a run yet.
"""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.payroll import (
    THIS_MONTH,
    compute_event,
    computed,
    fake_engine,
    new_run,
    read_run,
    rules_book,
    take_step,
    with_rules,
)
from verve.core.security import Principal
from verve.jobs.deps import JobDeps
from verve.modules.identity.schemas import Persona
from verve.modules.payroll import calculate, compute
from verve.modules.payroll.engine.types import LineCode
from verve.modules.payroll.models import AnomalyRule, AnomalySeverity
from verve.modules.payroll.rules import RulesBook

type SignIn = Callable[[Persona], dict[str, str]]

API: Final = "/api/v1"
PROBLEM: Final = "urn:verve:problem:"
NOVEMBER: Final = "2026-11"
REOPEN_NOTE: Final = {"note": "The September arrears are missing."}
STEPS: Final = ("compute", "submit-review", "finalize", "reopen", "mark-paid")
BODIES: Final[dict[str, dict[str, Any] | None]] = {
    "compute": None,
    "submit-review": {"note": "Ready for review."},
    "finalize": None,
    "reopen": REOPEN_NOTE,
    "mark-paid": None,
}
# The steps each state allows, whoever takes them; the cells left out answer 409.
ALLOWED: Final = {
    "draft": {"compute"},
    "computing": set(),
    "computed": {"compute", "submit-review"},
    "in_review": {"finalize", "reopen"},
    "finalized": {"mark-paid"},
    "paid": set(),
}
# What a run offers Meera, who prepared it, and Rohan, who did not.
OFFERED: Final = {
    "draft": (["compute"], ["compute"]),
    "computing": ([], []),
    "computed": (["compute", "submit_review"], ["compute", "submit_review"]),
    "in_review": (["reopen"], ["finalize", "reopen"]),
    "finalized": (["mark_paid"], ["mark_paid"]),
    "paid": ([], []),
}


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


def move_to_november(app: FastAPI) -> None:
    """Move the API's clock to Monday 2 November 2026; sign in again afterwards."""
    app.state.clock.advance(timedelta(days=7))


def events_of(owner_url: str, run_id: str) -> dict[str, list[dict[str, Any]]]:
    """A run's events by topic. The API and the worker keep clocks of their own, so the times
    of their events do not tell their order."""
    rows = fetch_all(
        owner_url,
        "SELECT topic, payload FROM app.domain_events WHERE aggregate_id = %s",
        (run_id,),
    )
    events: dict[str, list[dict[str, Any]]] = {}
    for topic, payload in rows:
        events.setdefault(topic, []).append(payload)
    return events


def actions_of(owner_url: str, run_id: str) -> list[str]:
    rows = fetch_all(
        owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id = %s ORDER BY seq",
        (run_id,),
    )
    return [action for (action,) in rows]


def employed_in_october(owner_url: str) -> int:
    ((count,),) = fetch_all(
        owner_url,
        "SELECT count(*) FROM app.employees WHERE join_date <= '2026-10-31' "
        "AND (exit_date IS NULL OR exit_date >= '2026-10-01')",
    )
    return int(count)


def code_of(owner_url: str, person: Principal) -> str:
    ((code,),) = fetch_all(
        owner_url, "SELECT code FROM app.employees WHERE id = %s", (person.employee_id,)
    )
    return str(code)


def pending_approval(owner_url: str, run_id: str) -> tuple[str, str]:
    ((approval_id, status),) = fetch_all(
        owner_url,
        "SELECT id, status FROM app.approvals WHERE subject_id = %s ORDER BY created_at DESC "
        "LIMIT 1",
        (run_id,),
    )
    return str(approval_id), status


async def run_in(
    state: str, api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> dict[str, Any]:
    """Make a run of October and take it to `state`: Meera prepares it, Rohan finalizes it."""
    meera, rohan = as_(Persona.MEERA), as_(Persona.ROHAN)
    run = await new_run(api, meera)
    if state == "draft":
        return run
    if state == "computing":
        response = await take_step(api, meera, run, "compute")
        assert response.status_code == 202, response.text
        return dict(response.json())
    run = await computed(api, meera, company.owner_url, deps, run)
    for step, headers, reached in (
        ("submit-review", meera, "in_review"),
        ("finalize", rohan, "finalized"),
        ("mark-paid", rohan, "paid"),
    ):
        if run["status"] == state:
            break
        response = await take_step(api, headers, run, step, BODIES[step])
        assert response.status_code == 200, response.text
        run = response.json()
        assert run["status"] == reached
    assert run["status"] == state
    return run


# Creating


async def test_hr_creates_the_run_of_this_month_or_the_last_one(
    api: httpx.AsyncClient, as_: SignIn, company: Database, company_app: FastAPI
) -> None:
    move_to_november(company_app)

    november = await api.post(
        f"{API}/payroll/runs", json={"period": NOVEMBER}, headers=as_(Persona.MEERA)
    )
    october = await new_run(api, as_(Persona.MEERA), THIS_MONTH)

    assert november.status_code == 201, november.text
    body = november.json()
    assert november.headers["etag"] == f'"{body["version"]}"'
    assert body["period"] == NOVEMBER
    assert body["fy"] == "FY2026-27"
    assert body["status"] == "draft"
    assert body["rules_version"] is None
    assert body["people"] == 0
    assert body["allowed_actions"] == ["compute"]
    assert body["created_by"]["name"] == "Meera Iyer"
    assert october["period"] == THIS_MONTH
    assert actions_of(company.owner_url, body["id"]) == ["payroll.created"]


@pytest.mark.parametrize("period", ["2026-08", "2026-11", "2025-10"])
async def test_a_run_is_made_only_for_this_month_or_the_last_one(
    api: httpx.AsyncClient, as_: SignIn, period: str
) -> None:
    response = await api.post(
        f"{API}/payroll/runs", json={"period": period}, headers=as_(Persona.MEERA)
    )

    assert response.status_code == 422, response.text
    assert response.json()["type"] == PROBLEM + "period-not-open"


async def test_a_month_without_rules_cannot_have_a_run(
    api: httpx.AsyncClient, as_: SignIn, company_app: FastAPI
) -> None:
    company_app.state.payroll_rules = RulesBook()

    response = await api.post(
        f"{API}/payroll/runs", json={"period": THIS_MONTH}, headers=as_(Persona.MEERA)
    )

    assert response.status_code == 422, response.text
    assert response.json()["type"] == PROBLEM + "no-rules-for-period"


async def test_a_month_has_one_run(api: httpx.AsyncClient, as_: SignIn) -> None:
    headers = as_(Persona.MEERA) | {"Idempotency-Key": "october-run"}
    first = await api.post(f"{API}/payroll/runs", json={"period": THIS_MONTH}, headers=headers)
    replayed = await api.post(f"{API}/payroll/runs", json={"period": THIS_MONTH}, headers=headers)
    again = await api.post(
        f"{API}/payroll/runs", json={"period": THIS_MONTH}, headers=as_(Persona.ROHAN)
    )

    assert first.status_code == 201, first.text
    assert replayed.status_code == 201
    assert replayed.json() == first.json()
    assert again.status_code == 409
    assert again.json()["type"] == PROBLEM + "payroll-run-exists"


async def test_runs_are_listed_newest_month_first(
    api: httpx.AsyncClient, as_: SignIn, company_app: FastAPI
) -> None:
    move_to_november(company_app)
    october = await new_run(api, as_(Persona.MEERA), THIS_MONTH)
    november = await new_run(api, as_(Persona.MEERA), NOVEMBER)

    first = await api.get(f"{API}/payroll/runs", params={"limit": 1}, headers=as_(Persona.ROHAN))
    second = await api.get(
        f"{API}/payroll/runs",
        params={"limit": 1, "cursor": first.json()["next_cursor"]},
        headers=as_(Persona.ROHAN),
    )
    everything = await api.get(
        f"{API}/payroll/runs", params={"limit": 100}, headers=as_(Persona.ROHAN)
    )

    assert [item["id"] for item in first.json()["items"]] == [november["id"]]
    assert [item["id"] for item in second.json()["items"]] == [october["id"]]
    periods = [item["period"] for item in everything.json()["items"]]
    assert periods == sorted(periods, reverse=True)


# Computing


async def test_asking_for_a_compute_hands_the_run_to_the_job(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    run = await new_run(api, as_(Persona.MEERA))

    response = await take_step(api, as_(Persona.MEERA), run, "compute")

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "computing"
    assert body["version"] == run["version"] + 1
    assert body["computed_by"]["name"] == "Meera Iyer"
    assert body["compute_requested_at"] is not None
    assert body["allowed_actions"] == []
    events = events_of(company.owner_url, run["id"])
    assert list(events) == ["payroll.compute_requested"]
    (payload,) = events["payroll.compute_requested"]
    assert payload["period"] == THIS_MONTH
    assert uuid.UUID(payload["compute_token"])
    assert actions_of(company.owner_url, run["id"]) == [
        "payroll.created",
        "payroll.compute_requested",
    ]


async def test_the_job_writes_the_results_and_the_run_is_computed(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps, book: RulesBook
) -> None:
    run = await new_run(api, as_(Persona.MEERA))

    done = await computed(api, as_(Persona.MEERA), company.owner_url, deps, run)

    people = employed_in_october(company.owner_url)
    rules = book.get("2026-27")
    assert rules is not None
    assert done["status"] == "computed"
    assert done["rules_version"] == rules.version
    assert done["people"] == people
    assert done["progress_done"] == done["progress_total"] == people
    assert done["last_error"] is None
    assert done["computed_at"] is not None
    assert done["allowed_actions"] == ["compute", "submit_review"]
    ((payslips, lines),) = fetch_all(
        company.owner_url,
        "SELECT (SELECT count(*) FROM app.payslips WHERE run_id = %s), "
        "(SELECT count(*) FROM app.payslip_lines WHERE run_id = %s)",
        (run["id"], run["id"]),
    )
    assert (payslips, lines) == (people, 3 * people)
    events = events_of(company.owner_url, run["id"])
    assert sorted(events) == ["payroll.compute_requested", "payroll.computed"]
    (payload,) = events["payroll.computed"]
    assert payload["ok"] is True
    assert payload["payslips"] == people
    assert actions_of(company.owner_url, run["id"])[-1] == "payroll.computed"


async def test_a_computing_run_is_computed_again_only_once_its_compute_has_stalled(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    company_app: FastAPI,
    deps: JobDeps,
) -> None:
    run = await new_run(api, as_(Persona.MEERA))
    computing = (await take_step(api, as_(Persona.MEERA), run, "compute")).json()
    stalled_event = compute_event(company.owner_url, run["id"])

    too_soon = await take_step(api, as_(Persona.ROHAN), computing, "compute")
    company_app.state.clock.advance(timedelta(minutes=11))
    stalled = await read_run(api, as_(Persona.ROHAN), run["id"])
    again = await take_step(api, as_(Persona.ROHAN), stalled, "compute")
    await compute.run(deps, stalled_event)
    after_old_job = await read_run(api, as_(Persona.ROHAN), run["id"])
    await compute.run(deps, compute_event(company.owner_url, run["id"]))
    after_new_job = await read_run(api, as_(Persona.ROHAN), run["id"])

    assert too_soon.status_code == 409
    assert too_soon.json()["type"] == PROBLEM + "payroll-run-state"
    assert stalled["allowed_actions"] == ["compute"]
    assert again.status_code == 202, again.text
    assert again.json()["computed_by"]["name"] == "Rohan Kulkarni"
    # The stalled job's token is no longer current, so it writes nothing.
    assert after_old_job["status"] == "computing"
    assert after_old_job["people"] == 0
    assert after_new_job["status"] == "computed"


async def test_a_compute_the_data_refuses_returns_the_run_to_draft(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    run = await new_run(api, as_(Persona.MEERA))

    # The worker has no rules for the run's year.
    no_rules = with_rules(jobs.deps, RulesBook())
    failed = await computed(api, as_(Persona.MEERA), company.owner_url, no_rules, run)

    assert failed["status"] == "draft"
    assert failed["last_error"] == (
        "No payroll rules file covers FY2026-27; the run cannot be paid."
    )
    assert failed["allowed_actions"] == ["compute"]
    (payload,) = events_of(company.owner_url, run["id"])["payroll.computed"]
    assert payload["ok"] is False
    assert payload["error"] == failed["last_error"]
    assert actions_of(company.owner_url, run["id"])[-1] == "payroll.compute_failed"


# Sending for review


async def test_a_computed_run_goes_for_review_by_another_hr_user(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    run = await run_in("computed", api, as_, company, deps)

    response = await take_step(
        api, as_(Persona.MEERA), run, "submit-review", {"note": "Ready for review."}
    )
    rohans_inbox = await api.get(
        f"{API}/approvals",
        params={"mine": "true", "status": "pending"},
        headers=as_(Persona.ROHAN),
    )
    meeras_inbox = await api.get(
        f"{API}/approvals",
        params={"mine": "true", "status": "pending"},
        headers=as_(Persona.MEERA),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "in_review"
    assert body["submitted_by"]["name"] == "Meera Iyer"
    assert body["allowed_actions"] == ["reopen"]
    approval_id, status = pending_approval(company.owner_url, run["id"])
    assert status == "pending"
    assert approval_id in [item["id"] for item in rohans_inbox.json()["items"]]
    assert approval_id not in [item["id"] for item in meeras_inbox.json()["items"]]
    (waiting,) = [item for item in rohans_inbox.json()["items"] if item["id"] == approval_id]
    assert waiting["subject_type"] == "payroll_run"
    assert waiting["payroll_run"]["period"] == THIS_MONTH
    assert waiting["payroll_run"]["computed_by"]["name"] == "Meera Iyer"
    (payload,) = events_of(company.owner_url, run["id"])["payroll.review_requested"]
    assert payload["note"] == "Ready for review."
    assert actions_of(company.owner_url, run["id"])[-1] == "payroll.submitted"


async def test_an_open_high_anomaly_keeps_the_run_from_review(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    deps: JobDeps,
    people: dict[Persona, Principal],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priya = code_of(company.owner_url, people[Persona.PRIYA])
    arjun = code_of(company.owner_url, people[Persona.ARJUN])
    raised = {
        priya: [(AnomalyRule.MISSING_BANK, AnomalySeverity.HIGH, {"bank": "missing"})],
        arjun: [(AnomalyRule.LOP_OVER, AnomalySeverity.LOW, {"lop_days": "6"})],
    }
    monkeypatch.setattr(calculate, "prepare", fake_engine(raised=raised))
    run = await computed(
        api, as_(Persona.MEERA), company.owner_url, deps, await new_run(api, as_(Persona.MEERA))
    )

    blocked = await take_step(api, as_(Persona.MEERA), run, "submit-review", {})
    anomalies = await api.get(
        f"{API}/payroll/runs/{run['id']}/anomalies",
        params={"severity": "high"},
        headers=as_(Persona.MEERA),
    )
    (high,) = anomalies.json()
    accepted = await api.post(
        f"{API}/payroll/anomalies/{high['id']}/accept",
        json={"note": "The account details arrive on Monday."},
        headers=as_(Persona.MEERA) | {"If-Match": f'"{high["version"]}"'},
    )
    run = await read_run(api, as_(Persona.MEERA), run["id"])
    sent = await take_step(api, as_(Persona.MEERA), run, "submit-review", {})

    assert run["open_anomalies"] == {"high": 0, "medium": 0, "low": 1}
    assert blocked.status_code == 409
    assert blocked.json()["type"] == PROBLEM + "open-anomalies"
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    assert sent.status_code == 200, sent.text


async def test_a_run_computed_under_other_rules_must_be_computed_again(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    company_app: FastAPI,
    deps: JobDeps,
) -> None:
    move_to_november(company_app)
    computed_run = await run_in("computed", api, as_, company, deps)
    in_review = await run_in_review_of_november(api, as_, company, deps)
    company_app.state.payroll_rules = changed_rules(company_app.state.payroll_rules)

    submit = await take_step(api, as_(Persona.MEERA), computed_run, "submit-review", {})
    finalize = await take_step(api, as_(Persona.ROHAN), in_review, "finalize")

    for response in (submit, finalize):
        assert response.status_code == 409, response.text
        assert response.json()["type"] == PROBLEM + "rules-changed"


async def run_in_review_of_november(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> dict[str, Any]:
    run = await new_run(api, as_(Persona.MEERA), NOVEMBER)
    run = await computed(api, as_(Persona.MEERA), company.owner_url, deps, run)
    response = await take_step(api, as_(Persona.MEERA), run, "submit-review", {})
    assert response.status_code == 200, response.text
    return dict(response.json())


def changed_rules(book: RulesBook) -> RulesBook:
    """The same rules under another version, as after an edit of the rules file."""
    rules = book.get("2026-27")
    assert rules is not None
    return RulesBook([rules.model_copy(update={"version": "FY2026-27+ffffffffffff"})])


# Finalizing


async def test_another_hr_user_finalizes_the_run_and_releases_the_payslips(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    run = await run_in("in_review", api, as_, company, deps)

    response = await take_step(api, as_(Persona.ROHAN), run, "finalize")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "finalized"
    assert body["finalized_by"]["name"] == "Rohan Kulkarni"
    assert body["allowed_actions"] == ["mark_paid"]
    _, status = pending_approval(company.owner_url, run["id"])
    assert status == "approved"
    events = events_of(company.owner_url, run["id"])
    assert len(events["payslip.released"]) == 1
    (decided,) = events["payroll.decided"]
    assert decided["decision"] == "finalized"
    assert decided["decided_by_name"] == "Rohan Kulkarni"
    assert actions_of(company.owner_url, run["id"])[-1] == "payroll.finalized"


@pytest.mark.parametrize("preparer", ["computed", "submitted"])
async def test_whoever_prepared_the_run_never_finalizes_it(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps, preparer: str
) -> None:
    # Meera computes; Rohan submits when Rohan is the second preparer.
    meera, rohan = as_(Persona.MEERA), as_(Persona.ROHAN)
    run = await computed(api, meera, company.owner_url, deps, await new_run(api, meera))
    submitter = meera if preparer == "computed" else rohan
    run = (await take_step(api, submitter, run, "submit-review", {})).json()
    approval_id, _ = pending_approval(company.owner_url, run["id"])

    attempts = [await take_step(api, meera, run, "finalize")]
    if preparer == "submitted":
        attempts.append(await take_step(api, rohan, run, "finalize"))
    current = await api.get(f"{API}/approvals/{approval_id}", headers=meera)
    attempts.append(
        await api.post(
            f"{API}/approvals/{approval_id}/decide",
            json={"decision": "approve", "note": None},
            headers=meera | {"If-Match": current.headers["etag"]},
        )
    )

    for response in attempts:
        assert response.status_code == 403, response.text
        assert response.json()["type"] == PROBLEM + "four-eyes"
    assert (await read_run(api, rohan, run["id"]))["status"] == "in_review"


async def test_admins_never_finalize_a_run(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    run = await run_in("in_review", api, as_, company, deps)
    approval_id, _ = pending_approval(company.owner_url, run["id"])

    finalize = await take_step(api, as_(Persona.KABIR), run, "finalize")
    current = await api.get(f"{API}/approvals/{approval_id}", headers=as_(Persona.KABIR))
    decide = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "approve", "note": None},
        headers=as_(Persona.KABIR) | {"If-Match": current.headers["etag"]},
    )

    assert current.status_code == 200, current.text
    assert "gross" not in str(current.json()["payroll_run"])
    for response in (finalize, decide):
        assert response.status_code == 403, response.text
    assert (await read_run(api, as_(Persona.ROHAN), run["id"]))["status"] == "in_review"


async def test_approving_in_the_inbox_finalizes_the_run(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    run = await run_in("in_review", api, as_, company, deps)
    approval_id, _ = pending_approval(company.owner_url, run["id"])
    current = await api.get(f"{API}/approvals/{approval_id}", headers=as_(Persona.ROHAN))

    response = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "approve", "note": "Totals match the bank file."},
        headers=as_(Persona.ROHAN) | {"If-Match": current.headers["etag"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    after = await read_run(api, as_(Persona.ROHAN), run["id"])
    assert after["status"] == "finalized"
    assert after["finalized_by"]["name"] == "Rohan Kulkarni"


async def test_rejecting_in_the_inbox_returns_the_run_to_draft(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    run = await run_in("in_review", api, as_, company, deps)
    approval_id, _ = pending_approval(company.owner_url, run["id"])
    current = await api.get(f"{API}/approvals/{approval_id}", headers=as_(Persona.ROHAN))

    response = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "reject", "note": "Overtime is missing."},
        headers=as_(Persona.ROHAN) | {"If-Match": current.headers["etag"]},
    )

    assert response.status_code == 200, response.text
    after = await read_run(api, as_(Persona.MEERA), run["id"])
    assert after["status"] == "draft"
    assert after["submitted_by"] is None
    assert after["allowed_actions"] == ["compute"]
    (payload,) = events_of(company.owner_url, run["id"])["payroll.decided"]
    assert payload["decision"] == "returned"
    assert payload["note"] == "Overtime is missing."
    assert actions_of(company.owner_url, run["id"])[-1] == "payroll.returned"


# Reopening and paying


async def test_reopening_a_run_in_review_cancels_its_approval(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    run = await run_in("in_review", api, as_, company, deps)

    response = await take_step(api, as_(Persona.MEERA), run, "reopen", REOPEN_NOTE)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "draft"
    assert response.json()["submitted_by"] is None
    ((status, note),) = fetch_all(
        company.owner_url,
        "SELECT status, decision_note FROM app.approvals WHERE subject_id = %s",
        (run["id"],),
    )
    assert (status, note) == ("cancelled", REOPEN_NOTE["note"])
    assert "payroll.decided" not in events_of(company.owner_url, run["id"])
    assert actions_of(company.owner_url, run["id"])[-1] == "payroll.reopened"


async def test_a_finalized_run_is_marked_paid_and_then_never_changes(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps
) -> None:
    run = await run_in("finalized", api, as_, company, deps)

    paid = await take_step(api, as_(Persona.ROHAN), run, "mark-paid")

    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid"
    assert paid.json()["paid_by"]["name"] == "Rohan Kulkarni"
    assert paid.json()["allowed_actions"] == []
    assert actions_of(company.owner_url, run["id"])[-1] == "payroll.paid"


# Every cell of the table


@pytest.mark.parametrize("state", list(ALLOWED))
async def test_each_state_allows_only_its_own_steps(
    api: httpx.AsyncClient, as_: SignIn, company: Database, deps: JobDeps, state: str
) -> None:
    run = await run_in(state, api, as_, company, deps)
    meera_sees = await read_run(api, as_(Persona.MEERA), run["id"])
    rohan_sees = await read_run(api, as_(Persona.ROHAN), run["id"])

    refused = {}
    for step in STEPS:
        if step in ALLOWED[state]:
            continue
        response = await take_step(api, as_(Persona.ROHAN), rohan_sees, step, BODIES[step])
        refused[step] = (response.status_code, response.json()["type"])

    assert (meera_sees["allowed_actions"], rohan_sees["allowed_actions"]) == OFFERED[state]
    assert refused == {
        step: (409, PROBLEM + "payroll-run-state") for step in STEPS if step not in ALLOWED[state]
    }
    after = await read_run(api, as_(Persona.ROHAN), run["id"])
    assert (after["status"], after["version"]) == (state, rohan_sees["version"])


async def test_a_step_needs_the_version_you_read(api: httpx.AsyncClient, as_: SignIn) -> None:
    run = await new_run(api, as_(Persona.MEERA))

    missing = await api.post(f"{API}/payroll/runs/{run['id']}/compute", headers=as_(Persona.MEERA))
    stale = await take_step(api, as_(Persona.MEERA), run | {"version": 99}, "compute")
    unknown = await take_step(api, as_(Persona.MEERA), run | {"id": str(uuid.uuid4())}, "compute")

    assert missing.status_code == 428
    assert stale.status_code == 412
    assert unknown.status_code == 404


# Rules


async def test_hr_reads_the_rules_of_a_year_as_loaded(
    api: httpx.AsyncClient, as_: SignIn, book: RulesBook
) -> None:
    response = await api.get(f"{API}/payroll/rules/FY2026-27", headers=as_(Persona.ROHAN))

    assert response.status_code == 200, response.text
    body = response.json()
    rules = book.get("2026-27")
    assert rules is not None
    assert (body["fy"], body["version"]) == ("FY2026-27", rules.version)
    assert (body["effective_from"], body["effective_to"]) == ("2026-04-01", "2027-03-31")
    assert body["sources"]
    assert {source["id"] for source in body["sources"]} == {source.id for source in rules.sources}
    assert body["rules"]["fy"] == "2026-27"
    assert body["rules"]["labels"]["TDS"] == rules.labels[LineCode.TDS]


async def test_the_rules_of_a_year_no_file_covers_are_not_found(
    api: httpx.AsyncClient, as_: SignIn
) -> None:
    uncovered = await api.get(f"{API}/payroll/rules/FY2031-32", headers=as_(Persona.MEERA))
    malformed = await api.get(f"{API}/payroll/rules/2026-27", headers=as_(Persona.MEERA))
    employee = await api.get(f"{API}/payroll/rules/FY2026-27", headers=as_(Persona.PRIYA))

    assert uncovered.status_code == 404, uncovered.text
    assert uncovered.json()["type"] == PROBLEM + "not-found"
    assert malformed.status_code == 422, malformed.text
    assert employee.status_code == 403
