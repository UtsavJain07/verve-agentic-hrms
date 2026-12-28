"""The daily span cap: per process and UTC day, one warning a day, and what it counts.

Spans past the cap are dropped and counted (`reason="daily_cap"`); spans no root span opened
never count against it. Nothing is posted: the exporter hands its batch to one that keeps it.
"""

import secrets
import threading
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Final

import pytest
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.trace import SpanContext, Status, StatusCode, TraceFlags

from testkit import LogCapture
from verve.ai.tracing.ids import RootTraces
from verve.ai.tracing.langfuse import DailyCap, LangfuseExporter
from verve.core.config import AppProfile, TracingSettings
from verve.metrics import Metrics, configure_metrics

RUN: Final = uuid.UUID("0193f7a2-6a3c-7d4e-8000-000000000001")
WORKER_TRACE: Final = 0x0193F7A26A3C7D4E80000000000000FF
SAMPLED: Final = TraceFlags(TraceFlags.SAMPLED)
RESOURCE: Final = Resource({"service.name": "verve-api", "service.version": "0.10.0"})
# 23:59 in UTC is already the next day in India: the cap follows UTC.
LATE: Final = datetime(2026, 12, 25, 23, 59, tzinfo=UTC)


class MovingClock:
    """A clock a test moves by hand."""

    def __init__(self, instant: datetime) -> None:
        self.instant = instant

    def now(self) -> datetime:
        return self.instant

    def today(self) -> date:
        return self.instant.date()


class Answering:
    """An exporter that keeps what it is handed and answers as told."""

    def __init__(self, result: SpanExportResult = SpanExportResult.SUCCESS) -> None:
        self.result = result
        self.spans: list[ReadableSpan] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        return self.result

    def shutdown(self) -> None:
        """Nothing to close."""

    def force_flush(self, timeout_millis: int = 30_000) -> bool:  # noqa: ARG002
        return True


def settings(limit: int) -> TracingSettings:
    return TracingSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        langfuse_public_key="pk-lf-" + secrets.token_hex(8),
        langfuse_secret_key="sk-lf-" + secrets.token_hex(16),
        langfuse_base_url="http://127.0.0.1:3000",
        langfuse_project_id="verve-test",
        langfuse_max_spans_per_day=limit,
    )


def tool_calls(count: int, *, trace_id: int = RUN.int) -> list[ReadableSpan]:
    return [
        ReadableSpan(
            name="tool.call",
            context=SpanContext(trace_id, index + 1, is_remote=False, trace_flags=SAMPLED),
            resource=RESOURCE,
            attributes={"verve.tool": "people_search"},
            status=Status(StatusCode.OK),
            start_time=1,
            end_time=2,
        )
        for index in range(count)
    ]


def exporter(
    limit: int, clock: MovingClock, inner: Answering | None = None
) -> tuple[LangfuseExporter, Answering]:
    roots = RootTraces()
    roots.add(RUN.int)
    sink = inner or Answering()
    return LangfuseExporter(sink, settings=settings(limit), clock=clock, roots=roots), sink


def sample(measured: Metrics, line_start: str) -> float | None:
    for line in measured.render().decode().splitlines():
        if line.startswith(line_start + " "):
            return float(line.rsplit(" ", 1)[1])
    return None


@pytest.fixture
def measured() -> Iterator[Metrics]:
    on = configure_metrics(TracingSettings(_env_file=None, metrics_enabled=True), "verve-worker")
    assert on is not None
    yield on
    on.shutdown()


def test_the_cap_grants_up_to_its_limit_then_nothing() -> None:
    cap = DailyCap(5, MovingClock(LATE))

    assert [cap.take(2), cap.take(2), cap.take(2), cap.take(1)] == [2, 2, 1, 0]


def test_a_new_utc_day_starts_a_new_allowance() -> None:
    clock = MovingClock(LATE)
    cap = DailyCap(3, clock)
    assert cap.take(5) == 3

    clock.instant += timedelta(minutes=2)

    assert cap.take(5) == 3


def test_one_warning_a_day_however_often_the_cap_refuses(logs: LogCapture) -> None:
    clock = MovingClock(LATE)
    cap = DailyCap(1, clock)
    for _ in range(4):
        cap.take(2)
    clock.instant += timedelta(days=1)
    for _ in range(3):
        cap.take(2)

    warned = logs.events("langfuse_daily_cap_reached")
    assert [(record["limit"], record["day"]) for record in warned] == [
        (1, "2026-12-25"),
        (1, "2026-12-26"),
    ]


def test_threads_never_take_more_than_the_limit_together() -> None:
    cap = DailyCap(100, MovingClock(LATE))
    granted: list[int] = []
    lock = threading.Lock()

    def take() -> None:
        for _ in range(50):
            got = cap.take(1)
            with lock:
                granted.append(got)

    workers = [threading.Thread(target=take) for _ in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()

    assert sum(granted) == 100


def test_past_the_cap_spans_are_dropped_and_counted(measured: Metrics) -> None:
    chosen, sink = exporter(3, MovingClock(LATE))

    assert chosen.export(tool_calls(2)) is SpanExportResult.SUCCESS
    assert chosen.export(tool_calls(2)) is SpanExportResult.SUCCESS
    assert chosen.export(tool_calls(4)) is SpanExportResult.SUCCESS

    assert len(sink.spans) == 3
    assert sample(measured, "verve_langfuse_spans_exported_total") == 3
    assert sample(measured, 'verve_langfuse_spans_dropped_total{reason="daily_cap"}') == 5


def test_spans_no_root_span_opened_never_count_against_the_cap(measured: Metrics) -> None:
    chosen, sink = exporter(2, MovingClock(LATE))

    chosen.export(tool_calls(10, trace_id=WORKER_TRACE))
    chosen.export(tool_calls(2))

    assert len(sink.spans) == 2
    assert sample(measured, "verve_langfuse_spans_dropped_total") is None
    assert sample(measured, 'verve_langfuse_spans_dropped_total{reason="daily_cap"}') is None


def mcp_request(trace_id: int, **attributes: str) -> ReadableSpan:
    return ReadableSpan(
        name="mcp.request",
        context=SpanContext(trace_id, 1, is_remote=False, trace_flags=SAMPLED),
        resource=RESOURCE,
        attributes={"verve.mcp.method": "tools/call", **attributes},
        status=Status(StatusCode.OK),
        start_time=1,
        end_time=2,
    )


def test_mcp_requests_refused_before_their_token_cost_nothing(measured: Metrics) -> None:
    roots = RootTraces()
    sink = Answering()
    chosen = LangfuseExporter(sink, settings=settings(3), clock=MovingClock(LATE), roots=roots)
    anonymous = [uuid.uuid4() for _ in range(50)]
    for call in anonymous:
        roots.add(call.int)

    chosen.export([mcp_request(call.int, **{"verve.request_id": "x" * 64}) for call in anonymous])
    roots.add(RUN.int)
    chosen.export(tool_calls(3))

    assert [span.name for span in sink.spans] == ["tool.call"] * 3
    assert sample(measured, 'verve_langfuse_spans_dropped_total{reason="daily_cap"}') is None


def test_an_admitted_mcp_request_leaves_without_the_request_id_its_client_chose() -> None:
    chosen, sink = exporter(5, MovingClock(LATE))
    call = str(uuid.uuid4())

    chosen.export(
        [mcp_request(RUN.int, **{"verve.mcp_call_id": call, "verve.request_id": "r" * 16})]
    )

    (sent,) = sink.spans
    assert sent.attributes is not None
    assert sent.attributes["verve.mcp_call_id"] == call
    assert "verve.request_id" not in sent.attributes


def test_a_forgotten_root_exports_nothing_of_its_trace() -> None:
    roots = RootTraces()
    roots.add(RUN.int)
    sink = Answering()
    chosen = LangfuseExporter(sink, settings=settings(5), clock=MovingClock(LATE), roots=roots)

    roots.discard(RUN.int)
    roots.discard(WORKER_TRACE)  # never remembered: nothing happens
    chosen.export(tool_calls(2))

    assert sink.spans == []
    assert len(roots) == 0


def test_a_refused_batch_is_counted_as_an_export_failure(measured: Metrics) -> None:
    chosen, _ = exporter(10, MovingClock(LATE), Answering(SpanExportResult.FAILURE))

    assert chosen.export(tool_calls(3)) is SpanExportResult.FAILURE

    assert sample(measured, 'verve_langfuse_spans_dropped_total{reason="export_failed"}') == 3
    assert sample(measured, "verve_langfuse_spans_exported_total") is None


def test_with_metrics_off_the_cap_still_holds() -> None:
    chosen, sink = exporter(1, MovingClock(LATE))

    chosen.export(tool_calls(3))

    assert len(sink.spans) == 1
