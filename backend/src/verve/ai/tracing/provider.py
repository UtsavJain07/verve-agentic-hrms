"""Verve's tracer provider: built from the settings, and never installed as the global one.

A global provider would let any library that traces (FastAPI's own telemetry, say) record spans
with attributes nobody chose, so Verve keeps its provider to itself and `span` reaches it
directly. The provider exists when `TRACE_DIR` is set or Langfuse export is configured (all four
`LANGFUSE_*` settings); otherwise tracing is off and the OpenTelemetry SDK is never imported.

Spans leave through one batch processor per destination, each behind the redacting exporter, so
the allow-list and the masking always run first: the JSON-lines files with `TRACE_DIR`, and the
Langfuse exporter over OTLP with Langfuse (batches of 512 spans at most, every 5 seconds, 10
seconds to send; a full queue drops spans, so no request ever waits on export). Only the spans
the Langfuse exporter would send enter its queue (`only_chosen`), and while Langfuse is down the
SDK's warning for each dropped span is let through once a minute (`QueueFullFilter`), so an
outage neither fills the queue with spans it would never send nor floods the log on the request
path. The provider's id generator gives a run's spans the run id as their trace id (`ids.py`).

Configuring also registers the process's secret values (the JWT key, the web app's shared key,
the providers' keys, the Langfuse keys, the metrics token) with the log processor, tracing or
not, so no log line carries one.
"""

import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, cast

import verve
from verve.ai.tracing.exporter import JsonlSpanExporter, RedactingExporter
from verve.ai.tracing.ids import RootIdGenerator
from verve.ai.tracing.redact import configured_secrets, use_secrets
from verve.core.clock import SystemClock
from verve.core.config import TracingSettings

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
    from opentelemetry.trace import Tracer

type TracingService = Literal["verve-api", "verve-worker", "verve-eval"]
"""The process a span comes from, recorded as the span's `service.name`."""

INSTRUMENTATION: Final = "verve"
# The Langfuse processor's batch: at most 512 spans queued and sent at once, every 5 seconds,
# with 10 seconds to send them.
EXPORT_QUEUE_SPANS: Final = 512
EXPORT_SCHEDULE_MILLIS: Final = 5000
EXPORT_TIMEOUT_MILLIS: Final = 10_000
MILLIS_PER_SECOND: Final = 1000
# The SDK's batch processors warn through this logger once for every span a full queue drops.
QUEUE_FULL_LOGGER: Final = "opentelemetry.sdk._shared_internal"
QUEUE_FULL_PREFIX: Final = "Queue full"
QUEUE_FULL_EVERY_SECONDS: Final = 60.0


class _Active:
    """The tracer spans go to, while a configured tracing is running; `None` means off."""

    tracer: "Tracer | None" = None
    tracing: "Tracing | None" = None


@dataclass(frozen=True, slots=True)
class Tracing:
    """A process's tracing once configured: where its spans go, and how to stop it.

    Attributes:
        service: The process's service name.
        directory: The folder its spans are written to; `None` when only Langfuse gets them.
        provider: Verve's tracer provider, which no library sees.
        export: The settings spans are exported to Langfuse with; `None` when export is off.
    """

    service: TracingService
    directory: Path | None
    provider: "TracerProvider | None" = field(default=None, repr=False, compare=False)
    export: TracingSettings | None = field(default=None, repr=False, compare=False)

    def shutdown(self) -> None:
        """Send the spans still buffered and close the files; spans opened later are dropped."""
        if _Active.tracing is self:
            _Active.tracer = None
            _Active.tracing = None
        if self.provider is not None:
            self.provider.shutdown()


def active_tracer() -> "Tracer | None":
    """Return the tracer spans go to, or `None` when tracing is off."""
    return _Active.tracer


def trace_link(run_id: uuid.UUID) -> str | None:
    """Return the address of a run's trace in Langfuse, or `None` while export is off.

    Args:
        run_id: The run.

    Returns:
        The trace's address in the Langfuse project spans are exported to (`trace_url`).
    """
    tracing = _Active.tracing
    if tracing is None or tracing.export is None:
        return None
    # Loaded already: export is on, so the Langfuse processor imported it.
    from verve.ai.tracing.langfuse import trace_url  # noqa: PLC0415

    return trace_url(tracing.export, run_id)


def configure_tracing(settings: TracingSettings, service: TracingService) -> Tracing | None:
    """Set up the process's tracing from its settings.

    The provider samples every span, names the service and Verve's version as its resource,
    and sends spans in batches through the redacting exporter to the JSON-lines files, to
    Langfuse, or to both. It is kept here, never handed to OpenTelemetry as the global provider,
    and it does not register its own exit handler: the process shuts it down last.

    Args:
        settings: The process's settings: `trace_dir` and the Langfuse settings say where spans
            go.
        service: The process's service name.

    Returns:
        The tracing to shut down when the process stops, or `None` when tracing is off (no
        `TRACE_DIR` and no Langfuse export).
    """
    secrets = configured_secrets(settings)
    use_secrets(secrets)
    exported = settings.langfuse_enabled
    if settings.trace_dir is None and not exported:
        return None
    # Imported here only: with tracing off the SDK is never loaded.
    from opentelemetry.sdk.resources import Resource  # noqa: PLC0415
    from opentelemetry.sdk.trace import TracerProvider  # noqa: PLC0415
    from opentelemetry.sdk.trace.id_generator import IdGenerator  # noqa: PLC0415
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON  # noqa: PLC0415

    resource = Resource({"service.name": service, "service.version": verve.__version__})
    provider = TracerProvider(
        sampler=ALWAYS_ON,
        resource=resource,
        shutdown_on_exit=False,
        # The generator keeps the SDK's interface without subclassing it (`ids.py`).
        id_generator=cast(IdGenerator, RootIdGenerator()),
    )
    if settings.trace_dir is not None:
        provider.add_span_processor(_files_processor(settings.trace_dir, secrets))
    if exported:
        provider.add_span_processor(_langfuse_processor(settings, secrets))
    tracing = Tracing(
        service=service,
        directory=settings.trace_dir,
        provider=provider,
        export=settings if exported else None,
    )
    if _Active.tracing is not None:
        _Active.tracing.shutdown()
    _Active.tracer = provider.get_tracer(INSTRUMENTATION, verve.__version__)
    _Active.tracing = tracing
    return tracing


def _files_processor(directory: Path, secrets: tuple[str, ...]) -> "SpanProcessor":
    """The processor that writes redacted spans to the JSON-lines files."""
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter  # noqa: PLC0415

    exporter = RedactingExporter(JsonlSpanExporter(directory), secrets)
    # The exporters keep the SDK's exporter interface without subclassing it, so their module
    # loads without the SDK.
    return BatchSpanProcessor(cast(SpanExporter, exporter))


def _langfuse_processor(settings: TracingSettings, secrets: tuple[str, ...]) -> "SpanProcessor":
    """The processor that sends redacted spans of root traces to Langfuse over OTLP."""
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter  # noqa: PLC0415

    # Imported here only: without export, neither they nor `httpx` are loaded by tracing.
    from verve.ai.tracing.langfuse import (  # noqa: PLC0415
        LangfuseExporter,
        langfuse_headers,
        otlp_endpoint,
    )
    from verve.ai.tracing.otlp import OtlpJsonExporter  # noqa: PLC0415

    sender = OtlpJsonExporter(
        endpoint=otlp_endpoint(settings),
        headers=langfuse_headers(settings),
        timeout=EXPORT_TIMEOUT_MILLIS / MILLIS_PER_SECOND,
    )
    chosen = LangfuseExporter(sender, settings=settings, clock=SystemClock())
    quiet_queue_full()
    batches = BatchSpanProcessor(
        cast(SpanExporter, RedactingExporter(chosen, secrets)),
        max_queue_size=EXPORT_QUEUE_SPANS,
        schedule_delay_millis=EXPORT_SCHEDULE_MILLIS,
        export_timeout_millis=EXPORT_TIMEOUT_MILLIS,
    )
    return only_chosen(batches, chosen.chosen)


def only_chosen(
    inner: "SpanProcessor", chosen: Callable[["ReadableSpan"], bool]
) -> "SpanProcessor":
    """Wrap a processor so that only the spans `chosen` accepts reach it when they end.

    Args:
        inner: The processor that queues and exports.
        chosen: Whether a span would be sent (`LangfuseExporter.chosen`).

    Returns:
        A processor that passes every call through, and a span's end only when it is chosen.
    """
    from opentelemetry.context import Context  # noqa: PLC0415
    from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor  # noqa: PLC0415

    class OnlyChosen(SpanProcessor):
        """Queues only the spans the exporter would send."""

        def on_start(self, span: Span, parent_context: Context | None = None) -> None:
            inner.on_start(span, parent_context=parent_context)

        def _on_ending(self, span: Span) -> None:
            inner._on_ending(span)  # noqa: SLF001 - the SDK's own hook, passed through

        def on_end(self, span: ReadableSpan) -> None:
            if chosen(span):
                inner.on_end(span)

        def shutdown(self) -> None:
            inner.shutdown()

        def force_flush(self, timeout_millis: int = 30_000) -> bool:
            return inner.force_flush(timeout_millis)

    return OnlyChosen()


class QueueFullFilter(logging.Filter):
    """Let the SDK's "Queue full" warning through at most once a period; other records pass.

    Args:
        every: The seconds between two warnings let through.
        clock: A monotonic clock, in seconds.
    """

    def __init__(
        self, every: float = QUEUE_FULL_EVERY_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        super().__init__()
        self._every = every
        self._clock = clock
        self._last: float | None = None
        self._lock = threading.Lock()

    def filter(self, record: logging.LogRecord) -> bool:
        """Whether a record is written."""
        if not str(record.msg).startswith(QUEUE_FULL_PREFIX):
            return True
        now = self._clock()
        with self._lock:
            if self._last is not None and now - self._last < self._every:
                return False
            self._last = now
            return True


def quiet_queue_full() -> None:
    """Fit the SDK's queue logger with one `QueueFullFilter`, however often tracing starts."""
    logger = logging.getLogger(QUEUE_FULL_LOGGER)
    if not any(isinstance(existing, QueueFullFilter) for existing in logger.filters):
        logger.addFilter(QueueFullFilter())
