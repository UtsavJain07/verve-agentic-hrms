"""Deciding on a run's proposed actions in the chat: once, re-validated, re-previewed, by the asker.

Approving twice (two POSTs, or two tabs at once) executes once; an edit is checked and
previewed again; a preview that changed since it was shown is sent again and nothing runs until
the asker decides on the new one; and nobody but the asker can decide, not even an admin who can
read the run.
"""

import asyncio
import uuid
from datetime import date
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
    preview_digest,
    status_of,
)
from testkit.databases import Database, fetch_all
from testkit.leave import application, apply
from testkit.people import leave_type_id
from testkit.rls import persona_principals
from verve.ai.copilot import runs
from verve.ai.copilot.models import ActionStatus, RunStatus
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

LEAVE_SCRIPT: Final = Script(writes=[("request_leave", CASUAL)])
LEAVE_BY_REF: Final = "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref = %s"
# Past Priya's 8 days of casual leave.
TOO_LONG: Final = CASUAL | {"start_date": "2026-11-02", "end_date": "2026-11-20"}
NEXT_WEEK: Final = CASUAL | {"start_date": "2026-11-05", "end_date": "2026-11-06"}
OTHER_DAY: Final = date(2026, 11, 16)


async def waiting_run(test: Harness, priya: Principal) -> tuple[uuid.UUID, uuid.UUID]:
    """Start Priya's leave run and execute it until it waits; return the run and its action."""
    run_id = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
    await runs.execute_turn(test.deps, run_id)
    ((action_id, _),) = actions_of(test.company, run_id)
    return run_id, action_id


def decisions_url(run_id: uuid.UUID) -> str:
    return f"/api/v1/copilot/runs/{run_id}/decisions"


def decision(
    action_id: uuid.UUID, digest: str, kind: str = "approve", **extra: Any
) -> dict[str, Any]:
    return {
        "decisions": [
            {"action_id": str(action_id), "decision": kind, "preview_sha256": digest} | extra
        ]
    }


def slug_of(response: httpx.Response) -> str:
    """The slug of a problem response."""
    return str(response.json()["type"]).rsplit(":", 1)[-1]


def leave_rows(company: Database, run_id: uuid.UUID, action_id: uuid.UUID) -> int:
    ((found,),) = fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",))
    return int(found)


async def test_approving_twice_executes_once(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id = await waiting_run(test, priya)
        body = decision(action_id, preview_digest(company, action_id))
        headers = bearer(app, priya)

        first = await api.post(decisions_url(run_id), json=body, headers=headers)
        second = await api.post(decisions_url(run_id), json=body, headers=headers)
        await runs.execute_turn(test.deps, run_id)

    assert first.status_code == 200, first.text
    assert first.json()["status"] == "queued"
    assert second.status_code == 409
    assert slug_of(second) == "run-not-waiting"
    assert leave_rows(company, run_id, action_id) == 1
    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXECUTED)]


async def test_two_tabs_approving_at_once_execute_once(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id = await waiting_run(test, priya)
        body = decision(action_id, preview_digest(company, action_id))
        headers = bearer(app, priya)

        answers = await asyncio.gather(
            api.post(decisions_url(run_id), json=body, headers=headers),
            api.post(decisions_url(run_id), json=body, headers=headers),
        )
        await runs.execute_turn(test.deps, run_id)

    assert sorted(answer.status_code for answer in answers) == [200, 409]
    (refused,) = [answer for answer in answers if answer.status_code == 409]
    assert slug_of(refused) in {"run-not-waiting", "action-decided"}
    assert leave_rows(company, run_id, action_id) == 1
    approved = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'agent_action.approved' "
        "AND entity_id = %s",
        (action_id,),
    )
    assert approved == [(1,)]


async def test_an_edit_past_the_balance_is_refused_and_nothing_runs(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id = await waiting_run(test, priya)
        refused = await api.post(
            decisions_url(run_id),
            json=decision(action_id, preview_digest(company, action_id), "edit", args=TOO_LONG),
            headers=bearer(app, priya),
        )

    assert refused.status_code == 422, refused.text
    assert slug_of(refused) == "action-args-invalid"
    assert [error["pointer"] for error in refused.json()["errors"]] == ["/body/decisions/0/args"]
    assert status_of(company, run_id) is RunStatus.WAITING_APPROVAL
    assert actions_of(company, run_id) == [(action_id, ActionStatus.PROPOSED)]
    assert leave_rows(company, run_id, action_id) == 0


async def test_an_edit_is_previewed_again_and_executed_as_edited(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id = await waiting_run(test, priya)
        shown = preview_digest(company, action_id)
        edited = await api.post(
            decisions_url(run_id),
            json=decision(action_id, shown, "edit", args=NEXT_WEEK),
            headers=bearer(app, priya),
        )
        await runs.execute_turn(test.deps, run_id)

    assert edited.status_code == 200, edited.text
    (card,) = edited.json()["actions"]
    assert card["status"] == "approved"
    assert card["args"]["start_date"] == "2026-11-05"
    assert card["preview_sha256"] != shown
    assert "Thu 5 Nov" in card["summary"] or "Thu 5 Nov" in card["preview"]["title"]
    ((start, end),) = fetch_all(
        company.owner_url,
        "SELECT start_date::text, end_date::text FROM app.leave_requests "
        "WHERE agent_action_ref = %s",
        (f"{run_id}:{action_id}",),
    )
    assert (start, end) == ("2026-11-05", "2026-11-06")


async def test_a_changed_preview_is_sent_again_and_nothing_runs_until_decided_again(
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
        run_id, action_id = await waiting_run(test, priya)
        shown = preview_digest(company, action_id)
        headers = bearer(app, priya)
        # Priya asks for other casual leave meanwhile: their balance after this one changes.
        casual = leave_type_id(company.owner_url, "CL")
        other = await apply(api, headers, application(casual, OTHER_DAY, OTHER_DAY))
        assert other.status_code == 201, other.text

        changed = await api.post(
            decisions_url(run_id), json=decision(action_id, shown), headers=headers
        )
        fresh = preview_digest(company, action_id)
        again = await api.post(
            decisions_url(run_id), json=decision(action_id, fresh), headers=headers
        )
        await runs.execute_turn(test.deps, run_id)

    assert changed.status_code == 409, changed.text
    assert slug_of(changed) == "preview-changed"
    assert fresh != shown
    kinds = [kind for _, kind, _ in events_of(company, run_id)]
    assert kinds.count("approval.required") == 2
    (resent,) = [
        data for _, kind, data in events_of(company, run_id) if kind == "approval.required"
    ][1:]
    assert resent["actions"][0]["preview_sha256"] == fresh
    assert again.status_code == 200, again.text
    assert leave_rows(company, run_id, action_id) == 1


async def test_nobody_but_the_asker_decides_not_even_an_admin(company: Database) -> None:
    people = persona_principals(company.owner_url)
    async with (
        copilot_on(company, script=LEAVE_SCRIPT) as test,
        api_of(company, test) as (
            app,
            api,
        ),
    ):
        run_id, action_id = await waiting_run(test, people[Persona.PRIYA])
        body = decision(action_id, preview_digest(company, action_id))
        answers = {
            persona: await api.post(
                decisions_url(run_id), json=body, headers=bearer(app, people[persona])
            )
            for persona in (Persona.ARJUN, Persona.MEERA, Persona.KABIR)
        }
        admin_reads = await api.get(
            f"/api/v1/copilot/runs/{run_id}", headers=bearer(app, people[Persona.KABIR])
        )
        inbox = await api.get(
            "/api/v1/approvals", params={"mine": "true"}, headers=bearer(app, people[Persona.MEERA])
        )
        ((approval_id,),) = fetch_all(
            company.owner_url,
            "SELECT approval_id FROM ai.agent_actions WHERE id = %s",
            (action_id,),
        )
        hidden = await api.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "approve"},
            headers=bearer(app, people[Persona.MEERA]) | {"If-Match": '"1"'},
        )

    assert {persona: answer.status_code for persona, answer in answers.items()} == {
        Persona.ARJUN: 404,
        Persona.MEERA: 404,
        Persona.KABIR: 404,
    }
    assert admin_reads.status_code == 200
    assert str(approval_id) not in {item["id"] for item in inbox.json()["items"]}
    assert hidden.status_code == 404, hidden.text
    assert actions_of(company, run_id) == [(action_id, ActionStatus.PROPOSED)]


async def test_a_batch_must_decide_every_proposed_action_once(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    script = Script(writes=[("request_leave", CASUAL), ("request_leave", NEXT_WEEK)])
    async with copilot_on(company, script=script) as test, api_of(company, test) as (app, api):
        run_id = await ask(test.sessions, priya)
        await runs.execute_turn(test.deps, run_id)
        (first, _), (second, _) = actions_of(company, run_id)
        partial = await api.post(
            decisions_url(run_id),
            json=decision(first, preview_digest(company, first)),
            headers=bearer(app, priya),
        )
        both = await api.post(
            decisions_url(run_id),
            json={
                "decisions": [
                    {
                        "action_id": str(first),
                        "decision": "reject",
                        "preview_sha256": preview_digest(company, first),
                    },
                    {
                        "action_id": str(second),
                        "decision": "approve",
                        "preview_sha256": preview_digest(company, second),
                    },
                ]
            },
            headers=bearer(app, priya),
        )
        await runs.execute_turn(test.deps, run_id)

    assert partial.status_code == 409
    assert slug_of(partial) == "action-decided"
    assert both.status_code == 200, both.text
    assert actions_of(company, run_id) == [
        (first, ActionStatus.REJECTED),
        (second, ActionStatus.EXECUTED),
    ]
    assert leave_rows(company, run_id, first) == 0
    assert leave_rows(company, run_id, second) == 1
