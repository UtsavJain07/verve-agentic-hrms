"""Attendance through the API on the seeded company: punches, views, corrections and holidays.

The frozen clock reads 10:00 in Kolkata on Monday 26 October 2026, and nobody has clocked in
yet; three people are on leave today. Priya's punch of Monday 19 October was left open and closed
at midnight, so that day needs a correction, and Wednesday 23 September has no record at all.
"""

import asyncio
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any, Final

import httpx
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.leave import application, apply, decide
from testkit.people import leave_type_id, someone
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

type SignIn = Callable[[Persona], dict[str, str]]

CLOCK: Final = "/api/v1/attendance/clock"
CORRECTIONS: Final = "/api/v1/attendance/regularisations"
OPEN_DAY: Final = date(2026, 10, 19)
UNRECORDED_DAY: Final = date(2026, 9, 23)
TODAY: Final = date(2026, 10, 26)
PROBLEM: Final = "urn:verve:problem:"
ARJUNS_TEAM: Final = ["Arunima", "Ekbal", "Harrison", "Meghana", "Priya", "Theodore"]
ON_LEAVE_TODAY: Final = (
    "EXISTS (SELECT 1 FROM app.attendance a WHERE a.employee_id = e.id "
    "AND a.work_date = '2026-10-26' AND a.status = 'on_leave')"
)


def correction(day: date, **extra: Any) -> dict[str, Any]:
    return {
        "work_date": day.isoformat(),
        "check_in": "09:30",
        "check_out": "18:30",
        "mode": "office",
        "reason": "Forgot to clock out",
    } | extra


async def punch(
    api: httpx.AsyncClient, headers: dict[str, str], action: str, mode: str = "office"
) -> httpx.Response:
    return await api.post(CLOCK, json={"action": action, "mode": mode}, headers=headers)


# Clocking in and out


async def test_clocking_in_and_out_records_the_day(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    clocked_in = await punch(api, as_(Persona.PRIYA), "in")
    company_app.state.clock.advance(timedelta(hours=9))
    # Signed in again: the morning's access token has expired by the evening.
    headers = as_(Persona.PRIYA)
    clocked_out = await punch(api, headers, "out")
    in_again = await punch(api, headers, "in")
    out_again = await punch(api, headers, "out")

    assert clocked_in.status_code == 200, clocked_in.text
    assert (clocked_in.json()["date"], clocked_in.json()["status"]) == ("2026-10-26", "present")
    assert clocked_in.json()["check_in"].startswith("2026-10-26T04:30:00")
    assert clocked_out.status_code == 200, clocked_out.text
    assert (clocked_out.json()["status"], clocked_out.json()["minutes"]) == ("present", 540)
    assert (in_again.status_code, in_again.json()["type"]) == (409, PROBLEM + "already-clocked-in")
    assert (out_again.status_code, out_again.json()["type"]) == (409, PROBLEM + "not-clocked-in")
    assert fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE actor_user_id = %s "
        "AND action LIKE 'attendance.%%' ORDER BY seq",
        (people[Persona.PRIYA].user_id,),
    ) == [("attendance.clocked_in",), ("attendance.clocked_out",)]


async def test_a_short_day_is_a_half_day_and_working_from_home_is_kept(
    api: httpx.AsyncClient, company_app: FastAPI, as_: SignIn
) -> None:
    await punch(api, as_(Persona.PRIYA), "in", "wfh")
    await punch(api, as_(Persona.ARJUN), "in", "wfh")
    company_app.state.clock.advance(timedelta(hours=3))
    short = await punch(api, as_(Persona.PRIYA), "out")
    company_app.state.clock.advance(timedelta(hours=5))
    full = await punch(api, as_(Persona.ARJUN), "out")

    assert (short.json()["status"], short.json()["mode"], short.json()["minutes"]) == (
        "half_day",
        "wfh",
        180,
    )
    assert (full.json()["status"], full.json()["minutes"]) == ("wfh", 480)


async def test_clocking_out_first_is_a_conflict(api: httpx.AsyncClient, as_: SignIn) -> None:
    response = await punch(api, as_(Persona.PRIYA), "out")

    assert (response.status_code, response.json()["type"]) == (409, PROBLEM + "not-clocked-in")


async def test_two_tabs_clocking_in_at_once_record_one_day(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    headers = as_(Persona.PRIYA)

    responses = await asyncio.gather(punch(api, headers, "in"), punch(api, headers, "in"))

    assert Counter(response.status_code for response in responses) == {200: 1, 409: 1}
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.attendance WHERE employee_id = %s AND work_date = '2026-10-26'",
        (people[Persona.PRIYA].employee_id,),
    ) == [(1,)]


async def test_nobody_clocks_in_on_a_day_of_leave(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    away = someone(company.owner_url, ON_LEAVE_TODAY)

    response = await punch(api, bearer(company_app, away), "in")

    assert (response.status_code, response.json()["type"]) == (409, PROBLEM + "conflict")


async def test_half_a_day_of_leave_leaves_the_other_half_to_work(
    api: httpx.AsyncClient, company_app: FastAPI, as_: SignIn, company: Database
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    afternoon = application(casual, TODAY, TODAY, start_half="second", end_half="second")
    today = {"from": TODAY.isoformat(), "to": TODAY.isoformat()}
    # Priya clocks in, then takes the afternoon off; Arjun takes the same afternoon off first.
    await punch(api, as_(Persona.PRIYA), "in")
    priyas = await apply(api, as_(Persona.PRIYA), afternoon)
    await decide(api, as_(Persona.ARJUN), priyas.json()["approval_id"], "approve")
    anvi = someone(company.owner_url, "u.email = 'anvi.konda@example.com'")
    arjuns = await apply(api, as_(Persona.ARJUN), afternoon)
    await decide(api, bearer(company_app, anvi), arjuns.json()["approval_id"], "approve")
    arjun_in = await punch(api, as_(Persona.ARJUN), "in")
    priya_with_leave = await api.get("/api/v1/attendance", params=today, headers=as_(Persona.PRIYA))

    cancelled = await api.post(
        f"/api/v1/leave/requests/{priyas.json()['id']}/cancel", headers=as_(Persona.PRIYA)
    )
    priya_without = await api.get("/api/v1/attendance", params=today, headers=as_(Persona.PRIYA))
    company_app.state.clock.advance(timedelta(hours=3))
    arjun_out = await punch(api, as_(Persona.ARJUN), "out")

    (day,) = priya_with_leave.json()["days"]
    assert (day["status"], day["note"]) == ("half_day", "Half-day leave")
    assert day["check_in"] is not None
    assert cancelled.status_code == 200, cancelled.text
    (day,) = priya_without.json()["days"]
    assert (day["status"], day["note"]) == ("present", None)
    assert arjun_in.status_code == 200, arjun_in.text
    assert (arjun_in.json()["status"], arjun_in.json()["note"]) == ("half_day", "Half-day leave")
    assert (arjun_out.json()["status"], arjun_out.json()["minutes"]) == ("half_day", 180)


# Views


async def test_the_month_view_fills_in_the_days_without_a_record(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    priya = people[Persona.PRIYA].employee_id
    october = {"employee": str(priya), "from": "2026-10-01", "to": "2026-10-31"}
    colleague = someone(
        company.owner_url,
        "e.manager_id = %s AND e.id <> %s",
        (
            people[Persona.ARJUN].employee_id,
            priya,
        ),
    )

    own = await api.get("/api/v1/attendance", headers=as_(Persona.PRIYA))
    for_manager = await api.get("/api/v1/attendance", params=october, headers=as_(Persona.ARJUN))
    for_hr = await api.get("/api/v1/attendance", params=october, headers=as_(Persona.MEERA))
    for_colleague = await api.get(
        "/api/v1/attendance", params=october, headers=bearer(company_app, colleague)
    )
    too_long = await api.get(
        "/api/v1/attendance",
        params={"from": "2026-01-01", "to": "2026-12-31"},
        headers=as_(Persona.PRIYA),
    )
    backwards = await api.get(
        "/api/v1/attendance",
        params={"from": "2026-10-31", "to": "2026-10-01"},
        headers=as_(Persona.PRIYA),
    )
    of_nobody = await api.get(
        "/api/v1/attendance", params={"employee": str(uuid.uuid4())}, headers=as_(Persona.MEERA)
    )

    assert own.status_code == 200, own.text
    assert own.json() == for_manager.json() == for_hr.json()
    days = {day["date"]: day for day in own.json()["days"]}
    assert len(days) == 31
    assert (days["2026-10-02"]["status"], days["2026-10-02"]["holiday"]) == (
        "holiday",
        "Gandhi Jayanti",
    )
    assert days["2026-10-03"]["status"] == "weekend"
    assert days["2026-10-19"]["status"] == "needs_regularisation"
    assert days["2026-10-20"]["holiday"] == "Dussehra"
    assert days["2026-10-21"]["status"] == "present"
    # Today has begun without a punch, and the rest of the month is still ahead.
    assert days["2026-10-26"]["status"] is None
    assert days["2026-10-27"]["status"] is None
    totals = own.json()["totals"]
    assert sum(totals.values()) == sum(1 for day in days.values() if day["status"] is not None)
    assert for_colleague.status_code == 403
    assert (too_long.status_code, too_long.json()["type"]) == (422, PROBLEM + "validation-failed")
    assert (backwards.status_code, backwards.json()["errors"][0]["pointer"]) == (422, "/query/to")
    assert of_nobody.status_code == 404


async def test_the_team_board_shows_a_managers_reports(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal]
) -> None:
    arjun = str(people[Persona.ARJUN].employee_id)
    await punch(api, as_(Persona.PRIYA), "in")

    own_team = await api.get("/api/v1/attendance/team", headers=as_(Persona.ARJUN))
    for_hr = await api.get(
        "/api/v1/attendance/team", params={"manager": arjun}, headers=as_(Persona.MEERA)
    )
    last_week = await api.get(
        "/api/v1/attendance/team", params={"date": "2026-10-19"}, headers=as_(Persona.ARJUN)
    )
    for_priya = await api.get(
        "/api/v1/attendance/team", params={"manager": arjun}, headers=as_(Persona.PRIYA)
    )

    assert own_team.status_code == 200, own_team.text
    board = own_team.json()
    assert (board["date"], board["manager_id"]) == ("2026-10-26", arjun)
    members = {member["employee"]["name"].split()[0]: member for member in board["members"]}
    assert list(members) == ARJUNS_TEAM
    assert members["Priya"]["day"]["status"] == "present"
    assert board["totals"]["present"] == 1
    assert for_hr.json() == board
    assert last_week.json()["date"] == "2026-10-19"
    assert {member["day"]["status"] for member in last_week.json()["members"]} - {
        "present",
        "wfh",
        "half_day",
        "absent",
        "on_leave",
        "needs_regularisation",
    } == set()
    assert for_priya.status_code == 403


async def test_holidays_are_listed_per_office(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    ((gurugram,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.locations WHERE name = 'Gurugram Office'"
    )

    own_office = await api.get("/api/v1/holidays", headers=as_(Persona.PRIYA))
    other_office = await api.get(
        "/api/v1/holidays",
        params={"location": str(gurugram), "year": "2026"},
        headers=as_(Persona.PRIYA),
    )

    assert own_office.status_code == 200, own_office.text
    own = {item["date"]: item["name"] for item in own_office.json()}
    other = {item["date"]: item["name"] for item in other_office.json()}
    assert own["2026-11-01"] == "Kannada Rajyotsava"
    assert other["2026-11-01"] == "Haryana Day"
    assert own["2026-11-09"] == other["2026-11-09"] == "Diwali"
    assert list(own) == sorted(own)


# Corrections


async def test_an_approved_correction_rewrites_the_day(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    asked = await api.post(
        CORRECTIONS,
        json=correction(OPEN_DAY),
        headers=as_(Persona.PRIYA) | {"Idempotency-Key": "c1"},
    )
    replayed = await api.post(
        CORRECTIONS,
        json=correction(OPEN_DAY),
        headers=as_(Persona.PRIYA) | {"Idempotency-Key": "c1"},
    )
    inbox = await api.get(
        "/api/v1/approvals",
        params={"mine": "true", "status": "pending"},
        headers=as_(Persona.ARJUN),
    )
    approved = await decide(api, as_(Persona.ARJUN), asked.json()["approval_id"], "approve")
    month = await api.get(
        "/api/v1/attendance",
        params={"from": "2026-10-19", "to": "2026-10-19"},
        headers=as_(Persona.PRIYA),
    )
    listed = await api.get(CORRECTIONS, headers=as_(Persona.PRIYA))

    assert asked.status_code == 201, asked.text
    assert (asked.json()["status"], asked.json()["check_in"], asked.json()["mode"]) == (
        "pending",
        "09:30",
        "office",
    )
    assert replayed.json() == asked.json()
    assert replayed.headers["idempotent-replayed"] == "true"
    (waiting,) = [
        item for item in inbox.json()["items"] if item["subject_type"] == "regularisation"
    ]
    assert waiting["regularisation"]["work_date"] == "2026-10-19"
    assert approved.status_code == 200, approved.text
    (day,) = month.json()["days"]
    assert (day["status"], day["minutes"], day["source"], day["note"]) == (
        "present",
        540,
        "regularisation",
        None,
    )
    assert day["check_in"].startswith("2026-10-19T04:00:00")
    assert [(item["id"], item["status"]) for item in listed.json()] == [
        (asked.json()["id"], "approved")
    ]
    assert fetch_all(
        company.owner_url,
        "SELECT topic FROM app.domain_events WHERE aggregate_id = %s ORDER BY id",
        (asked.json()["id"],),
    ) == [("regularisation.requested",), ("regularisation.decided",)]
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'attendance.corrected' "
        "AND actor_user_id = %s",
        (people[Persona.ARJUN].user_id,),
    ) == [(1,)]


async def test_a_rejected_correction_leaves_the_day_as_it_was(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    before = fetch_all(
        company.owner_url,
        "SELECT status, check_in, check_out, version FROM app.attendance "
        "WHERE employee_id = %s AND work_date = %s",
        (people[Persona.PRIYA].employee_id, OPEN_DAY),
    )
    asked = await api.post(CORRECTIONS, json=correction(OPEN_DAY), headers=as_(Persona.PRIYA))

    rejected = await decide(
        api, as_(Persona.ARJUN), asked.json()["approval_id"], "reject", "No badge record"
    )
    again = await api.post(CORRECTIONS, json=correction(OPEN_DAY), headers=as_(Persona.PRIYA))

    assert rejected.status_code == 200, rejected.text
    assert (
        fetch_all(
            company.owner_url,
            "SELECT status, check_in, check_out, version FROM app.attendance "
            "WHERE employee_id = %s AND work_date = %s",
            (people[Persona.PRIYA].employee_id, OPEN_DAY),
        )
        == before
    )
    # Once decided, the day may be corrected again.
    assert again.status_code == 201, again.text


async def test_an_approved_correction_adds_a_day_that_had_no_record(
    api: httpx.AsyncClient, as_: SignIn
) -> None:
    that_day = {"from": UNRECORDED_DAY.isoformat(), "to": UNRECORDED_DAY.isoformat()}
    before = await api.get("/api/v1/attendance", params=that_day, headers=as_(Persona.PRIYA))
    asked = await api.post(
        CORRECTIONS,
        json=correction(UNRECORDED_DAY, reason="Forgot to clock in and out"),
        headers=as_(Persona.PRIYA),
    )

    approved = await decide(api, as_(Persona.ARJUN), asked.json()["approval_id"], "approve")
    after = await api.get("/api/v1/attendance", params=that_day, headers=as_(Persona.PRIYA))

    assert [(day["status"], day["source"]) for day in before.json()["days"]] == [("absent", None)]
    assert approved.status_code == 200, approved.text
    (day,) = after.json()["days"]
    assert (day["status"], day["minutes"], day["source"]) == ("present", 540, "regularisation")


async def test_a_correction_of_a_day_that_became_leave_must_be_rejected(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    asked = await api.post(CORRECTIONS, json=correction(UNRECORDED_DAY), headers=as_(Persona.PRIYA))
    # Meanwhile the day is recorded as sick leave instead.
    sick = await apply(
        api,
        as_(Persona.PRIYA),
        application(leave_type_id(company.owner_url, "SL"), UNRECORDED_DAY, UNRECORDED_DAY),
    )
    leave_approved = await decide(api, as_(Persona.ARJUN), sick.json()["approval_id"], "approve")

    approved = await decide(api, as_(Persona.ARJUN), asked.json()["approval_id"], "approve")
    rejected = await decide(api, as_(Persona.ARJUN), asked.json()["approval_id"], "reject")

    assert (sick.status_code, leave_approved.status_code) == (201, 200), sick.text
    assert (approved.status_code, approved.json()["type"]) == (409, PROBLEM + "conflict")
    assert rejected.status_code == 200, rejected.text
    assert fetch_all(
        company.owner_url,
        "SELECT a.status, r.status FROM app.attendance a JOIN app.regularisations r "
        "ON r.employee_id = a.employee_id AND r.work_date = a.work_date WHERE r.id = %s",
        (asked.json()["id"],),
    ) == [("on_leave", "rejected")]


async def test_corrections_are_listed_for_the_person_their_managers_and_hr_only(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    priya = people[Persona.PRIYA].employee_id
    colleague = someone(
        company.owner_url,
        "e.manager_id = %s AND e.id <> %s",
        (people[Persona.ARJUN].employee_id, priya),
    )
    asked = await api.post(CORRECTIONS, json=correction(OPEN_DAY), headers=as_(Persona.PRIYA))
    waiting = {"employee": str(priya), "status": "pending"}

    for_manager = await api.get(CORRECTIONS, params=waiting, headers=as_(Persona.ARJUN))
    for_hr = await api.get(CORRECTIONS, params=waiting, headers=as_(Persona.MEERA))
    approved_only = await api.get(
        CORRECTIONS, params={"status": "approved"}, headers=as_(Persona.PRIYA)
    )
    for_colleague = await api.get(
        CORRECTIONS, params={"employee": str(priya)}, headers=bearer(company_app, colleague)
    )

    assert [item["id"] for item in for_manager.json()] == [asked.json()["id"]]
    assert for_hr.json() == for_manager.json()
    assert approved_only.json() == []
    assert for_colleague.status_code == 403


async def test_a_correction_is_refused_for_the_wrong_days(
    api: httpx.AsyncClient, company_app: FastAPI, as_: SignIn, company: Database
) -> None:
    headers = as_(Persona.PRIYA)
    away = someone(company.owner_url, ON_LEAVE_TODAY)

    first = await api.post(CORRECTIONS, json=correction(OPEN_DAY), headers=headers)
    duplicate = await api.post(CORRECTIONS, json=correction(OPEN_DAY), headers=headers)
    future = await api.post(CORRECTIONS, json=correction(date(2026, 10, 27)), headers=headers)
    too_old = await api.post(CORRECTIONS, json=correction(date(2026, 8, 26)), headers=headers)
    backwards = await api.post(
        CORRECTIONS, json=correction(OPEN_DAY, check_in="18:00", check_out="09:00"), headers=headers
    )
    on_leave = await api.post(
        CORRECTIONS, json=correction(date(2026, 10, 26)), headers=bearer(company_app, away)
    )

    assert first.status_code == 201, first.text
    assert (duplicate.status_code, duplicate.json()["type"]) == (409, PROBLEM + "conflict")
    for refused in (future, too_old):
        assert refused.status_code == 422, refused.text
        assert refused.json()["errors"][0]["pointer"] == "/body/work_date"
    assert (backwards.status_code, backwards.json()["type"]) == (
        422,
        PROBLEM + "validation-failed",
    )
    assert (on_leave.status_code, on_leave.json()["type"]) == (409, PROBLEM + "conflict")


async def test_a_waiting_correction_can_be_withdrawn_once(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    asked = await api.post(CORRECTIONS, json=correction(OPEN_DAY), headers=as_(Persona.PRIYA))
    path = f"{CORRECTIONS}/{asked.json()['id']}/cancel"
    approval_path = f"/api/v1/approvals/{asked.json()['approval_id']}"
    held = await api.get(approval_path, headers=as_(Persona.ARJUN))

    by_someone_else = await api.post(path, headers=as_(Persona.ARJUN))
    withdrawn = await api.post(path, headers=as_(Persona.PRIYA))
    twice = await api.post(path, headers=as_(Persona.PRIYA))
    late_decision = await api.post(
        f"{approval_path}/decide",
        json={"decision": "approve"},
        headers=as_(Persona.ARJUN) | {"If-Match": held.headers["etag"]},
    )

    assert by_someone_else.status_code == 404
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "cancelled"
    assert (twice.status_code, twice.json()["type"]) == (409, PROBLEM + "conflict")
    assert (late_decision.status_code, late_decision.json()["type"]) == (
        409,
        PROBLEM + "approval-decided",
    )
    assert fetch_all(
        company.owner_url,
        "SELECT status, version FROM app.approvals WHERE id = %s",
        (asked.json()["approval_id"],),
    ) == [("cancelled", 2)]


async def test_withdrawing_while_the_manager_approves_settles_one_way(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    asked = await api.post(CORRECTIONS, json=correction(OPEN_DAY), headers=as_(Persona.PRIYA))
    approval_path = f"/api/v1/approvals/{asked.json()['approval_id']}"
    held = await api.get(approval_path, headers=as_(Persona.ARJUN))

    withdrawn, decided = await asyncio.gather(
        api.post(f"{CORRECTIONS}/{asked.json()['id']}/cancel", headers=as_(Persona.PRIYA)),
        api.post(
            f"{approval_path}/decide",
            json={"decision": "approve"},
            headers=as_(Persona.ARJUN) | {"If-Match": held.headers["etag"]},
        ),
    )

    # Whichever came second found the first one's result.
    assert sorted([withdrawn.status_code, decided.status_code]) == [200, 409]
    ((status,),) = fetch_all(
        company.owner_url,
        "SELECT status FROM app.regularisations WHERE id = %s",
        (asked.json()["id"],),
    )
    ((day_status,),) = fetch_all(
        company.owner_url,
        "SELECT status FROM app.attendance WHERE employee_id = %s AND work_date = %s",
        (people[Persona.PRIYA].employee_id, OPEN_DAY),
    )
    if withdrawn.status_code == 200:
        assert (status, day_status) == ("cancelled", "needs_regularisation")
    else:
        assert (status, day_status) == ("approved", "present")
