"""What a span may carry: the allow-list at the call, then the redacting exporter's second check.

Spans are written through Verve's own provider into a temporary folder and read back, so the
tests see exactly what a file would hold. Every credential is made when the test runs.
"""

import json
import secrets
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final

import pytest
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.trace import SpanContext, Status, StatusCode, TraceFlags

from verve.ai.tracing import (
    SpanHandle,
    Tracing,
    configure_tracing,
    leaf_span,
    record_span,
    span,
)
from verve.ai.tracing.exporter import RedactingExporter
from verve.ai.tracing.provider import active_tracer
from verve.ai.tracing.redact import (
    ALLOWED_ATTRIBUTES,
    REDACTED_KEYS,
    SPAN_NAMES,
    TEXT_MAX,
    allowed_attributes,
    mask_text,
)
from verve.core.config import TracingSettings

PAT_PREFIX: Final = "vrv" + "_pat_"
SAMPLED: Final = TraceFlags(TraceFlags.SAMPLED)
RESOURCE: Final = Resource({"service.name": "verve-eval", "service.version": "0.9.0"})


class KeyedSettings(TracingSettings):
    """Tracing settings with a JWT key, as the API's settings have one."""

    jwt_secret: str | None = None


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


@pytest.fixture
def jwt_key() -> str:
    # Lower-case hex has a name's shape, so only the masking can keep it out of a file.
    return secrets.token_hex(24)


@pytest.fixture
def traced(tmp_path: Path, jwt_key: str) -> Iterator[Tracing]:
    settings = KeyedSettings(_env_file=None, trace_dir=tmp_path, jwt_secret=jwt_key)
    tracing = configure_tracing(settings, "verve-eval")
    assert tracing is not None
    yield tracing
    tracing.shutdown()


def written(tracing: Tracing) -> list[dict[str, object]]:
    """Stop the tracing (which writes what is buffered) and return the spans it wrote."""
    tracing.shutdown()
    return [
        json.loads(line)
        for path in sorted(tracing.directory.glob("spans-*.jsonl"))
        for line in path.read_text().splitlines()
    ]


def finished(
    name: str = "tool.call",
    attributes: dict[str, object] | None = None,
    *,
    status: Status | None = None,
    events: Sequence[Event] = (),
) -> ReadableSpan:
    return ReadableSpan(
        name=name,
        context=SpanContext(1, 2, is_remote=False, trace_flags=SAMPLED),
        resource=RESOURCE,
        attributes=attributes or {},  # type: ignore[arg-type]
        events=events,
        status=status or Status(StatusCode.UNSET),
        start_time=1,
        end_time=2,
    )


def test_the_allow_list_is_the_contracts() -> None:
    texts = {key for key, kind in ALLOWED_ATTRIBUTES.items() if kind is str}
    counts = {key for key, kind in ALLOWED_ATTRIBUTES.items() if kind is int}

    assert len(texts) == 21
    assert counts == {
        "verve.tokens.input",
        "verve.tokens.output",
        "verve.latency_ms",
        "verve.attempt",
        "verve.results",
    }
    assert ALLOWED_ATTRIBUTES["verve.degraded"] is bool
    assert all(key.startswith("verve.") for key in ALLOWED_ATTRIBUTES)
    assert {
        "mcp.request",
        "copilot.run",
        "copilot.node",
        "tool.call",
        "llm.call",
        "rag.retrieve",
        "analytics.answer",
    } == SPAN_NAMES


def test_a_key_outside_the_allow_list_is_dropped_at_the_call(traced: Tracing) -> None:
    with span(
        "tool.call",
        **{"verve.tool": "get_leave_balances", "message": "hello", "verve.status": 3},
    ) as handle:
        handle.set(**{"verve.effect": "read", "arguments": "a=1", "verve.results": "2"})

    [line] = written(traced)
    assert line["name"] == "tool.call"
    assert line["attributes"] == {"verve.tool": "get_leave_balances", "verve.effect": "read"}


@pytest.mark.parametrize(
    "planted",
    [
        "priya.nair@example.com",
        "Priya Nair",
        "9876543210",
        "+91 98765 43210",
        "ABCDE1234F",
        "abcde1234f",
        "123456789012",
        "1234 5678 9012",
    ],
)
def test_planted_personal_data_is_dropped_or_masked(traced: Tracing, planted: str) -> None:
    with span("copilot.node", **{"verve.node": planted, "verve.status": planted}):
        pass

    [line] = written(traced)
    assert planted not in json.dumps(line)
    assert planted.lower() not in json.dumps(line).lower()


def test_planted_credentials_are_dropped_or_masked(traced: Tracing, jwt_key: str) -> None:
    token = PAT_PREFIX + secrets.token_hex(24)
    upper_token = PAT_PREFIX + secrets.token_urlsafe(32)
    jwt = "eyJ" + secrets.token_hex(8) + "." + secrets.token_hex(8) + "." + secrets.token_hex(8)
    planted = (token, upper_token, jwt, jwt_key, "gsk_" + secrets.token_hex(16))

    for value in planted:
        with span("llm.call", **{"verve.model": value, "verve.provider": f"p:{value}"}):
            pass

    text = json.dumps(written(traced))
    assert all(value not in text for value in planted)


def test_ids_keep_their_shape_and_everything_else_needs_a_names_shape(traced: Tracing) -> None:
    run = "0193f7a2-6a3c-7d4e-8f00-123456789abc"
    with span(
        "copilot.run",
        **{
            "verve.run_id": run,
            "verve.thread_id": "not-an-id",
            "verve.request_id": "a" * 32,
            "verve.error_class": "ProviderUnavailable",
            "verve.model": "openai/gpt-oss-120b",
            "verve.status": "Done, said Priya",
        },
    ):
        pass

    [line] = written(traced)
    assert line["attributes"] == {
        "verve.run_id": run,
        "verve.request_id": "a" * 32,
        "verve.error_class": "ProviderUnavailable",
        "verve.model": "openai/gpt-oss-120b",
    }


def test_an_error_leaving_the_block_marks_the_span_with_its_class_only(traced: Tracing) -> None:
    message = "priya.nair@example.com could not be reached"
    with pytest.raises(LookupError), span("tool.call", **{"verve.tool": "get_profile"}):
        raise LookupError(message)

    [line] = written(traced)
    assert line["status"] == "error"
    assert line["attributes"] == {"verve.tool": "get_profile", "verve.error_class": "LookupError"}
    assert "priya" not in json.dumps(line)


def test_spans_inside_a_span_are_its_children(traced: Tracing) -> None:
    with span("copilot.run", **{"verve.status": "completed"}):
        with span("copilot.node", **{"verve.node": "route"}):
            record_span("llm.call", duration_ms=12, **{"verve.purpose": "route"})
        with leaf_span("tool.call", **{"verve.tool": "team_calendar"}):
            pass

    by_name = {str(line["name"]): line for line in written(traced)}
    run, node = by_name["copilot.run"], by_name["copilot.node"]
    model, tool = by_name["llm.call"], by_name["tool.call"]
    assert run["parent_span_id"] is None
    assert node["parent_span_id"] == run["span_id"]
    assert model["parent_span_id"] == node["span_id"]
    assert tool["parent_span_id"] == run["span_id"]
    assert len({line["trace_id"] for line in by_name.values()}) == 1
    assert int(str(model["end_ns"])) - int(str(model["start_ns"])) == 12_000_000


def test_a_recorded_span_carries_its_error_class(traced: Tracing) -> None:
    record_span("llm.call", duration_ms=-5, error_class="rate_limited", **{"verve.attempt": 2})

    [line] = written(traced)
    assert line["status"] == "error"
    assert line["attributes"] == {"verve.attempt": 2, "verve.error_class": "rate_limited"}
    assert line["start_ns"] == line["end_ns"]


def test_the_resource_names_the_service_and_its_version(traced: Tracing) -> None:
    with span("rag.retrieve", **{"verve.results": 3, "verve.degraded": False}):
        pass

    [line] = written(traced)
    assert line["attributes"] == {"verve.results": 3, "verve.degraded": False}
    resource = line["resource"]
    assert isinstance(resource, dict)
    assert resource["service.name"] == "verve-eval"
    assert set(resource) == {"service.name", "service.version"}


def test_the_exporter_checks_every_span_again() -> None:
    inner = Captured()
    exporter = RedactingExporter(inner, ["s" * 20])

    exporter.export(
        [
            finished(
                attributes={
                    "verve.tool": "x" * 200,
                    "verve.model": "a@example.com",
                    "verve.provider": "key:" + "s" * 20,
                    "http.url": "/api/v1/people?email=a@example.com",
                    "verve.latency_ms": "12",
                    "verve.degraded": 1,
                    "verve.attempt": True,
                    "verve.results": 2**70,
                    "verve.tokens.input": 7,
                },
                status=Status(StatusCode.ERROR, "the message priya.nair@example.com wrote"),
                events=[Event("exception", {"exception.message": "secret"})],
            )
        ]
    )

    [redacted] = inner.spans
    assert dict(redacted.attributes or {}) == {
        "verve.model": "[email]",
        "verve.provider": "key:[secret]",
        "verve.tokens.input": 7,
        REDACTED_KEYS: 6,
    }
    assert redacted.status.status_code is StatusCode.ERROR
    assert redacted.status.description is None
    assert not redacted.events


def test_a_span_of_another_name_is_never_written() -> None:
    inner = Captured()
    exporter = RedactingExporter(inner)

    assert exporter.export([finished("GET /api/v1/people")]) is SpanExportResult.SUCCESS
    assert inner.spans == []


def test_masking_hides_every_pattern_and_leaves_ordinary_text() -> None:
    key = secrets.token_urlsafe(20)
    text = (
        f"mail a.b@example.com, call +91 98765 43210 or 98765 43210 or (555) 010-0199, "
        f"PAN ABCDE1234F, Aadhaar 1234 5678 9012, {PAT_PREFIX}{secrets.token_urlsafe(32)}, "
        f"Bearer {secrets.token_urlsafe(16)}, key {key}"
    )

    masked = mask_text(text, [key])

    assert masked == (
        "mail [email], call [phone] or [phone] or [phone], PAN [pan], Aadhaar [aadhaar], "
        "[token], Bearer [token], key [secret]"
    )
    ordinary = "Request LV-2026-0042 on 2026-12-24 for 3 days, run 0193f7a2-6a3c-7d4e."
    assert mask_text(ordinary) == ordinary


def test_the_call_check_and_the_exporter_check_agree_on_types() -> None:
    attributes = {"verve.results": 3, "verve.degraded": True, "verve.attempt": False}

    assert allowed_attributes(attributes) == {"verve.results": 3, "verve.degraded": True}
    assert TEXT_MAX == 120


def test_without_a_folder_tracing_is_off_and_a_span_does_nothing(tmp_path: Path) -> None:
    assert configure_tracing(TracingSettings(_env_file=None), "verve-eval") is None
    assert active_tracer() is None

    with span("tool.call", **{"verve.tool": "x"}) as handle:
        handle.set(**{"verve.status": "ok"})
        handle.error("Nothing")
    record_span("llm.call", duration_ms=1)

    assert type(handle) is SpanHandle
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("traced")
def test_the_provider_is_never_the_global_one() -> None:
    assert active_tracer() is not None
    assert isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider)


def test_after_shutdown_spans_are_dropped(traced: Tracing) -> None:
    traced.shutdown()

    with span("tool.call", **{"verve.tool": "late"}):
        pass

    assert active_tracer() is None
    assert "late" not in "".join(path.read_text() for path in traced.directory.glob("*.jsonl"))


def test_without_a_folder_verve_never_imports_the_sdk() -> None:
    """The API and the worker import, and trace nothing, with the SDK's tracing refused to them.

    Two libraries Verve depends on load parts of the SDK whenever it is installed (redis-py its
    metrics, langsmith its tracer provider, each behind a `try/except ImportError`), so whether
    it is in `sys.modules` says nothing of Verve. The program refuses the SDK's tracing package to
    the whole process instead: any import of it by Verve would fail the program.
    """
    program = (
        "import importlib.abc, sys\n"
        "class Refuse(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path, target=None):\n"
        "        if (name + '.').startswith('opentelemetry.sdk.trace.'):\n"
        "            raise ModuleNotFoundError(name)\n"
        "sys.meta_path.insert(0, Refuse())\n"
        "from verve.ai.tracing import configure_tracing, span, record_span\n"
        "from verve.core.config import Settings\n"
        "import verve.main, verve.jobs.worker\n"
        "assert configure_tracing(Settings(_env_file=None), 'verve-api') is None\n"
        "with span('copilot.run', **{'verve.status': 'completed'}) as handle:\n"
        "    handle.set(**{'verve.node': 'route'})\n"
        "    record_span('llm.call', duration_ms=3)\n"
        "try:\n"
        "    import opentelemetry.sdk.trace\n"
        "except ImportError:\n"
        "    print('refused')\n"
    )

    found = subprocess.run(  # noqa: S603 - this interpreter, a fixed program
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert (found.returncode, found.stdout.strip()) == (0, "refused"), found.stderr[-2000:]
