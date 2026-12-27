"""Verve's tracer provider: built from the settings, and never installed as the global one.

A global provider would let any library that traces (FastAPI's own telemetry, say) record spans
with attributes nobody chose, so Verve keeps its provider to itself and `span` reaches it
directly. The OpenTelemetry SDK is imported only when `TRACE_DIR` is set.

Configuring also registers the process's secret values (the JWT key, the web app's shared key,
the providers' keys) with the log processor, tracing or not, so no log line carries one.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, cast

import verve
from verve.ai.tracing.exporter import JsonlSpanExporter, RedactingExporter
from verve.ai.tracing.redact import configured_secrets, use_secrets
from verve.core.config import TracingSettings

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.trace import Tracer

type TracingService = Literal["verve-api", "verve-worker", "verve-eval"]
"""The process a span comes from, recorded as the span's `service.name`."""

INSTRUMENTATION: Final = "verve"


class _Active:
    """The tracer spans go to, while a configured tracing is running; `None` means off."""

    tracer: "Tracer | None" = None
    tracing: "Tracing | None" = None


@dataclass(frozen=True, slots=True)
class Tracing:
    """A process's tracing once configured: where its spans go, and how to stop it.

    Attributes:
        service: The process's service name.
        directory: The folder its spans are written to.
        provider: Verve's tracer provider, which no library sees.
    """

    service: TracingService
    directory: Path
    provider: "TracerProvider | None" = field(default=None, repr=False, compare=False)

    def shutdown(self) -> None:
        """Write the spans still buffered and close the files; spans opened later are dropped."""
        if _Active.tracing is self:
            _Active.tracer = None
            _Active.tracing = None
        if self.provider is not None:
            self.provider.shutdown()


def active_tracer() -> "Tracer | None":
    """Return the tracer spans go to, or `None` when tracing is off."""
    return _Active.tracer


def configure_tracing(settings: TracingSettings, service: TracingService) -> Tracing | None:
    """Set up the process's tracing from its settings.

    The provider samples every span, names the service and Verve's version as its resource,
    and sends spans in batches through the redacting exporter to the JSON-lines files. It is
    kept here, never handed to OpenTelemetry as the global provider, and it does not register
    its own exit handler: the process shuts it down last.

    Args:
        settings: The process's settings; `trace_dir` says where spans go.
        service: The process's service name.

    Returns:
        The tracing to shut down when the process stops, or `None` when tracing is off (no
        `TRACE_DIR`).
    """
    secrets = configured_secrets(settings)
    use_secrets(secrets)
    if settings.trace_dir is None:
        return None
    # Imported here only: without TRACE_DIR the SDK is never loaded.
    from opentelemetry.sdk.resources import Resource  # noqa: PLC0415
    from opentelemetry.sdk.trace import TracerProvider  # noqa: PLC0415
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter  # noqa: PLC0415
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON  # noqa: PLC0415

    directory = settings.trace_dir
    resource = Resource({"service.name": service, "service.version": verve.__version__})
    provider = TracerProvider(sampler=ALWAYS_ON, resource=resource, shutdown_on_exit=False)
    exporter = RedactingExporter(JsonlSpanExporter(directory), secrets)
    # The exporters keep the SDK's exporter interface without subclassing it, so their module
    # loads without the SDK.
    provider.add_span_processor(BatchSpanProcessor(cast(SpanExporter, exporter)))
    tracing = Tracing(service=service, directory=directory, provider=provider)
    if _Active.tracing is not None:
        _Active.tracing.shutdown()
    _Active.tracer = provider.get_tracer(INSTRUMENTATION, verve.__version__)
    _Active.tracing = tracing
    return tracing
