"""Spans over OTLP/HTTP as JSON: `encode` writes the body, `OtlpJsonExporter` posts it.

The body is OTLP's JSON form: `resourceSpans[].scopeSpans[].spans[]`, ids in lower-case hex (32
characters for a trace, 16 for a span), times as strings of nanoseconds, attribute values typed
(`stringValue`, `intValue` as a string, `boolValue`, `doubleValue`), and status codes as numbers.
As a last line of defence `encode` keeps only the keys of the allow-list and Langfuse's own
(`LANGFUSE_KEYS`): anything else, the redaction marker included, never leaves.

The exporter posts with a synchronous `httpx` client used only on the batch processor's worker
thread, never on the event loop, so a slow receiver slows no request. A 429 or a server error is
retried once, after its `Retry-After` when that is at most 5 seconds; anything else drops the
batch, logged with the status and the count, never the body. `httpx` is imported only when an
exporter is built, which happens only when export is configured; the SDK's types are named for
the type checker alone.
"""

import json
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final

import structlog

from verve.ai.tracing.langfuse import LANGFUSE_KEYS
from verve.ai.tracing.redact import ALLOWED_ATTRIBUTES

if TYPE_CHECKING:
    import httpx
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExportResult

DEFAULT_TIMEOUT_SECONDS: Final = 10.0
# The longest `Retry-After` the one retry waits for; a longer one drops the batch.
MAX_RETRY_AFTER_SECONDS: Final = 5.0
# The wait before the retry when the answer names none.
DEFAULT_RETRY_AFTER_SECONDS: Final = 1.0
TOO_MANY_REQUESTS: Final = 429
SERVER_ERRORS: Final = range(500, 600)
SUCCESS_STATUSES: Final = range(200, 300)
# The resource attributes that leave: which service, at which version.
RESOURCE_KEYS: Final = ("service.name", "service.version")
EXPORTED_KEYS: Final = frozenset(ALLOWED_ATTRIBUTES) | LANGFUSE_KEYS
# OpenTelemetry's status codes (unset, ok, error) are OTLP's 0, 1 and 2, as are its span kinds
# one below OTLP's (OTLP keeps 0 for "unspecified").
OTLP_KIND_OFFSET: Final = 1
JSON_CONTENT: Final = "application/json"

log = structlog.get_logger(__name__)


def encode(spans: "Sequence[ReadableSpan]") -> dict[str, Any]:
    """Return the OTLP/JSON body for a batch of finished spans.

    Spans are grouped by their resource and then by their instrumentation scope, in the order
    they first appear.

    Args:
        spans: Finished spans, already redacted.

    Returns:
        The body, ready for `json.dumps`.
    """
    grouped: dict[tuple[Any, ...], dict[tuple[str, str], list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    resources: dict[tuple[Any, ...], dict[str, Any]] = {}
    for span in spans:
        resource = _resource_of(span)
        resource_key = tuple(sorted(resource.items()))
        resources[resource_key] = resource
        scope = span.instrumentation_scope
        scope_key = ("", "") if scope is None else (scope.name, scope.version or "")
        grouped[resource_key][scope_key].append(encode_span(span))
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": _attributes(resources[resource_key])},
                "scopeSpans": [
                    {"scope": {"name": name, "version": version}, "spans": encoded}
                    for (name, version), encoded in scopes.items()
                ],
            }
            for resource_key, scopes in grouped.items()
        ]
    }


def encode_span(span: "ReadableSpan") -> dict[str, Any]:
    """Return one span in OTLP's JSON form, with only the keys that may leave.

    Args:
        span: A finished span.

    Returns:
        Its ids, name, kind, times, attributes and status code.
    """
    context = span.context
    if context is None:
        raise ValueError("A finished span always has a context.")
    attributes = {
        key: value for key, value in (span.attributes or {}).items() if key in EXPORTED_KEYS
    }
    encoded: dict[str, Any] = {
        "traceId": f"{context.trace_id:032x}",
        "spanId": f"{context.span_id:016x}",
        "name": span.name,
        "kind": span.kind.value + OTLP_KIND_OFFSET,
        "startTimeUnixNano": str(span.start_time or 0),
        "endTimeUnixNano": str(span.end_time or span.start_time or 0),
        "attributes": _attributes(attributes),
        "status": {"code": span.status.status_code.value},
    }
    if span.parent is not None:
        encoded["parentSpanId"] = f"{span.parent.span_id:016x}"
    return encoded


def typed_value(value: object) -> dict[str, Any] | None:
    """Return an attribute value in OTLP's typed form, or `None` for a type that never leaves.

    Args:
        value: A text, a flag, a whole number or a decimal.

    Returns:
        `{"stringValue": ...}`, `{"boolValue": ...}`, `{"intValue": "..."}` (64-bit integers
        travel as text in JSON) or `{"doubleValue": ...}`.
    """
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    return None


def _attributes(attributes: Mapping[str, object]) -> list[dict[str, Any]]:
    encoded = []
    for key, value in attributes.items():
        typed = typed_value(value)
        if typed is not None:
            encoded.append({"key": key, "value": typed})
    return encoded


def _resource_of(span: "ReadableSpan") -> dict[str, Any]:
    attributes = span.resource.attributes
    return {key: attributes[key] for key in RESOURCE_KEYS if key in attributes}


def _result(*, ok: bool) -> "SpanExportResult":
    # Imported on first use: the SDK is loaded only once tracing is configured.
    from opentelemetry.sdk.trace.export import SpanExportResult  # noqa: PLC0415

    return SpanExportResult.SUCCESS if ok else SpanExportResult.FAILURE


def retry_after_seconds(header: str | None) -> float | None:
    """Return how long to wait before the one retry, or `None` when it is not worth waiting.

    Args:
        header: The answer's `Retry-After`, in seconds; a date or anything else is not waited
            for.

    Returns:
        The wait in seconds (1 when the header is absent), or `None` when it is over 5 seconds
        or unreadable.
    """
    if header is None:
        return DEFAULT_RETRY_AFTER_SECONDS
    try:
        seconds = float(header.strip())
    except ValueError:
        return None
    if not 0 <= seconds <= MAX_RETRY_AFTER_SECONDS:
        return None
    return seconds


class OtlpJsonExporter:
    """Posts batches of spans to an OTLP/HTTP endpoint as JSON.

    Args:
        endpoint: The full URL, such as `https://cloud.langfuse.com/api/public/otel/v1/traces`.
        headers: Headers every request carries (the receiver's credentials).
        timeout: Seconds to wait for a connection or an answer.
        client: The HTTP client; a new one when omitted. A test passes one over a mock
            transport.
        sleep: How the retry waits; a test passes its own.
    """

    def __init__(
        self,
        *,
        endpoint: str,
        headers: Mapping[str, str],
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        client: "httpx.Client | None" = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        # Imported here only: without export configured, `httpx` is never needed by tracing.
        import httpx  # noqa: PLC0415

        self.endpoint = endpoint
        self._headers = {**headers, "Content-Type": JSON_CONTENT}
        self._client = client if client is not None else httpx.Client(timeout=timeout)
        self._sleep = sleep
        self._closed = False

    def export(self, spans: "Sequence[ReadableSpan]") -> "SpanExportResult":
        """Post a batch; success only when the receiver accepted it.

        Returns:
            Success, or failure when the receiver refused the batch, failed twice, or could not
            be reached in time; an error is never raised into the processor.
        """
        if self._closed:
            return _result(ok=False)
        if not spans:
            return _result(ok=True)
        body = json.dumps(encode(spans), separators=(",", ":")).encode()
        status = self._post(body)
        if status in SUCCESS_STATUSES:
            return _result(ok=True)
        log.warning("langfuse_export_failed", status=status, count=len(spans))
        return _result(ok=False)

    def shutdown(self) -> None:
        """Close the client; later batches are refused."""
        self._closed = True
        self._client.close()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:  # noqa: ARG002
        """Nothing is buffered here: every batch is posted as it comes."""
        return True

    def _post(self, body: bytes) -> int | None:
        """Post the body, once more after a 429 or a server error; return the last status.

        Returns:
            The receiver's last status, or `None` when it could not be reached in time.
        """
        import httpx  # noqa: PLC0415 - loaded already by the constructor

        for attempt in range(2):
            try:
                response = self._client.post(self.endpoint, content=body, headers=self._headers)
            except httpx.HTTPError:
                return None
            status = response.status_code
            retryable = status == TOO_MANY_REQUESTS or status in SERVER_ERRORS
            wait = retry_after_seconds(response.headers.get("retry-after"))
            if attempt or not retryable or wait is None:
                return status
            self._sleep(wait)
        return None
