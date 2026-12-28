"""OTLP/HTTP as JSON: the body's shape, the keys that may leave, and how a post is retried.

Posts go through `httpx.MockTransport` only: nothing leaves the process.
"""

import json
from collections.abc import Callable
from typing import Final

import httpx
import pytest
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import SpanContext, SpanKind, Status, StatusCode, TraceFlags

from testkit import LogCapture
from verve.ai.tracing.langfuse import FORBIDDEN_KEYS, LANGFUSE_KEYS
from verve.ai.tracing.otlp import (
    EXPORTED_KEYS,
    OtlpJsonExporter,
    encode,
    encode_span,
    retry_after_seconds,
    typed_value,
)
from verve.ai.tracing.redact import ALLOWED_ATTRIBUTES, REDACTED_KEYS

TRACE: Final = 0x0193F7A26A3C7D4E8000000000000001
ENDPOINT: Final = "http://127.0.0.1:9/api/public/otel/v1/traces"
SAMPLED: Final = TraceFlags(TraceFlags.SAMPLED)
API: Final = Resource({"service.name": "verve-api", "service.version": "0.10.0", "host": "a"})
WORKER: Final = Resource({"service.name": "verve-worker", "service.version": "0.10.0"})
SCOPE: Final = InstrumentationScope("verve", "0.10.0")

type Handler = Callable[[httpx.Request], httpx.Response]


def finished(
    span_id: int = 0x0A,
    *,
    name: str = "llm.call",
    parent: int | None = None,
    resource: Resource = API,
    attributes: dict[str, object] | None = None,
    status: StatusCode = StatusCode.OK,
) -> ReadableSpan:
    return ReadableSpan(
        name=name,
        context=SpanContext(TRACE, span_id, is_remote=False, trace_flags=SAMPLED),
        parent=None
        if parent is None
        else SpanContext(TRACE, parent, is_remote=False, trace_flags=SAMPLED),
        resource=resource,
        attributes=attributes or {"verve.model": "llama-4-scout"},  # type: ignore[arg-type]
        kind=SpanKind.INTERNAL,
        status=Status(status),
        start_time=1_766_620_800_000_000_000,
        end_time=1_766_620_800_250_000_000,
        instrumentation_scope=SCOPE,
    )


class Posts:
    """A mock receiver that answers from a list of statuses and keeps every request."""

    def __init__(self, *answers: httpx.Response) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []
        self.slept: list[float] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answers.pop(0)

    def exporter(self, handler: Handler | None = None) -> OtlpJsonExporter:
        client = httpx.Client(transport=httpx.MockTransport(handler or self.handle))
        return OtlpJsonExporter(
            endpoint=ENDPOINT,
            headers={"langfuse-project-id": "verve-test"},
            client=client,
            sleep=self.slept.append,
        )


def test_the_body_is_otlp_json_with_hex_ids_string_times_and_typed_values() -> None:
    span = finished(
        0x0B,
        parent=0x0A,
        attributes={
            "verve.model": "llama-4-scout",
            "verve.tokens.input": 120,
            "verve.degraded": True,
            "gen_ai.request.model": "llama-4-scout",
        },
        status=StatusCode.ERROR,
    )

    body = encode([span])

    [resource_spans] = body["resourceSpans"]
    assert resource_spans["resource"]["attributes"] == [
        {"key": "service.name", "value": {"stringValue": "verve-api"}},
        {"key": "service.version", "value": {"stringValue": "0.10.0"}},
    ]
    [scope_spans] = resource_spans["scopeSpans"]
    assert scope_spans["scope"] == {"name": "verve", "version": "0.10.0"}
    [encoded] = scope_spans["spans"]
    assert encoded == {
        "traceId": "0193f7a26a3c7d4e8000000000000001",
        "spanId": "000000000000000b",
        "parentSpanId": "000000000000000a",
        "name": "llm.call",
        "kind": 1,
        "startTimeUnixNano": "1766620800000000000",
        "endTimeUnixNano": "1766620800250000000",
        "attributes": [
            {"key": "verve.model", "value": {"stringValue": "llama-4-scout"}},
            {"key": "verve.tokens.input", "value": {"intValue": "120"}},
            {"key": "verve.degraded", "value": {"boolValue": True}},
            {"key": "gen_ai.request.model", "value": {"stringValue": "llama-4-scout"}},
        ],
        "status": {"code": 2},
    }
    assert (len(encoded["traceId"]), len(encoded["spanId"])) == (32, 16)


def test_a_root_span_has_no_parent_id_and_status_codes_are_otlps() -> None:
    root = encode_span(finished(name="copilot.run", status=StatusCode.UNSET))
    ok = encode_span(finished(status=StatusCode.OK))

    assert "parentSpanId" not in root
    assert (root["status"], ok["status"]) == ({"code": 0}, {"code": 1})


def test_spans_are_grouped_by_resource_then_scope_in_first_seen_order() -> None:
    body = encode([finished(1), finished(2, resource=WORKER), finished(3)])

    services = [
        group["resource"]["attributes"][0]["value"]["stringValue"]
        for group in body["resourceSpans"]
    ]
    assert services == ["verve-api", "verve-worker"]
    api_ids = [s["spanId"] for s in body["resourceSpans"][0]["scopeSpans"][0]["spans"]]
    assert api_ids == ["0000000000000001", "0000000000000003"]


def test_only_allow_listed_and_langfuse_keys_leave() -> None:
    planted = dict.fromkeys(FORBIDDEN_KEYS, "x") | {
        "gen_ai.prompt.0.content": "the question",
        "gen_ai.completion.0.content": "the answer",
        REDACTED_KEYS: 3,
        "http.url": "/api/v1/people?email=a@example.com",
        "verve.run_id": "0193f7a2-6a3c-7d4e-8000-000000000001",
    }

    [encoded] = encode([finished(attributes=planted)])["resourceSpans"][0]["scopeSpans"][0]["spans"]

    assert [item["key"] for item in encoded["attributes"]] == ["verve.run_id"]
    assert frozenset(ALLOWED_ATTRIBUTES) | LANGFUSE_KEYS == EXPORTED_KEYS
    assert not EXPORTED_KEYS & FORBIDDEN_KEYS
    assert REDACTED_KEYS not in EXPORTED_KEYS


def test_typed_values_keep_flags_apart_from_numbers() -> None:
    assert typed_value(True) == {"boolValue": True}
    assert typed_value(2**62) == {"intValue": str(2**62)}
    assert typed_value(0.25) == {"doubleValue": 0.25}
    assert typed_value("ok") == {"stringValue": "ok"}
    assert typed_value(["a"]) is None
    assert typed_value(None) is None


@pytest.mark.parametrize(
    ("header", "wait"),
    [
        (None, 1.0),
        ("0", 0.0),
        ("2", 2.0),
        ("5", 5.0),
        (" 3 ", 3.0),
        ("6", None),
        ("-1", None),
        ("Wed, 24 Dec 2026 10:00:00 GMT", None),
    ],
)
def test_retry_after_is_waited_for_only_up_to_five_seconds(
    header: str | None, wait: float | None
) -> None:
    assert retry_after_seconds(header) == wait


def test_a_batch_is_posted_once_as_compact_json_with_the_headers() -> None:
    posts = Posts(httpx.Response(200))
    exporter = posts.exporter()

    assert exporter.export([finished()]) is SpanExportResult.SUCCESS

    [request] = posts.requests
    assert str(request.url) == ENDPOINT
    assert request.method == "POST"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["langfuse-project-id"] == "verve-test"
    assert b" " not in request.content
    assert json.loads(request.content) == encode([finished()])
    assert posts.slept == []


@pytest.mark.parametrize("first", [429, 500, 503])
def test_a_rate_limit_or_server_error_is_retried_once_after_its_wait(first: int) -> None:
    posts = Posts(httpx.Response(first, headers={"Retry-After": "2"}), httpx.Response(200))

    assert posts.exporter().export([finished()]) is SpanExportResult.SUCCESS
    assert (len(posts.requests), posts.slept) == (2, [2.0])


def test_without_retry_after_the_retry_waits_one_second() -> None:
    posts = Posts(httpx.Response(500), httpx.Response(200))

    assert posts.exporter().export([finished()]) is SpanExportResult.SUCCESS
    assert posts.slept == [1.0]


def test_a_second_failure_drops_the_batch_and_logs_status_and_count(logs: LogCapture) -> None:
    posts = Posts(httpx.Response(500), httpx.Response(502))

    assert posts.exporter().export([finished(1), finished(2)]) is SpanExportResult.FAILURE

    assert len(posts.requests) == 2
    [failed] = logs.events("langfuse_export_failed")
    assert (failed["status"], failed["count"]) == (502, 2)
    assert "llama" not in logs.text


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(429, headers={"Retry-After": "30"}),
        httpx.Response(503, headers={"Retry-After": "Wed, 24 Dec 2026 10:00:00 GMT"}),
        httpx.Response(400),
        httpx.Response(401),
    ],
)
def test_a_long_wait_or_a_refusal_drops_the_batch_without_a_retry(answer: httpx.Response) -> None:
    posts = Posts(answer)

    assert posts.exporter().export([finished()]) is SpanExportResult.FAILURE
    assert (len(posts.requests), posts.slept) == (1, [])


def test_an_unreachable_receiver_fails_without_raising(logs: LogCapture) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    exporter = Posts().exporter(refuse)

    assert exporter.export([finished()]) is SpanExportResult.FAILURE
    [failed] = logs.events("langfuse_export_failed")
    assert failed["status"] is None


def test_an_empty_batch_posts_nothing_and_after_shutdown_batches_are_refused() -> None:
    posts = Posts(httpx.Response(200))
    exporter = posts.exporter()

    assert exporter.export([]) is SpanExportResult.SUCCESS
    assert exporter.force_flush() is True
    exporter.shutdown()

    assert exporter.export([finished()]) is SpanExportResult.FAILURE
    assert posts.requests == []
