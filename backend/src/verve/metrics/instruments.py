"""The instruments: each metric's name, kind, labels and help, as `/metrics` prints them.

Every label takes its values from a fixed set (route templates, the registry's model ids,
purposes, guardrail checks, task names, or the sets below), so the number of series stays
bounded. Counters print as `<name>_total`, histograms as `<name>_bucket`, `<name>_sum` and
`<name>_count`, and up-down counters and observed values as gauges.

`LiveMetrics` creates every instrument on Verve's meter and records what the process tells
`metrics()`. It loads only while metrics are on.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from opentelemetry.metrics import CallbackOptions, Counter, Histogram, Meter, Observation
from opentelemetry.metrics import UpDownCounter as UpDown

from verve.metrics import (
    AI_BULKHEAD_IN_USE,
    AI_BULKHEAD_REJECTED,
    APPROVALS_PENDING,
    COPILOT_RUNS,
    DB_POOL_CONNECTIONS,
    GUARDRAIL_EVENTS,
    HTTP_IN_FLIGHT,
    HTTP_REQUEST_DURATION,
    HTTP_REQUESTS,
    JOB_DURATION,
    JOB_RUNS,
    JOBS,
    LANGFUSE_SPANS_DROPPED,
    LANGFUSE_SPANS_EXPORTED,
    LLM_BREAKER_OPEN,
    LLM_CALL_DURATION,
    LLM_CALLS,
    LLM_FAILOVERS,
    LLM_REQUESTS_LEFT_TODAY,
    LLM_TOKENS,
    OUTBOX_PENDING,
    SSE_CONNECTIONS,
    Metrics,
    MetricsService,
    release,
)
from verve.metrics.collectors import Collectors

if TYPE_CHECKING:
    from opentelemetry.sdk.metrics import MeterProvider

    from verve.metrics.render import PrometheusTextReader


class Kind(StrEnum):
    """How an instrument records, which decides how it is printed."""

    COUNTER = "counter"  # only goes up: `<name>_total`
    UP_DOWN = "up_down_counter"  # goes up and down: a gauge
    HISTOGRAM = "histogram"  # durations in buckets: `_bucket`, `_sum`, `_count`
    OBSERVED = "observable_gauge"  # read when collected: a gauge


# The exposition type each kind prints as.
EXPOSITION_TYPES: Final = {
    Kind.COUNTER: "counter",
    Kind.UP_DOWN: "gauge",
    Kind.HISTOGRAM: "histogram",
    Kind.OBSERVED: "gauge",
}
# Every histogram's bucket boundaries, in seconds: 5 ms to 10 s, with 300 ms (the target p95).
BUCKETS: Final = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.3, 0.5, 1.0, 2.5, 5.0, 10.0)

# The label values of the fixed sets.
STATUS_CLASSES: Final = ("1xx", "2xx", "3xx", "4xx", "5xx")
OTHER_ROUTE: Final = "other"  # the route of a request no route matched
LLM_OUTCOMES: Final = ("ok", "rate_limited", "error", "replayed", "fake")
TOKEN_DIRECTIONS: Final = ("input", "output")
POOLS: Final = ("main", "ai")
POOL_STATES: Final = ("checked_out", "idle", "overflow")
COPILOT_OUTCOMES: Final = ("completed", "waiting_approval", "cancelled", "failed")
LANGFUSE_DROP_REASONS: Final = ("daily_cap", "export_failed")
JOB_STATES: Final = ("todo", "doing")
JOB_OUTCOMES: Final = ("succeeded", "failed")


@dataclass(frozen=True, slots=True)
class Instrument:
    """One instrument, as it is created and printed.

    Attributes:
        name: The metric's name, without the `_total` a counter prints with.
        kind: How it records.
        labels: Its label names, in the order they print.
        help: What it counts, for the `# HELP` line.
    """

    name: str
    kind: Kind
    labels: tuple[str, ...]
    help: str

    @property
    def family(self) -> str:
        """The name of its `# HELP` and `# TYPE` lines: a counter's ends in `_total`."""
        return f"{self.name}_total" if self.kind is Kind.COUNTER else self.name

    @property
    def exposition_type(self) -> str:
        """Its type as `# TYPE` prints it: `counter`, `gauge` or `histogram`."""
        return EXPOSITION_TYPES[self.kind]


INSTRUMENTS: Final = (
    Instrument(
        HTTP_REQUESTS,
        Kind.COUNTER,
        ("method", "route", "status_class"),
        "HTTP requests by method, route template and status class.",
    ),
    Instrument(
        HTTP_REQUEST_DURATION,
        Kind.HISTOGRAM,
        ("method", "route"),
        "HTTP request durations in seconds, by method and route template.",
    ),
    Instrument(HTTP_IN_FLIGHT, Kind.UP_DOWN, (), "HTTP requests being served."),
    Instrument(SSE_CONNECTIONS, Kind.UP_DOWN, ("route",), "Open event streams, by route template."),
    Instrument(
        DB_POOL_CONNECTIONS,
        Kind.OBSERVED,
        ("pool", "state"),
        "Database connections by pool (main, ai) and state (checked_out, idle, overflow).",
    ),
    Instrument(
        LLM_CALLS,
        Kind.COUNTER,
        ("model", "purpose", "outcome"),
        "Model calls by model, purpose and outcome (ok, rate_limited, error, replayed, fake).",
    ),
    Instrument(
        LLM_TOKENS, Kind.COUNTER, ("model", "direction"), "Model tokens by model and direction."
    ),
    Instrument(
        LLM_CALL_DURATION, Kind.HISTOGRAM, ("model",), "Model call durations in seconds, by model."
    ),
    Instrument(
        LLM_FAILOVERS,
        Kind.COUNTER,
        ("from_model",),
        "Model calls that failed over, by the model they left.",
    ),
    Instrument(
        LLM_REQUESTS_LEFT_TODAY,
        Kind.OBSERVED,
        ("model",),
        "Requests each model has left today, as the quota counts them.",
    ),
    Instrument(
        LLM_BREAKER_OPEN,
        Kind.OBSERVED,
        ("model",),
        "Whether each model's circuit breaker is open (1) or not (0).",
    ),
    Instrument(
        GUARDRAIL_EVENTS,
        Kind.COUNTER,
        ("check", "action"),
        "Guardrail events by check and the action taken.",
    ),
    Instrument(
        COPILOT_RUNS,
        Kind.COUNTER,
        ("outcome",),
        "Assistant run segments by where they stopped "
        "(completed, waiting_approval, cancelled, failed).",
    ),
    Instrument(APPROVALS_PENDING, Kind.OBSERVED, (), "Approvals waiting for a decision."),
    Instrument(
        AI_BULKHEAD_IN_USE, Kind.UP_DOWN, (), "Model-backed requests holding a bulkhead place."
    ),
    Instrument(
        AI_BULKHEAD_REJECTED,
        Kind.COUNTER,
        (),
        "Model-backed requests refused as busy after waiting for a place.",
    ),
    Instrument(LANGFUSE_SPANS_EXPORTED, Kind.COUNTER, (), "Spans sent to Langfuse."),
    Instrument(
        LANGFUSE_SPANS_DROPPED,
        Kind.COUNTER,
        ("reason",),
        "Spans not sent to Langfuse, by reason (daily_cap, export_failed).",
    ),
    Instrument(
        JOBS,
        Kind.OBSERVED,
        ("queue", "status"),
        "Jobs waiting (todo) or running (doing), by queue.",
    ),
    Instrument(JOB_RUNS, Kind.COUNTER, ("task", "outcome"), "Job runs by task and outcome."),
    Instrument(
        JOB_DURATION,
        Kind.HISTOGRAM,
        ("task", "outcome"),
        "Job run durations in seconds, by task and outcome.",
    ),
    Instrument(
        OUTBOX_PENDING, Kind.OBSERVED, (), "Domain events not yet handed to their consumers."
    ),
)
BY_NAME: Final = {instrument.name: instrument for instrument in INSTRUMENTS}
# The API's unlabelled instruments, shown as 0 from the start so a dashboard reads them at once.
API_ZEROED: Final = (
    HTTP_IN_FLIGHT,
    AI_BULKHEAD_IN_USE,
    AI_BULKHEAD_REJECTED,
    LANGFUSE_SPANS_EXPORTED,
)
INPUT: Final = "input"
OUTPUT: Final = "output"

type Callback = Callable[[CallbackOptions], Iterable[Observation]]


class LiveMetrics(Metrics):
    """The instruments of a process whose metrics are on, on Verve's own meter provider.

    Args:
        service: The process the metrics come from.
        provider: Verve's meter provider, never the global one.
        reader: The reader `render` collects through.
    """

    def __init__(
        self, service: MetricsService, provider: "MeterProvider", reader: "PrometheusTextReader"
    ) -> None:
        self.service = service
        self.collectors = Collectors()
        self._provider = provider
        self._reader = reader
        self._closers: list[Callable[[], None]] = []
        meter = provider.get_meter("verve")
        self._counters: dict[str, Counter] = {}
        self._up_downs: dict[str, UpDown] = {}
        self._histograms: dict[str, Histogram] = {}
        observed = self._callbacks()
        for instrument in INSTRUMENTS:
            self._create(meter, instrument, observed)
        if service == "verve-api":
            for name in API_ZEROED:
                zeroed = self._counters.get(name) or self._up_downs[name]
                zeroed.add(0)

    def render(self) -> bytes:
        """Collect every instrument now and return them in Prometheus's text format."""
        return self._reader.render()

    def attach(self, closer: Callable[[], None]) -> None:
        """Have `shutdown` also call `closer` (the worker's endpoint stops with the metrics)."""
        self._closers.append(closer)

    def shutdown(self) -> None:
        """Stop keeping metrics: `metrics()` records nothing from now on."""
        release(self)
        while self._closers:
            self._closers.pop()()
        self._provider.shutdown()

    def http_request(self, method: str, route: str, status: int, seconds: float | None) -> None:
        """Count one HTTP request, and time it unless it was an event stream."""
        status_class = f"{status // 100}xx"
        self._add(HTTP_REQUESTS, 1, method=method, route=route, status_class=status_class)
        if seconds is not None:
            self._record(HTTP_REQUEST_DURATION, seconds, method=method, route=route)

    def in_flight(self, change: int) -> None:
        """Add `change` to the HTTP requests being served."""
        self._change(HTTP_IN_FLIGHT, change)

    def sse_connections(self, route: str, change: int) -> None:
        """Add `change` to the event streams open on a route template."""
        self._change(SSE_CONNECTIONS, change, route=route)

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
        """Count one model call, its tokens, its duration and any failover."""
        self._add(LLM_CALLS, 1, model=model, purpose=purpose, outcome=outcome)
        for direction, tokens in ((INPUT, input_tokens), (OUTPUT, output_tokens)):
            if tokens > 0:
                self._add(LLM_TOKENS, tokens, model=model, direction=direction)
        self._record(LLM_CALL_DURATION, seconds, model=model)
        if failover_from is not None:
            self._add(LLM_FAILOVERS, 1, from_model=failover_from)

    def job_run(self, task: str, outcome: str, seconds: float) -> None:
        """Count one run of a job, with its outcome and duration."""
        self._add(JOB_RUNS, 1, task=task, outcome=outcome)
        self._record(JOB_DURATION, seconds, task=task, outcome=outcome)

    def guardrail_event(self, check: str, action: str) -> None:
        """Count one guardrail event."""
        self._add(GUARDRAIL_EVENTS, 1, check=check, action=action)

    def copilot_run(self, outcome: str) -> None:
        """Count one run segment by where it stopped."""
        self._add(COPILOT_RUNS, 1, outcome=outcome)

    def bulkhead_in_use(self, change: int) -> None:
        """Add `change` to the bulkhead places held."""
        self._change(AI_BULKHEAD_IN_USE, change)

    def bulkhead_rejected(self) -> None:
        """Count one request refused as busy."""
        self._add(AI_BULKHEAD_REJECTED, 1)

    def langfuse_exported(self, count: int) -> None:
        """Count spans Langfuse accepted."""
        self._add(LANGFUSE_SPANS_EXPORTED, count)

    def langfuse_dropped(self, reason: str, count: int) -> None:
        """Count spans not sent to Langfuse."""
        self._add(LANGFUSE_SPANS_DROPPED, count, reason=reason)

    def _callbacks(self) -> dict[str, Callback]:
        collectors = self.collectors
        return {
            DB_POOL_CONNECTIONS: collectors.pool_connections,
            LLM_REQUESTS_LEFT_TODAY: collectors.requests_left_today,
            LLM_BREAKER_OPEN: collectors.breakers_open,
            APPROVALS_PENDING: collectors.approvals_pending,
            JOBS: collectors.jobs_by_state,
            OUTBOX_PENDING: collectors.outbox_pending,
        }

    def _create(self, meter: Meter, instrument: Instrument, observed: dict[str, Callback]) -> None:
        name, description = instrument.name, instrument.help
        match instrument.kind:
            case Kind.COUNTER:
                self._counters[name] = meter.create_counter(name, description=description)
            case Kind.UP_DOWN:
                self._up_downs[name] = meter.create_up_down_counter(name, description=description)
            case Kind.HISTOGRAM:
                self._histograms[name] = meter.create_histogram(name, description=description)
            case Kind.OBSERVED:
                meter.create_observable_gauge(
                    name, callbacks=[observed[name]], description=description
                )

    def _add(self, name: str, amount: int, **labels: str) -> None:
        self._counters[name].add(amount, labels)

    def _change(self, name: str, change: int, **labels: str) -> None:
        self._up_downs[name].add(change, labels)

    def _record(self, name: str, seconds: float, **labels: str) -> None:
        self._histograms[name].record(max(seconds, 0.0), labels)
