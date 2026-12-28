"""A fake Langfuse OTLP receiver on this machine, for the export tests.

`FakeOtlp` is a `ThreadingHTTPServer` on `127.0.0.1` and a free port, started by the test itself:
nothing ever leaves the machine. `POST /api/public/otel/v1/traces` records the request's headers
and its JSON, after checking the OTLP/JSON shape (the required keys, ids of 32 and 16 lower-case
hex characters, times as strings of digits); a body of the wrong shape is answered 400 and kept
as a problem. A test can make it fail (`fail_with`: 500, or 429 with a `Retry-After`) or answer
slowly (`delay`). `GET /project/{project}/traces/{trace}` answers `Trace <trace>: <n> spans`,
the number of spans received for that trace, which is what the Inspector's link opens in the
end-to-end test.
"""

import json
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any, Final, Self

TRACES_PATH: Final = "/api/public/otel/v1/traces"
TRACE_PAGE: Final = re.compile(r"/project/([A-Za-z0-9_-]{1,100})/traces/([0-9a-f]{32})")
TRACE_ID: Final = re.compile(r"[0-9a-f]{32}")
SPAN_ID: Final = re.compile(r"[0-9a-f]{16}")
DIGITS: Final = re.compile(r"[0-9]+")
TYPED_VALUES: Final = frozenset({"stringValue", "intValue", "boolValue", "doubleValue"})
SPAN_KEYS: Final = (
    "traceId",
    "spanId",
    "name",
    "kind",
    "startTimeUnixNano",
    "endTimeUnixNano",
    "attributes",
    "status",
)


@dataclass(frozen=True, slots=True)
class Received:
    """One accepted export: its headers (names in lower case), its body, and its bytes."""

    headers: dict[str, str]
    body: dict[str, Any]
    raw: bytes

    def spans(self) -> Iterator[dict[str, Any]]:
        """Every span the export holds."""
        for resource in self.body["resourceSpans"]:
            for scope in resource["scopeSpans"]:
                yield from scope["spans"]


@dataclass(slots=True)
class _Failure:
    status: int
    retry_after: str | None
    left: int | None


def otlp_problems(body: object) -> list[str]:
    """Return what is wrong with an OTLP/JSON traces body; empty when it has the right shape.

    Args:
        body: The parsed JSON.

    Returns:
        One line per problem found.
    """
    if not isinstance(body, dict) or not isinstance(body.get("resourceSpans"), list):
        return ["the body has no resourceSpans list"]
    problems: list[str] = []
    for resource in body["resourceSpans"]:
        if not isinstance(resource, dict):
            problems.append("a resourceSpans entry is not an object")
            continue
        attributes = resource.get("resource", {}).get("attributes")
        problems.extend(_attribute_problems(attributes, "resource"))
        scopes = resource.get("scopeSpans")
        if not isinstance(scopes, list):
            problems.append("a resource has no scopeSpans list")
            continue
        for scope in scopes:
            if not isinstance(scope, dict) or not isinstance(scope.get("spans"), list):
                problems.append("a scope has no spans list")
                continue
            for span in scope["spans"]:
                problems.extend(_span_problems(span))
    return problems


def _span_problems(span: object) -> list[str]:
    if not isinstance(span, dict):
        return ["a span is not an object"]
    missing = [key for key in SPAN_KEYS if key not in span]
    if missing:
        return [f"a span lacks {', '.join(missing)}"]
    problems = []
    if not isinstance(span["traceId"], str) or not TRACE_ID.fullmatch(span["traceId"]):
        problems.append("a trace id is not 32 lower-case hex characters")
    if not isinstance(span["spanId"], str) or not SPAN_ID.fullmatch(span["spanId"]):
        problems.append("a span id is not 16 lower-case hex characters")
    parent = span.get("parentSpanId")
    if parent is not None and not (isinstance(parent, str) and SPAN_ID.fullmatch(parent)):
        problems.append("a parent span id is not 16 lower-case hex characters")
    problems.extend(
        f"{key} is not a string of digits"
        for key in ("startTimeUnixNano", "endTimeUnixNano")
        if not isinstance(span[key], str) or not DIGITS.fullmatch(span[key])
    )
    if not isinstance(span["kind"], int) or not isinstance(span["status"], dict):
        problems.append("a span's kind or status has the wrong type")
    elif not isinstance(span["status"].get("code"), int):
        problems.append("a status has no numeric code")
    problems.extend(_attribute_problems(span["attributes"], "span"))
    return problems


def _attribute_problems(attributes: object, owner: str) -> list[str]:
    if not isinstance(attributes, list):
        return [f"a {owner} has no attributes list"]
    problems = []
    for item in attributes:
        value = item.get("value") if isinstance(item, dict) else None
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            problems.append(f"a {owner} attribute has no key")
        elif not isinstance(value, dict) or len(value) != 1 or set(value) - TYPED_VALUES:
            problems.append(f"{owner} attribute {item['key']} has no single typed value")
        elif "intValue" in value and not (
            isinstance(value["intValue"], str) and re.fullmatch(r"-?[0-9]+", value["intValue"])
        ):
            problems.append(f"{owner} attribute {item['key']} has an intValue that is not text")
    return problems


@dataclass
class FakeOtlp:
    """The fake receiver: start it (or use it as a context manager), point export at `base_url`.

    Attributes:
        received: The exports accepted so far, oldest first.
        problems: What was wrong with each body refused for its shape.
        requests: How many export requests came, whatever was answered.
    """

    received: list[Received] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    requests: int = 0
    _failure: _Failure | None = None
    _delay: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _server: ThreadingHTTPServer | None = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.stop()

    def start(self) -> Self:
        """Listen on 127.0.0.1 and a free port, on a daemon thread."""
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        """Stop listening."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    @property
    def base_url(self) -> str:
        """`http://127.0.0.1:<port>`, the value of `LANGFUSE_BASE_URL` for the test."""
        assert self._server is not None, "the receiver is not started"
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def fail_with(
        self, status: int, *, retry_after: str | None = None, times: int | None = None
    ) -> None:
        """Answer the next `times` exports (all, for `None`) with `status`, refusing them."""
        with self._lock:
            self._failure = _Failure(status, retry_after, times)

    def delay(self, seconds: float) -> None:
        """Wait `seconds` before answering each export from now on."""
        self._delay = seconds

    def recover(self) -> None:
        """Accept exports again, promptly."""
        with self._lock:
            self._failure = None
        self._delay = 0.0

    def spans(self) -> list[dict[str, Any]]:
        """Every span accepted so far."""
        with self._lock:
            return [span for export in self.received for span in export.spans()]

    def spans_of(self, trace_hex: str) -> list[dict[str, Any]]:
        """The spans accepted for one trace."""
        return [span for span in self.spans() if span["traceId"] == trace_hex]

    def raw(self) -> bytes:
        """Every accepted byte, the exports one after another."""
        with self._lock:
            return b"\n".join(export.raw for export in self.received)

    def headers(self) -> list[dict[str, str]]:
        """The headers of every accepted export."""
        with self._lock:
            return [export.headers for export in self.received]

    def answer_export(self, headers: dict[str, str], raw: bytes) -> tuple[int, dict[str, str]]:
        """Record one export, or refuse it as told; return the status and extra headers."""
        if self._delay:
            time.sleep(self._delay)
        with self._lock:
            self.requests += 1
            failure = self._failure
            if failure is not None:
                if failure.left is not None:
                    failure.left -= 1
                    if failure.left <= 0:
                        self._failure = None
                extra = {} if failure.retry_after is None else {"Retry-After": failure.retry_after}
                return failure.status, extra
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        found = otlp_problems(body)
        with self._lock:
            if found:
                self.problems.extend(found)
                return HTTPStatus.BAD_REQUEST, {}
            assert isinstance(body, dict)
            self.received.append(Received(headers, body, raw))
        return HTTPStatus.OK, {}


def _handler(receiver: FakeOtlp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            if self.path != TRACES_PATH:
                self._send(HTTPStatus.NOT_FOUND, b"")
                return
            headers = {name.lower(): value for name, value in self.headers.items()}
            status, extra = receiver.answer_export(headers, raw)
            self._send(status, b"{}", "application/json", extra)

        def do_GET(self) -> None:
            page = TRACE_PAGE.fullmatch(self.path)
            if page is None:
                self._send(HTTPStatus.NOT_FOUND, b"")
                return
            trace_hex = page.group(2)
            count = len(receiver.spans_of(trace_hex))
            self._send(HTTPStatus.OK, f"Trace {trace_hex}: {count} spans".encode())

        def _send(
            self,
            status: int,
            body: bytes,
            content_type: str = "text/plain; charset=utf-8",
            extra: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            """Write nothing: the requests carry the test's key."""

    return Handler
