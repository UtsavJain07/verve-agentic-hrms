"""Approvals through the API on the seeded company: the inbox, the impact brief and decisions.

Three leave requests wait in Arjun's inbox, oldest first: Harrison's (already overdue),
Arunima's, and Priya's casual leave on 23 and 24 November. Isaac, who has no manager, waits for
HR. Arjun's manager is Anvi; Meera and Rohan work in HR under Nitesh; Kabir is the admin. The
frozen clock reads 10:00 in Kolkata on Monday 26 October 2026.

Payroll runs and bank-account changes wait for HR as a group. Meera prepares October's run, with
a stand-in for the pay engine; Priya asks for a new bank account.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.leave import application, apply, balances_of, decide
from testkit.payroll import computed, fake_engine, new_run, rules_book, take_step, with_rules
from testkit.people import leave_type_id, principal_for, someone
from verve.core.security import Principal
from verve.jobs import consumers, schedules
from verve.modules.identity.schemas import Persona
from verve.modules.payroll import calculate

type SignIn = Callable[[Persona], dict[str, str]]

NOW: Final = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
TODAY: Final = date(2026, 10, 26)
NEXT_MONDAY: Final = date(2026, 11, 2)
ARJUNS_INBOX: Final = ["LV-0145", "LV-0153", "LV-0154"]
PROBLEM: Final = "urn:verve:problem:"
PENDING: Final = {"mine": "true", "status": "pending"}


def request_and_approval(owner_url: str, code: str) -> tuple[str, str]:
    """Return the ids of a seeded request and of its pending approval."""
    ((request_id, approval_id),) = fetch_all(
        owner_url,
        "SELECT r.id, a.id FROM app.leave_requests r "
        "JOIN app.approvals a ON a.subject_id = r.id AND a.status = 'pending' WHERE r.code = %s",
        (code,),
    )
    return str(request_id), str(approval_id)


def decide_path(approval_id: str) -> str:
    return f"/api/v1/approvals/{approval_id}/decide"


# The inbox


async def test_the_inbox_shows_what_waits_for_you_oldest_first(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal]
) -> None:
    arjun = await api.get("/api/v1/approvals", params=PENDING, headers=as_(Persona.ARJUN))
    hr = await api.get("/api/v1/approvals", params=PENDING, headers=as_(Persona.MEERA))
    priya_decides = await api.get("/api/v1/approvals", params=PENDING, headers=as_(Persona.PRIYA))
    priya_sees = await api.get("/api/v1/approvals", headers=as_(Persona.PRIYA))

    assert arjun.status_code == 200, arjun.text
    waiting = arjun.json()["items"]
    assert [item["leave"]["code"] for item in waiting] == ARJUNS_INBOX
    assert {item["approver"]["id"] for item in waiting} == {str(people[Persona.ARJUN].employee_id)}
    assert (
        datetime.fromisoformat(waiting[0]["due_at"])
        < NOW
        < datetime.fromisoformat(waiting[-1]["due_at"])
    )
    hrs = hr.json()["items"]
    assert [item["id"] for item in hrs] == sorted(item["id"] for item in hrs)
    by_subject = {item["subject_type"]: item for item in hrs}
    assert len(by_subject) == len(hrs)
    isaacs = by_subject["leave_request"]
    assert (isaacs["leave"]["code"], isaacs["approver_rule"], isaacs["approver"]) == (
        "LV-0148",
        "hr",
        None,
    )
    # The demo payroll leaves someone's change of bank account waiting for HR.
    bank = by_subject["bank_change"]
    assert (bank["leave"], bank["approver_rule"], bank["approver"]) == (None, "hr", None)
    assert bank["bank_change"]["status"] == "pending"
    assert priya_decides.json()["items"] == []
    own = priya_sees.json()["items"]
    assert {item["requested_by"]["id"] for item in own} == {str(people[Persona.PRIYA].employee_id)}
    assert "LV-0154" in [item["leave"]["code"] for item in own]


async def test_the_inbox_pages_with_a_cursor(api: httpx.AsyncClient, as_: SignIn) -> None:
    pending: list[dict[str, Any]] = []
    cursor = None
    while True:
        params = {"status": "pending", "limit": "2"} | ({"cursor": cursor} if cursor else {})
        page = await api.get("/api/v1/approvals", params=params, headers=as_(Persona.MEERA))
        assert page.status_code == 200, page.text
        pending += page.json()["items"]
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break
    history = await api.get(
        "/api/v1/approvals", params={"status": "approved", "limit": "3"}, headers=as_(Persona.MEERA)
    )
    following = await api.get(
        "/api/v1/approvals",
        params={"status": "approved", "limit": "3", "cursor": history.json()["next_cursor"]},
        headers=as_(Persona.MEERA),
    )
    mixed_up = await api.get(
        "/api/v1/approvals",
        params={"status": "pending", "cursor": history.json()["next_cursor"]},
        headers=as_(Persona.MEERA),
    )

    # HR sees every pending approval, oldest first: the leave requests, the change of bank
    # account the demo payroll leaves waiting and the job opening the demo hiring leaves waiting.
    # History comes newest first.
    ids = [item["id"] for item in pending]
    assert ids == sorted(set(ids))
    assert [item["leave"]["code"] for item in pending if item["leave"] is not None] == [
        "LV-0145",
        "LV-0148",
        "LV-0152",
        "LV-0153",
        "LV-0154",
    ]
    assert [item["subject_type"] for item in pending if item["leave"] is None] == [
        "bank_change",
        "requisition",
    ]
    shown = [item["id"] for item in history.json()["items"] + following.json()["items"]]
    assert shown == sorted(shown, reverse=True)
    assert len(set(shown)) == 6
    assert mixed_up.status_code == 400


async def test_the_impact_brief_is_shown_to_whoever_decides(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    _, approval_id = request_and_approval(company.owner_url, "LV-0154")
    path = f"/api/v1/approvals/{approval_id}"
    outsider = someone(
        company.owner_url,
        "u.role = 'employee' AND e.manager_id <> %s",
        (people[Persona.ARJUN].employee_id,),
    )

    for_arjun = await api.get(path, headers=as_(Persona.ARJUN))
    for_hr = await api.get(path, headers=as_(Persona.MEERA))
    for_priya = await api.get(path, headers=as_(Persona.PRIYA))
    for_outsider = await api.get(path, headers=bearer(company_app, outsider))

    assert for_arjun.status_code == 200, for_arjun.text
    assert for_arjun.headers["etag"] == '"1"'
    brief = for_arjun.json()["impact"]
    # Arjun's six current reports, Priya included (one more report has left).
    assert brief["team_size"] == 6
    assert [day["date"] for day in brief["days"]] == ["2026-11-23", "2026-11-24"]
    assert all(day["out"] >= 1 and day["out"] + day["present"] == 6 for day in brief["days"])
    assert brief["coverage"] == min(day["coverage"] for day in brief["days"])
    assert [Decimal(brief[key]) for key in ("balance_before", "pending_days", "balance_after")] == [
        Decimal(10),
        Decimal(0),
        Decimal(8),
    ]
    assert brief["flags"] == []
    assert for_hr.json()["impact"] == brief
    assert for_priya.status_code == 200
    assert for_priya.json()["impact"] is None
    assert for_outsider.status_code == 404


# Deciding


async def test_a_decision_needs_the_version_you_read(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    _, approval_id = request_and_approval(company.owner_url, "LV-0154")

    missing = await api.post(
        decide_path(approval_id), json={"decision": "approve"}, headers=as_(Persona.ARJUN)
    )
    stale = await api.post(
        decide_path(approval_id),
        json={"decision": "approve"},
        headers=as_(Persona.ARJUN) | {"If-Match": '"7"'},
    )

    assert (missing.status_code, missing.json()["type"]) == (
        428,
        PROBLEM + "precondition-required",
    )
    assert (stale.status_code, stale.json()["type"]) == (412, PROBLEM + "precondition-failed")
    assert fetch_all(
        company.owner_url, "SELECT status, version FROM app.approvals WHERE id = %s", (approval_id,)
    ) == [("pending", 1)]


async def test_approving_consumes_the_days_and_marks_the_attendance(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    request_id, approval_id = request_and_approval(company.owner_url, "LV-0154")
    priya = people[Persona.PRIYA].employee_id

    approved = await decide(api, as_(Persona.ARJUN), approval_id, "approve", "Enjoy the break")
    again = await api.post(
        decide_path(approval_id),
        json={"decision": "reject"},
        headers=as_(Persona.ARJUN) | {"If-Match": approved.headers["etag"]},
    )
    request = await api.get(f"/api/v1/leave/requests/{request_id}", headers=as_(Persona.PRIYA))

    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert (body["status"], body["decision_note"], body["decided_by"]) == (
        "approved",
        "Enjoy the break",
        str(people[Persona.ARJUN].user_id),
    )
    assert approved.headers["etag"] == '"2"'
    assert (again.status_code, again.json()["type"]) == (409, PROBLEM + "approval-decided")
    assert request.json()["status"] == "approved"
    assert await balances_of(api, as_(Persona.PRIYA), "CL") == {
        "balance": Decimal(8),
        "pending": Decimal(0),
        "available": Decimal(8),
    }
    assert fetch_all(
        company.owner_url,
        "SELECT entry_type, days FROM app.leave_ledger WHERE ref_id = %s",
        (request_id,),
    ) == [("consume", Decimal("-2.00"))]
    assert fetch_all(
        company.owner_url,
        "SELECT work_date, status FROM app.attendance WHERE employee_id = %s "
        "AND work_date BETWEEN '2026-11-23' AND '2026-11-24' ORDER BY work_date",
        (priya,),
    ) == [(date(2026, 11, 23), "on_leave"), (date(2026, 11, 24), "on_leave")]
    assert fetch_all(
        company.owner_url,
        "SELECT status FROM app.availability WHERE request_id = %s",
        (request_id,),
    ) == [("approved",)]
    assert fetch_all(
        company.owner_url,
        "SELECT topic, payload ->> 'decision', payload ->> 'note' FROM app.domain_events "
        "WHERE aggregate_id = %s",
        (request_id,),
    ) == [("leave.decided", "approved", "Enjoy the break")]
    assert fetch_all(
        company.owner_url,
        "SELECT action, actor_user_id FROM audit.audit_log WHERE entity_id IN (%s, %s) "
        "ORDER BY action",
        (request_id, approval_id),
    ) == [
        ("approval.decided", people[Persona.ARJUN].user_id),
        ("leave_request.approved", people[Persona.ARJUN].user_id),
    ]


async def test_rejecting_frees_the_days(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    request_id, approval_id = request_and_approval(company.owner_url, "LV-0154")

    rejected = await decide(api, as_(Persona.ARJUN), approval_id, "reject", "Release week")
    request = await api.get(f"/api/v1/leave/requests/{request_id}", headers=as_(Persona.PRIYA))

    assert rejected.status_code == 200, rejected.text
    assert (rejected.json()["status"], rejected.json()["decision_note"]) == (
        "rejected",
        "Release week",
    )
    assert request.json()["status"] == "rejected"
    assert await balances_of(api, as_(Persona.PRIYA), "CL") == {
        "balance": Decimal(10),
        "pending": Decimal(0),
        "available": Decimal(10),
    }
    assert fetch_all(
        company.owner_url,
        "SELECT (SELECT count(*) FROM app.availability WHERE request_id = %s), "
        "(SELECT count(*) FROM app.leave_ledger WHERE ref_id = %s)",
        (request_id, request_id),
    ) == [(0, 0)]
    assert fetch_all(
        company.owner_url,
        "SELECT payload ->> 'decision' FROM app.domain_events WHERE aggregate_id = %s",
        (request_id,),
    ) == [("rejected",)]


async def test_an_approval_the_balance_no_longer_covers_is_refused(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    request_id, approval_id = request_and_approval(company.owner_url, "LV-0154")
    # Days taken after Priya asked (a correction of an old mistake): one casual day is left.
    fetch_all(
        company.owner_url,
        "INSERT INTO app.leave_ledger (employee_id, leave_type_id, entry_type, days, period, "
        "note, created_at) VALUES (%s, %s, 'adjust', -9, '2026', 'Correction', "
        "'2026-10-26 04:00+00') RETURNING id",
        (people[Persona.PRIYA].employee_id, leave_type_id(company.owner_url, "CL")),
    )

    refused = await decide(api, as_(Persona.ARJUN), approval_id, "approve")

    assert (refused.status_code, refused.json()["type"]) == (
        422,
        PROBLEM + "insufficient-balance",
    )
    assert fetch_all(
        company.owner_url,
        "SELECT a.status, r.status FROM app.approvals a JOIN app.leave_requests r "
        "ON r.id = a.subject_id WHERE a.id = %s",
        (approval_id,),
    ) == [("pending", "pending")]
    assert fetch_all(
        company.owner_url, "SELECT count(*) FROM app.leave_ledger WHERE ref_id = %s", (request_id,)
    ) == [(0,)]


# Who decides


async def test_nobody_decides_their_own_request(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    applied = await apply(api, as_(Persona.MEERA), application(casual, NEXT_MONDAY, NEXT_MONDAY))
    approval_id = applied.json()["approval_id"]

    own = await api.get(f"/api/v1/approvals/{approval_id}", headers=as_(Persona.MEERA))
    attempt = await api.post(
        decide_path(approval_id),
        json={"decision": "approve"},
        headers=as_(Persona.MEERA) | {"If-Match": own.headers["etag"]},
    )
    waiting = await api.get("/api/v1/approvals", params=PENDING, headers=as_(Persona.MEERA))
    by_admin = await decide(api, as_(Persona.KABIR), approval_id, "approve")

    assert applied.status_code == 201, applied.text
    assert (own.json()["approver_rule"], own.json()["approver"]["name"]) == (
        "manager",
        "Nitesh Raghavan",
    )
    assert own.json()["impact"] is None
    assert (attempt.status_code, attempt.json()["type"]) == (403, PROBLEM + "approval-not-yours")
    assert approval_id not in [item["id"] for item in waiting.json()["items"]]
    assert by_admin.status_code == 200, by_admin.text
    assert by_admin.json()["decided_by"] == str(people[Persona.KABIR].user_id)


async def test_hr_decides_requests_that_have_no_approver(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    _, approval_id = request_and_approval(company.owner_url, "LV-0148")

    hidden = await api.get(f"/api/v1/approvals/{approval_id}", headers=as_(Persona.ARJUN))
    approved = await decide(api, as_(Persona.MEERA), approval_id, "approve")

    assert hidden.status_code == 404
    assert approved.status_code == 200, approved.text
    assert (approved.json()["approver_rule"], approved.json()["status"]) == ("hr", "approved")


async def test_the_head_of_the_company_has_no_manager_so_hr_decides(
    api: httpx.AsyncClient, company_app: FastAPI, as_: SignIn, company: Database
) -> None:
    head = someone(company.owner_url, "e.manager_id IS NULL")
    casual = leave_type_id(company.owner_url, "CL")

    applied = await apply(
        api, bearer(company_app, head), application(casual, NEXT_MONDAY, NEXT_MONDAY)
    )
    approval = await api.get(
        f"/api/v1/approvals/{applied.json()['approval_id']}", headers=as_(Persona.MEERA)
    )

    assert applied.status_code == 201, applied.text
    assert (approval.json()["approver_rule"], approval.json()["approver"]) == ("hr", None)


async def test_hr_may_step_in_on_an_approval_named_to_a_manager(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    _, approval_id = request_and_approval(company.owner_url, "LV-0145")

    by_hr = await decide(api, as_(Persona.ROHAN), approval_id, "reject", "Release freeze")
    late = await api.post(
        decide_path(approval_id),
        json={"decision": "approve"},
        headers=as_(Persona.ARJUN) | {"If-Match": '"1"'},
    )

    assert by_hr.status_code == 200, by_hr.text
    assert by_hr.json()["approver"]["name"] == "Arjun Mehta"
    assert (late.status_code, late.json()["type"]) == (409, PROBLEM + "approval-decided")


async def test_a_manager_on_leave_today_hands_decisions_to_their_own_manager(
    api: httpx.AsyncClient, company_app: FastAPI, as_: SignIn, company: Database
) -> None:
    anvi = someone(company.owner_url, "u.email = 'anvi.konda@example.com'")
    casual = leave_type_id(company.owner_url, "CL")
    away = await apply(api, as_(Persona.ARJUN), application(casual, TODAY, TODAY))
    approved = await decide(api, bearer(company_app, anvi), away.json()["approval_id"], "approve")

    applied = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_MONDAY, NEXT_MONDAY))
    approval = await api.get(
        f"/api/v1/approvals/{applied.json()['approval_id']}", headers=as_(Persona.PRIYA)
    )
    for_anvi = await api.get("/api/v1/approvals", params=PENDING, headers=bearer(company_app, anvi))

    assert (away.status_code, approved.status_code) == (201, 200)
    assert applied.status_code == 201, applied.text
    assert (approval.json()["approver_rule"], approval.json()["approver"]["id"]) == (
        "skip_level",
        str(anvi.employee_id),
    )
    assert approval.json()["id"] in [item["id"] for item in for_anvi.json()["items"]]


async def test_hr_decides_when_the_manager_and_theirs_are_both_away(
    api: httpx.AsyncClient, company_app: FastAPI, as_: SignIn, company: Database
) -> None:
    anvi = someone(company.owner_url, "u.email = 'anvi.konda@example.com'")
    ((anvis_manager,),) = fetch_all(
        company.owner_url, "SELECT manager_id FROM app.employees WHERE id = %s", (anvi.employee_id,)
    )
    above_anvi = principal_for(company.owner_url, anvis_manager)
    casual = leave_type_id(company.owner_url, "CL")
    for applicant, approver in (
        (as_(Persona.ARJUN), anvi),
        (bearer(company_app, anvi), above_anvi),
    ):
        away = await apply(api, applicant, application(casual, TODAY, TODAY))
        approved = await decide(
            api, bearer(company_app, approver), away.json()["approval_id"], "approve"
        )
        assert approved.status_code == 200, approved.text

    applied = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_MONDAY, NEXT_MONDAY))
    approval = await api.get(
        f"/api/v1/approvals/{applied.json()['approval_id']}", headers=as_(Persona.PRIYA)
    )

    assert (approval.json()["approver_rule"], approval.json()["approver"]) == ("hr", None)


async def test_a_manager_who_has_left_hands_decisions_to_the_next_manager_up(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    fetch_all(
        company.owner_url,
        "UPDATE app.employees SET status = 'exited', exit_date = '2026-10-23' WHERE id = %s "
        "RETURNING id",
        (people[Persona.ARJUN].employee_id,),
    )
    casual = leave_type_id(company.owner_url, "CL")

    applied = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_MONDAY, NEXT_MONDAY))
    approval = await api.get(
        f"/api/v1/approvals/{applied.json()['approval_id']}", headers=as_(Persona.PRIYA)
    )

    assert (approval.json()["approver_rule"], approval.json()["approver"]["name"]) == (
        "skip_level",
        "Anvi Konda",
    )


async def test_a_bulk_decision_reports_each_item_on_its_own(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    inbox = await api.get("/api/v1/approvals", params=PENDING, headers=as_(Persona.ARJUN))
    first, second, third = inbox.json()["items"]
    unknown = str(uuid.UUID(int=1))

    response = await api.post(
        "/api/v1/approvals/decide",
        json={
            "items": [
                {"id": first["id"], "version": first["version"]},
                {"id": second["id"], "version": second["version"] + 1},
                {"id": unknown, "version": 1},
                {"id": third["id"], "version": third["version"]},
            ],
            "decision": "approve",
            "note": "Approved together",
        },
        headers=as_(Persona.ARJUN),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [(item["id"], item["status"], item["problem_type"]) for item in body["results"]] == [
        (first["id"], 200, None),
        (second["id"], 412, PROBLEM + "precondition-failed"),
        (unknown, 404, PROBLEM + "not-found"),
        (third["id"], 200, None),
    ]
    assert (body["succeeded"], body["failed"]) == (2, 2)
    assert [item["approval"]["decision_note"] for item in body["results"] if item["approval"]] == [
        "Approved together",
        "Approved together",
    ]
    assert fetch_all(
        company.owner_url,
        "SELECT status FROM app.approvals WHERE id = %s",
        (second["id"],),
    ) == [("pending",)]


async def test_a_bulk_decision_decides_only_what_is_the_callers_to_decide(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    # Anyone signed in may send one (the assistant's proposals wait for their askers), but
    # Priya's own leave request is not theirs to decide, and a teammate's is not even visible.
    _, own = request_and_approval(company.owner_url, "LV-0154")
    _, teammates = request_and_approval(company.owner_url, "LV-0153")

    response = await api.post(
        "/api/v1/approvals/decide",
        json={
            "items": [{"id": own, "version": 1}, {"id": teammates, "version": 1}],
            "decision": "approve",
        },
        headers=as_(Persona.PRIYA),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["succeeded"], body["failed"]) == (0, 2)
    assert [(item["status"], item["problem_type"]) for item in body["results"]] == [
        (403, PROBLEM + "approval-not-yours"),
        (404, PROBLEM + "not-found"),
    ]
    assert fetch_all(
        company.owner_url,
        "SELECT DISTINCT status FROM app.approvals WHERE id IN (%s, %s)",
        (own, teammates),
    ) == [("pending",)]


# Payroll runs and bank-account changes


async def run_in_review(
    api: httpx.AsyncClient,
    as_: SignIn,
    company_app: FastAPI,
    company: Database,
    jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, str]:
    """Have Meera compute October's run and send it for review; return the run and approval."""
    monkeypatch.setattr(calculate, "prepare", fake_engine())
    deps = with_rules(jobs.deps, rules_book(company_app))
    meera = as_(Persona.MEERA)
    run = await computed(api, meera, company.owner_url, deps, await new_run(api, meera))
    response = await take_step(api, meera, run, "submit-review", {})
    assert response.status_code == 200, response.text
    ((approval_id,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.approvals WHERE subject_id = %s", (run["id"],)
    )
    return run["id"], str(approval_id)


async def bank_change(api: httpx.AsyncClient, as_: SignIn, company: Database) -> str:
    """Have Priya ask for a new bank account; return the approval."""
    response = await api.post(
        "/api/v1/me/bank-account-changes",
        json={"account_number": "556677889900"},
        headers=as_(Persona.PRIYA),
    )
    assert response.status_code == 201, response.text
    ((approval_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.approvals WHERE subject_id = %s",
        (response.json()["id"],),
    )
    return str(approval_id)


async def test_hr_and_admins_see_payroll_and_bank_approvals_without_pay(
    api: httpx.AsyncClient,
    as_: SignIn,
    company_app: FastAPI,
    company: Database,
    jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id, run_approval = await run_in_review(api, as_, company_app, company, jobs, monkeypatch)
    bank_approval = await bank_change(api, as_, company)

    rohan = await api.get("/api/v1/approvals", params=PENDING, headers=as_(Persona.ROHAN))
    meera = await api.get("/api/v1/approvals", params=PENDING, headers=as_(Persona.MEERA))
    kabir = await api.get(
        "/api/v1/approvals", params={"status": "pending", "limit": 100}, headers=as_(Persona.KABIR)
    )
    priya = await api.get("/api/v1/approvals", params=PENDING, headers=as_(Persona.PRIYA))

    rohans = {item["id"]: item for item in rohan.json()["items"]}
    assert {run_approval, bank_approval} <= set(rohans)
    # Meera prepared the run, so it does not wait for Meera; the bank change does.
    meeras = {item["id"] for item in meera.json()["items"]}
    assert run_approval not in meeras
    assert bank_approval in meeras
    assert {run_approval, bank_approval} <= {item["id"] for item in kabir.json()["items"]}
    assert not {run_approval, bank_approval} & {item["id"] for item in priya.json()["items"]}
    subject = rohans[run_approval]["payroll_run"]
    assert set(subject) == {
        "period",
        "fy",
        "status",
        "people",
        "open_anomalies",
        "computed_by",
        "submitted_by",
    }
    assert (subject["period"], subject["status"]) == ("2026-10", "in_review")
    assert subject["submitted_by"]["name"] == "Meera Iyer"
    assert rohans[run_approval]["bank_change"] is None
    assert rohans[bank_approval]["bank_change"]["account_masked"] == "XXXXXXXX9900"
    assert rohans[bank_approval]["payroll_run"] is None
    assert run_id


async def test_admins_decide_neither_payroll_runs_nor_bank_changes(
    api: httpx.AsyncClient,
    as_: SignIn,
    company_app: FastAPI,
    company: Database,
    jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, run_approval = await run_in_review(api, as_, company_app, company, jobs, monkeypatch)
    bank_approval = await bank_change(api, as_, company)

    for approval_id in (run_approval, bank_approval):
        response = await decide(api, as_(Persona.KABIR), approval_id, "approve")
        assert response.status_code == 403, response.text
        assert response.json()["type"] == PROBLEM + "approval-not-yours"
    assert fetch_all(
        company.owner_url,
        "SELECT DISTINCT status FROM app.approvals WHERE id IN (%s, %s)",
        (run_approval, bank_approval),
    ) == [("pending",)]


async def test_a_bulk_decision_applies_each_subjects_own_rules(
    api: httpx.AsyncClient,
    as_: SignIn,
    company_app: FastAPI,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id, run_approval = await run_in_review(api, as_, company_app, company, jobs, monkeypatch)
    bank_approval = await bank_change(api, as_, company)
    items = [{"id": approval_id, "version": 1} for approval_id in (run_approval, bank_approval)]

    by_meera = await api.post(
        "/api/v1/approvals/decide",
        json={"items": items, "decision": "approve", "note": "All checked."},
        headers=as_(Persona.MEERA),
    )
    by_rohan = await api.post(
        "/api/v1/approvals/decide",
        json={"items": items[:1], "decision": "approve", "note": "All checked."},
        headers=as_(Persona.ROHAN),
    )

    assert by_meera.status_code == 200, by_meera.text
    assert [(item["status"], item["problem_type"]) for item in by_meera.json()["results"]] == [
        (403, PROBLEM + "four-eyes"),
        (200, None),
    ]
    assert [item["status"] for item in by_rohan.json()["results"]] == [200]
    ((status, finalized_by),) = fetch_all(
        company.owner_url,
        "SELECT status, finalized_by FROM app.payroll_runs WHERE id = %s",
        (run_id,),
    )
    assert (status, finalized_by) == ("finalized", people[Persona.ROHAN].user_id)


async def test_reminders_of_a_run_in_review_reach_only_who_may_finalize_it(
    api: httpx.AsyncClient,
    as_: SignIn,
    company_app: FastAPI,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, run_approval = await run_in_review(api, as_, company_app, company, jobs, monkeypatch)

    # Two days on, the approval is overdue.
    await schedules.remind(jobs.deps, NOW + timedelta(days=2))
    ((event_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.domain_events WHERE topic = 'approval.reminder' AND aggregate_id = %s",
        (run_approval,),
    )
    await consumers.notify(jobs.deps, event_id)

    reminded = {
        user_id
        for (user_id,) in fetch_all(
            company.owner_url,
            "SELECT user_id FROM app.notifications WHERE event_id = %s",
            (event_id,),
        )
    }
    hr = {
        user_id
        for (user_id,) in fetch_all(
            company.owner_url, "SELECT id FROM app.users WHERE role = 'hr' AND is_active"
        )
    }
    assert reminded == hr - {people[Persona.MEERA].user_id}
    assert people[Persona.ROHAN].user_id in reminded
