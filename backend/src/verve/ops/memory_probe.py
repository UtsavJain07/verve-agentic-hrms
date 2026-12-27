"""The memory probe: the API, an ingestion and a few answers in one process, and its peak memory.

`verve probe memory` measures what the single-process demo will hold: the API, the ingestion job
and the parser's child process together. It reports the peak resident memory of the process and
of its largest child, and of its control group when the system says; CI runs it in the API image
under a 512 MiB limit, and it fails when the process and its child together pass 450 MiB, when a
question goes unanswered, when the assistant's turn does not end with its action carried out or
when Ask your data does not answer.

The probe talks to the API in its own process: Meera uploads the policy, the ingestion job reads
it right there, Meera publishes it, and Priya asks each question and reads the answer's stream to
its end. Then Priya asks Vera for casual leave, approves the request Vera proposes, and waits for
the run to file it. Then Meera asks Ask your data about attrition, which drafts SQL, validates it
and runs it on the analytics views. Last, Priya connects an editor over MCP: they create a token,
and Verve's own MCP client discovers the server, lists its tools, reads their balances and asks for
the Monday and Tuesday after the assistant's leave, accepting and approving the confirmation form.
That session calls no model. The other model calls are answered from the recordings
(`LLM_MODE=replay`).
"""

import asyncio
import json
import resource
import sys
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Final

import httpx
from fastapi import FastAPI
from sqlalchemy import text

from verve.core.broker import MemoryBroker
from verve.core.config import LlmMode, Settings
from verve.core.context import system_context
from verve.core.db import transaction
from verve.jobs.deps import JobDeps
from verve.main import API_PREFIX, create_app
from verve.mcp.client import McpClient, McpClientError
from verve.mcp.protocol import CallToolResult, ElicitAction, ElicitRequest, ElicitResult
from verve.modules.knowledge import ingest

MEMORY_LIMIT_MIB: Final = 450
MIB: Final = 1024 * 1024
CGROUP_PEAK: Final = Path("/sys/fs/cgroup/memory.peak")
# `ru_maxrss` is in bytes on macOS and in kibibytes on Linux.
MAX_RSS_UNIT: Final = 1 if sys.platform == "darwin" else 1024
PROBE_HOST: Final = "http://probe"
POLICY_TITLE: Final = "Memory probe policy"
# The upload event names the version it is about.
UPLOAD_EVENT: Final = text(
    "SELECT id FROM app.domain_events WHERE topic = 'document.uploaded' "
    "AND payload ->> 'version_id' = :version ORDER BY occurred_at DESC LIMIT 1"
)
ANSWER_COMPLETED: Final = "answer.completed"
# The assistant's turn: a request for leave that ends in an action to approve.
COPILOT_MESSAGE: Final = "apply casual leave next Thu\u2013Fri"
# Where a run stops on its own: waiting for a decision, or ended.
RUN_STOPPED: Final = frozenset(
    {"waiting_approval", "completed", "failed", "cancelled", "interrupted"}
)
RUN_POLL_SECONDS: Final = 0.25
RUN_WAIT_SECONDS: Final = 120.0
COPILOT_EXECUTED: Final = "executed"
# Ask your data: the question Meera asks in the browser tests, and how an answer that ran ends.
ANALYTICS_QUESTION: Final = "Attrition by department, last two quarters"
ANALYTICS_ANSWERED: Final = "answered"
# The MCP session: Priya's token, the tools it uses, and how a confirmed change ends.
MCP_TOKEN: Final = {"name": "Memory probe", "scopes": ["hr.read", "hr.write"], "expires_in_days": 7}
MCP_TOOLS: Final = frozenset({"get_leave_balances", "request_leave"})
MCP_LEAVE_TYPE: Final = "CL"
MCP_REASON: Final = "Memory probe leave"
MCP_EXECUTED: Final = "executed"
MONDAY: Final = 0


class ProbeError(RuntimeError):
    """A step of the probe failed; the message says which, never what a file holds."""


@dataclass(frozen=True, slots=True)
class MemoryReport:
    """What the probe measured and did.

    Attributes:
        peak_rss_mib: The peak resident memory of this process.
        children_peak_rss_mib: The peak resident memory of its largest child process.
        cgroup_peak_mib: The peak of the control group, where the system reports one.
        questions: How many questions there were to ask.
        answers_completed: How many answers came to their end.
        answers_abstained: How many of them were the abstention.
        chunks: How many passages the policy became.
        copilot_outcome: How the assistant's turn ended (`executed` when its action was carried
            out), or `None` when it failed or was cancelled.
        analytics_status: How the Ask your data question ended (`answered` when its SQL ran).
        mcp_status: How the leave asked for over MCP ended (`executed` when it was filed), or
            `None` when the call failed or still asked for input.
    """

    peak_rss_mib: float
    children_peak_rss_mib: float
    cgroup_peak_mib: float | None
    questions: int
    answers_completed: int
    answers_abstained: int
    chunks: int
    copilot_outcome: str | None
    analytics_status: str
    mcp_status: str | None

    @property
    def ok(self) -> bool:
        """Whether every step succeeded, within the memory limit."""
        within = self.peak_rss_mib + self.children_peak_rss_mib <= MEMORY_LIMIT_MIB
        answered = self.questions > 0 and self.answers_completed == self.questions
        acted = self.copilot_outcome == COPILOT_EXECUTED
        connected = self.mcp_status == MCP_EXECUTED
        return (
            within
            and answered
            and acted
            and connected
            and self.analytics_status == ANALYTICS_ANSWERED
        )

    def as_dict(self) -> dict[str, Any]:
        """Return the report as JSON-ready values."""
        return {
            "peak_rss_mib": self.peak_rss_mib,
            "children_peak_rss_mib": self.children_peak_rss_mib,
            "cgroup_peak_mib": self.cgroup_peak_mib,
            "questions": self.questions,
            "answers_completed": self.answers_completed,
            "answers_abstained": self.answers_abstained,
            "chunks": self.chunks,
            "copilot_outcome": self.copilot_outcome,
            "analytics_status": self.analytics_status,
            "mcp_status": self.mcp_status,
            "limit_mib": MEMORY_LIMIT_MIB,
            "ok": self.ok,
        }


async def run_probe(
    settings: Settings, *, document: Path, questions: Path, record: bool = False
) -> MemoryReport:
    """Ingest a policy and answer questions in this process, then report its peak memory.

    Args:
        settings: The API's settings (replayed recordings, the anchor date, the database).
        document: The policy to upload and ingest.
        questions: The questions to ask, as JSON.
        record: Whether model calls that are not recorded yet are recorded.

    Returns:
        The report.

    Raises:
        ValueError: If the questions file holds no list of questions.
        OSError: If a file cannot be read.
        ProbeError: If a step failed: the upload, the ingestion, publishing, a question, the
            assistant's turn, Ask your data or the MCP session.
    """
    asked = await asyncio.to_thread(load_questions, questions)
    policy = await asyncio.to_thread(document.read_bytes)
    if record:
        settings = settings.model_copy(update={"llm_mode": LlmMode.REPLAY_OR_RECORD})
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=PROBE_HOST) as client:
            meera = await sign_in(client, "meera")
            version_id = await upload(client, meera, document.name, policy)
            await ingest_in_process(app, version_id)
            chunks = await publish(client, meera, version_id)
            priya = await sign_in(client, "priya")
            outcomes = [await ask(client, priya, question) for question in asked]
            copilot_outcome, leave_end = await copilot_turn(client, priya)
            analytics_status = await ask_data(client, meera)
            first_day = monday_after(leave_end or app.state.clock.today())
            mcp_status = await mcp_session(app, client, priya, first_day)
    return MemoryReport(
        peak_rss_mib=peak_rss_mib(resource.RUSAGE_SELF),
        children_peak_rss_mib=peak_rss_mib(resource.RUSAGE_CHILDREN),
        cgroup_peak_mib=cgroup_peak_mib(),
        questions=len(asked),
        answers_completed=sum(1 for outcome in outcomes if outcome is not None),
        answers_abstained=sum(1 for outcome in outcomes if outcome is True),
        chunks=chunks,
        copilot_outcome=copilot_outcome,
        analytics_status=analytics_status,
        mcp_status=mcp_status,
    )


async def sign_in(client: httpx.AsyncClient, persona: str) -> dict[str, str]:
    """Sign in as a demo persona and return the headers that carry the session."""
    response = await client.post(f"{API_PREFIX}/auth/persona", json={"persona": persona})
    _expect(response, "persona sign-in")
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def upload(
    client: httpx.AsyncClient, headers: dict[str, str], filename: str, policy: bytes
) -> uuid.UUID:
    """Upload the policy as a new document and return its first version's id."""
    response = await client.post(
        f"{API_PREFIX}/knowledge/documents",
        headers=headers | {"Idempotency-Key": uuid.uuid4().hex},
        data={"title": POLICY_TITLE, "category": "general"},
        files={"file": (filename, policy)},
    )
    _expect(response, "upload")
    versions = response.json()["versions"]
    return uuid.UUID(versions[0]["id"])


async def ingest_in_process(app: FastAPI, version_id: uuid.UUID) -> None:
    """Run the ingestion job for the upload in this process, as the worker would."""
    deps = JobDeps(
        sessions=app.state.sessions,
        broker=MemoryBroker(),
        clock=app.state.clock,
        payroll_rules=app.state.payroll_rules,
        gateway=app.state.gateway,
    )
    async with transaction(deps.sessions, system_context("memory_probe")) as session:
        event_id = (await session.execute(UPLOAD_EVENT, {"version": str(version_id)})).scalar()
    if event_id is None:
        raise ProbeError("The upload left no event to ingest.")
    await ingest.run(deps, event_id)
    # Passages that the job could not embed at once wait for the periodic embedding job.
    await ingest.embed_pending(deps, deps.clock.now())


async def publish(client: httpx.AsyncClient, headers: dict[str, str], version_id: uuid.UUID) -> int:
    """Publish the ingested version and return how many passages it has."""
    response = await client.get(f"{API_PREFIX}/knowledge/versions/{version_id}", headers=headers)
    _expect(response, "reading the version")
    version = response.json()
    response = await client.post(
        f"{API_PREFIX}/knowledge/versions/{version_id}/publish",
        headers=headers | {"If-Match": f'"{version["version"]}"'},
    )
    _expect(response, "publishing")
    return int(response.json()["chunk_count"])


async def ask(client: httpx.AsyncClient, headers: dict[str, str], question: str) -> bool | None:
    """Ask one question and read its stream to the end.

    Returns:
        Whether the answer was the abstention, or `None` when the stream ended without
        `answer.completed`.
    """
    response = await client.post(
        f"{API_PREFIX}/knowledge/ask", headers=headers, json={"question": question}
    )
    _expect(response, "asking")
    for event, data in server_sent_events(response.text):
        if event == ANSWER_COMPLETED:
            return bool(json.loads(data)["abstained"])
    return None


async def copilot_turn(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> tuple[str | None, date | None]:
    """Ask the assistant for leave, approve what it proposes, and return how the run ended.

    A run's stream stays open while it waits for a decision, and the probe's in-process
    transport hands over a response only once it has ended, so the probe follows the run by
    reading it instead.

    Returns:
        The run's outcome once it completed (`None` when it failed or was cancelled), and the last
        day of the leave it proposed, when it proposed one.
    """
    response = await client.post(
        f"{API_PREFIX}/copilot/threads",
        headers=headers | {"Idempotency-Key": uuid.uuid4().hex},
        json={"message": COPILOT_MESSAGE},
    )
    _expect(response, "copilot turn")
    run_id = response.json()["run"]["id"]
    run = await stopped_run(client, headers, run_id)
    if run["status"] == "waiting_approval":
        decisions = [
            {
                "action_id": card["id"],
                "decision": "approve",
                "preview_sha256": card["preview_sha256"],
            }
            for card in run["actions"]
            if card["status"] == "proposed"
        ]
        response = await client.post(
            f"{API_PREFIX}/copilot/runs/{run_id}/decisions",
            headers=headers,
            json={"decisions": decisions},
        )
        _expect(response, "approval")
        run = await stopped_run(client, headers, run_id)
    outcome = run["outcome"] if run["status"] == "completed" else None
    return outcome, leave_end(run["actions"])


async def ask_data(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    """Ask Ask your data its question and return how it ended (`answered` when its SQL ran)."""
    response = await client.post(
        f"{API_PREFIX}/analytics/questions", headers=headers, json={"question": ANALYTICS_QUESTION}
    )
    _expect(response, "Ask your data question")
    return str(response.json()["status"])


async def mcp_session(
    app: FastAPI, client: httpx.AsyncClient, headers: dict[str, str], first_day: date
) -> str | None:
    """Connect over MCP as the signed-in person and ask for two days of leave from `first_day`.

    The token is created through the API and never written down; the confirmation form is
    accepted with an approval, as the person would in their editor.

    Returns:
        The change's status (`executed` when the leave was filed), or `None` when the call
        failed or still asked for input.

    Raises:
        ProbeError: If the token was refused, the server answered with an error or the tools the
            session needs are not offered.
    """
    response = await client.post(f"{API_PREFIX}/me/tokens", headers=headers, json=MCP_TOKEN)
    _expect(response, "token creation")
    token = str(response.json()["token"])
    leave = {
        "leave_type": MCP_LEAVE_TYPE,
        "start_date": first_day.isoformat(),
        "end_date": (first_day + timedelta(days=1)).isoformat(),
        "reason": MCP_REASON,
    }
    try:
        async with McpClient(app, token, elicitation=True) as mcp:
            await mcp.discover()
            offered = {tool.name for tool in (await mcp.list_tools()).tools}
            if not MCP_TOOLS.issubset(offered):
                raise ProbeError("The probe's MCP session was not offered the leave tools.")
            await mcp.call_tool("get_leave_balances", {})
            result = await mcp.call_tool("request_leave", leave, answer=approve_in_form)
    except McpClientError as error:
        raise ProbeError(f"The probe's MCP session failed with code {error.code}.") from None
    if not isinstance(result, CallToolResult) or result.is_error:
        return None
    report = result.structured_content
    return str(report["status"]) if isinstance(report, dict) and "status" in report else None


def approve_in_form(_: ElicitRequest) -> ElicitResult:
    """The person's answer to a confirmation form: accept it, and approve."""
    return ElicitResult(action=ElicitAction.ACCEPT, content={"decision": "approve"})


def leave_end(actions: list[dict[str, Any]]) -> date | None:
    """Return the last day of the leave a run proposed, or `None` when it proposed none."""
    for card in actions:
        end = (card.get("args") or {}).get("end_date")
        if card.get("tool") == "request_leave" and isinstance(end, str):
            return date.fromisoformat(end)
    return None


def monday_after(day: date) -> date:
    """Return the first Monday after `day`."""
    return day + timedelta(days=(MONDAY - day.weekday() - 1) % 7 + 1)


async def stopped_run(
    client: httpx.AsyncClient, headers: dict[str, str], run_id: str
) -> dict[str, Any]:
    """Read a run until it waits for a decision or has ended.

    Raises:
        ProbeError: If it is still going after `RUN_WAIT_SECONDS`.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + RUN_WAIT_SECONDS
    while True:
        response = await client.get(f"{API_PREFIX}/copilot/runs/{run_id}", headers=headers)
        _expect(response, "reading the run")
        run: dict[str, Any] = response.json()
        if run["status"] in RUN_STOPPED:
            return run
        if loop.time() > deadline:
            raise ProbeError("The probe's copilot run did not stop in time.")
        await asyncio.sleep(RUN_POLL_SECONDS)


def server_sent_events(body: str) -> list[tuple[str, str]]:
    """Split an event stream into (event, data) pairs; comments such as pings are skipped."""
    events = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        name, data = "message", []
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data.append(line.removeprefix("data:").removeprefix(" "))
        if data:
            events.append((name, "\n".join(data)))
    return events


def _expect(response: httpx.Response, step: str) -> None:
    """Fail the probe with the step and the status when the API refused it."""
    if response.is_error:
        raise ProbeError(f"The probe's {step} failed with HTTP {response.status_code}.")


def load_questions(path: Path) -> list[str]:
    """Read a JSON list of questions: strings, or objects with a `question`.

    Raises:
        ValueError: If the file holds anything else, or no question.
    """
    value = json.loads(path.read_text(encoding="utf-8"))
    items = value if isinstance(value, list) else []
    questions = [item.get("question") if isinstance(item, dict) else item for item in items]
    if not questions or not all(isinstance(text, str) and text.strip() for text in questions):
        raise ValueError(f"{path.name} must hold a JSON list of questions.")
    return [str(text) for text in questions]


def peak_rss_mib(who: int) -> float:
    """Return the peak resident memory of this process or of its largest child, in MiB."""
    return round(resource.getrusage(who).ru_maxrss * MAX_RSS_UNIT / MIB, 1)


def cgroup_peak_mib(path: Path = CGROUP_PEAK) -> float | None:
    """Return the control group's peak memory in MiB, or `None` where the system tells none."""
    try:
        return round(int(path.read_text(encoding="ascii").strip()) / MIB, 1)
    except (OSError, ValueError):
        return None
