"""The hire is one transaction: a failure at any step leaves nothing behind.

A failure is injected at three points after the employee row is written: creating the user, the
pay revision (after the checklist), and recording the hire (after the pay revision). Each answers
500 and leaves every table as it was. Two hires of one application at once give one 201 and one
409.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Final, LiteralString

import httpx
import pytest
from fastapi import FastAPI

from testkit import sign_in_as
from testkit.databases import Database, fetch_all
from testkit.onboarding import hire
from verve.modules.onboarding import hire as hire_module
from verve.modules.org import service as org_service

AWAITING_HIRE: LiteralString = (
    "SELECT a.id FROM app.applications a JOIN app.offers o ON o.application_id = a.id "
    "WHERE o.status = 'accepted' AND a.employee_id IS NULL ORDER BY a.id LIMIT 1"
)
# Every table a hire writes to; a failed hire leaves each with the rows it had.
WRITTEN: Final = (
    "app.employees",
    "app.employee_private",
    "app.job_history",
    "app.users",
    "app.compensations",
    "app.checklists",
    "app.checklist_tasks",
    "app.domain_events",
    "audit.audit_log",
)
# (where the failure is injected, the module attribute it replaces)
FAILURES: Final = {
    "creating the user": (org_service, "create_user"),
    "the pay revision, after the checklist": (hire_module, "create_compensation"),
    "recording the hire, after the pay revision": (hire_module, "record_hire"),
}


class InjectedFailureError(RuntimeError):
    """The failure a test injects into the hire."""


async def fail(*_args: object, **_kwargs: object) -> Any:
    raise InjectedFailureError


@asynccontextmanager
async def answering_errors(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """A client that receives the app's 500 answer instead of the exception behind it."""
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
    ):
        yield client


def counts(company: Database) -> dict[str, int]:
    found = {}
    for table in WRITTEN:
        # The table names are this module's constants.
        query = f"SELECT count(*) FROM {table}"  # noqa: S608
        ((count,),) = fetch_all(company.owner_url, query)  # type: ignore[arg-type]
        found[table] = int(count)
    return found


def recruiting_state(company: Database, application_id: str) -> list[tuple[Any, ...]]:
    """The application and its requisition, as a hire would change them."""
    return fetch_all(
        company.owner_url,
        "SELECT a.stage, a.employee_id, a.hired_at, a.version, r.hired_count, r.status, "
        "r.version FROM app.applications a JOIN app.requisitions r ON r.id = a.requisition_id "
        "WHERE a.id = %s",
        (application_id,),
    )


@pytest.mark.parametrize("failure", list(FAILURES))
async def test_a_failure_at_any_step_leaves_nothing_behind(
    company: Database,
    company_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    module, name = FAILURES[failure]
    application_id = str(fetch_all(company.owner_url, AWAITING_HIRE)[0][0])
    async with answering_errors(company_app) as client:
        hr = await sign_in_as(client, "meera")
        before, state = counts(company), recruiting_state(company, application_id)
        monkeypatch.setattr(module, name, fail)

        response = await hire(client, hr, application_id)

    assert response.status_code == 500
    assert response.json()["type"] == "urn:verve:problem:internal-error"
    assert counts(company) == before
    assert recruiting_state(company, application_id) == state


async def test_two_hires_at_once_give_one_employee(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    application_id = str(fetch_all(company.owner_url, AWAITING_HIRE)[0][0])
    employees = counts(company)["app.employees"]

    url = f"/api/v1/recruiting/applications/{application_id}"
    current = await api.get(url, headers=hr)
    preview = await api.get(f"{url}/hire-preview", headers=hr)
    body = {"work_email": preview.json()["work_email"]}

    # Read once, then send both hires together, each with a key of its own.
    first, second = await asyncio.gather(
        *(
            api.post(
                f"{url}/hire",
                headers=hr
                | {"If-Match": current.headers["etag"], "Idempotency-Key": str(uuid.uuid4())},
                json=body,
            )
            for _ in range(2)
        )
    )

    assert sorted([first.status_code, second.status_code]) == [201, 409]
    refused = first if first.status_code == 409 else second
    assert refused.json()["type"] == "urn:verve:problem:already-hired"
    assert counts(company)["app.employees"] == employees + 1
