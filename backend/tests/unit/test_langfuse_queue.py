"""The Langfuse queue holds only spans it would send, and a full queue warns once a minute."""

import logging
from collections.abc import Sequence

from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

from verve.ai.tracing.provider import (
    QUEUE_FULL_LOGGER,
    QueueFullFilter,
    only_chosen,
    quiet_queue_full,
)


class Keeping(SpanExporter):
    """Keeps every span it is handed."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.names.extend(span.name for span in spans)
        return SpanExportResult.SUCCESS


class Clock:
    """A monotonic clock a test moves by hand."""

    def __init__(self) -> None:
        self.seconds = 1000.0

    def __call__(self) -> float:
        return self.seconds


def record(message: str) -> logging.LogRecord:
    return logging.LogRecord(
        QUEUE_FULL_LOGGER, logging.WARNING, __file__, 1, message, ("span",), None
    )


def test_only_the_chosen_spans_reach_the_processor_behind() -> None:
    kept = Keeping()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(
        only_chosen(SimpleSpanProcessor(kept), lambda span: span.name == "tool.call")
    )
    tracer = provider.get_tracer("test")

    with tracer.start_as_current_span("mcp.request"):
        with tracer.start_as_current_span("tool.call"):
            pass
        with tracer.start_as_current_span("db.query"):
            pass
    provider.force_flush()
    provider.shutdown()

    assert kept.names == ["tool.call"]


def test_a_full_queue_warns_once_a_minute_and_other_records_pass() -> None:
    clock = Clock()
    quiet = QueueFullFilter(every=60.0, clock=clock)

    assert quiet.filter(record("Queue full, dropping %s."))
    assert not quiet.filter(record("Queue full, dropping %s."))
    clock.seconds += 59.9
    assert not quiet.filter(record("Queue full, dropping %s."))
    clock.seconds += 0.2
    assert quiet.filter(record("Queue full, dropping %s."))
    assert quiet.filter(record("Exception while exporting %s."))


def test_the_filter_is_fitted_once_however_often_tracing_starts() -> None:
    logger = logging.getLogger(QUEUE_FULL_LOGGER)
    before = [existing for existing in logger.filters if isinstance(existing, QueueFullFilter)]
    try:
        quiet_queue_full()
        quiet_queue_full()
        fitted = [existing for existing in logger.filters if isinstance(existing, QueueFullFilter)]
        assert len(fitted) == 1
    finally:
        for existing in list(logger.filters):
            if isinstance(existing, QueueFullFilter) and existing not in before:
                logger.removeFilter(existing)
