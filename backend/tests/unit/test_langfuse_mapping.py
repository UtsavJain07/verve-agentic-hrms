"""Which spans reach Langfuse, with which attributes, the headers, and the trace's address.

The chain runs as configured (the redacting exporter first) into an exporter that keeps what it
is handed; nothing is posted. Keys are made when the test runs.
"""

import json
import secrets
import subprocess
import sys
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final

import pytest
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.trace import SpanContext, Status, StatusCode, TraceFlags

import verve
from testkit import StoppedClock
from verve.ai.tracing.exporter import RedactingExporter
from verve.ai.tracing.ids import RootTraces
from verve.ai.tracing.langfuse import (
    ENVIRONMENT,
    EXPORTED_SPAN_NAMES,
    FORBIDDEN_KEYS,
    FORBIDDEN_PREFIXES,
    GENERATION,
    INPUT_TOKENS,
    LANGFUSE_KEYS,
    OBSERVATION_TYPE,
    OUTPUT_TOKENS,
    RELEASE,
    REQUEST_MODEL,
    SESSION_ID,
    TRACE_NAME,
    LangfuseExporter,
    langfuse_attributes,
    langfuse_headers,
    otlp_endpoint,
    trace_url,
)
from verve.ai.tracing.otlp import encode
from verve.ai.tracing.redact import ALLOWED_ATTRIBUTES, REDACTED_KEYS, SPAN_NAMES
from verve.core.config import AppProfile, TracingSettings

RUN: Final = uuid.UUID("0193f7a2-6a3c-7d4e-8000-000000000001")
THREAD: Final = "0193f7a2-6a3c-7d4e-8000-0000000000aa"
OTHER_TRACE: Final = 0x0193F7A26A3C7D4E80000000000000FF
SAMPLED: Final = TraceFlags(TraceFlags.SAMPLED)
RESOURCE: Final = Resource({"service.name": "verve-api", "service.version": verve.__version__})
NOON: Final = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
BASE_URL: Final = "http://127.0.0.1:3000"
PROJECT: Final = "verve-test"


class Captured:
    """An exporter that keeps what it is handed."""

    def __init__(self) -> None:
        self.spans: list[ReadableSpan] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        """Nothing to close."""

    def force_flush(self, timeout_millis: int = 30_000) -> bool:  # noqa: ARG002
        return True


def configured(**values: object) -> TracingSettings:
    return TracingSettings(
        _env_file=None,
        app_profile=AppProfile.DEV,
        langfuse_public_key="pk-lf-" + secrets.token_hex(8),
        langfuse_secret_key="sk-lf-" + secrets.token_hex(16),
        langfuse_base_url=BASE_URL,
        langfuse_project_id=PROJECT,
        **values,
    )


def finished(
    name: str,
    attributes: dict[str, object] | None = None,
    *,
    trace_id: int = RUN.int,
    span_id: int = 0x0A,
    parent: int | None = None,
) -> ReadableSpan:
    return ReadableSpan(
        name=name,
        context=SpanContext(trace_id, span_id, is_remote=False, trace_flags=SAMPLED),
        parent=None
        if parent is None
        else SpanContext(trace_id, parent, is_remote=False, trace_flags=SAMPLED),
        resource=RESOURCE,
        attributes=attributes or {},  # type: ignore[arg-type]
        status=Status(StatusCode.OK),
        start_time=1,
        end_time=2,
    )


def chain(roots: RootTraces, **values: object) -> tuple[RedactingExporter, Captured]:
    sink = Captured()
    chosen = LangfuseExporter(
        sink, settings=configured(**values), clock=StoppedClock(NOON), roots=roots
    )
    return RedactingExporter(chosen), sink


@pytest.fixture
def roots() -> RootTraces:
    found = RootTraces()
    found.add(RUN.int)
    return found


def test_every_span_gets_the_environment_and_release() -> None:
    added = langfuse_attributes(finished("tool.call", parent=1), environment="dev", release="1.2")

    assert added == {ENVIRONMENT: "dev", RELEASE: "1.2"}


def test_a_run_names_its_trace_and_its_session() -> None:
    run = finished("copilot.run", {"verve.run_id": str(RUN), "verve.thread_id": THREAD})

    added = langfuse_attributes(run, environment="dev", release="1.2")

    assert added == {
        ENVIRONMENT: "dev",
        RELEASE: "1.2",
        TRACE_NAME: "copilot.run",
        SESSION_ID: THREAD,
    }


def test_an_mcp_request_names_its_trace_without_a_session() -> None:
    added = langfuse_attributes(finished("mcp.request"), environment="dev", release="1.2")

    assert added[TRACE_NAME] == "mcp.request"
    assert SESSION_ID not in added


def test_a_model_call_is_a_generation_with_its_model_and_tokens() -> None:
    call = finished(
        "llm.call",
        {"verve.model": "llama-4-scout", "verve.tokens.input": 812, "verve.tokens.output": 64},
        parent=1,
    )

    added = langfuse_attributes(call, environment="test", release="1.2")

    assert added == {
        ENVIRONMENT: "test",
        RELEASE: "1.2",
        OBSERVATION_TYPE: GENERATION,
        REQUEST_MODEL: "llama-4-scout",
        INPUT_TOKENS: 812,
        OUTPUT_TOKENS: 64,
    }


def test_values_of_the_wrong_type_are_not_mapped() -> None:
    call = finished("llm.call", {"verve.tokens.input": True, "verve.model": 3}, parent=1)
    child_run = finished("copilot.run", {"verve.thread_id": 7}, parent=1)

    call_added = langfuse_attributes(call, environment="dev", release="1")
    run_added = langfuse_attributes(child_run, environment="dev", release="1")

    assert set(call_added) == {ENVIRONMENT, RELEASE, OBSERVATION_TYPE}
    assert set(run_added) == {ENVIRONMENT, RELEASE}


def test_the_exported_names_are_recorded_names_and_the_added_keys_never_carry_text() -> None:
    assert EXPORTED_SPAN_NAMES <= SPAN_NAMES
    assert not LANGFUSE_KEYS & FORBIDDEN_KEYS
    assert not any(key.startswith(FORBIDDEN_PREFIXES) for key in LANGFUSE_KEYS)
    assert not LANGFUSE_KEYS & set(ALLOWED_ATTRIBUTES)


def test_only_the_seven_names_of_a_root_trace_leave(roots: RootTraces) -> None:
    exporter, sink = chain(roots)
    spans = [
        finished("copilot.run", {"verve.thread_id": THREAD}, span_id=1),
        finished("copilot.node", {"verve.node": "route"}, span_id=2, parent=1),
        finished("llm.call", {"verve.model": "llama-4-scout"}, span_id=3, parent=2),
        finished("tool.call", {"verve.tool": "people_search"}, span_id=4, parent=2),
        finished("db.query", span_id=5, parent=2),
        # A worker job's own model call: no root span opened its trace.
        finished("llm.call", {"verve.model": "llama-4-scout"}, trace_id=OTHER_TRACE, span_id=6),
    ]

    assert exporter.export(spans) is SpanExportResult.SUCCESS

    assert [(s.name, s.context.span_id) for s in sink.spans if s.context] == [
        ("copilot.run", 1),
        ("copilot.node", 2),
        ("llm.call", 3),
        ("tool.call", 4),
    ]


def test_forbidden_keys_never_leave_and_the_redaction_marker_is_dropped(roots: RootTraces) -> None:
    exporter, sink = chain(roots)
    planted = dict.fromkeys(FORBIDDEN_KEYS, "Priya asked about leave") | {
        "gen_ai.prompt.0.content": "the question",
        "gen_ai.completion.0.content": "the answer",
        "verve.model": "a@example.com",
        "verve.tokens.input": 5,
    }

    exporter.export([finished("llm.call", planted, parent=1)])

    [sent] = sink.spans
    attributes = dict(sent.attributes or {})
    assert attributes[REDACTED_KEYS] == len(FORBIDDEN_KEYS) + 2
    # Mapped from the redacted value: the address was masked before Langfuse's key was set.
    assert attributes[REQUEST_MODEL] == "[email]"
    body = json.dumps(encode(sink.spans))
    keys = {
        item["key"]
        for group in encode(sink.spans)["resourceSpans"]
        for scope in group["scopeSpans"]
        for span in scope["spans"]
        for item in span["attributes"]
    }
    assert not keys & FORBIDDEN_KEYS
    assert not any(key.startswith(FORBIDDEN_PREFIXES) for key in keys)
    assert REDACTED_KEYS not in keys
    assert "Priya" not in body
    assert "a@example.com" not in body
    assert keys == {"verve.model", "verve.tokens.input", *LANGFUSE_KEYS} - {
        TRACE_NAME,
        SESSION_ID,
        OUTPUT_TOKENS,
    }


def test_the_environment_is_the_profile_and_the_release_the_version(roots: RootTraces) -> None:
    exporter, sink = chain(roots)

    exporter.export([finished("tool.call", {"verve.tool": "people_search"}, parent=1)])

    [sent] = sink.spans
    assert (sent.attributes or {})[ENVIRONMENT] == "dev"
    assert (sent.attributes or {})[RELEASE] == verve.__version__


def test_the_three_headers_carry_the_secret_key_the_project_and_the_version() -> None:
    settings = configured()
    assert settings.langfuse_secret_key is not None

    headers = langfuse_headers(settings)

    assert headers == {
        "Authorization": f"Bearer {settings.langfuse_secret_key.get_secret_value()}",
        "langfuse-project-id": PROJECT,
        "x-langfuse-ingestion-version": "4",
    }
    assert otlp_endpoint(settings) == f"{BASE_URL}/api/public/otel/v1/traces"


def test_without_the_four_settings_there_are_no_headers_and_no_link() -> None:
    off = TracingSettings(_env_file=None)

    with pytest.raises(ValueError, match="not configured"):
        langfuse_headers(off)
    with pytest.raises(ValueError, match="not configured"):
        otlp_endpoint(off)
    assert trace_url(off, RUN) is None


def test_the_link_is_the_project_trace_page_of_the_run_hex() -> None:
    assert trace_url(configured(), RUN) == (
        f"{BASE_URL}/project/{PROJECT}/traces/0193f7a26a3c7d4e8000000000000001"
    )


def test_without_export_the_api_and_worker_never_load_the_exporters() -> None:
    program = (
        "import sys\n"
        "from verve.ai.tracing import configure_tracing\n"
        "from verve.core.config import Settings\n"
        "import verve.main, verve.jobs.worker\n"
        "assert configure_tracing(Settings(_env_file=None), 'verve-api') is None\n"
        "loaded = sorted(m for m in sys.modules if m in "
        "('verve.ai.tracing.otlp', 'verve.ai.tracing.langfuse'))\n"
        "print(loaded)\n"
    )

    found = subprocess.run(  # noqa: S603 - this interpreter, a fixed program
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert (found.returncode, found.stdout.strip()) == (0, "[]"), found.stderr[-2000:]
