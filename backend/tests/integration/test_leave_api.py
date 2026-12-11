"""Leave through the API on the seeded company: types, balances, previews, requests and changes.

The frozen clock reads 10:00 in Kolkata on Monday 26 October 2026. Priya has 10 days of casual
leave, 2 of them reserved by Priya's request waiting in Arjun's inbox (23 and 24 November).
"""

import statistics
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.leave import application, apply, balances_of, decide
from testkit.people import act_as, leave_type_id, someone
from verve.core.db import libpq_url
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona
from verve.modules.leave import requests as leave_requests

TODAY: Final = date(2026, 10, 26)
NEXT_MONDAY: Final = date(2026, 11, 2)
NEXT_TUESDAY: Final = date(2026, 11, 3)
NEXT_WEDNESDAY: Final = date(2026, 11, 4)
NEXT_THURSDAY: Final = date(2026, 11, 5)
NEXT_FRIDAY: Final = date(2026, 11, 6)
PROBLEM: Final = "urn:verve:problem:"
PREVIEWS: Final = 60


# Leave types


async def test_everyone_reads_the_leave_types_and_hr_manages_them(
    api: httpx.AsyncClient, as_: Any
) -> None:
    listed = await api.get("/api/v1/leave/types", headers=as_(Persona.PRIYA))
    new_type = {
        "code": "BL",
        "name": "Bereavement leave",
        "annual_quota": "5",
        "accrual": "upfront",
    }
    created = await api.post(
        "/api/v1/leave/types",
        json=new_type,
        headers=as_(Persona.MEERA) | {"Idempotency-Key": "bereavement"},
    )
    replayed = await api.post(
        "/api/v1/leave/types",
        json=new_type,
        headers=as_(Persona.MEERA) | {"Idempotency-Key": "bereavement"},
    )
    unconditional = await api.patch(
        f"/api/v1/leave/types/{created.json()['id']}",
        json={"annual_quota": "6"},
        headers=as_(Persona.MEERA),
    )
    updated = await api.patch(
        f"/api/v1/leave/types/{created.json()['id']}",
        json={"annual_quota": "6", "max_consecutive": 3},
        headers=as_(Persona.MEERA) | {"If-Match": created.headers["etag"]},
    )
    stale = await api.patch(
        f"/api/v1/leave/types/{created.json()['id']}",
        json={"active": False},
        headers=as_(Persona.MEERA) | {"If-Match": created.headers["etag"]},
    )

    assert [item["code"] for item in listed.json()] == ["CL", "EL", "LOP", "ML", "PL", "SL"]
    assert created.status_code == 201, created.text
    assert created.headers["etag"] == '"1"'
    assert (replayed.json(), replayed.headers["idempotent-replayed"]) == (created.json(), "true")
    assert unconditional.status_code == 428
    assert updated.status_code == 200, updated.text
    assert (updated.json()["annual_quota"], updated.json()["max_consecutive"]) == ("6.00", 3)
    assert updated.headers["etag"] == '"2"'
    assert stale.status_code == 412


async def test_a_leave_type_code_is_unique(api: httpx.AsyncClient, as_: Any) -> None:
    response = await api.post(
        "/api/v1/leave/types",
        json={
            "code": "CL",
            "name": "Casual leave again",
            "annual_quota": "1",
            "accrual": "upfront",
        },
        headers=as_(Persona.MEERA),
    )

    assert response.status_code == 409, response.text


# Balances and the ledger


async def test_balances_set_aside_what_waiting_requests_reserve(
    api: httpx.AsyncClient, as_: Any, people: dict[Persona, Principal]
) -> None:
    own = await balances_of(api, as_(Persona.PRIYA), "CL")
    by_manager = await balances_of(api, as_(Persona.ARJUN), "CL", people[Persona.PRIYA].employee_id)
    by_hr = await balances_of(api, as_(Persona.MEERA), "CL", people[Persona.PRIYA].employee_id)
    by_colleague = await api.get(
        "/api/v1/leave/balances",
        headers=as_(Persona.PRIYA),
        params={"employee": str(people[Persona.ARJUN].employee_id)},
    )

    assert own == {"balance": Decimal(10), "pending": Decimal(2), "available": Decimal(8)}
    assert by_manager == by_hr == own
    assert by_colleague.status_code == 403


async def test_the_ledger_lists_entries_newest_first(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")

    first = await api.get(
        "/api/v1/leave/ledger", headers=as_(Persona.PRIYA), params={"type": str(casual), "limit": 4}
    )
    second = await api.get(
        "/api/v1/leave/ledger",
        headers=as_(Persona.PRIYA),
        params={"type": str(casual), "limit": 50, "cursor": first.json()["next_cursor"]},
    )

    entries = first.json()["items"] + second.json()["items"]
    assert first.status_code == second.status_code == 200
    assert [entry["period"] for entry in entries] == [f"2026-{m:02d}" for m in range(10, 0, -1)]
    assert {entry["entry_type"] for entry in entries} == {"accrual"}
    assert sum(Decimal(entry["days"]) for entry in entries) == Decimal(10)


# Previews


async def test_a_preview_counts_working_days_and_writes_nothing(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    before = fetch_all(company.owner_url, "SELECT count(*) FROM app.leave_requests")

    response = await api.post(
        "/api/v1/leave/requests/preview",
        json=application(casual, NEXT_FRIDAY, date(2026, 11, 10), end_half="first"),
        headers=as_(Persona.PRIYA),
    )

    body = response.json()
    assert response.status_code == 200, response.text
    # Friday, Monday and half of Tuesday; the weekend is skipped, and so is Diwali (Monday 9th).
    assert body["working_dates"] == ["2026-11-06", "2026-11-10"]
    assert body["half_dates"] == ["2026-11-10"]
    assert body["holidays_skipped"] == ["2026-11-09"]
    assert body["weekends_skipped"] == ["2026-11-07", "2026-11-08"]
    assert Decimal(body["days"]) == Decimal("1.5")
    assert (Decimal(body["balance_before"]), Decimal(body["pending_days"])) == (10, 2)
    assert Decimal(body["balance_after"]) == Decimal("6.5")
    assert (body["flags"], body["can_apply"]) == ([], True)
    assert fetch_all(company.owner_url, "SELECT count(*) FROM app.leave_requests") == before


@pytest.mark.parametrize(
    ("code", "start", "end", "extra", "flags"),
    [
        ("CL", date(2026, 11, 7), date(2026, 11, 8), {}, ["no_working_days"]),
        ("ML", NEXT_MONDAY, NEXT_MONDAY, {"end_half": "first"}, ["half_day_not_allowed"]),
        ("SL", NEXT_MONDAY, date(2026, 11, 20), {}, ["insufficient_balance", "document_needed"]),
        ("CL", NEXT_MONDAY, NEXT_THURSDAY, {}, ["over_max_consecutive"]),
        ("CL", date(2026, 11, 23), date(2026, 11, 23), {}, ["overlaps_own"]),
        ("CL", date(2026, 10, 22), date(2026, 10, 23), {}, ["starts_in_past"]),
        ("CL", date(2026, 7, 1), date(2026, 7, 1), {}, ["out_of_range"]),
    ],
    ids=["weekend", "half-day", "balance", "too-long", "overlap", "past", "too-old"],
)
async def test_a_preview_flags_what_stops_or_worries_a_request(
    api: httpx.AsyncClient,
    as_: Any,
    company: Database,
    code: str,
    start: date,
    end: date,
    extra: dict[str, str],
    flags: list[str],
) -> None:
    response = await api.post(
        "/api/v1/leave/requests/preview",
        json=application(leave_type_id(company.owner_url, code), start, end, **extra),
        headers=as_(Persona.PRIYA),
    )

    assert response.status_code == 200, response.text
    assert set(flags) <= set(response.json()["flags"])


async def test_a_preview_shows_teammates_who_are_out(
    api: httpx.AsyncClient, as_: Any, company: Database, people: dict[Persona, Principal]
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    ((teammate,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.employees WHERE manager_id = %s AND id <> %s ORDER BY code LIMIT 1",
        (people[Persona.ARJUN].employee_id, people[Persona.PRIYA].employee_id),
    )
    teammate_leave = await apply(
        api,
        as_(Persona.ARJUN),
        application(casual, NEXT_TUESDAY, NEXT_TUESDAY, employee_id=str(teammate)),
    )

    response = await api.post(
        "/api/v1/leave/requests/preview",
        json=application(casual, NEXT_MONDAY, NEXT_WEDNESDAY),
        headers=as_(Persona.PRIYA),
    )

    assert teammate_leave.status_code == 201, teammate_leave.text
    out = response.json()["team_out"]
    assert [absence["employee"]["id"] for absence in out] == [str(teammate)]
    assert set(out[0]) == {
        "employee",
        "starts_on",
        "ends_on",
        "half_day_start",
        "half_day_end",
        "status",
    }


async def test_previews_answer_within_100_ms_at_the_95th_percentile(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    headers = as_(Persona.PRIYA)
    body = application(leave_type_id(company.owner_url, "EL"), NEXT_MONDAY, NEXT_FRIDAY)
    await api.post("/api/v1/leave/requests/preview", json=body, headers=headers)  # warm up
    timings = []
    for _ in range(PREVIEWS):
        started = time.perf_counter()
        response = await api.post("/api/v1/leave/requests/preview", json=body, headers=headers)
        timings.append(time.perf_counter() - started)
        assert response.status_code == 200

    assert statistics.quantiles(timings, n=20)[-1] < 0.1


# Applying


async def test_applying_reserves_the_days_and_asks_the_manager(
    api: httpx.AsyncClient, as_: Any, company: Database, people: dict[Persona, Principal]
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    body = application(casual, NEXT_TUESDAY, NEXT_WEDNESDAY)

    created = await apply(api, as_(Persona.PRIYA), body, key="two-days")
    replayed = await apply(api, as_(Persona.PRIYA), body, key="two-days")
    inbox = await api.get(
        "/api/v1/approvals", headers=as_(Persona.ARJUN), params={"status": "pending", "mine": True}
    )

    request = created.json()
    assert created.status_code == 201, created.text
    assert (request["status"], Decimal(request["days"]), request["code"]) == (
        "pending",
        Decimal(2),
        "LV-0155",
    )
    assert request["employee"]["id"] == str(people[Persona.PRIYA].employee_id)
    assert (replayed.status_code, replayed.json()) == (201, request)
    assert replayed.headers["idempotent-replayed"] == "true"
    assert request["approval_id"] in [item["id"] for item in inbox.json()["items"]]
    assert await balances_of(api, as_(Persona.PRIYA), "CL") == {
        "balance": Decimal(10),
        "pending": Decimal(4),
        "available": Decimal(6),
    }
    assert fetch_all(
        company.owner_url,
        "SELECT topic, payload ->> 'approver_rule' FROM app.domain_events WHERE aggregate_id = %s",
        (uuid.UUID(request["id"]),),
    ) == [("leave.requested", "manager")]
    assert fetch_all(
        company.owner_url,
        "SELECT status, starts_on, ends_on FROM app.availability WHERE request_id = %s",
        (uuid.UUID(request["id"]),),
    ) == [("pending", NEXT_TUESDAY, NEXT_WEDNESDAY)]
    assert fetch_all(
        company.owner_url,
        "SELECT action, actor_user_id FROM audit.audit_log WHERE entity_id = %s",
        (uuid.UUID(request["id"]),),
    ) == [("leave_request.created", people[Persona.PRIYA].user_id)]


async def test_overlapping_leave_is_refused_but_two_halves_of_a_day_fit(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    headers = as_(Persona.PRIYA)

    whole = await apply(api, headers, application(casual, NEXT_MONDAY, NEXT_TUESDAY))
    overlapping = await apply(api, headers, application(casual, NEXT_TUESDAY, NEXT_TUESDAY))
    morning = await apply(
        api, headers, application(casual, NEXT_THURSDAY, NEXT_THURSDAY, end_half="first")
    )
    afternoon = await apply(
        api, headers, application(casual, NEXT_THURSDAY, NEXT_THURSDAY, start_half="second")
    )

    assert whole.status_code == morning.status_code == afternoon.status_code == 201
    assert overlapping.status_code == 409
    assert overlapping.json()["type"] == f"{PROBLEM}leave-overlap"
    assert whole.json()["code"] in overlapping.json()["detail"]
    assert Decimal(morning.json()["days"]) == Decimal(afternoon.json()["days"]) == Decimal("0.5")


async def test_leave_beyond_the_balance_is_refused(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    sick = leave_type_id(company.owner_url, "SL")

    response = await apply(
        api, as_(Persona.PRIYA), application(sick, NEXT_MONDAY, date(2026, 11, 20))
    )

    assert response.status_code == 422
    assert response.json()["type"] == f"{PROBLEM}insufficient-balance"


@pytest.mark.parametrize(
    ("code", "start", "end", "extra", "pointer"),
    [
        ("CL", date(2026, 11, 7), date(2026, 11, 8), {}, "/body/end_date"),
        ("ML", NEXT_MONDAY, NEXT_MONDAY, {"end_half": "first"}, "/body/start_half"),
        ("CL", date(2026, 7, 1), date(2026, 7, 1), {}, "/body/start_date"),
        ("CL", NEXT_TUESDAY, NEXT_MONDAY, {}, "/body/end_date"),
        (
            "CL",
            NEXT_MONDAY,
            NEXT_MONDAY,
            {"start_half": "second", "end_half": "first"},
            "/body/end_date",
        ),
    ],
    ids=["weekend", "half-day", "too-old", "backwards", "afternoon-to-morning"],
)
async def test_a_request_that_cannot_be_taken_names_the_field(
    api: httpx.AsyncClient,
    as_: Any,
    company: Database,
    code: str,
    start: date,
    end: date,
    extra: dict[str, str],
    pointer: str,
) -> None:
    body = application(leave_type_id(company.owner_url, code), start, end, **extra)

    response = await apply(api, as_(Persona.PRIYA), body)

    assert response.status_code == 422
    assert [error["pointer"] for error in response.json()["errors"]] == [pointer]


async def test_a_manager_applies_for_a_report_but_not_for_anyone_else(
    api: httpx.AsyncClient, as_: Any, company: Database, people: dict[Persona, Principal]
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    priya = people[Persona.PRIYA].employee_id

    for_report = await apply(
        api,
        as_(Persona.ARJUN),
        application(casual, NEXT_FRIDAY, NEXT_FRIDAY, employee_id=str(priya)),
    )
    for_colleague = await apply(
        api,
        as_(Persona.PRIYA),
        application(
            casual, NEXT_FRIDAY, NEXT_FRIDAY, employee_id=str(people[Persona.MEERA].employee_id)
        ),
    )

    assert for_report.status_code == 201, for_report.text
    assert for_report.json()["employee"]["id"] == str(priya)
    assert for_colleague.status_code == 403


async def test_leave_for_nobody_for_a_leaver_or_of_no_known_type_is_refused(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    ((leaver,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.employees WHERE status = 'exited' ORDER BY id LIMIT 1",
    )

    for_nobody = await apply(
        api,
        as_(Persona.MEERA),
        application(casual, NEXT_FRIDAY, NEXT_FRIDAY, employee_id=str(uuid.uuid4())),
    )
    for_leaver = await apply(
        api,
        as_(Persona.MEERA),
        application(casual, NEXT_FRIDAY, NEXT_FRIDAY, employee_id=str(leaver)),
    )
    of_no_type = await apply(
        api, as_(Persona.PRIYA), application(uuid.uuid4(), NEXT_FRIDAY, NEXT_FRIDAY)
    )

    refused = (for_nobody, for_leaver, of_no_type)
    assert [response.status_code for response in refused] == [422, 422, 422]
    assert [response.json()["errors"][0]["pointer"] for response in refused] == [
        "/body/employee_id",
        "/body/employee_id",
        "/body/leave_type_id",
    ]


async def test_the_database_refuses_an_overlap_the_check_did_not_see(
    api: httpx.AsyncClient,
    as_: Any,
    company: Database,
    people: dict[Persona, Principal],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    first = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_FRIDAY, NEXT_FRIDAY))

    # The overlap check runs under the person's balance lock and normally catches this first.
    # Hiding the first request from the check leaves the exclusion constraint as the only guard.
    async def no_overlaps(*_: object) -> list[object]:
        return []

    monkeypatch.setattr(leave_requests, "_own_overlaps", no_overlaps)
    second = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_FRIDAY, NEXT_FRIDAY))

    assert first.status_code == 201, first.text
    assert (second.status_code, second.json()["type"]) == (409, PROBLEM + "leave-overlap")
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.leave_requests WHERE employee_id = %s AND start_date = %s",
        (people[Persona.PRIYA].employee_id, NEXT_FRIDAY),
    ) == [(1,)]


async def test_a_request_is_seen_by_the_person_their_managers_and_hr_only(
    api: httpx.AsyncClient, company_app: FastAPI, as_: Any, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    created = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_FRIDAY, NEXT_FRIDAY))
    path = f"/api/v1/leave/requests/{created.json()['id']}"
    outsider = someone(
        company.owner_url,
        "u.role = 'employee' AND e.manager_id <> (SELECT manager_id FROM app.employees "
        "WHERE work_email = 'priya.nair@example.com')",
    )

    seen = {
        who: (await api.get(path, headers=as_(who))).status_code
        for who in (Persona.PRIYA, Persona.ARJUN, Persona.MEERA, Persona.KABIR)
    }
    hidden = await api.get(path, headers=bearer(company_app, outsider))

    assert seen == dict.fromkeys(seen, 200)
    assert hidden.status_code == 404


async def test_listing_requests_filters_by_person_and_status(
    api: httpx.AsyncClient, as_: Any, people: dict[Persona, Principal]
) -> None:
    mine = await api.get(
        "/api/v1/leave/requests", headers=as_(Persona.PRIYA), params={"mine": True}
    )
    team = await api.get(
        "/api/v1/leave/requests", headers=as_(Persona.ARJUN), params={"status": "pending"}
    )

    assert mine.status_code == team.status_code == 200
    assert {item["employee"]["id"] for item in mine.json()["items"]} == {
        str(people[Persona.PRIYA].employee_id)
    }
    assert {item["status"] for item in team.json()["items"]} == {"pending"}
    assert len(team.json()["items"]) >= 3


async def test_hr_pages_through_one_persons_requests(
    api: httpx.AsyncClient, as_: Any, people: dict[Persona, Principal]
) -> None:
    priya = str(people[Persona.PRIYA].employee_id)
    path = "/api/v1/leave/requests"

    first = await api.get(path, params={"employee": priya, "limit": 1}, headers=as_(Persona.MEERA))
    second = await api.get(
        path,
        params={"employee": priya, "limit": 1, "cursor": first.json()["next_cursor"]},
        headers=as_(Persona.MEERA),
    )
    nobodys = await api.get(
        path, params={"employee": str(uuid.uuid4())}, headers=as_(Persona.MEERA)
    )

    assert first.status_code == second.status_code == 200, first.text
    # Priya's history: one approved leave, and the request waiting in Arjun's inbox.
    (newer,), (older,) = first.json()["items"], second.json()["items"]
    assert {newer["employee"]["id"], older["employee"]["id"]} == {priya}
    assert {newer["status"], older["status"]} == {"approved", "pending"}
    assert second.json()["next_cursor"] is None
    assert nobodys.json()["items"] == []


# Cancelling and withdrawing


async def test_cancelling_a_waiting_request_frees_its_days(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    created = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_MONDAY, NEXT_MONDAY))
    path = f"/api/v1/leave/requests/{created.json()['id']}/cancel"

    cancelled = await api.post(path, headers=as_(Persona.PRIYA))
    again = await api.post(path, headers=as_(Persona.PRIYA))

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert again.status_code == 409
    assert again.json()["type"] == f"{PROBLEM}leave-not-cancellable"
    assert (await balances_of(api, as_(Persona.PRIYA), "CL"))["available"] == Decimal(8)
    request_id = uuid.UUID(created.json()["id"])
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.availability WHERE request_id = %s",
        (request_id,),
    ) == [(0,)]
    assert fetch_all(
        company.owner_url,
        "SELECT status, decided_by IS NOT NULL FROM app.approvals WHERE subject_id = %s",
        (request_id,),
    ) == [("cancelled", True)]


async def test_a_manager_may_not_cancel_a_reports_leave_but_hr_may(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    created = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_FRIDAY, NEXT_FRIDAY))
    path = f"/api/v1/leave/requests/{created.json()['id']}/cancel"

    by_manager = await api.post(path, headers=as_(Persona.ARJUN))
    by_hr = await api.post(path, headers=as_(Persona.MEERA))

    assert (by_manager.status_code, by_manager.json()["type"]) == (403, PROBLEM + "forbidden")
    assert by_hr.status_code == 200, by_hr.text
    assert by_hr.json()["status"] == "cancelled"


async def test_cancelling_approved_leave_gives_the_days_back(
    api: httpx.AsyncClient, as_: Any, company: Database, people: dict[Persona, Principal]
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    created = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_MONDAY, NEXT_TUESDAY))
    approved = await decide(api, as_(Persona.ARJUN), created.json()["approval_id"], "approve")
    on_leave = fetch_all(
        company.owner_url,
        "SELECT work_date, status FROM app.attendance WHERE employee_id = %s "
        "AND work_date >= %s ORDER BY 1",
        (people[Persona.PRIYA].employee_id, NEXT_MONDAY),
    )

    cancelled = await api.post(
        f"/api/v1/leave/requests/{created.json()['id']}/cancel", headers=as_(Persona.PRIYA)
    )

    assert approved.status_code == 200, approved.text
    assert on_leave == [(NEXT_MONDAY, "on_leave"), (NEXT_TUESDAY, "on_leave")]
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert fetch_all(
        company.owner_url,
        "SELECT entry_type, days FROM app.leave_ledger WHERE ref_id = %s ORDER BY created_at",
        (uuid.UUID(created.json()["id"]),),
    ) == [("consume", Decimal(-2)), ("reverse", Decimal(2))]
    assert await balances_of(api, as_(Persona.PRIYA), "CL") == {
        "balance": Decimal(10),
        "pending": Decimal(2),
        "available": Decimal(8),
    }
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.attendance WHERE employee_id = %s AND work_date >= %s",
        (people[Persona.PRIYA].employee_id, NEXT_MONDAY),
    ) == [(0,)]


async def test_leave_that_has_started_is_withdrawn_not_cancelled(
    api: httpx.AsyncClient, as_: Any, company: Database, people: dict[Persona, Principal]
) -> None:
    earned = leave_type_id(company.owner_url, "EL")
    # Monday to Friday of this week; it is 10:00 on Monday, so the first half-day has begun.
    created = await apply(
        api, as_(Persona.PRIYA), application(earned, date(2026, 10, 26), date(2026, 10, 30))
    )
    await decide(api, as_(Persona.ARJUN), created.json()["approval_id"], "approve")
    path = f"/api/v1/leave/requests/{created.json()['id']}"

    cancelled = await api.post(f"{path}/cancel", headers=as_(Persona.PRIYA))
    withdrawn = await api.post(f"{path}/withdraw", headers=as_(Persona.PRIYA))
    again = await api.post(f"{path}/withdraw", headers=as_(Persona.PRIYA))

    assert cancelled.status_code == 409
    assert withdrawn.status_code == 200, withdrawn.text
    request = withdrawn.json()
    assert (request["status"], request["end_date"], request["end_half"]) == (
        "approved",
        "2026-10-26",
        "first",
    )
    assert Decimal(request["days"]) == Decimal("0.5")
    assert again.status_code == 409
    assert fetch_all(
        company.owner_url,
        "SELECT entry_type, days FROM app.leave_ledger WHERE ref_id = %s ORDER BY created_at",
        (uuid.UUID(request["id"]),),
    ) == [("consume", Decimal(-5)), ("reverse", Decimal("4.5"))]
    assert fetch_all(
        company.owner_url,
        "SELECT work_date, status FROM app.attendance WHERE employee_id = %s "
        "AND work_date >= '2026-10-26' ORDER BY 1",
        (people[Persona.PRIYA].employee_id,),
    ) == [(date(2026, 10, 26), "half_day")]
    assert fetch_all(
        company.owner_url,
        "SELECT ends_on, half_day_end FROM app.availability WHERE request_id = %s",
        (uuid.UUID(request["id"]),),
    ) == [(date(2026, 10, 26), True)]


async def test_leave_that_has_not_started_cannot_be_withdrawn(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    created = await apply(api, as_(Persona.PRIYA), application(casual, NEXT_MONDAY, NEXT_MONDAY))

    waiting = await api.post(
        f"/api/v1/leave/requests/{created.json()['id']}/withdraw", headers=as_(Persona.PRIYA)
    )
    await decide(api, as_(Persona.ARJUN), created.json()["approval_id"], "approve")
    not_started = await api.post(
        f"/api/v1/leave/requests/{created.json()['id']}/withdraw", headers=as_(Persona.PRIYA)
    )

    assert waiting.status_code == not_started.status_code == 409
    assert waiting.json()["type"] == f"{PROBLEM}leave-not-cancellable"


@pytest.mark.parametrize(
    ("start", "end", "days"),
    [
        # Saturday 5 to Tuesday 8 December: Monday and Tuesday are its working days.
        pytest.param(date(2026, 12, 5), date(2026, 12, 8), Decimal(2), id="weekend"),
        # Diwali, Monday 9 November, is a holiday: Tuesday is its only working day.
        pytest.param(date(2026, 11, 9), date(2026, 11, 10), Decimal(1), id="holiday"),
    ],
)
async def test_leave_that_starts_on_a_day_off_is_cancelled_not_withdrawn_that_day(
    api: httpx.AsyncClient,
    as_: Any,
    company: Database,
    company_app: FastAPI,
    people: dict[Persona, Principal],
    start: date,
    end: date,
    days: Decimal,
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    before = await balances_of(api, as_(Persona.PRIYA), "CL")
    created = await apply(api, as_(Persona.PRIYA), application(casual, start, end))
    await decide(api, as_(Persona.ARJUN), created.json()["approval_id"], "approve")
    path = f"/api/v1/leave/requests/{created.json()['id']}"
    # 10:00 on the day off the leave begins with: none of its working half-days has begun.
    company_app.state.clock.advance(start - TODAY)

    withdrawn = await api.post(f"{path}/withdraw", headers=as_(Persona.PRIYA))
    cancelled = await api.post(f"{path}/cancel", headers=as_(Persona.PRIYA))

    assert (withdrawn.status_code, withdrawn.json()["type"]) == (
        409,
        f"{PROBLEM}leave-not-cancellable",
    )
    assert withdrawn.json()["detail"] == "The leave has not started; cancel it instead."
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert fetch_all(
        company.owner_url,
        "SELECT entry_type, days FROM app.leave_ledger WHERE ref_id = %s ORDER BY created_at",
        (uuid.UUID(created.json()["id"]),),
    ) == [("consume", -days), ("reverse", days)]
    assert await balances_of(api, as_(Persona.PRIYA), "CL") == before
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.attendance WHERE employee_id = %s AND work_date >= %s",
        (people[Persona.PRIYA].employee_id, start),
    ) == [(0,)]


async def test_leave_with_only_days_off_left_has_nothing_to_withdraw(
    api: httpx.AsyncClient, as_: Any, company: Database, company_app: FastAPI
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    # Thursday 5 to Monday 9 November: Thursday and Friday, then the weekend and Diwali.
    created = await apply(
        api, as_(Persona.PRIYA), application(casual, NEXT_THURSDAY, date(2026, 11, 9))
    )
    await decide(api, as_(Persona.ARJUN), created.json()["approval_id"], "approve")
    # 14:00 on the Friday: only days off are left after this half-day.
    company_app.state.clock.advance(NEXT_FRIDAY - TODAY + timedelta(hours=4))

    withdrawn = await api.post(
        f"/api/v1/leave/requests/{created.json()['id']}/withdraw", headers=as_(Persona.PRIYA)
    )

    assert (withdrawn.status_code, withdrawn.json()["detail"]) == (
        409,
        "No working half-day of the leave is left to withdraw.",
    )
    assert fetch_all(
        company.owner_url,
        "SELECT end_date, days FROM app.leave_requests WHERE id = %s",
        (uuid.UUID(created.json()["id"]),),
    ) == [(date(2026, 11, 9), Decimal(2))]


# Adjustments


async def test_hr_adjusts_a_balance_with_a_reason_but_never_their_own(
    api: httpx.AsyncClient, as_: Any, company: Database, people: dict[Persona, Principal]
) -> None:
    earned = leave_type_id(company.owner_url, "EL")
    priya = people[Persona.PRIYA]
    before = await balances_of(api, as_(Persona.PRIYA), "EL")
    comp_off = {
        "employee_id": str(priya.employee_id),
        "leave_type_id": str(earned),
        "days": "1.5",
        "note": "Worked on the Diwali release weekend",
    }

    added = await api.post(
        "/api/v1/leave/adjustments",
        json=comp_off,
        headers=as_(Persona.MEERA) | {"Idempotency-Key": "comp-off"},
    )
    # A retry after a lost response: the same key gets the same answer, not a second credit.
    retried = await api.post(
        "/api/v1/leave/adjustments",
        json=comp_off,
        headers=as_(Persona.MEERA) | {"Idempotency-Key": "comp-off"},
    )
    own = await api.post(
        "/api/v1/leave/adjustments",
        json={
            "employee_id": str(people[Persona.MEERA].employee_id),
            "leave_type_id": str(earned),
            "days": "5",
            "note": "Generous to myself",
        },
        headers=as_(Persona.MEERA),
    )
    too_much = await api.post(
        "/api/v1/leave/adjustments",
        json={
            "employee_id": str(priya.employee_id),
            "leave_type_id": str(earned),
            "days": "-100",
            "note": "Taking away more than there is",
        },
        headers=as_(Persona.MEERA),
    )

    assert added.status_code == 201, added.text
    assert (added.json()["entry_type"], added.json()["period"]) == ("adjust", "2026-10")
    assert (retried.json(), retried.headers["idempotent-replayed"]) == (added.json(), "true")
    assert (await balances_of(api, as_(Persona.PRIYA), "EL"))["balance"] == before[
        "balance"
    ] + Decimal("1.5")
    assert own.status_code == 403
    assert too_much.status_code == 422
    assert fetch_all(
        company.owner_url,
        "SELECT actor_user_id, entity_id, after ->> 'note' FROM audit.audit_log "
        "WHERE action = 'leave_balance.adjusted'",
    ) == [
        (people[Persona.MEERA].user_id, priya.employee_id, "Worked on the Diwali release weekend")
    ]


async def test_unknown_people_teams_and_types_are_refused(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    casual = str(leave_type_id(company.owner_url, "CL"))
    nobody = str(uuid.uuid4())
    hr = as_(Persona.MEERA)

    no_type = await api.patch(
        f"/api/v1/leave/types/{nobody}",
        json={"annual_quota": "5"},
        headers=hr | {"If-Match": '"1"'},
    )
    no_balances = await api.get("/api/v1/leave/balances", params={"employee": nobody}, headers=hr)
    no_team = await api.get("/api/v1/leave/calendar", params={"team": nobody}, headers=hr)
    no_adjustee = await api.post(
        "/api/v1/leave/adjustments",
        json={"employee_id": nobody, "leave_type_id": casual, "days": "1", "note": "Comp-off"},
        headers=hr,
    )

    assert [response.status_code for response in (no_type, no_balances, no_team)] == [404] * 3
    assert no_adjustee.status_code == 422
    assert no_adjustee.json()["errors"][0]["pointer"] == "/body/employee_id"


async def test_leave_type_and_adjustment_values_are_checked(
    api: httpx.AsyncClient, as_: Any, company: Database, people: dict[Persona, Principal]
) -> None:
    casual = str(leave_type_id(company.owner_url, "CL"))
    hr = as_(Persona.MEERA)
    current = next(
        item
        for item in (await api.get("/api/v1/leave/types", headers=hr)).json()
        if item["id"] == casual
    )

    unnamed = await api.patch(
        f"/api/v1/leave/types/{casual}", json={"name": None}, headers=hr | {"If-Match": '"1"'}
    )
    unchanged = await api.patch(
        f"/api/v1/leave/types/{casual}",
        json={"name": current["name"], "annual_quota": current["annual_quota"]},
        headers=hr | {"If-Match": '"1"'},
    )
    nothing = await api.post(
        "/api/v1/leave/adjustments",
        json={
            "employee_id": str(people[Persona.PRIYA].employee_id),
            "leave_type_id": casual,
            "days": "0",
            "note": "No change at all",
        },
        headers=hr,
    )

    assert (unnamed.status_code, unnamed.json()["type"]) == (422, PROBLEM + "validation-failed")
    # Sending the values it already has changes nothing: no new version, nothing to audit.
    assert (unchanged.status_code, unchanged.headers["etag"]) == (200, '"1"')
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'leave_type.updated'",
    ) == [(0,)]
    assert (nothing.status_code, nothing.json()["type"]) == (422, PROBLEM + "validation-failed")


# The calendar and who is out


async def test_the_team_calendar_shows_absences_without_reasons(
    api: httpx.AsyncClient, as_: Any, people: dict[Persona, Principal]
) -> None:
    response = await api.get(
        "/api/v1/leave/calendar",
        headers=as_(Persona.PRIYA),
        params={"from": "2026-11-01", "to": "2026-11-30"},
    )

    body = response.json()
    assert response.status_code == 200, response.text
    assert body["manager_id"] == str(people[Persona.ARJUN].employee_id)
    members = {member["id"] for member in body["members"]}
    assert str(people[Persona.PRIYA].employee_id) in members
    assert len(body["absences"]) >= 2  # the inbox requests of Priya and a teammate
    assert all(
        set(absence)
        == {
            "employee",
            "starts_on",
            "ends_on",
            "half_day_start",
            "half_day_end",
            "status",
        }
        for absence in body["absences"]
    )
    assert all(absence["employee"]["id"] in members for absence in body["absences"])


def test_a_colleague_sees_when_someone_is_out_but_never_why(
    company: Database, people: dict[Persona, Principal]
) -> None:
    priya = people[Persona.PRIYA].employee_id
    colleague = someone(
        company.owner_url,
        "u.role = 'employee' AND e.manager_id = %s AND e.id <> %s",
        (people[Persona.ARJUN].employee_id, priya),
    )

    # Straight to the database as the app's role, acting for the colleague: no service between.
    with psycopg.connect(libpq_url(company.app_url)) as conn:
        act_as(conn, colleague)
        public = conn.execute("SELECT * FROM app.availability WHERE employee_id = %s", (priya,))
        columns = {column.name for column in public.description or ()}
        out = public.fetchall()
        private = conn.execute(
            "SELECT (SELECT count(*) FROM app.leave_requests WHERE employee_id = %s), "
            "(SELECT count(*) FROM app.leave_ledger WHERE employee_id = %s), "
            "(SELECT count(*) FROM app.approvals WHERE requested_by = %s)",
            (priya, priya, priya),
        ).fetchone()

    assert columns == {
        "request_id",
        "employee_id",
        "starts_on",
        "ends_on",
        "half_day_start",
        "half_day_end",
        "status",
    }
    assert out  # Priya's request waiting in Arjun's inbox, at least
    assert private == (0, 0, 0)


async def test_who_is_out_today_and_over_a_range(
    api: httpx.AsyncClient, as_: Any, company: Database
) -> None:
    ((department,),) = fetch_all(
        company.owner_url,
        "SELECT department_id FROM app.employees WHERE work_email = 'priya.nair@example.com'",
    )
    november = {"from": "2026-11-01", "to": "2026-11-30"}

    today = await api.get("/api/v1/availability", headers=as_(Persona.PRIYA))
    in_department = await api.get(
        "/api/v1/availability",
        headers=as_(Persona.PRIYA),
        params=november | {"department": str(department)},
    )
    too_long = await api.get(
        "/api/v1/availability",
        headers=as_(Persona.PRIYA),
        params={"from": "2026-11-01", "to": "2026-12-31"},
    )
    backwards = await api.get(
        "/api/v1/availability",
        headers=as_(Persona.PRIYA),
        params={"from": "2026-11-30", "to": "2026-11-01"},
    )

    expected = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.availability WHERE starts_on <= '2026-10-26' "
        "AND ends_on >= '2026-10-26'",
    )
    expected_in_department = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.availability a JOIN app.employees e ON e.id = a.employee_id "
        "WHERE e.department_id = %s AND a.starts_on <= '2026-11-30' AND a.ends_on >= '2026-11-01'",
        (department,),
    )
    assert today.status_code == 200
    assert [(len(today.json()),)] == expected
    assert in_department.status_code == 200, in_department.text
    assert [(len(in_department.json()),)] == expected_in_department
    assert expected_in_department != [(0,)]  # Priya's own request, at least
    assert too_long.status_code == 422
    assert (backwards.status_code, backwards.json()["errors"][0]["pointer"]) == (422, "/query/to")
