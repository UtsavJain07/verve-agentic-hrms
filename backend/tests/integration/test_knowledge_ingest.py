"""Ingestion of a policy version: parse, chunk, embed and index, or fail with a reason.

Each test creates a draft through the services as Meera, then runs the job on its upload event
as the worker would, on the fake provider.
"""

import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, Final

import pytest

from testkit.databases import Database
from testkit.databases import fetch_all as rows_of
from testkit.files import doctype_docx, garbage_pdf, locked_pdf, scanned_pdf
from testkit.jobs import ANCHOR, Jobs
from testkit.knowledge import (
    SYNTHETIC_LINE,
    create_policy,
    inconsistencies,
    ingest_version,
    policy_markdown,
    published_policy,
)
from testkit.rls import persona_principals
from testkit.timing import budget
from verve.ai.llm import Gateway
from verve.ai.llm.errors import ProviderUnavailable
from verve.ai.llm.types import CallContext, EmbedKind, EmbedResult
from verve.core.broker import KNOWLEDGE_PROGRESS_EVENT
from verve.core.clock import COMPANY_TZ
from verve.core.context import system_context
from verve.core.db import transaction
from verve.core.security import Principal
from verve.core.storage import FileKind
from verve.modules.files.extract import LOCKED_REASON
from verve.modules.identity.schemas import Persona
from verve.modules.knowledge import ingest
from verve.modules.knowledge.parse import NO_TEXT_REASON, TOO_LONG_REASON
from verve.modules.knowledge.parse_docx import DOCTYPE_REASON
from verve.modules.knowledge.parse_pdf import DAMAGED_REASON
from verve.seed.knowledge import policy_docx, policy_pdf

NOW: Final = datetime(2026, 10, 26, 10, 0, tzinfo=COMPANY_TZ)
SOURCE: Final = policy_markdown().decode()
PLAIN_TEXT: Final = (
    f"{SYNTHETIC_LINE}\n\nPROBE POLICY\n\nScope\n\nThis probe policy applies to every employee. "
    "It exists only for tests.\n\nRequests\n\nSend a request two working days ahead.\n"
).encode()
VERSION: Final = (
    "SELECT ingest_status, ingest_error, chunk_count, embedded_count, embedding_model, pages, "
    "text IS NOT NULL, ingest_counts FROM app.document_versions WHERE id = %s"
)
COUNTS: Final = {"blocks", "chunks", "tokens", "embedded", "ms_parse", "ms_chunk", "ms_embed"}
# Sections of about a hundred words: this many fill 30 pages.
LONG_SECTIONS: Final = 73


class RefusingGateway(Gateway):
    """A gateway whose provider refuses every embedding, as when it is down."""

    async def embed(
        self, texts: Sequence[str], *, kind: EmbedKind, call: CallContext
    ) -> EmbedResult:
        """Refuse."""
        del texts, kind, call
        raise ProviderUnavailable("fake", "down for the test")


def meera(company: Database) -> Principal:
    return persona_principals(company.owner_url)[Persona.MEERA]


def version_of(company: Database, version_id: object) -> tuple[Any, ...]:
    (row,) = rows_of(company.owner_url, VERSION, (version_id,))
    return row


def ingested(company: Database, version_id: object) -> list[tuple[Any, ...]]:
    """The outcome, chunks and reason of each `document.ingested` event of a version."""
    return rows_of(
        company.owner_url,
        "SELECT payload ->> 'outcome', (payload ->> 'chunks')::int, payload ->> 'reason' "
        "FROM app.domain_events WHERE topic = 'document.ingested' "
        "AND payload ->> 'version_id' = %s",
        (str(version_id),),
    )


def audited(company: Database, version_id: object) -> list[str]:
    return [
        action
        for (action,) in rows_of(
            company.owner_url,
            "SELECT action FROM audit.audit_log WHERE entity_id = %s ORDER BY seq",
            (version_id,),
        )
    ]


def long_source(sections: int = LONG_SECTIONS) -> str:
    """A Markdown policy of `sections` sections of about a hundred words; 73 fill 30 pages."""
    paragraph = (
        "Every request is recorded in Verve with its dates and reason, and the approver answers "
        "within two working days. The employee sees the decision on the request page, and the "
        "balance moves at once. "
    ) * 3
    sections = "\n\n".join(
        f"## {number}. Section {number}\n\n{paragraph}\n\n- A first point about section "
        f"{number}.\n- A second point, a little longer than the first one."
        for number in range(1, sections + 1)
    )
    return f"{SYNTHETIC_LINE}\n\n# Long probe policy\n\n{sections}\n"


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        (FileKind.MARKDOWN, SOURCE.encode()),
        (FileKind.TEXT, PLAIN_TEXT),
        (FileKind.DOCX, policy_docx(SOURCE, "Probe policy")),
        (FileKind.PDF, policy_pdf(SOURCE, "Probe policy")),
    ],
    ids=["markdown", "text", "docx", "pdf"],
)
async def test_each_kind_of_file_is_indexed_with_passages_counts_and_vectors(
    kind: FileKind, data: bytes, company: Database, jobs: Jobs
) -> None:
    policy = await create_policy(jobs.deps, meera(company), data=data, kind=kind)

    await ingest_version(jobs.deps, company.owner_url, policy.version_id)

    status, error, chunks, embedded, model, pages, has_text, counts = version_of(
        company, policy.version_id
    )
    assert (status, error) == ("indexed", None)
    assert chunks == embedded >= 1
    assert model == jobs.deps.gateway.embedding_model()
    assert (pages is not None) == (kind is FileKind.PDF)
    assert has_text
    assert set(counts) == COUNTS
    assert counts["chunks"] == chunks
    assert ingested(company, policy.version_id) == [("indexed", chunks, None)]
    assert audited(company, policy.version_id) == [
        "document_version.uploaded",
        "document_version.indexed",
    ]
    # A draft's passages are found by nobody until it is published.
    assert rows_of(
        company.owner_url,
        "SELECT DISTINCT published FROM app.document_chunks WHERE version_id = %s",
        (policy.version_id,),
    ) == [(False,)]
    assert inconsistencies(company.owner_url) == {}


@pytest.mark.parametrize(
    ("kind", "data", "reason"),
    [
        (FileKind.PDF, scanned_pdf(), NO_TEXT_REASON),
        (FileKind.PDF, locked_pdf(), LOCKED_REASON),
        (FileKind.PDF, garbage_pdf(), DAMAGED_REASON),
        (FileKind.DOCX, doctype_docx(), DOCTYPE_REASON),
        (FileKind.PDF, policy_pdf(long_source(160), "Long probe policy"), TOO_LONG_REASON),
        (FileKind.MARKDOWN, ("# Long\n\n" + "word " * 61_000).encode(), TOO_LONG_REASON),
        (FileKind.MARKDOWN, b"   \n\n\t\n", NO_TEXT_REASON),
    ],
    ids=["scan", "locked", "damaged", "doctype", "too-many-pages", "too-much-text", "blank"],
)
async def test_a_file_without_usable_text_fails_with_its_reason(
    kind: FileKind, data: bytes, reason: str, company: Database, jobs: Jobs
) -> None:
    policy = await create_policy(jobs.deps, meera(company), data=data, kind=kind)

    await ingest_version(jobs.deps, company.owner_url, policy.version_id)

    status, error, chunks, embedded, model, _, has_text, _ = version_of(company, policy.version_id)
    assert (status, error) == ("failed", reason)
    assert (chunks, embedded, model, has_text) == (0, 0, None, False)
    assert ingested(company, policy.version_id) == [("failed", 0, reason)]
    assert audited(company, policy.version_id)[-1] == "document_version.failed"
    # The uploader hears of the failure as of each stage before it.
    assert jobs.broker.published[-1][1].id == policy.version_id


async def test_a_refused_embedding_indexes_the_passages_for_embed_pending_to_finish(
    company: Database, jobs: Jobs
) -> None:
    refusing = replace(jobs.deps, gateway=RefusingGateway.fake())
    policy = await create_policy(refusing, meera(company))

    await ingest_version(refusing, company.owner_url, policy.version_id)
    waiting = version_of(company, policy.version_id)
    embedded = await ingest.embed_pending(jobs.deps, NOW)

    status, _, chunks, before, model, *_ = waiting
    assert (status, before, model) == ("indexed", 0, None)
    assert embedded == chunks >= 1
    _, _, _, after, model, *_ = version_of(company, policy.version_id)
    assert after == chunks
    assert model == jobs.deps.gateway.embedding_model()
    assert await ingest.embed_pending(jobs.deps, NOW) == 0


async def test_a_reindex_clears_the_vectors_of_another_model_and_embed_pending_remakes_them(
    company: Database, jobs: Jobs
) -> None:
    (total,) = rows_of(company.owner_url, "SELECT count(*) FROM app.document_chunks")[0]

    async with transaction(jobs.deps.sessions, system_context("test")) as session:
        cleared = await ingest.request_reindex(session, model="another-model")
    emptied = rows_of(
        company.owner_url,
        "SELECT sum(embedded_count), count(embedding_model) FROM app.document_versions",
    )
    remade = await ingest.embed_pending(jobs.deps, NOW)

    assert cleared == remade == total
    assert emptied == [(0, 0)]
    assert rows_of(
        company.owner_url,
        "SELECT count(*) FROM app.document_versions "
        "WHERE embedded_count <> chunk_count OR embedding_model IS NULL",
    ) == [(0,)]
    assert rows_of(
        company.owner_url,
        "SELECT action, after ->> 'passages' FROM audit.audit_log "
        "WHERE action = 'knowledge.reindex_requested'",
    ) == [("knowledge.reindex_requested", str(total))]


async def test_progress_reaches_the_uploader_and_every_manager_after_each_stage(
    company: Database, jobs: Jobs
) -> None:
    managers = {
        user_id
        for (user_id,) in rows_of(
            company.owner_url,
            "SELECT id FROM app.users WHERE role IN ('hr', 'admin') AND is_active",
        )
    }
    policy = await create_policy(jobs.deps, meera(company))

    await ingest_version(jobs.deps, company.owner_url, policy.version_id)

    heard = Counter(user_id for user_id, _ in jobs.broker.published)
    events = {(event.type, event.id) for _, event in jobs.broker.published}
    assert events == {(KNOWLEDGE_PROGRESS_EVENT, policy.version_id)}
    # Parsing, chunking, embedding and indexed.
    assert heard == dict.fromkeys(managers, 4)
    assert jobs.broker.published[0][0] == meera(company).user_id


async def test_a_repeated_delivery_leaves_an_indexed_version_as_it_is(
    company: Database, jobs: Jobs
) -> None:
    policy = await create_policy(jobs.deps, meera(company))
    await ingest_version(jobs.deps, company.owner_url, policy.version_id)
    first = version_of(company, policy.version_id)
    chunk_ids = rows_of(
        company.owner_url,
        "SELECT id FROM app.document_chunks WHERE version_id = %s ORDER BY ordinal",
        (policy.version_id,),
    )

    await ingest_version(jobs.deps, company.owner_url, policy.version_id)

    assert version_of(company, policy.version_id) == first
    assert (
        rows_of(
            company.owner_url,
            "SELECT id FROM app.document_chunks WHERE version_id = %s ORDER BY ordinal",
            (policy.version_id,),
        )
        == chunk_ids
    )
    assert len(ingested(company, policy.version_id)) == 1


async def test_a_30_page_pdf_is_indexed_within_a_minute_on_the_fake_provider(
    company: Database, jobs: Jobs
) -> None:
    data = policy_pdf(long_source(), "Long probe policy")
    policy = await create_policy(
        jobs.deps, meera(company), data=data, kind=FileKind.PDF, title="Long probe policy"
    )

    started = time.perf_counter()
    await ingest_version(jobs.deps, company.owner_url, policy.version_id)
    elapsed = time.perf_counter() - started

    status, _, chunks, embedded, _, pages, *_ = version_of(company, policy.version_id)
    assert (status, pages) == ("indexed", 30)
    assert chunks == embedded >= LONG_SECTIONS
    assert elapsed < budget(60)


async def test_a_published_policy_is_consistent_and_its_passages_published(
    company: Database, jobs: Jobs
) -> None:
    policy = await published_policy(jobs.deps, company.owner_url, meera(company))

    assert rows_of(
        company.owner_url,
        "SELECT d.listed, v.status, v.effective_from, bool_and(c.published) "
        "FROM app.documents d JOIN app.document_versions v ON v.document_id = d.id "
        "JOIN app.document_chunks c ON c.version_id = v.id WHERE d.id = %s "
        "GROUP BY d.listed, v.status, v.effective_from",
        (policy.document_id,),
    ) == [(True, "published", ANCHOR, True)]
    assert inconsistencies(company.owner_url) == {}
