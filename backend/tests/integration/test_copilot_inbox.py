"""A run's proposed actions in the Approvals inbox: the asker's own, decided there or in the chat.

The inbox lists an asker's pending proposals among the approvals waiting for them, with the
preview as their brief; a decision there settles the action and queues the run, as the chat's
card does. HR and admins no longer see other people's proposals, and still see every business
approval; reminders skip proposals, which expire on their own.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx

from testkit import bearer
from testkit.copilot_runs import (
    CASUAL,
    Harness,
    Script,
    actions_of,
    api_of,
    ask,
    copilot_on,
    events_of,
    status_of,
)
from testkit.databases import Database, fetch_all
from testkit.leave import application, apply
from testkit.people import leave_type_id
from testkit.rls import persona_principals
from verve.ai.copilot import runs
from verve.ai.copilot.models import ActionStatus, RunStatus
from verve.core.context import system_context
from verve.core.db import transaction
from verve.core.security import Principal
from verve.modules.approvals import service as approvals
from verve.modules.identity.schemas import Persona

LEAVE_SCRIPT: Final = Script(writes=[("request_leave", CASUAL)])
LEAVE_BY_REF: Final = "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref = %s"


async def waiting_run(test: Harness, priya: Principal) -> tuple[uuid.UUID, uuid.UUID, str]:
    """Execute Priya's leave run until it waits; return the run, its action and the approval."""
    run_id = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
    await runs.execute_turn(test.deps, run_id)
    ((action_id, _),) = actions_of(test.company, run_id)
    ((approval_id,),) = fetch_all(
        test.company.owner_url,
        "SELECT approval_id FROM ai.agent_actions WHERE id = %s",
        (action_id,),
    )
    return run_id, action_id, str(approval_id)


async def decide(
    api: httpx.AsyncClient, headers: dict[str, str], approval_id: str, decision: str
) -> httpx.Response:
    """Read the approval, then decide it with the version read."""
    current = await api.get(f"/api/v1/approvals/{approval_id}", headers=headers)
    assert current.status_code == 200, current.text
    return await api.post(
        f"/api/v1/approvals/{approval_id}/decide",
        json={"decision": decision},
        headers=headers | {"If-Match": current.headers["etag"]},
    )


def slug_of(response: httpx.Response) -> str:
    """The slug of a problem response."""
    return str(response.json()["type"]).rsplit(":", 1)[-1]


def ids_of(response: httpx.Response) -> set[str]:
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["items"]}


def leave_rows(company: Database, run_id: uuid.UUID, action_id: uuid.UUID) -> int:
    ((found,),) = fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",))
    return int(found)


async def test_the_asker_finds_the_proposal_in_the_inbox_with_its_preview(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id, approval_id = await waiting_run(test, priya)
        mine = await api.get(
            "/api/v1/approvals", params={"mine": "true"}, headers=bearer(app, priya)
        )

    (item,) = [item for item in mine.json()["items"] if item["id"] == approval_id]
    assert item["kind"] == "agent_action"
    assert item["subject_type"] == "agent_action"
    assert item["subject_id"] == str(action_id)
    subject: dict[str, Any] = item["agent_action"]
    assert subject["tool"] == "request_leave"
    assert subject["run_id"] == str(run_id)
    assert subject["summary"] == "Casual leave, Thu 29 Oct \u2013 Fri 30 Oct 2026, 2 days"
    assert subject["preview"]["title"] == subject["summary"]
    assert subject["risk"] == "low"
    expires = datetime.fromisoformat(subject["expires_at"])
    created = datetime.fromisoformat(item["created_at"])
    # The frozen clock moves a millisecond each time it is read.
    assert abs(expires - created - timedelta(hours=24)) < timedelta(seconds=1)


async def test_hr_and_admins_see_business_approvals_but_not_someone_elses_proposals(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        _, _, approval_id = await waiting_run(test, people[Persona.PRIYA])
        ((business,),) = fetch_all(
            company.owner_url,
            "SELECT count(*) FROM app.approvals WHERE kind = 'business'",
        )
        seen = {}
        for persona in (Persona.MEERA, Persona.KABIR):
            headers = bearer(app, people[persona])
            listed: set[str] = set()
            cursor = None
            while True:
                params = {"limit": "100"} | ({"cursor": cursor} if cursor else {})
                page = await api.get("/api/v1/approvals", params=params, headers=headers)
                listed |= ids_of(page)
                cursor = page.json()["next_cursor"]
                if cursor is None:
                    break
            single = await api.get(f"/api/v1/approvals/{approval_id}", headers=headers)
            seen[persona] = (approval_id in listed, len(listed), single.status_code)

    for persona in (Persona.MEERA, Persona.KABIR):
        found, count, single = seen[persona]
        assert not found
        assert count == business
        assert single == 404


async def test_approving_in_the_inbox_queues_the_run_which_then_executes_once(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id, approval_id = await waiting_run(test, priya)
        headers = bearer(app, priya)
        approved = await decide(api, headers, approval_id, "approve")
        again = await decide(api, headers, approval_id, "approve")
        assert status_of(company, run_id) is RunStatus.QUEUED
        await runs.execute_turn(test.deps, run_id)

    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert again.status_code == 409
    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXECUTED)]
    assert leave_rows(company, run_id, action_id) == 1
    ((via, decided_by),) = fetch_all(
        company.owner_url,
        "SELECT decided_via, decided_by FROM ai.agent_actions WHERE id = %s",
        (action_id,),
    )
    assert (via, decided_by) == ("inbox", priya.user_id)
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'agent_action.approved' "
        "AND entity_id = %s",
        (action_id,),
    ) == [(1,)]


async def test_rejecting_in_the_inbox_ends_the_run_without_executing(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id, approval_id = await waiting_run(test, priya)
        rejected = await decide(api, bearer(app, priya), approval_id, "reject")
        await runs.execute_turn(test.deps, run_id)

    assert rejected.status_code == 200, rejected.text
    assert actions_of(company, run_id) == [(action_id, ActionStatus.REJECTED)]
    assert status_of(company, run_id) is RunStatus.COMPLETED
    assert leave_rows(company, run_id, action_id) == 0
    assert "action.executed" not in [kind for _, kind, _ in events_of(company, run_id)]


async def test_a_changed_preview_sends_the_inbox_back_to_the_card(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id, approval_id = await waiting_run(test, priya)
        headers = bearer(app, priya)
        casual = leave_type_id(company.owner_url, "CL")
        day = datetime(2026, 11, 16, tzinfo=UTC).date()
        other = await apply(api, headers, application(casual, day, day))
        assert other.status_code == 201, other.text

        changed = await decide(api, headers, approval_id, "approve")

    assert changed.status_code == 409, changed.text
    assert slug_of(changed) == "preview-changed"
    assert actions_of(company, run_id) == [(action_id, ActionStatus.PROPOSED)]
    kinds = [kind for _, kind, _ in events_of(company, run_id)]
    assert kinds.count("approval.required") == 2
    assert status_of(company, run_id) is RunStatus.WAITING_APPROVAL


async def test_an_overdue_proposal_expires_when_the_inbox_decides_it(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id, approval_id = await waiting_run(test, priya)
        headers = bearer(app, priya)
        current = await api.get(f"/api/v1/approvals/{approval_id}", headers=headers)
        fetch_all(
            company.owner_url,
            "UPDATE app.approvals SET due_at = due_at - interval '2 days' WHERE id = %s "
            "RETURNING id",
            (approval_id,),
        )
        late = await api.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "approve"},
            headers=headers | {"If-Match": current.headers["etag"]},
        )

    assert late.status_code == 409, late.text
    assert slug_of(late) == "approval-decided"
    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXPIRED)]
    assert status_of(company, run_id) is RunStatus.COMPLETED
    assert leave_rows(company, run_id, action_id) == 0


async def test_reminders_skip_proposed_actions(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=LEAVE_SCRIPT) as test:
        _, _, approval_id = await waiting_run(test, priya)
        later = test.deps.clock.now() + timedelta(hours=23)
        async with transaction(test.sessions, system_context("tests")) as session:
            await approvals.remind_approvals(session, later)

    assert fetch_all(
        company.owner_url,
        "SELECT reminded_on FROM app.approvals WHERE id = %s",
        (uuid.UUID(approval_id),),
    ) == [(None,)]
