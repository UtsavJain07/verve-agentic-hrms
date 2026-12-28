"""Every chat call answered 429 (`LLM_FAULTS=chat:429`): the assistant degrades, reads do not.

The API runs on a real socket in `fake` mode with the fault in its settings, so the gateway it
builds itself acts the fault out. First twenty clients send 200 reads over 20 s with no model
traffic, for the reads' usual p95. Then the same reads run while ten assistant turns and two
policy questions are asked: every turn ends degraded within 15 s (the keyword rules of
`ai/copilot/degraded.py`), each policy answer ends flagged as degraded, every chat call in the
ledger failed at once as rate limited, and the reads have no 5xx and a p95 within twice the
usual one.
"""

import asyncio
import json
import time
from datetime import date
from typing import Final

import httpx

from testkit import LogCapture, SettingsMaker, bearer
from testkit.chaos import (
    LoadReport,
    crud_requests,
    run_load,
    serving_in_thread,
    start_turn,
    wait_for_run,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.core.config import AppProfile, LlmMode
from verve.main import create_app
from verve.modules.identity.schemas import Persona

CLIENTS: Final = 20
READS: Final = 200
LOAD_SECONDS: Final = 20.0
TURN_SECONDS: Final = 15.0
TURN_GAP_SECONDS: Final = 1.5
CHAT_CALLS: Final = (
    "SELECT status, error_class, count(*) FROM ai.llm_calls "
    "WHERE operation IN ('chat', 'stream', 'structured') GROUP BY status, error_class"
)
# A call that fails over every model on an injected 429 takes milliseconds, never a wait.
CHAT_CALL_MS: Final = 2000
SLOWEST_CHAT_CALL: Final = (
    "SELECT coalesce(max(latency_ms), 0) FROM ai.llm_calls "
    "WHERE operation IN ('chat', 'stream', 'structured')"
)
# Room for a busy machine's timer noise on a p95 of a few tens of milliseconds.
P95_SLACK_SECONDS: Final = 0.025
MESSAGES: Final = (
    (Persona.PRIYA, "How many days of earned leave can I carry forward?"),
    (Persona.ARJUN, "Show my leave balance"),
    (Persona.ROHAN, "What is the notice period in the policy?"),
    (Persona.KABIR, "Who joined the team this month?"),
    (Persona.MEERA, "Show the open positions"),
    (Persona.PRIYA, "Apply for casual leave next Monday"),
    (Persona.ARJUN, "What does the travel policy say about hotels?"),
    (Persona.ROHAN, "Show my latest payslip"),
    (Persona.KABIR, "How many approvals are waiting for me?"),
    (Persona.MEERA, "Hello"),
)
QUESTIONS: Final = (
    (Persona.PRIYA, "How many days of earned leave can I carry forward to the next year?"),
    (Persona.ARJUN, "How many days of earned leave can I carry forward?"),
)


async def ask_policy(http: httpx.AsyncClient, headers: dict[str, str], question: str) -> dict:
    """Ask a policy question over HTTP and return the stream's last event, `answer.completed`."""
    response = await http.post(
        "/api/v1/knowledge/ask", json={"question": question}, headers=headers
    )
    assert response.status_code == 200, response.text
    events = [
        json.loads(line.removeprefix("data:").strip())
        for line in response.text.splitlines()
        if line.startswith("data:")
    ]
    last: dict = events[-1]
    return last


async def timed_turn(
    http: httpx.AsyncClient, headers: dict[str, str], message: str, delay: float
) -> tuple[dict[str, object], float]:
    """Start a turn after `delay` seconds; return the run as it settled and how long it took."""
    await asyncio.sleep(delay)
    started = time.perf_counter()
    run_id = await start_turn(http, headers, message)
    run = await wait_for_run(http, headers, run_id, within_seconds=TURN_SECONDS)
    return run, time.perf_counter() - started


async def test_with_every_model_call_429_turns_degrade_and_reads_stay_fast(
    make_settings: SettingsMaker, company: Database, logs: LogCapture, anchor: date
) -> None:
    settings = make_settings(
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        database_url=company.app_url,
        llm_mode=LlmMode.FAKE,
        llm_faults="chat:429",
    )
    app = create_app(settings)
    logs.start()
    people = persona_principals(company.owner_url)
    headers = {persona: bearer(app, principal) for persona, principal in people.items()}
    signed_in = [
        (headers[persona], people[persona].employee_id)
        for persona in (Persona.PRIYA, Persona.ARJUN, Persona.ROHAN)
    ]
    reads = crud_requests(signed_in, READS)

    with serving_in_thread(app) as served:
        usual = await run_load(served.base_url, reads, clients=CLIENTS, spread_seconds=LOAD_SECONDS)
        async with httpx.AsyncClient(base_url=served.base_url, timeout=60) as http:
            load = asyncio.create_task(
                run_load(served.base_url, reads, clients=CLIENTS, spread_seconds=LOAD_SECONDS)
            )
            settled = await asyncio.gather(
                *(
                    timed_turn(http, headers[persona], message, index * TURN_GAP_SECONDS)
                    for index, (persona, message) in enumerate(MESSAGES)
                ),
                return_exceptions=True,
            )
            answers = [
                await ask_policy(http, headers[persona], question)
                for persona, question in QUESTIONS
            ]
            faulted: LoadReport = await load

    # Every turn ended degraded, each within 15 s.
    turns = [turn for turn in settled if not isinstance(turn, BaseException)]
    assert len(turns) == len(MESSAGES), settled
    assert [(run["status"], run["outcome"]) for run, _ in turns] == [
        ("completed", "degraded")
    ] * len(MESSAGES)
    assert max(seconds for _, seconds in turns) < TURN_SECONDS
    # Each policy answer ended, flagged as degraded, with no model having written it.
    assert [answer["type"] for answer in answers] == ["answer.completed"] * len(QUESTIONS)
    ends = [
        (answer["degraded"], answer["model"], answer["abstained"], answer["abstain_reason"])
        for answer in answers
    ]
    assert all(degraded and model is None for degraded, model, _, _ in ends), ends
    # Every chat call failed at once as rate limited: the fault reached each one.
    chats = {
        (status, error): count for status, error, count in fetch_all(company.owner_url, CHAT_CALLS)
    }
    assert chats
    assert set(chats) <= {("error", "rate_limited"), ("error", "quota_exhausted")}, chats
    [(slowest,)] = fetch_all(company.owner_url, SLOWEST_CHAT_CALL)
    assert slowest < CHAT_CALL_MS
    # The reads: no 5xx, and a p95 within twice the usual one.
    assert usual.server_errors == []
    assert faulted.server_errors == []
    assert faulted.statuses() == {200: READS}
    assert faulted.p95() <= 2 * usual.p95() + P95_SLACK_SECONDS, (usual.p95(), faulted.p95())
