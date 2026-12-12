"""Payslips through the API: who reads whose, and a run's results for HR.

The payroll rows are written as the schema owner (testkit.payroll): five runs of FY2025-26, one
in each state, each with results but the draft. Priya, Arjun, Meera, Rohan and Kabir have a
payslip in every run with results. A person sees their payslip once its run is finalized; HR
sees every payslip; an admin sees someone else's only through an audited break-glass read; a
manager never sees a report's.
"""

import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest

from testkit.databases import Database, fetch_all
from testkit.payroll import PayrollRows, add_payroll_rows
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

type SignIn = Callable[[Persona], dict[str, str]]

API: Final = "/api/v1"
PROBLEM: Final = "urn:verve:problem:"
FY: Final = {"fy": "FY2025-26"}
REASON: Final = "Payroll dispute raised with the help desk."
RELEASED: Final = ["2025-05", "2025-04"]
WITH_RESULTS: Final = ["2025-07", "2025-06", "2025-05", "2025-04"]


@pytest.fixture
def rows(company: Database, people: dict[Persona, Principal]) -> PayrollRows:
    return add_payroll_rows(company.owner_url, people)


def payslip_of(owner_url: str, person: Principal, period: str) -> str:
    ((payslip_id,),) = fetch_all(
        owner_url,
        "SELECT id FROM app.payslips WHERE employee_id = %s AND period = %s",
        (person.employee_id, period),
    )
    return str(payslip_id)


def periods(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["period"] for item in response.json()["items"]]


def break_glass_reads(owner_url: str) -> list[tuple[Any, ...]]:
    return fetch_all(
        owner_url,
        "SELECT actor_user_id, entity_type, entity_id, after FROM audit.audit_log "
        "WHERE action = 'payslip.break_glass_read' ORDER BY seq",
    )


async def test_people_read_their_own_payslips_once_released(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
    rows: PayrollRows,
) -> None:
    priya = people[Persona.PRIYA]

    listed = await api.get(f"{API}/payslips", params=FY, headers=as_(Persona.PRIYA))
    released = await api.get(
        f"{API}/payslips/{payslip_of(company.owner_url, priya, '2025-05')}",
        headers=as_(Persona.PRIYA),
    )
    in_review = await api.get(
        f"{API}/payslips/{payslip_of(company.owner_url, priya, '2025-06')}",
        headers=as_(Persona.PRIYA),
    )

    assert periods(listed) == RELEASED
    first = listed.json()["items"][0]
    assert first["run_id"] == str(rows.finalized_run)
    assert first["run_status"] == "finalized"
    assert first["employee_id"] == str(priya.employee_id)
    assert first["net"] == "83000.00"
    assert released.status_code == 200, released.text
    body = released.json()
    assert [line["code"] for line in body["lines"]] == ["BASIC", "PF_EE"]
    assert body["tax"]["months_left"] == 6
    assert body["tax"]["tds"] == "4897.00"
    assert body["bank_masked"] == "XXXXXX1234"
    assert body["structure_id"] == str(rows.structure)
    assert body["rules_version"].startswith("FY2025-26+")
    assert in_review.status_code == 404


async def test_hr_reads_anyones_payslips_of_any_run(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
    rows: PayrollRows,
) -> None:
    priya = people[Persona.PRIYA]

    listed = await api.get(
        f"{API}/payslips",
        params=FY | {"employee": str(priya.employee_id)},
        headers=as_(Persona.MEERA),
    )
    computed = await api.get(
        f"{API}/payslips/{payslip_of(company.owner_url, priya, '2025-07')}",
        headers=as_(Persona.ROHAN),
    )

    assert periods(listed) == WITH_RESULTS
    assert computed.status_code == 200, computed.text
    assert computed.json()["run_id"] == str(rows.computed_run)
    assert break_glass_reads(company.owner_url) == []


@pytest.mark.usefixtures("rows")
async def test_managers_never_read_their_reports_payslips(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    priya = people[Persona.PRIYA]

    listed = await api.get(
        f"{API}/payslips",
        params={"employee": str(priya.employee_id)},
        headers=as_(Persona.ARJUN),
    )
    one = await api.get(
        f"{API}/payslips/{payslip_of(company.owner_url, priya, '2025-05')}",
        headers=as_(Persona.ARJUN),
    )
    own = await api.get(f"{API}/payslips", params=FY, headers=as_(Persona.ARJUN))
    colleague = await api.get(
        f"{API}/payslips",
        params={"employee": str(people[Persona.MEERA].employee_id)},
        headers=as_(Persona.PRIYA),
    )

    for refused in (listed, one, colleague):
        assert refused.status_code == 403, refused.text
        assert refused.json()["type"] == PROBLEM + "forbidden"
    assert periods(own) == RELEASED


@pytest.mark.usefixtures("rows")
async def test_admins_read_other_peoples_payslips_only_through_an_audited_reason(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    priya, kabir = people[Persona.PRIYA], people[Persona.KABIR]
    whose = FY | {"employee": str(priya.employee_id)}
    released = payslip_of(company.owner_url, priya, "2025-05")

    without = await api.get(f"{API}/payslips", params=whose, headers=as_(Persona.KABIR))
    one_without = await api.get(f"{API}/payslips/{released}", headers=as_(Persona.KABIR))
    listed = await api.get(
        f"{API}/payslips",
        params=whose | {"break_glass_reason": REASON},
        headers=as_(Persona.KABIR),
    )
    one = await api.get(
        f"{API}/payslips/{released}",
        params={"break_glass_reason": REASON},
        headers=as_(Persona.KABIR),
    )
    own = await api.get(f"{API}/payslips", params=FY, headers=as_(Persona.KABIR))

    for refused in (without, one_without):
        assert refused.status_code == 403, refused.text
    # Only released runs, as for the person themself.
    assert periods(listed) == RELEASED
    assert one.status_code == 200, one.text
    assert one.json()["employee_id"] == str(priya.employee_id)
    assert periods(own) == RELEASED
    reads = break_glass_reads(company.owner_url)
    assert [(actor, kind, entity) for actor, kind, entity, _ in reads] == [
        (kabir.user_id, "employee", priya.employee_id),
        (kabir.user_id, "employee", priya.employee_id),
    ]
    assert reads[0][3] == {"reason": REASON, "fy": "FY2025-26"}
    assert reads[1][3] == {"reason": REASON, "payslip_id": released}


@pytest.mark.parametrize("reason", ["too short", "x" * 201])
async def test_a_break_glass_reason_is_ten_to_two_hundred_characters(
    api: httpx.AsyncClient,
    as_: SignIn,
    people: dict[Persona, Principal],
    reason: str,
) -> None:
    response = await api.get(
        f"{API}/payslips",
        params={"employee": str(people[Persona.PRIYA].employee_id), "break_glass_reason": reason},
        headers=as_(Persona.KABIR),
    )

    assert response.status_code == 422, response.text


@pytest.mark.usefixtures("rows")
async def test_payslips_page_by_month(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal]
) -> None:
    whose = FY | {"employee": str(people[Persona.PRIYA].employee_id), "limit": 3}

    first = await api.get(f"{API}/payslips", params=whose, headers=as_(Persona.MEERA))
    second = await api.get(
        f"{API}/payslips",
        params=whose | {"cursor": first.json()["next_cursor"]},
        headers=as_(Persona.MEERA),
    )

    assert periods(first) + periods(second) == WITH_RESULTS
    assert second.json()["next_cursor"] is None


@pytest.mark.usefixtures("rows")
async def test_unknown_people_and_payslips_are_not_found(
    api: httpx.AsyncClient, as_: SignIn
) -> None:
    person = await api.get(
        f"{API}/payslips", params={"employee": str(uuid.uuid4())}, headers=as_(Persona.MEERA)
    )
    payslip = await api.get(f"{API}/payslips/{uuid.uuid4()}", headers=as_(Persona.PRIYA))

    assert person.status_code == 404
    assert payslip.status_code == 404


# A run's results


async def test_hr_reads_a_runs_totals_and_its_payslips(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal], rows: PayrollRows
) -> None:
    run = rows.computed_run

    summary = await api.get(f"{API}/payroll/runs/{run}/summary", headers=as_(Persona.MEERA))
    table = await api.get(f"{API}/payroll/runs/{run}/payslips", headers=as_(Persona.MEERA))
    found = await api.get(
        f"{API}/payroll/runs/{run}/payslips", params={"q": "PRIYA"}, headers=as_(Persona.MEERA)
    )
    paged = await api.get(
        f"{API}/payroll/runs/{run}/payslips", params={"limit": 2}, headers=as_(Persona.MEERA)
    )
    rest = await api.get(
        f"{API}/payroll/runs/{run}/payslips",
        params={"limit": 10, "cursor": paged.json()["next_cursor"]},
        headers=as_(Persona.MEERA),
    )

    assert summary.status_code == 200, summary.text
    totals = summary.json()
    assert (totals["employees"], totals["gross"], totals["net"]) == (5, "475000.00", "415000.00")
    assert totals["rules_version"].startswith("FY2025-26+")
    assert table.status_code == 200, table.text
    codes = [row["employee_code"] for row in table.json()["items"]]
    assert codes == sorted(codes)
    assert len(codes) == 5
    assert all(row["open_anomalies"] == 1 for row in table.json()["items"])
    assert [row["employee_id"] for row in found.json()["items"]] == [
        str(people[Persona.PRIYA].employee_id)
    ]
    assert [row["employee_code"] for row in paged.json()["items"] + rest.json()["items"]] == codes


async def test_a_run_without_results_has_no_summary(
    api: httpx.AsyncClient, as_: SignIn, rows: PayrollRows
) -> None:
    draft = await api.get(
        f"{API}/payroll/runs/{rows.draft_run}/summary", headers=as_(Persona.MEERA)
    )
    unknown = await api.get(
        f"{API}/payroll/runs/{uuid.uuid4()}/payslips", headers=as_(Persona.MEERA)
    )

    assert draft.status_code == 404
    assert unknown.status_code == 404
