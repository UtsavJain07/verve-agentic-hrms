"""The memory probe: the API, an ingestion and a few answers in one process, and its peak memory.

`verve probe memory` measures what the single-process demo will hold: the API, the ingestion job
and the parser's child process together. It reports the peak resident memory of the process and
of its largest child, and of its control group when the system says; CI runs it in the API image
under a 512 MiB limit, and it fails when the process and its child together pass 450 MiB or when a
question goes unanswered.

The probe talks to the API in its own process: Meera uploads the policy, the ingestion job reads
it right there, Meera publishes it, and Priya asks each question and reads the answer's stream to
its end. Model calls are answered from the recordings (`LLM_MODE=replay`).
"""

import asyncio
import json
import resource
import sys
import uuid
from dataclasses import dataclass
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
    """

    peak_rss_mib: float
    children_peak_rss_mib: float
    cgroup_peak_mib: float | None
    questions: int
    answers_completed: int
    answers_abstained: int
    chunks: int

    @property
    def ok(self) -> bool:
        """Whether every question was answered within the memory limit."""
        within = self.peak_rss_mib + self.children_peak_rss_mib <= MEMORY_LIMIT_MIB
        answered = self.questions > 0 and self.answers_completed == self.questions
        return within and answered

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
        ProbeError: If a step failed: the upload, the ingestion, publishing or a question.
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
    return MemoryReport(
        peak_rss_mib=peak_rss_mib(resource.RUSAGE_SELF),
        children_peak_rss_mib=peak_rss_mib(resource.RUSAGE_CHILDREN),
        cgroup_peak_mib=cgroup_peak_mib(),
        questions=len(asked),
        answers_completed=sum(1 for outcome in outcomes if outcome is not None),
        answers_abstained=sum(1 for outcome in outcomes if outcome is True),
        chunks=chunks,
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
