"""The assistant's routes end to end: conversations, runs, the Inspector and the controls.

Each route is called as a signed-in person against a copy of the demo company, with the runs
executed by hand (the supervisor is not started): who may read what, the status codes and the
problems each control answers with.
"""

import uuid
from typing import Any, Final

import httpx

from testkit import bearer
from testkit.copilot_runs import api_of, copilot_on, events_of, status_of
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import runs
from verve.ai.copilot.models import RunStatus
from verve.modules.identity.schemas import Persona

API: Final = "/api/v1/copilot"
THREADS_OF: Final = "SELECT count(*) FROM ai.agent_threads WHERE user_id = %s"


async def test_a_conversation_starts_once_per_key_and_takes_one_open_run(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        headers = bearer(app, priya)
        keyed = headers | {"Idempotency-Key": "first-question-1"}
        body = {"message": "How many casual leave days do I have?", "page": {"page": "/app/leave"}}
        started = await api.post(f"{API}/threads", json=body, headers=keyed)
        again = await api.post(f"{API}/threads", json=body, headers=keyed)
        assert started.status_code == 201, started.text
        thread_id = started.json()["thread"]["id"]
        run_id = uuid.UUID(started.json()["run"]["id"])

        busy = await api.post(f"{API}/threads/{thread_id}/runs", json=body, headers=headers)
        await runs.execute_turn(test.deps, run_id)
        follow_up = await api.post(
            f"{API}/threads/{thread_id}/runs", json={"message": "Thanks"}, headers=headers
        )
        listed = await api.get(f"{API}/threads", headers=headers)
        thread = await api.get(f"{API}/threads/{thread_id}", headers=headers)

    assert started.status_code == 201, started.text
    assert started.json()["thread"]["title"] == body["message"]
    assert started.json()["run"]["status"] == "queued"
    assert again.status_code == 201
    assert again.json() == started.json()
    assert again.headers["Idempotent-Replayed"] == "true"
    assert fetch_all(company.owner_url, THREADS_OF, (priya.user_id,)) == [(1,)]
    assert events_of(company, run_id)[0][2]["position"] == 1

    assert busy.status_code == 409
    assert slug_of(busy) == "run-active"
    assert follow_up.status_code == 202, follow_up.text
    assert follow_up.json()["status"] == "queued"

    assert [item["id"] for item in listed.json()["items"]] == [thread_id]
    assert listed.json()["items"][0]["open_run_id"] == follow_up.json()["id"]
    assert [message["role"] for message in thread.json()["messages"]] == [
        "user",
        "assistant",
        "user",
    ]
    assert [run["id"] for run in thread.json()["runs"]] == [str(run_id), follow_up.json()["id"]]


async def test_a_conversation_is_its_askers_alone_and_goes_when_deleted(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    priya, kabir = people[Persona.PRIYA], people[Persona.KABIR]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        started = await api.post(
            f"{API}/threads", json={"message": "Hello"}, headers=bearer(app, priya)
        )
        thread_id = started.json()["thread"]["id"]
        run_id = uuid.UUID(started.json()["run"]["id"])
        await runs.execute_turn(test.deps, run_id)
        url = f"{API}/threads/{thread_id}"
        admin_reads = await api.get(url, headers=bearer(app, kabir))
        admin_deletes = await api.delete(url, headers=bearer(app, kabir))
        deleted = await api.delete(url, headers=bearer(app, priya))
        gone = await api.get(url, headers=bearer(app, priya))
        run_gone = await api.get(f"{API}/runs/{run_id}", headers=bearer(app, priya))

    assert [admin_reads.status_code, admin_deletes.status_code] == [404, 404]
    assert deleted.status_code == 204
    assert [gone.status_code, run_gone.status_code] == [404, 404]
    assert fetch_all(company.owner_url, THREADS_OF, (priya.user_id,)) == [(0,)]


async def test_runs_are_listed_for_their_askers_and_for_admins(company: Database) -> None:
    people = persona_principals(company.owner_url)
    priya, arjun, kabir = people[Persona.PRIYA], people[Persona.ARJUN], people[Persona.KABIR]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        mine = await start(api, app, priya, "Hello")
        theirs = await start(api, app, arjun, "Hi")
        await runs.execute_turn(test.deps, mine)

        own = await api.get(f"{API}/runs", headers=bearer(app, priya))
        own_by_id = await api.get(
            f"{API}/runs", params={"user_id": str(priya.user_id)}, headers=bearer(app, priya)
        )
        everyone = await api.get(f"{API}/runs", headers=bearer(app, kabir))
        one_person = await api.get(
            f"{API}/runs", params={"user_id": str(arjun.user_id)}, headers=bearer(app, kabir)
        )
        queued = await api.get(
            f"{API}/runs", params={"status": "queued"}, headers=bearer(app, kabir)
        )

    assert ids_of(own) == [str(mine)]
    assert own.json()["items"][0]["user_name"]
    assert own_by_id.status_code == 403
    assert ids_of(everyone) == [str(theirs), str(mine)]
    assert all(item["user_name"] for item in everyone.json()["items"])
    assert ids_of(one_person) == [str(theirs)]
    assert ids_of(queued) == [str(theirs)]


async def test_a_run_is_read_by_its_asker_and_admins_only(company: Database) -> None:
    people = persona_principals(company.owner_url)
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        run_id = await start(api, app, people[Persona.PRIYA], "Hello")
        await runs.execute_turn(test.deps, run_id)
        answers = {
            persona: await api.get(f"{API}/runs/{run_id}", headers=bearer(app, people[persona]))
            for persona in (Persona.PRIYA, Persona.ARJUN, Persona.MEERA, Persona.KABIR)
        }

    codes = {persona: answer.status_code for persona, answer in answers.items()}
    assert codes == {Persona.PRIYA: 200, Persona.ARJUN: 404, Persona.MEERA: 404, Persona.KABIR: 200}
    detail = answers[Persona.PRIYA].json()
    assert detail["status"] == "completed"
    assert [step["node"] for step in detail["steps"]] == [
        "load_context",
        "specialist",
        "respond_direct",
        "verify",
    ]
    assert detail["checkpoints"][0]["node"] == "input"
    assert answers[Persona.KABIR].json()["steps"] == detail["steps"]


async def test_the_askers_controls_answer_with_their_problems(company: Database) -> None:
    people = persona_principals(company.owner_url)
    priya, arjun = people[Persona.PRIYA], people[Persona.ARJUN]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        headers = bearer(app, priya)
        queued = await start(api, app, priya, "Hello")
        early_feedback = await api.post(
            f"{API}/runs/{queued}/feedback", json={"rating": "up"}, headers=headers
        )
        others_cancel = await api.post(f"{API}/runs/{queued}/cancel", headers=bearer(app, arjun))
        cancelled = await api.post(f"{API}/runs/{queued}/cancel", headers=headers)
        cancelled_again = await api.post(f"{API}/runs/{queued}/cancel", headers=headers)

        done = await start(api, app, priya, "Hello again")
        await runs.execute_turn(test.deps, done)
        resumed = await api.post(f"{API}/runs/{done}/resume", headers=headers)
        unknown = await api.post(
            f"{API}/runs/{done}/replay", json={"checkpoint_id": "no-such-one"}, headers=headers
        )
        feedback = await api.post(
            f"{API}/runs/{done}/feedback",
            json={"rating": "down", "tags": ["too_slow"], "comment": "Slow today"},
            headers=headers,
        )

    assert early_feedback.status_code == 409
    assert slug_of(early_feedback) == "run-active"
    assert others_cancel.status_code == 404
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert status_of(company, queued) is RunStatus.CANCELLED
    assert cancelled_again.status_code == 409
    assert slug_of(cancelled_again) == "run-finished"
    assert resumed.status_code == 409
    assert slug_of(resumed) == "run-not-interrupted"
    assert unknown.status_code == 422
    assert unknown.json()["errors"][0]["pointer"] == "/body/checkpoint_id"
    assert feedback.status_code == 200, feedback.text
    assert feedback.json()["rating"] == "down"
    assert feedback.json()["tags"] == ["too_slow"]


async def test_suggestions_follow_the_role_and_the_page(company: Database) -> None:
    people = persona_principals(company.owner_url)
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        leave = await api.get(
            f"{API}/suggestions",
            params={"page": "/app/leave"},
            headers=bearer(app, people[Persona.PRIYA]),
        )
        anywhere = await api.get(f"{API}/suggestions", headers=bearer(app, people[Persona.MEERA]))
        bad_page = await api.get(
            f"{API}/suggestions",
            params={"page": "https://example.com"},
            headers=bearer(app, people[Persona.PRIYA]),
        )

    assert leave.status_code == 200
    prompts = leave.json()["prompts"]
    assert 1 <= len(prompts) <= 4
    assert len({prompt["message"] for prompt in prompts}) == len(prompts)
    assert anywhere.status_code == 200
    assert anywhere.json()["prompts"]
    assert bad_page.status_code == 422


async def start(api: httpx.AsyncClient, app: Any, principal: Any, message: str) -> uuid.UUID:
    started = await api.post(
        f"{API}/threads", json={"message": message}, headers=bearer(app, principal)
    )
    assert started.status_code == 201, started.text
    return uuid.UUID(started.json()["run"]["id"])


def ids_of(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def slug_of(response: httpx.Response) -> str:
    return str(response.json()["type"]).rsplit(":", 1)[-1]
