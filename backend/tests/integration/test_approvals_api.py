"""Approvals through the API on the seeded company: the inbox, the impact brief and decisions.

Three leave requests wait in Arjun's inbox, oldest first: Harrison's (already overdue),
Arunima's, and Priya's casual leave on 23 and 24 November. Isaac, who has no manager, waits for
HR. Arjun's manager is Anvi; Meera and Rohan work in HR under Nitesh; Kabir is the admin. The
frozen clock reads 10:00 in Kolkata on Monday 26 October 2026.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Final

import httpx
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.leave import application, apply, balances_of, decide
from testkit.people import leave_type_id, principal_for, someone
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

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
    (isaacs,) = hr.json()["items"]
    assert (isaacs["leave"]["code"], isaacs["approver_rule"], isaacs["approver"]) == (
        "LV-0148",
        "hr",
        None,
    )
    assert priya_decides.json()["items"] == []
    own = priya_sees.json()["items"]
    assert {item["requested_by"]["id"] for item in own} == {str(people[Persona.PRIYA].employee_id)}
    assert "LV-0154" in [item["leave"]["code"] for item in own]


async def test_the_inbox_pages_with_a_cursor(api: httpx.AsyncClient, as_: SignIn) -> None:
    pending: list[str] = []
    cursor = None
    while True:
        params = {"status": "pending", "limit": "2"} | ({"cursor": cursor} if cursor else {})
        page = await api.get("/api/v1/approvals", params=params, headers=as_(Persona.MEERA))
        assert page.status_code == 200, page.text
        pending += [item["leave"]["code"] for item in page.json()["items"]]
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

    # HR sees every pending approval, oldest first; history comes newest first.
    assert pending == ["LV-0145", "LV-0148", "LV-0152", "LV-0153", "LV-0154"]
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


async def test_a_bulk_decision_needs_the_approving_permission(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    _, approval_id = request_and_approval(company.owner_url, "LV-0154")

    response = await api.post(
        "/api/v1/approvals/decide",
        json={"items": [{"id": approval_id, "version": 1}], "decision": "approve"},
        headers=as_(Persona.PRIYA),
    )

    assert (response.status_code, response.json()["type"]) == (403, PROBLEM + "forbidden")
