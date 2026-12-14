"""Helpers for tests of policy answers: passages, failing models, and the events of a stream.

- `passage(...)` builds a retrieval candidate without a database, for the units.
- `down(operation)` and `at_limit(operation)` are the faults a fake gateway acts out for a provider
  out of reach (retried, then `ProviderUnavailable`) and one at its limit (a 429 whose retry-after
  is too long to wait for, so `QuotaExhausted` at once): `Gateway.fake(faults=[...])`.
- `failing(gateway, operation, error)` makes one operation of a fake gateway raise `error`, for
  what no fault acts out: a stream cut off after some pieces, a malformed answer, or a missing
  recording.
- `comparable(events)` drops what differs between two runs of the same question (`ts`, every
  `*_ms` field, the answer's id), so streams can be compared for equality.
- `read_stream(body)` reads an ask response's server-sent events back, checking that each one's
  `event` and `id` lines match its JSON.
- `published_version(owner_url, ...)` writes a listed document for everyone with one published
  version and no passages, for tests that add passages of their own.
- `PINNED_THRESHOLDS` are fixed thresholds for the fake models, and `pin_thresholds(monkeypatch)`
  makes an answer use them, so a test of the flow does not move when `calibration.yaml` is tuned.
"""

import hashlib
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any, Final, Literal

import psycopg
import pytest

from testkit.databases import fetch_all
from verve.ai.llm import GatewayError, LLMRequest
from verve.ai.llm.faults import ANY_TARGET, Fault, FaultKind, FaultOperation
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import StreamDelta, StreamEnd
from verve.ai.rag import run, service
from verve.ai.rag.abstain import Threshold, Thresholds
from verve.ai.rag.events import ASK_EVENTS, AskEvent
from verve.ai.rag.retrieval import Candidate
from verve.ai.rag.schemas import ThresholdSource
from verve.core.db import libpq_url

Operation = Literal["complete", "stream", "embed", "rerank"]
# Fixed ids, so a candidate built twice is the same candidate.
NAMESPACE = uuid.UUID("6f1d2c3b-0000-4000-8000-000000000000")
# The rows a published version needs; written as the schema owner, so no policy applies.
NEW_FILE: Final = (
    "INSERT INTO app.files (sha256, content_type, size_bytes, data, filename, uploaded_by, "
    "created_at) VALUES (%s, 'text/markdown', %s, %s, %s, %s, %s) RETURNING id"
)
NEW_DOCUMENT: Final = (
    "INSERT INTO app.documents (doc_key, title, category, listed, created_by, created_at, "
    "updated_at, version) VALUES (%s, %s, 'general', true, %s, %s, %s, 1) RETURNING id"
)
NEW_VERSION: Final = (
    "INSERT INTO app.document_versions (document_id, number, title, status, effective_from, "
    "file_id, filename, content_type, size_bytes, text, blocks, ingest_status, "
    "ingest_started_at, ingest_finished_at, uploaded_by, published_at, published_by, created_at, "
    "updated_at, version) VALUES (%s, 1, %s, 'published', %s, %s, %s, 'text/markdown', %s, %s, "
    "'[]', 'indexed', %s, %s, %s, %s, %s, %s, %s, 1) RETURNING id"
)


# Fixed thresholds for the fake models: what the flow tests decide against.
PINNED_THRESHOLDS: Final = Thresholds(
    rerank={"fake/lexical-v1": Threshold(0.34, ThresholdSource.PROVISIONAL)},
    fused={"fake/hash-384-v1": Threshold(0.0325, ThresholdSource.PROVISIONAL)},
    keyword={"english": Threshold(0.10, ThresholdSource.PROVISIONAL)},
    grounding={"fake/lexical-v1": 0.5, "lexical": 0.5},
)


def pin_thresholds(monkeypatch: pytest.MonkeyPatch) -> Thresholds:
    """Make answers and searches decide against `PINNED_THRESHOLDS`; return them."""
    monkeypatch.setattr(run, "current_thresholds", lambda: PINNED_THRESHOLDS)
    monkeypatch.setattr(service, "current_thresholds", lambda: PINNED_THRESHOLDS)
    return PINNED_THRESHOLDS


def passage(
    key: str,
    content: str,
    *,
    header: str | None = None,
    doc_key: str = "leave-policy",
    title: str = "Leave policy",
    version_number: int = 2,
    section_path: Sequence[str] = ("Leave policy",),
    char_start: int = 0,
    lead_chars: int = 0,
    **scores: Any,
) -> Candidate:
    """Return a candidate passage named `key`, its ids derived from the key and the document.

    Args:
        key: A name for the passage, unique within the test.
        content: Its text.
        header: Its contextual header; the title and section path by default.
        doc_key: Its document's key.
        title: Its version's title.
        version_number: Its version's number.
        section_path: The headings above it.
        char_start: Where it starts in the version's text.
        lead_chars: How many characters at its start repeat a table header.
        scores: Stage ranks and scores, such as `rerank_score=0.8`.

    Returns:
        The candidate.
    """
    return replace(
        Candidate(
            chunk_id=uuid.uuid5(NAMESPACE, f"chunk:{doc_key}:{key}"),
            version_id=uuid.uuid5(NAMESPACE, f"version:{doc_key}:{version_number}"),
            document_id=uuid.uuid5(NAMESPACE, f"document:{doc_key}"),
            doc_key=doc_key,
            title=title,
            version_number=version_number,
            effective_from=date(2026, 4, 1),
            section_path=tuple(section_path),
            page=None,
            char_start=char_start,
            char_end=char_start + len(content) - lead_chars,
            lead_chars=lead_chars,
            header=header if header is not None else " > ".join((title, *section_path)),
            content=content,
        ),
        **scores,
    )


def down(operation: FaultOperation, *, target: str = ANY_TARGET) -> Fault:
    """Return the fault of a provider that cannot be reached: retried, then given up on."""
    return Fault(kind=FaultKind.UNAVAILABLE, operation=operation, target=target)


def at_limit(
    operation: FaultOperation,
    *,
    retry_after: float = 60.0,
    target: str = ANY_TARGET,
    count: int | None = None,
) -> Fault:
    """Return the fault of a model at its limit: a 429 asking the caller to wait `retry_after`.

    Waits of more than 10 seconds are not waited for, so the call refuses at once.
    """
    return Fault(
        kind=FaultKind.RATE_LIMITED,
        operation=operation,
        target=target,
        count=count,
        retry_after=retry_after,
    )


def failing(
    gateway: Gateway, operation: Operation, error: GatewayError, *, after: int = 0
) -> Gateway:
    """Make one operation of `gateway` raise `error`, as a refusing provider would.

    Args:
        gateway: A fake gateway; it is changed in place.
        operation: The operation that refuses.
        error: What it raises.
        after: For `stream`, how many pieces of the answer come before the error.

    Returns:
        The same gateway.
    """
    if operation == "stream":
        real_stream = gateway.stream

        async def stream(request: LLMRequest) -> AsyncIterator[StreamDelta | StreamEnd]:
            given = 0
            async for item in real_stream(request):
                if given == after:
                    raise error
                given += 1
                yield item
            raise error

        gateway.stream = stream  # type: ignore[method-assign]
        return gateway

    async def refuse(*args: object, **kwargs: object) -> Any:
        del args, kwargs
        raise error

    setattr(gateway, operation, refuse)
    return gateway


async def collect(events: AsyncIterator[AskEvent]) -> list[AskEvent]:
    """Return every event of a stream."""
    return [event async for event in events]


def comparable(events: Sequence[AskEvent]) -> list[dict[str, Any]]:
    """Return the events without what differs between two runs: times, latencies and the id."""
    return [
        {
            name: value
            for name, value in event.model_dump(mode="json").items()
            if name not in {"ts", "answer_id"} and not name.endswith("_ms")
        }
        for event in events
    ]


def event_types(events: Sequence[AskEvent]) -> list[str]:
    """Return the types of the events, in order."""
    return [event.type for event in events]


def read_stream(body: str) -> list[AskEvent]:
    """Return the events of an ask response's body, in order; comments (pings) are skipped.

    Raises:
        AssertionError: If an event's `event` or `id` line disagrees with its JSON.
    """
    events: list[AskEvent] = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if line and not line.startswith(":"):
                name, _, value = line.partition(":")
                fields[name] = value.removeprefix(" ")
        if "data" not in fields:
            continue
        event = ASK_EVENTS.validate_json(fields["data"])
        assert (fields.get("event"), fields.get("id")) == (event.type, str(event.seq))
        events.append(event)
    return events


def published_version(
    owner_url: str, *, doc_key: str, title: str, effective_from: date
) -> tuple[uuid.UUID, uuid.UUID]:
    """Write a listed document for everyone with one published version and no passages.

    Args:
        owner_url: The schema owner's URL of the test's database.
        doc_key: The document's key; it must be new.
        title: Its title.
        effective_from: The version's effective date.

    Returns:
        The document's id and the version's.
    """
    ((uploader,),) = fetch_all(
        owner_url, "SELECT id FROM app.users WHERE role = 'hr' ORDER BY email LIMIT 1"
    )
    body = f"# {title}\n"
    data = body.encode()
    filename = f"{doc_key}.md"
    when = datetime.combine(effective_from, datetime.min.time(), UTC)
    with psycopg.connect(libpq_url(owner_url)) as conn:
        file_id = _returned(
            conn.execute(
                NEW_FILE,
                (hashlib.sha256(data).digest(), len(data), data, filename, uploader, when),
            )
        )
        document_id = _returned(conn.execute(NEW_DOCUMENT, (doc_key, title, uploader, when, when)))
        version_id = _returned(
            conn.execute(
                NEW_VERSION,
                (
                    document_id,
                    title,
                    effective_from,
                    file_id,
                    filename,
                    len(data),
                    body,
                    when,
                    when,
                    uploader,
                    when,
                    uploader,
                    when,
                    when,
                ),
            )
        )
    return document_id, version_id


def _returned(cursor: psycopg.Cursor[tuple[Any, ...]]) -> uuid.UUID:
    """Return the id an INSERT ... RETURNING id gave back."""
    row = cursor.fetchone()
    assert row is not None
    found: uuid.UUID = row[0]
    return found
