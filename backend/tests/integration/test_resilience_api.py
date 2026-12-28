"""The API dying right after an approved change commits: the change exists once, and is reported.

Two ways a change is approved, each through the API on a copy of the demo company:

- in the chat: Priya approves Vera's leave request over HTTP on an API whose settings carry
  `AGENT_FAULTS=crash_after_commit:request_leave`, so the execution commits and the process
  acts as if it were killed. A second API process starts once the run's lease has lapsed,
  finds the run interrupted, and Priya resumes it there: the run completes with the stored
  result and there is still one leave request;
- over MCP: the client's confirmation reaches an API that dies right after the change commits
  (the test stops the process at that point), so the answer never arrives. The client sends
  the same confirmation to a second API process, which reports the change as done from its
  stored row: one leave request.
"""

import secrets
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from typing import Any, Final

import pytest
from pydantic import SecretStr

from testkit import AppRunner, SettingsMaker, bearer
from testkit.chaos import start_turn, wait_for_run
from testkit.copilot import J7_MESSAGE
from testkit.copilot_runs import (
    CASUAL,
    LEASE_START,
    actions_of,
    events_of,
    preview_digest,
    status_of,
)
from testkit.databases import Database, fetch_all
from testkit.jobs import until
from testkit.mcp import READ_WRITE, approve, asked, create_token
from testkit.rls import persona_principals
from verve.ai.copilot import runs
from verve.ai.copilot.models import ActionStatus, RunStatus
from verve.core.agent_faults import SimulatedCrash
from verve.core.clock import FrozenClock
from verve.core.config import AppProfile, LlmMode, Settings
from verve.main import create_app
from verve.mcp import confirm
from verve.mcp.client import McpClient
from verve.mcp.protocol import CallToolResult, Method
from verve.modules.identity.schemas import Persona

TURN_SECONDS: Final = 15.0
CRASH_SECONDS: Final = 15.0
LEAVE_BY_REF: Final = "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref = %s"
MCP_ACTIONS: Final = (
    "SELECT id, status FROM ai.mcp_actions WHERE tool = 'request_leave' ORDER BY created_at"
)
LEAVE_OF_MCP: Final = "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref LIKE %s"


def api_settings(
    make_settings: SettingsMaker, company: Database, anchor: date, secret: str, **extra: Any
) -> Settings:
    """The settings of one API process; every process of the test signs with the same secret."""
    return make_settings(
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        database_url=company.app_url,
        llm_mode=LlmMode.FAKE,
        jwt_secret=SecretStr(secret),
        **extra,
    )


def crashed(exc: BaseException) -> bool:
    """Whether `exc` is the injected crash, as it is or inside a group."""
    if isinstance(exc, SimulatedCrash):
        return True
    return isinstance(exc, BaseExceptionGroup) and exc.subgroup(SimulatedCrash) is not None


async def test_a_chat_approval_whose_api_died_after_the_commit_runs_once(
    make_settings: SettingsMaker, run_app: AppRunner, company: Database, anchor: date
) -> None:
    secret = secrets.token_urlsafe(32)
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    leases = FrozenClock(LEASE_START)
    dying = create_app(
        api_settings(
            make_settings,
            company,
            anchor,
            secret,
            agent_faults="crash_after_commit:request_leave",
        ),
        lease_clock=leases,
    )
    signed_in = bearer(dying, priya)

    async with run_app(dying) as client:
        run_id = await start_turn(client, signed_in, J7_MESSAGE)
        waiting = await wait_for_run(client, signed_in, run_id, within_seconds=TURN_SECONDS)
        ((action_id, _),) = actions_of(company, uuid.UUID(run_id))
        decided = await client.post(
            f"/api/v1/copilot/runs/{run_id}/decisions",
            json={
                "decisions": [
                    {
                        "action_id": str(action_id),
                        "decision": "approve",
                        "preview_sha256": preview_digest(company, action_id),
                    }
                ]
            },
            headers=signed_in,
        )
        supervisor = dying.state.copilot.supervisor
        await until(lambda: supervisor.crashed is not None, CRASH_SECONDS)
    ref = f"{run_id}:{action_id}"
    at_crash = (
        status_of(company, uuid.UUID(run_id)),
        actions_of(company, uuid.UUID(run_id)),
        fetch_all(company.owner_url, LEAVE_BY_REF, (ref,)),
    )

    # The next process starts once real time has moved past the lease.
    leases.advance(runs.LEASE + timedelta(seconds=1))
    restarted = create_app(api_settings(make_settings, company, anchor, secret), lease_clock=leases)
    async with run_app(restarted) as client:
        recovered = status_of(company, uuid.UUID(run_id))
        resumed = await client.post(
            f"/api/v1/copilot/runs/{run_id}/resume", headers=bearer(restarted, priya)
        )
        assert (recovered, resumed.status_code) == (RunStatus.INTERRUPTED, 202), resumed.text
        ended = await wait_for_run(
            client, bearer(restarted, priya), run_id, within_seconds=TURN_SECONDS
        )

    assert waiting["status"] == "waiting_approval"
    assert decided.status_code == 200, decided.text
    assert isinstance(supervisor.crashed, SimulatedCrash)
    assert at_crash == (RunStatus.RUNNING, [(action_id, ActionStatus.EXECUTED)], [(1,)])
    assert (ended["status"], ended["outcome"]) == ("completed", "executed")
    assert actions_of(company, uuid.UUID(run_id)) == [(action_id, ActionStatus.EXECUTED)]
    assert fetch_all(company.owner_url, LEAVE_BY_REF, (ref,)) == [(1,)]
    executed = [
        data for _, kind, data in events_of(company, uuid.UUID(run_id)) if kind == "action.executed"
    ]
    assert len(executed) == 1
    assert executed[0]["ok"] is True


async def test_an_mcp_confirmation_whose_api_died_after_the_commit_runs_once(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    company: Database,
    anchor: date,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = secrets.token_urlsafe(32)
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    dying = create_app(api_settings(make_settings, company, anchor, secret))
    carry_out: Callable[..., Awaitable[Any]] = vars(confirm)["_execute"]

    async def commit_then_die(*args: Any, **kwargs: Any) -> Any:
        await carry_out(*args, **kwargs)
        raise SimulatedCrash("The API stopped right after the change committed.")

    async with run_app(dying) as client:
        token, _ = await create_token(client, bearer(dying, priya), scopes=READ_WRITE)
        async with McpClient(dying, token, elicitation=True) as mcp:
            form = asked(await mcp.call_tool("request_leave", CASUAL))
            confirmation: dict[str, Any] = {
                "name": "request_leave",
                "arguments": CASUAL,
                "inputResponses": {
                    key: approve()(request).wire() for key, request in form.input_requests.items()
                },
                "requestState": form.request_state,
            }
            monkeypatch.setattr(confirm, "_execute", commit_then_die)
            try:
                await mcp.request(Method.TOOLS_CALL, confirmation)
            except BaseException as exc:  # noqa: BLE001 - the crash, checked below
                lost: BaseException | None = exc
            else:
                lost = None
            monkeypatch.undo()
    ((action_id, at_crash),) = fetch_all(company.owner_url, MCP_ACTIONS)
    leave_of_action = (f"%:{action_id}",)
    made_at_crash = fetch_all(company.owner_url, LEAVE_OF_MCP, leave_of_action)

    restarted = create_app(api_settings(make_settings, company, anchor, secret))
    async with run_app(restarted), McpClient(restarted, token, elicitation=True) as mcp:
        again = CallToolResult.model_validate(await mcp.request(Method.TOOLS_CALL, confirmation))

    assert lost is not None
    assert crashed(lost)
    assert at_crash == "executed"
    assert made_at_crash == [(1,)]
    assert not again.is_error
    assert again.structured_content is not None
    assert again.structured_content["status"] == "executed"
    assert fetch_all(company.owner_url, MCP_ACTIONS) == [(action_id, "executed")]
    assert fetch_all(company.owner_url, LEAVE_OF_MCP, leave_of_action) == [(1,)]
