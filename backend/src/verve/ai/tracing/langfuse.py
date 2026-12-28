"""Langfuse export: which spans leave, with which attributes, and how many a day.

Spans reach Langfuse over OTLP (`otlp.py`) only when its four settings are set, and only after
the redacting exporter has checked them (`RedactingExporter(LangfuseExporter(...))`). Of those,
only the AI, graph, tool and MCP spans of traces a root span opened leave (`EXPORTED_SPAN_NAMES`,
`ROOT_SPAN_NAMES`): a model call a worker job made on its own is never sent, and an MCP request
leaves only once its token held (`verve.mcp_call_id`), so anonymous traffic spends nothing of the
cap. The request id a client may choose (`verve.request_id`) stays out. Each span gains the
attributes Langfuse reads (`LANGFUSE_KEYS`), every one derived from an allow-listed value (the
model, the token counts, the conversation's id) or from the process's settings (the profile, the
version), never from text. The keys that would carry text or a person (`FORBIDDEN_KEYS`,
`FORBIDDEN_PREFIXES`) are never set.

A process exports at most `LANGFUSE_MAX_SPANS_PER_DAY` spans a UTC day; past that, spans are
dropped and counted, with one warning a day. The Inspector links a run to its trace without
storing anything: the trace id is the run id (`ids.py`), so `trace_url` builds the address.
The SDK's types are named for the type checker alone.
"""

import threading
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date
from typing import TYPE_CHECKING, Final

import structlog

import verve
from verve.ai.tracing.exporter import SpanSink
from verve.ai.tracing.ids import ROOT_TRACES, RootTraces
from verve.core.clock import Clock
from verve.core.config import TracingSettings
from verve.metrics import metrics

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExportResult

# The spans Langfuse receives: a run and its nodes, tool calls, model calls, retrieval, analytics
# answers, and the MCP request that parents its tool calls.
EXPORTED_SPAN_NAMES: Final = frozenset(
    {
        "copilot.run",
        "copilot.node",
        "tool.call",
        "llm.call",
        "rag.retrieve",
        "analytics.answer",
        "mcp.request",
    }
)
# An MCP request is exported only when it was admitted: its token held, so it has a call id.
MCP_REQUEST: Final = "mcp.request"
MCP_CALL_ID: Final = "verve.mcp_call_id"
# Attributes the redaction allows in the files but Langfuse never receives: a client may choose
# its request id (`X-Request-ID`).
NOT_EXPORTED: Final = frozenset({"verve.request_id"})
# The spans that open a trace of their own (`root_span`); only their traces are exported.
ROOT_SPAN_NAMES: Final = frozenset({"copilot.run", "mcp.request"})

# The attributes Langfuse reads, and the only ones added to a span on its way out.
ENVIRONMENT: Final = "langfuse.environment"  # every span: the profile, such as `dev`
RELEASE: Final = "langfuse.release"  # every span: Verve's version
TRACE_NAME: Final = "langfuse.trace.name"  # a root span: its own name
SESSION_ID: Final = "langfuse.session.id"  # `copilot.run`: the conversation's id
OBSERVATION_TYPE: Final = "langfuse.observation.type"  # `llm.call`: `generation`
REQUEST_MODEL: Final = "gen_ai.request.model"  # `llm.call`: the model that answered
INPUT_TOKENS: Final = "gen_ai.usage.input_tokens"  # `llm.call`: tokens sent
OUTPUT_TOKENS: Final = "gen_ai.usage.output_tokens"  # `llm.call`: tokens received
LANGFUSE_KEYS: Final = frozenset(
    {
        ENVIRONMENT,
        RELEASE,
        TRACE_NAME,
        SESSION_ID,
        OBSERVATION_TYPE,
        REQUEST_MODEL,
        INPUT_TOKENS,
        OUTPUT_TOKENS,
    }
)
GENERATION: Final = "generation"

# Keys Langfuse would show as a person, an input or an output: never set on any span.
FORBIDDEN_KEYS: Final = frozenset(
    {
        "langfuse.user.id",
        "user.id",
        "langfuse.observation.input",
        "langfuse.observation.output",
        "langfuse.trace.input",
        "langfuse.trace.output",
        "input.value",
        "output.value",
        "gen_ai.input.messages",
        "gen_ai.output.messages",
        "gen_ai.tool.call.arguments",
        "gen_ai.tool.call.result",
    }
)
FORBIDDEN_PREFIXES: Final = ("gen_ai.prompt", "gen_ai.completion")

# The spans' allow-listed attributes Langfuse's own are derived from.
THREAD_ID: Final = "verve.thread_id"
MODEL: Final = "verve.model"
TOKENS_INPUT: Final = "verve.tokens.input"
TOKENS_OUTPUT: Final = "verve.tokens.output"
OTLP_PATH: Final = "/api/public/otel/v1/traces"
INGESTION_VERSION: Final = "4"
DAILY_CAP: Final = "daily_cap"
EXPORT_FAILED: Final = "export_failed"

log = structlog.get_logger(__name__)


def langfuse_attributes(
    span: "ReadableSpan", *, environment: str, release: str
) -> dict[str, str | int]:
    """Return the attributes Langfuse reads for a span, derived from allow-listed values only.

    Args:
        span: A redacted span of a root span's trace.
        environment: The process's profile, such as `dev`.
        release: Verve's version.

    Returns:
        The environment and release on every span; the trace's name on a root span; the
        conversation's id on a run; the observation type, model and token counts on a model
        call, as far as the span holds them.
    """
    attributes = span.attributes or {}
    added: dict[str, str | int] = {ENVIRONMENT: environment, RELEASE: release}
    if span.name in ROOT_SPAN_NAMES and span.parent is None:
        added[TRACE_NAME] = span.name
    if span.name == "copilot.run" and isinstance(thread := attributes.get(THREAD_ID), str):
        added[SESSION_ID] = thread
    if span.name == "llm.call":
        added[OBSERVATION_TYPE] = GENERATION
        if isinstance(model := attributes.get(MODEL), str):
            added[REQUEST_MODEL] = model
        for source, target in ((TOKENS_INPUT, INPUT_TOKENS), (TOKENS_OUTPUT, OUTPUT_TOKENS)):
            count = attributes.get(source)
            if isinstance(count, int) and not isinstance(count, bool):
                added[target] = count
    return added


def langfuse_headers(settings: TracingSettings) -> dict[str, str]:
    """Return the headers every export request carries.

    Args:
        settings: Settings with all four Langfuse settings.

    Returns:
        `Authorization: Bearer <secret key>`, `langfuse-project-id` and
        `x-langfuse-ingestion-version: 4`.

    Raises:
        ValueError: If Langfuse export is not configured.
    """
    secret = settings.langfuse_secret_key
    project = settings.langfuse_project_id
    if not settings.langfuse_enabled or secret is None or project is None:
        raise ValueError("Langfuse export is not configured.")
    return {
        "Authorization": f"Bearer {secret.get_secret_value()}",
        "langfuse-project-id": project,
        "x-langfuse-ingestion-version": INGESTION_VERSION,
    }


def otlp_endpoint(settings: TracingSettings) -> str:
    """Return the address spans are posted to: the base URL's OTLP traces path.

    Raises:
        ValueError: If Langfuse export is not configured.
    """
    if not settings.langfuse_enabled or settings.langfuse_base_url is None:
        raise ValueError("Langfuse export is not configured.")
    return f"{settings.langfuse_base_url}{OTLP_PATH}"


def trace_url(settings: TracingSettings, run_id: uuid.UUID) -> str | None:
    """Return the address of a run's trace in Langfuse, or `None` when export is off.

    The trace id is the run id's hex (`ids.py`), so nothing needs to be stored.

    Args:
        settings: The process's settings.
        run_id: The run.

    Returns:
        `<base>/project/<project id>/traces/<run id hex>`, or `None`.
    """
    if not settings.langfuse_enabled:
        return None
    base, project = settings.langfuse_base_url, settings.langfuse_project_id
    return f"{base}/project/{project}/traces/{run_id.hex}"


class DailyCap:
    """How many spans a process may still export today, in UTC; safe to use from any thread.

    Args:
        limit: The spans a day.
        clock: Real time.
    """

    def __init__(self, limit: int, clock: Clock) -> None:
        self.limit = limit
        self._clock = clock
        self._day: date | None = None
        self._used = 0
        self._warned: date | None = None
        self._lock = threading.Lock()

    def take(self, wanted: int) -> int:
        """Take up to `wanted` of today's spans; return how many were granted.

        The first time a day's spans run out, one warning is logged.
        """
        with self._lock:
            today = self._clock.now().astimezone(UTC).date()
            if today != self._day:
                self._day, self._used = today, 0
            granted = max(0, min(wanted, self.limit - self._used))
            self._used += granted
            first_refusal = granted < wanted and self._warned != today
            if first_refusal:
                self._warned = today
        if first_refusal:
            log.warning("langfuse_daily_cap_reached", limit=self.limit, day=today.isoformat())
        return granted


class LangfuseExporter:
    """Chooses the spans Langfuse receives, adds its attributes, and keeps the daily cap.

    It sits between the redacting exporter and the OTLP exporter, so what it reads is already
    redacted. Spans of other names, and spans of traces no root span opened, are left out
    without counting against the cap.

    Args:
        inner: The exporter that sends what is chosen (`OtlpJsonExporter`).
        settings: The process's settings: the profile and the daily cap.
        clock: Real time, for the cap's UTC day.
        roots: The trace ids root spans were given.
    """

    def __init__(
        self,
        inner: SpanSink,
        *,
        settings: TracingSettings,
        clock: Clock,
        roots: RootTraces = ROOT_TRACES,
    ) -> None:
        self.inner = inner
        self.environment = settings.app_profile.value
        self.release = verve.__version__
        self.cap = DailyCap(settings.langfuse_max_spans_per_day, clock)
        self._roots = roots

    def chosen(self, span: "ReadableSpan") -> bool:
        """Whether a span goes to Langfuse: one of its names, in a trace a root span opened.

        An MCP request goes only when it was admitted (it carries its call id).
        """
        context = span.context
        if span.name == MCP_REQUEST and MCP_CALL_ID not in (span.attributes or {}):
            return False
        return (
            span.name in EXPORTED_SPAN_NAMES
            and context is not None
            and context.trace_id in self._roots
        )

    def export(self, spans: "Sequence[ReadableSpan]") -> "SpanExportResult":
        """Send the chosen spans of a batch within today's cap, with Langfuse's attributes."""
        chosen = [span for span in spans if self.chosen(span)]
        granted = self.cap.take(len(chosen))
        if granted < len(chosen):
            metrics().langfuse_dropped(DAILY_CAP, len(chosen) - granted)
        if not granted:
            return _result(ok=True)
        batch = [self.mapped(span) for span in chosen[:granted]]
        result = self.inner.export(batch)
        if result is _result(ok=True):
            metrics().langfuse_exported(len(batch))
        else:
            metrics().langfuse_dropped(EXPORT_FAILED, len(batch))
        return result

    def mapped(self, span: "ReadableSpan") -> "ReadableSpan":
        """Return a copy of a span with Langfuse's attributes added."""
        from opentelemetry.sdk.trace import ReadableSpan  # noqa: PLC0415

        attributes: Mapping[str, object] = {
            key: value for key, value in (span.attributes or {}).items() if key not in NOT_EXPORTED
        }
        added = langfuse_attributes(span, environment=self.environment, release=self.release)
        return ReadableSpan(
            name=span.name,
            context=span.context,
            parent=span.parent,
            resource=span.resource,
            attributes={**attributes, **added},  # type: ignore[dict-item]
            kind=span.kind,
            status=span.status,
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )

    def shutdown(self) -> None:
        """Shut the inner exporter down."""
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        """Flush the inner exporter."""
        return self.inner.force_flush(timeout_millis)


def _result(*, ok: bool) -> "SpanExportResult":
    # Imported on first use: the SDK is loaded only once tracing is configured.
    from opentelemetry.sdk.trace.export import SpanExportResult  # noqa: PLC0415

    return SpanExportResult.SUCCESS if ok else SpanExportResult.FAILURE
