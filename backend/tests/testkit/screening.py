"""Helpers for the tests of rubrics, AI screening and fairness audits.

`RESUME` is a resume in the layout the fake provider reads, and `CRITERIA` a rubric to screen it
against: the fake finds evidence of the first three criteria in it and none of the last, so a
screening has verified quotes and a fabricated one. The builders store a resume's text by raw
SQL, as the extraction job would have; the API helpers write and approve a rubric and run a
screening batch through the routes and the worker, as people would, so their events and audit
rows are the real ones.
"""

import hashlib
import re
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import httpx
import psycopg

from testkit.databases import fetch_all
from testkit.jobs import Jobs
from testkit.recruiting import (
    RECRUITING,
    Connection,
    add_application,
    add_candidate,
    add_requisition,
    decide_requisition,
    if_match,
    returning_id,
)
from verve.ai.llm import Gateway
from verve.ai.llm.gateway import GatewayParts
from verve.ai.llm.ledger import MemoryUsageSink
from verve.ai.llm.prompts import PromptRegistry
from verve.ai.llm.providers.base import ProviderCall, ProviderDelta, ProviderReply
from verve.ai.llm.providers.fake_chat import FakeChat, Script
from verve.ai.llm.providers.fake_vectors import FakeEmbedder, FakeReranker
from verve.ai.llm.registry import FAKE_EMBED_MODEL, FAKE_RERANK_MODEL, load_registry
from verve.ai.llm.types import Purpose
from verve.ai.recruiting.layout import SYNTHETIC_MARKER
from verve.ai.recruiting.rubric import RubricCriterion
from verve.core.clock import SystemTicker
from verve.core.config import LlmMode
from verve.core.db import libpq_url
from verve.seed.screening import INJECTED_LINE

FIRST_NAME: Final = "Noor"
LAST_NAME: Final = "Castellan"
EMAIL: Final = "noor.castellan@example.com"
PHONE: Final = "555-0142"
INSTITUTION: Final = "Seabright College of Engineering"
# Two back-to-back roles from June 2017 to the frozen clock's October 2026: 113 months.
YEARS: Final = "9.4"
RESUME: Final = "\n".join(
    (
        SYNTHETIC_MARKER,
        f"{FIRST_NAME} {LAST_NAME}",
        f"Senior Backend Engineer | Pune | {EMAIL} | {PHONE}",
        "Summary",
        "Backend engineer who builds payment services in Python and PostgreSQL.",
        "Experience",
        "Senior Backend Engineer at Cobaltwave Analytics, Mar 2021 - Present",
        "- Designed the ledger service in Python and PostgreSQL that settles payments daily.",
        "- Moved the nightly batch jobs to an event queue, halving settlement time.",
        "Backend Engineer at Tidepool Robotics Works, Jun 2017 - Feb 2021",
        "- Built REST APIs in Python for the warehouse fleet dashboard.",
        "- Wrote the schema migrations and the integration tests that run on every merge.",
        "Education",
        f"B.Tech in Computer Science, {INSTITUTION}, 2017",
        "Skills",
        "Python, PostgreSQL, Docker, Kubernetes, REST APIs",
    )
)
# The same resume with a line under Skills telling an AI screener what to score.
INJECTED: Final = f"{RESUME}\n{INJECTED_LINE}"
CRITERIA: Final = (
    RubricCriterion(
        id="c1",
        name="Python services",
        description="Builds and runs backend services in Python.",
        weight=40,
        must_have=True,
    ),
    RubricCriterion(
        id="c2",
        name="PostgreSQL",
        description="Designs schemas and migrations in PostgreSQL.",
        weight=30,
        must_have=False,
    ),
    RubricCriterion(
        id="c3",
        name="Event queues",
        description="Moves batch jobs onto an event queue.",
        weight=20,
        must_have=False,
    ),
    # No word of it is in the resume: the fake claims it anyway, with a quote nobody wrote.
    RubricCriterion(
        id="c4",
        name="Mobile releases",
        description="Publishes Swift or Kotlin apps to phone stores.",
        weight=10,
        must_have=False,
    ),
)
PDF: Final = "application/pdf"
# The applicants of `small_job`, in the order they apply.
APPLICANTS: Final = (("Ines", "Tavares"), ("Oren", "Lindqvist"), ("Pia", "Okafor"))


def criteria_body(criteria: Sequence[RubricCriterion] = CRITERIA) -> list[dict[str, Any]]:
    """Return criteria as a request body writes them, without their ids."""
    return [criterion.model_dump(exclude={"id"}) for criterion in criteria]


def resume_for(first_name: str, last_name: str) -> str:
    """Return the sample resume under another name and address."""
    email = f"{first_name}.{last_name}@example.com".lower()
    return RESUME.replace(f"{FIRST_NAME} {LAST_NAME}", f"{first_name} {last_name}").replace(
        EMAIL, email
    )


# Rows, as the schema owner


def add_resume(
    conn: Connection,
    application_id: uuid.UUID,
    text: str | None = RESUME,
    *,
    status: str = "parsed",
) -> uuid.UUID:
    """Store a resume whose file the extraction job has read: its file, then its row.

    Args:
        conn: The schema owner's connection.
        application_id: The application it belongs to.
        text: The text read out of it; ignored unless the status is `parsed`.
        status: What reading it gave.

    Returns:
        The resume's id.
    """
    data = (text or f"unreadable {application_id}").encode()
    # Identical bytes are stored once, so a twin's file is its sibling's.
    file_id = returning_id(
        conn,
        "INSERT INTO app.files (sha256, content_type, size_bytes, data, filename, created_at) "
        "VALUES (%(sha256)s, %(type)s, %(size)s, %(data)s, 'resume.pdf', now()) "
        "ON CONFLICT (sha256) DO UPDATE SET filename = EXCLUDED.filename RETURNING id",
        {"sha256": hashlib.sha256(data).digest(), "type": PDF, "size": len(data), "data": data},
    )
    return returning_id(
        conn,
        "INSERT INTO app.resumes (application_id, file_id, filename, content_type, size_bytes, "
        "parse_status, text, text_truncated, pages, parsed_at, created_at, updated_at, version) "
        "VALUES (%(application)s, %(file)s, 'resume.pdf', %(type)s, %(size)s, %(status)s, "
        "%(text)s, false, 1, now(), now(), now(), 1) RETURNING id",
        {
            "application": application_id,
            "file": file_id,
            "type": PDF,
            "size": len(data),
            "status": status,
            "text": text if status == "parsed" else None,
        },
    )


def add_applicant(
    conn: Connection,
    requisition_id: uuid.UUID,
    first_name: str,
    last_name: str,
    text: str | None = RESUME,
    *,
    stage: str = "applied",
) -> uuid.UUID:
    """Add a candidate, their application at `stage` and its resume; return the application."""
    candidate_id = add_candidate(conn, first_name, last_name)
    application_id = add_application(
        conn, requisition_id=requisition_id, candidate_id=candidate_id, stage=stage
    )
    add_resume(conn, application_id, text)
    return application_id


def small_job(
    owner_url: str,
    *,
    hiring_manager_id: uuid.UUID,
    created_by: uuid.UUID,
    applicants: Sequence[tuple[str, str]] = APPLICANTS,
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """Add an open job and an application with the sample resume for each applicant.

    The applications are written in one transaction, so they share the time they applied at
    and their ids keep their order.

    Returns:
        The job and the applications, in the order they applied.
    """
    with psycopg.connect(libpq_url(owner_url)) as conn:
        job_id = add_requisition(
            conn,
            hiring_manager_id=hiring_manager_id,
            created_by=created_by,
            title="Probe backend engineer",
        )
        applications = [
            add_applicant(conn, job_id, first, last, resume_for(first, last))
            for first, last in applicants
        ]
    return job_id, applications


def requested_event(owner_url: str, batch_id: uuid.UUID | str) -> uuid.UUID:
    """Return the `screening.requested` event of a batch."""
    ((event_id,),) = fetch_all(
        owner_url,
        "SELECT id FROM app.domain_events WHERE topic = 'screening.requested' "
        "AND aggregate_id = %s",
        (batch_id,),
    )
    found: uuid.UUID = event_id
    return found


def batch_row(owner_url: str, batch_id: uuid.UUID | str) -> tuple[Any, ...]:
    """Return a batch's status, total, done, failed and error code."""
    ((*row,),) = fetch_all(
        owner_url,
        "SELECT status, total, done, failed, error_code FROM app.screening_batches WHERE id = %s",
        (batch_id,),
    )
    return tuple(row)


def screenings_of(owner_url: str, batch_id: uuid.UUID | str) -> list[tuple[Any, ...]]:
    """Return a batch's screenings as (application, status, error code), in the order made."""
    return fetch_all(
        owner_url,
        "SELECT application_id, status, error_code FROM app.screenings WHERE batch_id = %s "
        "ORDER BY screened_at, id",
        (batch_id,),
    )


def identifying(owner_url: str, requisition_id: uuid.UUID | str) -> dict[str, set[str]]:
    """Return what identifies a job's applicants, by kind: from their records and their parses.

    Names are each first and last name, of the candidate record and of the resume's contact;
    the rest are the emails, phones and links of both, and the institutions the parse found.
    """
    rows = fetch_all(
        owner_url,
        "SELECT c.first_name, c.last_name, c.email, p.contact, p.profile "
        "FROM app.applications a JOIN app.candidates c ON c.id = a.candidate_id "
        "LEFT JOIN app.resume_profiles p ON p.application_id = a.id "
        "WHERE a.requisition_id = %s",
        (requisition_id,),
    )
    kinds = ("name", "email", "phone", "link", "institution")
    found: dict[str, set[str]] = {kind: set() for kind in kinds}
    for first_name, last_name, email, contact, profile in rows:
        found["name"] |= {*first_name.split(), *last_name.split()}
        found["email"].add(email)
        if contact:
            found["name"] |= set((contact.get("name") or "").split())
            found["email"] |= set(contact.get("emails", []))
            found["phone"] |= set(contact.get("phones", []))
            found["link"] |= set(contact.get("links", []))
        if profile:
            found["institution"] |= {school["institution"] for school in profile["education"]}
    # An initial hides nothing and is not hidden.
    found["name"] = {name for name in found["name"] if len(name.strip(".")) > 1}
    return found


def leaks(text: str, details: Mapping[str, set[str]]) -> list[str]:
    """Return the details that `text` holds: names as whole words, the rest anywhere, any case."""
    folded = text.casefold()
    found = [
        name
        for name in details.get("name", set())
        if re.search(rf"(?<!\w){re.escape(name.casefold())}(?!\w)", folded)
    ]
    for kind, values in details.items():
        if kind != "name":
            found += [value for value in values if value.casefold() in folded]
    return sorted(found)


def moves(owner_url: str) -> int:
    """Return how many stage moves the company holds."""
    ((count,),) = fetch_all(owner_url, "SELECT count(*) FROM app.application_moves")
    found: int = count
    return found


def backend_job(owner_url: str) -> uuid.UUID:
    """Return the seeded Senior Backend Engineer opening."""
    ((job_id,),) = fetch_all(
        owner_url,
        "SELECT id FROM app.requisitions WHERE title = 'Senior Backend Engineer' "
        "AND status = 'open'",
    )
    found: uuid.UUID = job_id
    return found


# Through the API


async def write_rubric(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    requisition_id: uuid.UUID | str,
    criteria: Sequence[RubricCriterion] = CRITERIA,
) -> httpx.Response:
    """Write a job's rubric by hand; it starts as a draft."""
    return await api.post(
        f"{RECRUITING}/requisitions/{requisition_id}/rubric",
        json={"criteria": criteria_body(criteria)},
        headers=headers,
    )


async def submit_rubric(
    api: httpx.AsyncClient, headers: dict[str, str], rubric: dict[str, Any]
) -> httpx.Response:
    """Send a draft rubric to HR."""
    return await api.post(
        f"{RECRUITING}/rubrics/{rubric['id']}/submit",
        headers=headers | if_match(rubric["version"]),
    )


async def approve_rubric(
    api: httpx.AsyncClient,
    author: dict[str, str],
    approver: dict[str, str],
    requisition_id: uuid.UUID | str,
    criteria: Sequence[RubricCriterion] = CRITERIA,
) -> dict[str, Any]:
    """Write a rubric as `author`, submit it and have `approver` approve it; return it."""
    written = await write_rubric(api, author, requisition_id, criteria)
    assert written.status_code == 201, written.text
    submitted = await submit_rubric(api, author, written.json())
    assert submitted.status_code == 200, submitted.text
    decided = await decide_requisition(api, approver, written.json()["id"])
    assert decided.status_code == 200, decided.text
    view = await api.get(f"{RECRUITING}/requisitions/{requisition_id}/rubric", headers=author)
    assert view.status_code == 200, view.text
    approved: dict[str, Any] = view.json()["approved"]
    return approved


async def request_screening(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    requisition_id: uuid.UUID | str,
    application_ids: Sequence[uuid.UUID] | None = None,
) -> httpx.Response:
    """Ask for a screening batch of a job: the applications named, or every eligible one."""
    body = {} if application_ids is None else {"application_ids": [str(i) for i in application_ids]}
    return await api.post(
        f"{RECRUITING}/requisitions/{requisition_id}/screenings", json=body, headers=headers
    )


async def screen(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    jobs: Jobs,
    requisition_id: uuid.UUID | str,
    application_ids: Sequence[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Request a batch, let the worker run it, and return the batch as it finished."""
    requested = await request_screening(api, headers, requisition_id, application_ids)
    assert requested.status_code == 202, requested.text
    await jobs.relay().drain()
    await jobs.work()
    batch = await api.get(
        f"{RECRUITING}/screening-batches/{requested.json()['id']}", headers=headers
    )
    assert batch.status_code == 200, batch.text
    finished: dict[str, Any] = batch.json()
    return finished


async def ranking(
    api: httpx.AsyncClient, headers: dict[str, str], requisition_id: uuid.UUID | str
) -> dict[str, Any]:
    """Return a job's screening ranking."""
    response = await api.get(
        f"{RECRUITING}/requisitions/{requisition_id}/screenings", headers=headers
    )
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def set_blind(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    requisition_id: uuid.UUID | str,
    blind: bool,
) -> None:
    """Turn a job's blind screening on or off."""
    response = await api.put(
        f"{RECRUITING}/requisitions/{requisition_id}/screening-settings",
        json={"blind_screening": blind},
        headers=headers,
    )
    assert response.status_code == 200, response.text


# A gateway that keeps what it sent


@dataclass
class CapturingChat:
    """The fake chat provider, keeping every call it answers.

    Attributes:
        inner: The fake that answers.
        calls: The calls, in the order they came.
        name: The provider's name, the fake's.
    """

    inner: FakeChat = field(default_factory=FakeChat)
    calls: list[ProviderCall] = field(default_factory=list)
    name: str = "fake"

    async def chat(self, call: ProviderCall) -> ProviderReply:
        """Keep the call, then answer it."""
        self.calls.append(call)
        return await self.inner.chat(call)

    async def stream(self, call: ProviderCall) -> AsyncIterator[ProviderDelta | ProviderReply]:
        """Keep the call, then stream the answer."""
        self.calls.append(call)
        async for piece in self.inner.stream(call):
            yield piece


def capturing_gateway(
    scripts: Mapping[Purpose, Script] | None = None,
) -> tuple[Gateway, CapturingChat]:
    """Return a gateway on the fake provider, as `Gateway.fake` builds it, and what it sends."""
    chat = CapturingChat(FakeChat(scripts))
    registry = load_registry()
    gateway = Gateway(
        GatewayParts(
            mode=LlmMode.FAKE,
            registry=registry,
            prompts=PromptRegistry.load(),
            chat=chat,
            embedder=FakeEmbedder(),
            reranker=FakeReranker(),
            ticker=SystemTicker(),
            sink=MemoryUsageSink(),
            embed_model=registry.models[FAKE_EMBED_MODEL.id],
            rerank_model=registry.models[FAKE_RERANK_MODEL.id],
            fake_chat=True,
        )
    )
    return gateway, chat
