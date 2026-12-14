"""Journey 4 through the API with the real date past the last payroll rules file.

Payroll's rules come one file per financial year, and the last one shipped, FY2026-27, ends on
31 March 2027. The API runs on a clock frozen at the anchor date, Monday 26 October 2026, so
"this month" is October 2026 whatever the real date is. Here the real clock reads 1 June 2027,
in a year no rules file covers, and journey 4 still runs from end to end: Meera makes October's
run, computes it with the real pay engine and sends it for review, Rohan finalizes it, and Priya
reads the payslip. No step asks the real clock what day it is.
"""

from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.databases import Database
from testkit.jobs import Jobs
from testkit.payroll import (
    BOOK_YEAR,
    THIS_MONTH,
    computed,
    new_run,
    read_run,
    rules_book,
    take_step,
)
from verve.core.clock import COMPANY_TZ, SystemClock
from verve.core.config import ACCESS_TOKEN_TTL
from verve.modules.identity.schemas import Persona

API: Final = "/api/v1"
# 10:00 on 1 June 2027 in the company's time zone: two months into FY2027-28, which no rules
# file covers.
REAL_NOW: Final = datetime(2027, 6, 1, 10, 0, tzinfo=COMPANY_TZ)
ACCEPT_NOTE: Final = "Checked with the team leads before the month closed."


@pytest.fixture(autouse=True)
def real_clock_after_the_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real clock reads 1 June 2027 for the whole test."""
    monkeypatch.setattr(SystemClock, "now", lambda _self: REAL_NOW.astimezone(UTC))
    monkeypatch.setattr(SystemClock, "today", lambda _self: REAL_NOW.date())


async def sign_in(api: httpx.AsyncClient, persona: Persona) -> dict[str, Any]:
    """Sign in as a persona, as the role picker does, and return the token pair."""
    response = await api.post(f"{API}/auth/persona", json={"persona": persona.value})
    assert response.status_code == 200, response.text
    pair: dict[str, Any] = response.json()
    return pair


def bearer_of(pair: Mapping[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {pair['access_token']}"}


async def accept_open_anomalies(
    api: httpx.AsyncClient, headers: dict[str, str], run_id: str
) -> None:
    """Accept everything the compute flagged with one note, as Meera does before submitting."""
    listed = await api.get(
        f"{API}/payroll/runs/{run_id}/anomalies", params={"status": "open"}, headers=headers
    )
    assert listed.status_code == 200, listed.text
    items = [{"id": item["id"], "version": item["version"]} for item in listed.json()]
    assert items, "the seeded company always has someone without a bank account"
    response = await api.post(
        f"{API}/payroll/anomalies/accept",
        json={"items": items, "note": ACCEPT_NOTE},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["failed"] == 0


async def test_journey_4_runs_the_anchor_month_while_the_real_date_has_no_rules(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database, jobs: Jobs
) -> None:
    book = rules_book(company_app)
    # The real clock is in a financial year no rules file covers.
    assert SystemClock().today() == date(2027, 6, 1)
    assert book.get("2027-28") is None

    # Meera signs in. The API's clock is frozen at the anchor, in October 2026; the access
    # token's expiry is months behind the real clock, and its lifetime still counts from now.
    meera_pair = await sign_in(api, Persona.MEERA)
    meera = bearer_of(meera_pair)
    assert datetime.fromisoformat(meera_pair["access_expires_at"]) < SystemClock().now()
    assert meera_pair["access_expires_in"] == ACCESS_TOKEN_TTL.total_seconds()
    meta = await api.get(f"{API}/meta")
    assert meta.status_code == 200, meta.text
    clock = meta.json()["clock"]
    assert (clock["frozen"], clock["today"]) == (True, "2026-10-26")
    period = clock["today"][:7]
    assert period == THIS_MONTH

    # The month's run, computed with the real pay engine under FY2026-27's rules.
    run = await computed(
        api, meera, company.owner_url, jobs.deps, await new_run(api, meera, period)
    )
    rules = book.get(BOOK_YEAR)
    assert rules is not None
    assert (run["status"], run["fy"], run["rules_version"]) == (
        "computed",
        "FY2026-27",
        rules.version,
    )

    # Meera accepts what the compute flagged and sends the run for review.
    await accept_open_anomalies(api, meera, run["id"])
    run = await read_run(api, meera, run["id"])
    submitted = await take_step(api, meera, run, "submit-review", {"note": "Every flag checked."})
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "in_review"

    # Rohan, who prepared none of it, finalizes it.
    rohan = bearer_of(await sign_in(api, Persona.ROHAN))
    finalized = await take_step(api, rohan, submitted.json(), "finalize")
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()["status"] == "finalized"

    # Priya finds October's payslip at the top of the list and opens it.
    priya = bearer_of(await sign_in(api, Persona.PRIYA))
    listed = await api.get(f"{API}/payslips", params={"fy": "FY2026-27"}, headers=priya)
    assert listed.status_code == 200, listed.text
    latest = listed.json()["items"][0]
    assert (latest["period"], latest["run_id"]) == (period, run["id"])
    payslip = await api.get(f"{API}/payslips/{latest['id']}", headers=priya)
    assert payslip.status_code == 200, payslip.text
    assert (payslip.json()["period"], payslip.json()["run_status"]) == (period, "finalized")
