"""Changes proposed over MCP in the Approvals inbox: decided one by one or several at once.

A change from a client without a form waits in its person's inbox as an `agent_action` approval of
subject `mcp_action`. A bulk decision runs every change it approves right after it commits, and
rejects the others without running them; a change decided already, or past its deadline, fails on
its own while the rest go through. Reminders leave these approvals alone: they expire by
themselves. Approving a change whose details changed since it was asked for is refused once (409
`preview-changed`) while the approval shows the new details; approving again carries it out. A
rejection is not checked again.
"""

import uuid
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from typing import Any, Final

import httpx
from fastapi import FastAPI

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.leave import application, apply, decide
from testkit.mcp import READ_WRITE, client, complete, count, create_token, slug_of
from testkit.people import leave_type_id
from verve.core.clock import FrozenClock
from verve.jobs.schedules import remind
from verve.modules.identity.schemas import Persona

DAYS: Final = (
    ("2026-10-29", "2026-10-30"),
    ("2026-11-19", "2026-11-19"),
    ("2026-11-26", "2026-11-26"),
)
ACTION: Final = "SELECT status, approval_id FROM ai.mcp_actions WHERE id = %s"
VERSION: Final = "SELECT version FROM app.approvals WHERE id = %s"
PREVIEW: Final = "SELECT preview_sha256, preview FROM ai.mcp_actions WHERE id = %s"
APPROVAL_STATUS: Final = "SELECT status FROM app.approvals WHERE id = %s"

type As = Callable[[Persona], dict[str, str]]


async def waiting_changes(
    api: httpx.AsyncClient,
    as_: As,
    company: Database,
    company_app: FastAPI,
    days: Sequence[tuple[str, str]] = DAYS,
) -> tuple[str, list[tuple[str, uuid.UUID]]]:
    """Leave Priya's leave requests (three, unless `days` says otherwise) waiting in their inbox;
    return the token's id and each change with its approval."""
    token, record = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    changes = []
    async with client(company_app, token, elicitation=False) as mcp:
        for start, end in days:
            arguments = {
                "leave_type": "CL",
                "start_date": start,
                "end_date": end,
                "reason": "Family function",
            }
            report = complete(await mcp.call_tool("request_leave", arguments)).structured_content
            ((_, approval_id),) = fetch_all(
                company.owner_url, ACTION, (uuid.UUID(report["action_id"]),)
            )
            changes.append((report["action_id"], approval_id))
    return record["id"], changes


def bulk_items(company: Database, approvals: list[uuid.UUID]) -> list[dict[str, Any]]:
    return [
        {"id": str(approval), "version": fetch_all(company.owner_url, VERSION, (approval,))[0][0]}
        for approval in approvals
    ]


def status_of(company: Database, action_id: str) -> str:
    ((status, _),) = fetch_all(company.owner_url, ACTION, (uuid.UUID(action_id),))
    found: str = status
    return found


def preview_of(company: Database, action_id: str) -> tuple[str, dict[str, Any]]:
    ((digest, preview),) = fetch_all(company.owner_url, PREVIEW, (uuid.UUID(action_id),))
    return digest, preview


def approval_status(company: Database, approval_id: uuid.UUID) -> str:
    ((status,),) = fetch_all(company.owner_url, APPROVAL_STATUS, (approval_id,))
    found: str = status
    return found


async def change_the_balance(api: httpx.AsyncClient, as_: As, company: Database) -> None:
    """Ask for another day of casual leave, so the waiting change's balance preview differs."""
    casual = leave_type_id(company.owner_url, "CL")
    body = application(casual, date(2026, 11, 19), date(2026, 11, 19))
    other = await apply(api, as_(Persona.PRIYA), body)
    assert other.status_code == 201, other.text


def leaves_by(company: Database, token_id: str) -> int:
    return count(
        company.owner_url,
        "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref LIKE %s",
        f"{token_id}:%",
    )


async def test_a_bulk_approval_runs_every_change_it_approves(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token_id, changes = await waiting_changes(api, as_, company, company_app)

    response = await api.post(
        "/api/v1/approvals/decide",
        json={
            "items": bulk_items(company, [approval for _, approval in changes[:2]]),
            "decision": "approve",
        },
        headers=as_(Persona.PRIYA),
    )

    assert response.status_code == 200, response.text
    assert (response.json()["succeeded"], response.json()["failed"]) == (2, 0)
    assert [status_of(company, action) for action, _ in changes] == [
        "executed",
        "executed",
        "proposed",
    ]
    made = count(
        company.owner_url,
        "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref LIKE %s",
        f"{token_id}:%",
    )
    assert made == 2


async def test_a_bulk_rejection_runs_nothing(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token_id, changes = await waiting_changes(api, as_, company, company_app)

    response = await api.post(
        "/api/v1/approvals/decide",
        json={
            "items": bulk_items(company, [approval for _, approval in changes]),
            "decision": "reject",
            "note": "Not this month",
        },
        headers=as_(Persona.PRIYA),
    )

    assert response.status_code == 200, response.text
    assert [status_of(company, action) for action, _ in changes] == ["rejected"] * 3
    made = count(
        company.owner_url,
        "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref LIKE %s",
        f"{token_id}:%",
    )
    assert made == 0


async def test_a_change_past_its_deadline_fails_alone_in_a_bulk_decision(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    _, changes = await waiting_changes(api, as_, company, company_app)
    items = bulk_items(company, [approval for _, approval in changes])
    # The first change's deadline passes, though nothing has expired it yet.
    fetch_all(
        company.owner_url,
        "UPDATE ai.mcp_actions SET expires_at = created_at + interval '1 second' "
        "WHERE id = %s RETURNING id",
        (uuid.UUID(changes[0][0]),),
    )
    clock: FrozenClock = company_app.state.clock
    clock.advance(timedelta(seconds=2))

    response = await api.post(
        "/api/v1/approvals/decide",
        json={"items": items, "decision": "approve"},
        headers=as_(Persona.PRIYA),
    )

    assert response.status_code == 200, response.text
    assert (response.json()["succeeded"], response.json()["failed"]) == (2, 1)
    assert [status_of(company, action) for action, _ in changes] == [
        "expired",
        "executed",
        "executed",
    ]


async def test_reminders_leave_changes_from_mcp_alone(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI, jobs: Jobs
) -> None:
    _, changes = await waiting_changes(api, as_, company, company_app)
    approvals = [approval for _, approval in changes]
    reminded = "SELECT count(*) FROM app.approvals WHERE id = ANY(%s) AND reminded_on IS NOT NULL"

    await remind(jobs.deps, company_app.state.clock.now() + timedelta(minutes=14))

    assert count(company.owner_url, reminded, approvals) == 0


async def test_approving_a_change_whose_details_changed_shows_them_first(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token_id, [(action_id, approval_id)] = await waiting_changes(
        api, as_, company, company_app, DAYS[:1]
    )
    asked_digest, asked_preview = preview_of(company, action_id)
    await change_the_balance(api, as_, company)
    priya = as_(Persona.PRIYA)

    refused = await decide(api, priya, str(approval_id), "approve")

    assert refused.status_code == 409, refused.text
    assert slug_of(refused) == "preview-changed"
    fresh_digest, fresh_preview = preview_of(company, action_id)
    assert fresh_digest != asked_digest
    assert fresh_preview != asked_preview
    assert status_of(company, action_id) == "proposed"
    assert approval_status(company, approval_id) == "pending"
    assert leaves_by(company, token_id) == 0
    shown = await api.get(f"/api/v1/approvals/{approval_id}", headers=priya)
    assert shown.json()["mcp_action"]["preview_sha256"] == fresh_digest

    approved = await decide(api, priya, str(approval_id), "approve")

    assert approved.status_code == 200, approved.text
    assert status_of(company, action_id) == "executed"
    assert approval_status(company, approval_id) == "approved"
    assert leaves_by(company, token_id) == 1


async def test_rejecting_a_change_whose_details_changed_is_not_checked_again(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token_id, [(action_id, approval_id)] = await waiting_changes(
        api, as_, company, company_app, DAYS[:1]
    )
    asked = preview_of(company, action_id)
    await change_the_balance(api, as_, company)

    rejected = await decide(api, as_(Persona.PRIYA), str(approval_id), "reject")

    assert rejected.status_code == 200, rejected.text
    assert status_of(company, action_id) == "rejected"
    assert preview_of(company, action_id) == asked
    assert leaves_by(company, token_id) == 0
