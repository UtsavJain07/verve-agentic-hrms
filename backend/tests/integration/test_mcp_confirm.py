"""Writes over MCP happen only after their person confirms them, in the client's form or the inbox.

A client declaring form elicitation gets an input-required result; approving in the form runs the
change once, however often the answer is sent. Rejecting, declining or dismissing the form leaves
everything as it was. A state that does not fit the call is refused with nothing done, and a
preview that changed between the rounds is shown again, even to an approval of a form shown
before the change. A client without elicitation leaves the change in its person's own Approvals
inbox, where approving runs it right after the decision commits; nobody else sees it. Undecided
changes expire after 15 minutes, and an approved change a crash left behind is carried out by
`get_action_status` and by the job, as the token that asked for it.
"""

import uuid
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.leave import application, apply
from testkit.leave import decide as decide_approval
from testkit.mcp import (
    READ_WRITE,
    asked,
    cancel,
    client,
    complete,
    count,
    create_token,
    decline,
    reject,
    text_of,
    write_digests,
)
from testkit.people import leave_type_id
from verve.core.clock import FrozenClock
from verve.jobs.schedules import expire_mcp_actions
from verve.mcp.client import Answer, McpClient, McpClientError
from verve.mcp.confirm import CHANGED_PREFIX, execute_stale_actions
from verve.mcp.protocol import INVALID_PARAMS
from verve.modules.identity.schemas import Persona

CASUAL: Final = {
    "leave_type": "CL",
    "start_date": "2026-10-29",
    "end_date": "2026-10-30",
    "reason": "Family function",
}
SUMMARY: Final = "Casual leave, Thu 29 Oct \u2013 Fri 30 Oct 2026, 2 days"
LEAVE_BY_REF: Final = "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref = %s"
LEAVE_ID: Final = "SELECT id FROM app.leave_requests WHERE agent_action_ref = %s"
ACTION: Final = (
    "SELECT status, asked_via, decided_via, approval_id FROM ai.mcp_actions WHERE id = %s"
)
APPROVAL: Final = "SELECT status, approver_rule, due_at, kind FROM app.approvals WHERE id = %s"
AUDITED: Final = "SELECT count(*) FROM audit.audit_log WHERE action = %s AND entity_id = %s"
LEAVE_AUDIT: Final = (
    "SELECT channel, token_id FROM audit.audit_log "
    "WHERE entity_type = 'leave_request' AND entity_id = %s"
)
CALL_STATUSES: Final = "SELECT status FROM ai.mcp_calls WHERE token_id = %s ORDER BY at, id"
ACTION_AUDIT: Final = (
    "SELECT channel, token_id FROM audit.audit_log WHERE action = %s AND entity_id = %s"
)
# The tables a refused or undone change must leave as they were (its own row aside).
BUSINESS_TABLES: Final = (
    "app.leave_requests",
    "app.regularisations",
    "app.approvals",
    "app.leave_ledger",
)

type As = Callable[[Persona], dict[str, str]]


def report_of(result: dict[str, Any]) -> dict[str, Any]:
    """Return a write's report from a raw `tools/call` result."""
    assert result.get("resultType", "complete") == "complete", result
    report: dict[str, Any] = result["structuredContent"]
    return report


def action_of(company: Database, action_id: str) -> tuple[Any, ...]:
    (row,) = fetch_all(company.owner_url, ACTION, (uuid.UUID(action_id),))
    return row


def only_action(company: Database, token_id: str) -> str:
    """Return the id of the one change a token asked for."""
    ((action_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM ai.mcp_actions WHERE token_id = %s",
        (uuid.UUID(token_id),),
    )
    return str(action_id)


def leaves_made(company: Database, token_id: str, action_id: str) -> int:
    return count(company.owner_url, LEAVE_BY_REF, f"{token_id}:{action_id}")


async def answered(
    mcp: McpClient, state: str, response: dict[str, Any], arguments: dict[str, Any] = CASUAL
) -> dict[str, Any]:
    """Send the retry of a `request_leave` call with an answer and a state."""
    return await mcp.request(
        "tools/call",
        {
            "name": "request_leave",
            "arguments": arguments,
            "inputResponses": {"confirm": response},
            "requestState": state,
        },
    )


APPROVED: Final = {"action": "accept", "content": {"decision": "approve"}}


async def test_approving_in_the_form_runs_the_change_once_however_often_it_is_sent(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        first = asked(await mcp.call_tool("request_leave", CASUAL))
        assert first.request_state is not None
        assert first.input_requests is not None
        form = first.input_requests["confirm"].params
        assert form.message.startswith(SUMMARY)
        assert form.requested_schema["required"] == ["decision"]
        results = [await answered(mcp, first.request_state, APPROVED) for _ in range(3)]

    reports = [report_of(result) for result in results]
    assert [report["status"] for report in reports] == ["executed"] * 3
    assert reports[0] == reports[1] == reports[2]
    report = reports[0]
    assert report["summary"] == SUMMARY
    assert report["result"]["ok"] is True
    action_id = report["action_id"]
    assert leaves_made(company, record["id"], action_id) == 1
    assert count(company.owner_url, AUDITED, "mcp_action.executed", uuid.UUID(action_id)) == 1
    assert action_of(company, action_id)[:3] == ("executed", "elicitation", "elicitation")
    ((leave_id,),) = fetch_all(company.owner_url, LEAVE_ID, (f"{record['id']}:{action_id}",))
    audited = fetch_all(company.owner_url, LEAVE_AUDIT, (leave_id,))
    assert audited
    assert set(audited) == {("mcp", uuid.UUID(record["id"]))}
    statuses = [
        s for (s,) in fetch_all(company.owner_url, CALL_STATUSES, (uuid.UUID(record["id"]),))
    ]
    assert statuses == ["input_required", "ok", "ok", "ok"]


@pytest.mark.parametrize(
    ("answer", "words"),
    [(reject(), "was rejected"), (decline(), "was declined"), (cancel(), "was cancelled")],
)
async def test_rejecting_declining_or_dismissing_the_form_changes_nothing(
    api: httpx.AsyncClient,
    as_: As,
    company: Database,
    company_app: FastAPI,
    answer: Answer,
    words: str,
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    before = write_digests(company.owner_url, BUSINESS_TABLES)

    async with client(company_app, token) as mcp:
        result = complete(await mcp.call_tool("request_leave", CASUAL, answer=answer))

    report = result.structured_content
    assert report["status"] == "rejected"
    assert words in text_of(result)
    assert not result.is_error
    assert write_digests(company.owner_url, BUSINESS_TABLES) == before
    assert action_of(company, report["action_id"])[0] == "rejected"
    assert leaves_made(company, record["id"], report["action_id"]) == 0
    statuses = [
        s for (s,) in fetch_all(company.owner_url, CALL_STATUSES, (uuid.UUID(record["id"]),))
    ]
    assert statuses == ["input_required", "refused"]


async def test_an_answer_without_a_decision_asks_again(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        first = asked(await mcp.call_tool("request_leave", CASUAL))
        assert first.request_state is not None
        again = await answered(mcp, first.request_state, {"action": "accept", "content": {}})

    assert again["resultType"] == "input_required"
    assert "confirm" in again["inputRequests"]


@pytest.mark.parametrize("decision", [["approve"], ["approve", "reject"], 1, True])
async def test_an_answer_whose_decision_is_not_a_word_asks_again_with_nothing_done(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI, decision: Any
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        first = asked(await mcp.call_tool("request_leave", CASUAL))
        assert first.request_state is not None
        answer = {"action": "accept", "content": {"decision": decision}}
        again = await answered(mcp, first.request_state, answer)

    assert again["resultType"] == "input_required"
    assert "confirm" in again["inputRequests"]
    action_id = only_action(company, record["id"])
    assert action_of(company, action_id)[0] == "proposed"
    assert leaves_made(company, record["id"], action_id) == 0


@pytest.mark.parametrize("problem", ["signature", "token", "person", "expired", "arguments"])
async def test_a_state_that_does_not_fit_the_call_is_refused_with_nothing_done(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI, problem: str
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    other_token, _ = await create_token(api, as_(Persona.PRIYA), name="Other", scopes=READ_WRITE)
    arjuns, _ = await create_token(api, as_(Persona.ARJUN), scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        first = asked(await mcp.call_tool("request_leave", CASUAL))
    state = first.request_state
    assert state is not None
    sender, arguments = token, CASUAL
    match problem:
        case "signature":
            body, _, signature = state.rpartition(".")
            flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
            state = f"{body}.{flipped}"
        case "token":
            sender = other_token
        case "person":
            sender = arjuns
        case "expired":
            clock: FrozenClock = company_app.state.clock
            clock.advance(timedelta(minutes=15, seconds=1))
        case "arguments":
            arguments = CASUAL | {"reason": "Another reason"}

    async with client(company_app, sender) as mcp:
        with pytest.raises(McpClientError) as refused:
            await answered(mcp, state, APPROVED, arguments)

    assert refused.value.code == INVALID_PARAMS
    action_id = str(
        fetch_all(
            company.owner_url,
            "SELECT id FROM ai.mcp_actions WHERE token_id = %s",
            (uuid.UUID(record["id"]),),
        )[0][0]
    )
    assert action_of(company, action_id)[0] == "proposed"
    assert leaves_made(company, record["id"], action_id) == 0


async def test_a_retry_without_its_state_is_refused(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        asked(await mcp.call_tool("request_leave", CASUAL))
        with pytest.raises(McpClientError) as refused:
            await mcp.request(
                "tools/call",
                {
                    "name": "request_leave",
                    "arguments": CASUAL,
                    "inputResponses": {"confirm": APPROVED},
                },
            )

    assert refused.value.code == INVALID_PARAMS


async def test_a_preview_that_changed_between_the_rounds_is_shown_again(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    priya = as_(Persona.PRIYA)
    token, record = await create_token(api, priya, scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        first = asked(await mcp.call_tool("request_leave", CASUAL))
        assert first.request_state is not None
        assert first.input_requests is not None
        shown = first.input_requests["confirm"].params.message
        casual = leave_type_id(company.owner_url, "CL")
        other = await apply(api, priya, application(casual, date(2026, 11, 19), date(2026, 11, 19)))
        assert other.status_code == 201, other.text
        again = await answered(mcp, first.request_state, APPROVED)
        assert again["resultType"] == "input_required"
        message = again["inputRequests"]["confirm"]["params"]["message"]
        assert message.startswith(CHANGED_PREFIX)
        assert message != CHANGED_PREFIX + shown
        done = await answered(mcp, again["requestState"], APPROVED)

    report = report_of(done)
    assert report["status"] == "executed"
    assert leaves_made(company, record["id"], report["action_id"]) == 1


async def test_approving_a_form_shown_before_the_details_changed_asks_again(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    priya = as_(Persona.PRIYA)
    token, record = await create_token(api, priya, scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        first = asked(await mcp.call_tool("request_leave", CASUAL))
        assert first.request_state is not None
        casual = leave_type_id(company.owner_url, "CL")
        other = await apply(api, priya, application(casual, date(2026, 11, 19), date(2026, 11, 19)))
        assert other.status_code == 201, other.text
        # The first approval finds the new details, stores them and shows them in a new form.
        shown = await answered(mcp, first.request_state, APPROVED)
        assert shown["resultType"] == "input_required"
        # An approval of the first form, sent again, approves details the person never saw.
        stale = await answered(mcp, first.request_state, APPROVED)
        action_id = only_action(company, record["id"])
        assert stale["resultType"] == "input_required"
        message = stale["inputRequests"]["confirm"]["params"]["message"]
        assert message.startswith(CHANGED_PREFIX)
        assert message == shown["inputRequests"]["confirm"]["params"]["message"]
        assert action_of(company, action_id)[0] == "proposed"
        assert leaves_made(company, record["id"], action_id) == 0
        done = await answered(mcp, stale["requestState"], APPROVED)

    report = report_of(done)
    assert report["status"] == "executed"
    assert leaves_made(company, record["id"], action_id) == 1


async def test_without_elicitation_the_change_waits_in_the_persons_own_inbox(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    priya = as_(Persona.PRIYA)
    token, record = await create_token(api, priya, scopes=READ_WRITE)
    async with client(company_app, token, elicitation=False) as mcp:
        waiting = complete(await mcp.call_tool("request_leave", CASUAL))
    report = waiting.structured_content
    assert report["status"] == "waiting_approval"
    assert report["approve_url"] == "http://localhost:3000/app/approvals"
    assert report["expires_at"] is not None
    assert "Approvals inbox" in text_of(waiting)
    action_id = report["action_id"]
    status, asked_via, _, approval_id = action_of(company, action_id)
    assert (status, asked_via) == ("proposed", "inbox")
    approval_status, rule, due_at, kind = fetch_all(company.owner_url, APPROVAL, (approval_id,))[0]
    assert (approval_status, rule, kind) == ("pending", "requester", "agent_action")
    ((created_at,),) = fetch_all(
        company.owner_url,
        "SELECT created_at FROM ai.mcp_actions WHERE id = %s",
        (uuid.UUID(action_id),),
    )
    assert abs(due_at - created_at - timedelta(minutes=15)) < timedelta(seconds=1)

    mine = await api.get("/api/v1/approvals", params={"mine": "true"}, headers=priya)
    (item,) = [item for item in mine.json()["items"] if item["id"] == str(approval_id)]
    assert item["subject_type"] == "mcp_action"
    card = item["mcp_action"]
    assert (card["tool"], card["summary"], card["status"]) == ("request_leave", SUMMARY, "proposed")
    assert (card["token_id"], card["token_name"]) == (record["id"], "VS Code")
    assert card["client_name"] == "verve-mcp-client"

    decided = await decide_approval(api, priya, str(approval_id), "approve")

    assert decided.status_code == 200, decided.text
    assert action_of(company, action_id)[:3] == ("executed", "inbox", "inbox")
    ((leave_id,),) = fetch_all(company.owner_url, LEAVE_ID, (f"{record['id']}:{action_id}",))
    assert set(fetch_all(company.owner_url, LEAVE_AUDIT, (leave_id,))) == {
        ("mcp", uuid.UUID(record["id"]))
    }
    async with client(company_app, token, elicitation=False) as mcp:
        status_report = complete(
            await mcp.call_tool("get_action_status", {"action_id": action_id})
        ).structured_content
    assert status_report["status"] == "executed"
    assert status_report["result"]["ok"] is True


async def test_rejecting_in_the_inbox_rejects_the_change(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    priya = as_(Persona.PRIYA)
    token, record = await create_token(api, priya, scopes=READ_WRITE)
    async with client(company_app, token, elicitation=False) as mcp:
        report = complete(await mcp.call_tool("request_leave", CASUAL)).structured_content
        approval_id = action_of(company, report["action_id"])[3]
        decided = await decide_approval(api, priya, str(approval_id), "reject")
        assert decided.status_code == 200, decided.text
        status = complete(
            await mcp.call_tool("get_action_status", {"action_id": report["action_id"]})
        )

    assert status.structured_content["status"] == "rejected"
    assert leaves_made(company, record["id"], report["action_id"]) == 0


async def test_nobody_else_sees_or_decides_the_change(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    async with client(company_app, token, elicitation=False) as mcp:
        report = complete(await mcp.call_tool("request_leave", CASUAL)).structured_content
    approval_id = action_of(company, report["action_id"])[3]

    for persona in (Persona.ARJUN, Persona.MEERA, Persona.KABIR):
        headers = as_(persona)
        seen = await api.get(f"/api/v1/approvals/{approval_id}", headers=headers)
        decided = await api.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "approve"},
            headers=headers | {"If-Match": '"1"'},
        )
        assert seen.status_code == 404, (persona, seen.text)
        assert decided.status_code in {403, 404}, (persona, decided.text)
        listed = await api.get("/api/v1/approvals", params={"limit": "100"}, headers=headers)
        assert str(approval_id) not in {item["id"] for item in listed.json()["items"]}
    arjuns, _ = await create_token(api, as_(Persona.ARJUN), scopes=READ_WRITE)
    async with client(company_app, arjuns) as mcp:
        other = complete(
            await mcp.call_tool("get_action_status", {"action_id": report["action_id"]})
        )
    assert other.is_error
    assert action_of(company, report["action_id"])[0] == "proposed"


async def test_the_job_expires_undecided_changes_and_closes_their_approvals(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI, jobs: Jobs
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    async with client(company_app, token, elicitation=False) as mcp:
        inbox = complete(await mcp.call_tool("request_leave", CASUAL)).structured_content
    async with client(company_app, token) as mcp:
        form = asked(await mcp.call_tool("request_leave", CASUAL | {"reason": "Wedding"}))
    assert form.request_state is not None
    now = company_app.state.clock.now()

    early = await expire_mcp_actions(jobs.deps, now + timedelta(minutes=14))
    expired = await expire_mcp_actions(jobs.deps, now + timedelta(minutes=16))

    assert (early, expired) == (0, 2)
    approval_id = action_of(company, inbox["action_id"])[3]
    assert action_of(company, inbox["action_id"])[0] == "expired"
    assert fetch_all(company.owner_url, APPROVAL, (approval_id,))[0][0] == "expired"
    ((form_status,),) = fetch_all(
        company.owner_url,
        "SELECT status FROM ai.mcp_actions WHERE id <> %s",
        (uuid.UUID(inbox["action_id"]),),
    )
    assert form_status == "expired"
    async with client(company_app, token) as mcp:
        status = complete(
            await mcp.call_tool("get_action_status", {"action_id": inbox["action_id"]})
        )
    assert status.structured_content["status"] == "expired"
    assert status.structured_content["expires_at"] is None


async def test_a_decision_after_the_deadline_expires_the_change_on_the_spot(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    priya = as_(Persona.PRIYA)
    token, record = await create_token(api, priya, scopes=READ_WRITE)
    async with client(company_app, token, elicitation=False) as mcp:
        report = complete(await mcp.call_tool("request_leave", CASUAL)).structured_content
    approval_id = action_of(company, report["action_id"])[3]
    clock: FrozenClock = company_app.state.clock
    clock.advance(timedelta(minutes=15, seconds=1))
    priya = as_(Persona.PRIYA)

    decided = await decide_approval(api, priya, str(approval_id), "approve")

    assert decided.status_code == 409, decided.text
    assert action_of(company, report["action_id"])[0] == "expired"
    assert fetch_all(company.owner_url, APPROVAL, (approval_id,))[0][0] == "expired"
    assert leaves_made(company, record["id"], report["action_id"]) == 0


async def test_an_undecided_change_past_its_deadline_reports_expired(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    async with client(company_app, token, elicitation=False) as mcp:
        report = complete(await mcp.call_tool("request_leave", CASUAL)).structured_content
        clock: FrozenClock = company_app.state.clock
        clock.advance(timedelta(minutes=16))
        status = complete(
            await mcp.call_tool("get_action_status", {"action_id": report["action_id"]})
        )

    assert status.structured_content["status"] == "expired"
    assert action_of(company, report["action_id"])[0] == "expired"


async def test_a_crash_after_the_decision_is_recovered_by_the_status_call(
    api: httpx.AsyncClient,
    as_: As,
    company: Database,
    company_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priya = as_(Persona.PRIYA)
    token, record = await create_token(api, priya, scopes=READ_WRITE)
    async with client(company_app, token, elicitation=False) as mcp:
        report = complete(await mcp.call_tool("request_leave", CASUAL)).structured_content
        approval_id = action_of(company, report["action_id"])[3]
        # The process dies between the decision's commit and the change's execution.
        monkeypatch.setattr(company_app.state, "mcp", None)
        decided = await decide_approval(api, priya, str(approval_id), "approve")
        assert decided.status_code == 200, decided.text
        assert action_of(company, report["action_id"])[0] == "approved"
        status = complete(
            await mcp.call_tool("get_action_status", {"action_id": report["action_id"]})
        )

    assert status.structured_content["status"] == "executed"
    assert leaves_made(company, record["id"], report["action_id"]) == 1


async def test_a_change_recovered_by_another_tokens_status_call_runs_as_the_token_that_asked(
    api: httpx.AsyncClient,
    as_: As,
    company: Database,
    company_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priya = as_(Persona.PRIYA)
    asker, record = await create_token(api, priya, scopes=READ_WRITE)
    other, _ = await create_token(api, priya, name="Other", scopes=READ_WRITE)
    async with client(company_app, asker, elicitation=False) as mcp:
        report = complete(await mcp.call_tool("request_leave", CASUAL)).structured_content
    action_id = report["action_id"]
    approval_id = action_of(company, action_id)[3]
    # The process dies between the decision's commit and the change's execution.
    monkeypatch.setattr(company_app.state, "mcp", None)
    decided = await decide_approval(api, priya, str(approval_id), "approve")
    assert decided.status_code == 200, decided.text
    assert action_of(company, action_id)[0] == "approved"

    async with client(company_app, other, elicitation=False) as mcp:
        status = complete(await mcp.call_tool("get_action_status", {"action_id": action_id}))

    assert status.structured_content["status"] == "executed"
    assert leaves_made(company, record["id"], action_id) == 1
    asked_by = uuid.UUID(record["id"])
    ((leave_id,),) = fetch_all(company.owner_url, LEAVE_ID, (f"{record['id']}:{action_id}",))
    assert set(fetch_all(company.owner_url, LEAVE_AUDIT, (leave_id,))) == {("mcp", asked_by)}
    executed = fetch_all(
        company.owner_url, ACTION_AUDIT, ("mcp_action.executed", uuid.UUID(action_id))
    )
    assert executed == [("mcp", asked_by)]


async def test_a_crash_after_the_decision_is_recovered_by_the_job(
    api: httpx.AsyncClient,
    as_: As,
    company: Database,
    company_app: FastAPI,
    jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priya = as_(Persona.PRIYA)
    token, record = await create_token(api, priya, scopes=READ_WRITE)
    async with client(company_app, token, elicitation=False) as mcp:
        report = complete(await mcp.call_tool("request_leave", CASUAL)).structured_content
    approval_id = action_of(company, report["action_id"])[3]
    monkeypatch.setattr(company_app.state, "mcp", None)
    decided = await decide_approval(api, priya, str(approval_id), "approve")
    assert decided.status_code == 200, decided.text
    now = company_app.state.clock.now()
    deps = jobs.deps

    soon = await execute_stale_actions(
        deps.sessions, now, gateway=deps.gateway, rules=deps.payroll_rules
    )
    later = await execute_stale_actions(
        deps.sessions, now + timedelta(minutes=2), gateway=deps.gateway, rules=deps.payroll_rules
    )

    assert (soon, later) == (0, 1)
    assert action_of(company, report["action_id"])[0] == "executed"
    assert leaves_made(company, record["id"], report["action_id"]) == 1
