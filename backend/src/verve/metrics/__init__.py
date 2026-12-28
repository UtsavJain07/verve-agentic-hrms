"""Metrics: counters, gauges and histograms of the API and the worker, served to Prometheus.

`METRICS_ENABLED` switches them on (off by default). Off, `configure_metrics` returns `None`,
`metrics()` returns an object whose every method does nothing, `/metrics` answers 404, and no
module under `verve.metrics.` is imported: only this package, which imports the settings alone.
The instruments' names are fixed here, and their labels come from fixed sets (route templates,
model ids, purposes, checks, tasks), so the number of series stays bounded.

On, `configure_metrics` builds Verve's own meter provider (`provider.py`, never OpenTelemetry's
global one) and returns the live metrics, which `metrics()` gives from then on until they shut
down. Code anywhere records through `metrics()`, the same calls whether metrics are on or off.
"""

from dataclasses import dataclass
from typing import Final, Literal

import structlog

from verve.core.config import TracingSettings

type MetricsService = Literal["verve-api", "verve-worker"]
"""The process the metrics come from."""

# HTTP: requests by method, route template and status class; their durations; those in flight;
# the open event streams.
HTTP_REQUESTS: Final = "verve_http_requests"
HTTP_REQUEST_DURATION: Final = "verve_http_request_duration_seconds"
HTTP_IN_FLIGHT: Final = "verve_http_in_flight"
SSE_CONNECTIONS: Final = "verve_sse_connections"
# The main and AI connection pools, by state.
DB_POOL_CONNECTIONS: Final = "verve_db_pool_connections"
# Model calls: by model, purpose and outcome; tokens; durations; failovers; what each model has
# left today; whether its breaker is open.
LLM_CALLS: Final = "verve_llm_calls"
LLM_TOKENS: Final = "verve_llm_tokens"
LLM_CALL_DURATION: Final = "verve_llm_call_duration_seconds"
LLM_FAILOVERS: Final = "verve_llm_failovers"
LLM_REQUESTS_LEFT_TODAY: Final = "verve_llm_requests_left_today"
LLM_BREAKER_OPEN: Final = "verve_llm_breaker_open"
# The assistant: guardrail events by check and action, runs by outcome, approvals waiting.
GUARDRAIL_EVENTS: Final = "verve_guardrail_events"
COPILOT_RUNS: Final = "verve_copilot_runs"
APPROVALS_PENDING: Final = "verve_approvals_pending"
# The AI bulkhead: places in use, and requests refused as busy.
AI_BULKHEAD_IN_USE: Final = "verve_ai_bulkhead_in_use"
AI_BULKHEAD_REJECTED: Final = "verve_ai_bulkhead_rejected"
# Spans sent to Langfuse, and spans dropped by reason.
LANGFUSE_SPANS_EXPORTED: Final = "verve_langfuse_spans_exported"
LANGFUSE_SPANS_DROPPED: Final = "verve_langfuse_spans_dropped"
# The worker: jobs by queue and status, job runs and their durations by task and outcome, and
# the domain events not yet relayed.
JOBS: Final = "verve_jobs"
JOB_RUNS: Final = "verve_job_runs"
JOB_DURATION: Final = "verve_job_duration_seconds"
OUTBOX_PENDING: Final = "verve_outbox_pending"

INSTRUMENT_NAMES: Final = (
    HTTP_REQUESTS,
    HTTP_REQUEST_DURATION,
    HTTP_IN_FLIGHT,
    SSE_CONNECTIONS,
    DB_POOL_CONNECTIONS,
    LLM_CALLS,
    LLM_TOKENS,
    LLM_CALL_DURATION,
    LLM_FAILOVERS,
    LLM_REQUESTS_LEFT_TODAY,
    LLM_BREAKER_OPEN,
    GUARDRAIL_EVENTS,
    COPILOT_RUNS,
    APPROVALS_PENDING,
    AI_BULKHEAD_IN_USE,
    AI_BULKHEAD_REJECTED,
    LANGFUSE_SPANS_EXPORTED,
    LANGFUSE_SPANS_DROPPED,
    JOBS,
    JOB_RUNS,
    JOB_DURATION,
    OUTBOX_PENDING,
)


class Metrics:
    """A process's instruments. This one records nothing: it is what `metrics()` gives when off.

    The live metrics (`instruments.LiveMetrics`) record each call; every label value comes from
    a fixed set, never from text.
    """

    def render(self) -> bytes:
        """Return the metrics in Prometheus's text format; empty when nothing is kept."""
        return b""

    def shutdown(self) -> None:
        """Stop keeping metrics; later records are dropped."""

    def http_request(self, method: str, route: str, status: int, seconds: float | None) -> None:
        """Count one HTTP request by method, route template and status, with its duration.

        Args:
            method: The request's method, such as `GET`.
            route: The matched route's template, or `other`.
            status: The response's status code.
            seconds: How long it took; `None` for an event stream, whose length says nothing.
        """

    def in_flight(self, change: int) -> None:
        """Add `change` (1 or -1) to the HTTP requests being served."""

    def sse_connections(self, route: str, change: int) -> None:
        """Add `change` (1 or -1) to the event streams open on a route template."""

    def llm_call(  # noqa: PLR0913 - keyword-only, one per ledger column read
        self,
        *,
        model: str,
        purpose: str,
        outcome: str,
        input_tokens: int,
        output_tokens: int,
        seconds: float,
        failover_from: str | None,
    ) -> None:
        """Count one model call, from its ledger row.

        Args:
            model: The model that answered, or tried to.
            purpose: Why it was called.
            outcome: `ok`, `rate_limited`, `error`, `replayed` or `fake`.
            input_tokens: Tokens sent.
            output_tokens: Tokens received.
            seconds: How long the call took.
            failover_from: The model it failed over from, if it did.
        """

    def job_run(self, task: str, outcome: str, seconds: float) -> None:
        """Count one run of the job `task`, with its outcome and how long it took."""

    def guardrail_event(self, check: str, action: str) -> None:
        """Count one guardrail event of `check` that led to `action`."""

    def copilot_run(self, outcome: str) -> None:
        """Count one run segment of the assistant by where it stopped, such as `completed`."""

    def bulkhead_in_use(self, change: int) -> None:
        """Add `change` (1 or -1) to the bulkhead places held."""

    def bulkhead_rejected(self) -> None:
        """Count one model-backed request refused as busy."""

    def langfuse_exported(self, count: int) -> None:
        """Count spans Langfuse accepted."""

    def langfuse_dropped(self, reason: str, count: int) -> None:
        """Count spans not sent to Langfuse, by reason (`daily_cap`, `export_failed`)."""


NO_METRICS: Final = Metrics()


@dataclass(slots=True)
class _Configured:
    """The process's metrics, while configured ones are running; `None` means off."""

    metrics: Metrics | None = None


_configured = _Configured()


log = structlog.get_logger(__name__)


def configure_metrics(settings: TracingSettings, service: MetricsService) -> Metrics | None:
    """Set up the process's metrics as its settings say.

    Args:
        settings: The process's settings; `METRICS_ENABLED` decides.
        service: The process the metrics come from.

    Returns:
        The metrics, to shut down when the process stops; `None` when they are off, in which
        case no module under `verve.metrics.` is imported.
    """
    if not settings.metrics_enabled:
        return None
    # Imported here only: with metrics off, the provider and its instruments never load.
    from verve.metrics.provider import build_metrics  # noqa: PLC0415

    measured = build_metrics(service)
    if _configured.metrics is not None:
        _configured.metrics.shutdown()
    _configured.metrics = measured
    log.info("metrics_enabled", service=service)
    return measured


def release(measured: Metrics) -> None:
    """Stop `metrics()` giving `measured`, which is shutting down; a later one is left alone."""
    if _configured.metrics is measured:
        _configured.metrics = None


def metrics() -> Metrics:
    """Return the process's metrics; an object that records nothing while they are off."""
    return _configured.metrics or NO_METRICS
