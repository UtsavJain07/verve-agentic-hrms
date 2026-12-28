"""Where spans are written: JSON-lines files, each span through a redaction pass first.

`JsonlSpanExporter` appends one JSON object per span to `spans-<YYYYMMDD>-<n>.jsonl`, starting a
new file past 20 MB or on a new day and keeping the 7 newest; `RedactingExporter` wraps it, or the
Langfuse exporter, and checks every span again against the allow-list before the inner exporter
sees it. The exporters keep the SDK's exporter interface (`SpanSink`) without subclassing it, and
its types are named for the type checker only: nothing here imports the SDK when the module loads.

A line holds the span's ids, name, times (nanoseconds since the epoch), status, attributes and
the service that recorded it, and nothing else: no events, links or status message, since an
exception's message may hold personal data.
"""

import json
import re
import threading
from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Final, Protocol

from verve.ai.tracing.redact import REDACTED_KEYS, SPAN_NAMES, TEXT_MAX, redact_attributes

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

__all__ = [
    "FILES_KEPT",
    "FILE_MAX_BYTES",
    "FILE_NAME",
    "FLUSH_TIMEOUT_MILLIS",
    "TEXT_MAX",
    "JsonlSpanExporter",
    "RedactingExporter",
    "SpanSink",
]

FILE_MAX_BYTES: Final = 20 * 1024 * 1024
FILES_KEPT: Final = 7
FILE_NAME: Final = "spans-{day}-{number}.jsonl"
FILE_PATTERN: Final = re.compile(r"spans-(?P<day>\d{8})-(?P<number>\d+)\.jsonl")
FLUSH_TIMEOUT_MILLIS: Final = 30_000
# The resource attributes a line keeps: which service, at which version.
RESOURCE_KEYS: Final = ("service.name", "service.version")


class SpanSink(Protocol):
    """What a span exporter does, as the SDK's batch processor calls it."""

    def export(self, spans: "Sequence[ReadableSpan]") -> "SpanExportResult":
        """Take a batch of finished spans; never raises."""

    def shutdown(self) -> None:
        """Stop; later batches are refused."""

    def force_flush(self, timeout_millis: int = ...) -> bool:
        """Finish what is buffered; true when it finished in time."""


def _result(*, ok: bool) -> "SpanExportResult":
    # Imported on first use: the SDK is loaded only once tracing is configured.
    from opentelemetry.sdk.trace.export import SpanExportResult  # noqa: PLC0415

    return SpanExportResult.SUCCESS if ok else SpanExportResult.FAILURE


def _day_of(end_ns: int | None) -> str:
    """The UTC day a span ended on, as `YYYYMMDD`; the file it goes to is that day's."""
    at = datetime.now(UTC) if end_ns is None else datetime.fromtimestamp(end_ns / 1e9, UTC)
    return at.strftime("%Y%m%d")


def span_line(span: "ReadableSpan") -> dict[str, object]:
    """Return the JSON object a span is written as.

    Args:
        span: A finished span.

    Returns:
        Its trace, span and parent ids (hex), name, start and end (nanoseconds), status
        (`unset`, `ok` or `error`), attributes and resource (service name and version).
    """
    context = span.context
    parent = span.parent
    resource = span.resource.attributes
    return {
        "trace_id": f"{context.trace_id:032x}" if context is not None else None,
        "span_id": f"{context.span_id:016x}" if context is not None else None,
        "parent_span_id": f"{parent.span_id:016x}" if parent is not None else None,
        "name": span.name,
        "start_ns": span.start_time,
        "end_ns": span.end_time,
        "status": span.status.status_code.name.lower(),
        "attributes": dict(span.attributes or {}),
        "resource": {key: resource[key] for key in RESOURCE_KEYS if key in resource},
    }


class JsonlSpanExporter:
    """Writes spans as JSON lines to rotating files in one folder.

    A span goes to the file of the UTC day it ended on. A file grows to `max_bytes` at most (a
    single larger line still gets a file of its own), then the next number starts; after each
    new file only the newest `keep` files are left. Writing is serialised, so the processor's
    worker thread and a shutdown never interleave lines.

    Args:
        directory: The folder; created when missing.
        max_bytes: The size past which a new file starts.
        keep: How many files are kept; older ones are deleted.
    """

    def __init__(
        self, directory: Path, *, max_bytes: int = FILE_MAX_BYTES, keep: int = FILES_KEPT
    ) -> None:
        self.directory = directory
        self.max_bytes = max_bytes
        self.keep = keep
        self._lock = threading.Lock()
        self._file: IO[bytes] | None = None
        self._day = ""
        self._number = 0
        self._size = 0
        self._closed = False

    def export(self, spans: "Sequence[ReadableSpan]") -> "SpanExportResult":
        """Write a batch of finished spans.

        Returns:
            Success, or failure once shut down or when the folder cannot be written; an error
            is never raised into the processor.
        """
        with self._lock:
            if self._closed:
                return _result(ok=False)
            try:
                for span in spans:
                    line = json.dumps(span_line(span), separators=(",", ":"), default=str)
                    self._write(_day_of(span.end_time), (line + "\n").encode())
                if self._file is not None:
                    self._file.flush()
            except OSError:
                self._close_file()
                return _result(ok=False)
        return _result(ok=True)

    def shutdown(self) -> None:
        """Close the current file; later batches are refused."""
        with self._lock:
            self._closed = True
            self._close_file()

    def force_flush(self, timeout_millis: int = FLUSH_TIMEOUT_MILLIS) -> bool:  # noqa: ARG002
        """Write out what is buffered; true when everything was written in time."""
        with self._lock:
            if self._file is not None:
                try:
                    self._file.flush()
                except OSError:
                    return False
        return True

    def files(self) -> list[Path]:
        """The span files in the folder, oldest first."""
        found = [
            (match["day"], int(match["number"]), path)
            for path in self.directory.glob("spans-*.jsonl")
            if (match := FILE_PATTERN.fullmatch(path.name)) is not None
        ]
        return [path for _, _, path in sorted(found)]

    def _write(self, day: str, data: bytes) -> None:
        file = self._file
        if file is None or day != self._day:
            file = self._open(day)
        elif self._size and self._size + len(data) > self.max_bytes:
            file = self._start(day, self._number + 1)
        file.write(data)
        self._size += len(data)

    def _open(self, day: str) -> IO[bytes]:
        """Continue the day's newest file if it has room, else start the next one."""
        self.directory.mkdir(parents=True, exist_ok=True)
        numbers = [
            int(match["number"])
            for path in self.directory.glob(f"spans-{day}-*.jsonl")
            if (match := FILE_PATTERN.fullmatch(path.name)) is not None
        ]
        newest = max(numbers, default=0)
        if newest and self._path(day, newest).stat().st_size < self.max_bytes:
            return self._start(day, newest)
        return self._start(day, newest + 1)

    def _start(self, day: str, number: int) -> IO[bytes]:
        self._close_file()
        path = self._path(day, number)
        file = path.open("ab")
        self._file = file
        self._day, self._number, self._size = day, number, path.stat().st_size
        self._prune()
        return file

    def _prune(self) -> None:
        files = self.files()
        for path in files[: max(len(files) - self.keep, 0)]:
            path.unlink(missing_ok=True)

    def _path(self, day: str, number: int) -> Path:
        return self.directory / FILE_NAME.format(day=day, number=number)

    def _close_file(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            finally:
                self._file = None


class RedactingExporter:
    """Checks every span against the allow-list and masks its text before the inner exporter.

    A span whose name is not one of Verve's is dropped. Of the rest, an attribute outside the
    allow-list, or of the wrong type or shape, is dropped and counted in `verve.redacted_keys`;
    text that is kept is masked and cut to 120 characters. Events, links and the status message
    never pass.

    Args:
        inner: The exporter that writes or sends what passes: the JSON-lines files, the
            Langfuse exporter, or any exporter of the SDK's.
        secrets: The configured secret values, masked wherever they appear.
    """

    def __init__(self, inner: "SpanSink | SpanExporter", secrets: Collection[str] = ()):
        self.inner = inner
        self.secrets = tuple(secrets)

    def export(self, spans: "Sequence[ReadableSpan]") -> "SpanExportResult":
        """Redact a batch of finished spans, then hand it to the inner exporter."""
        kept = [self.redact(span) for span in spans if span.name in SPAN_NAMES]
        if not kept:
            return _result(ok=True)
        return self.inner.export(kept)

    def redact(self, span: "ReadableSpan") -> "ReadableSpan":
        """Return a copy of a span holding only what may be written."""
        from opentelemetry.sdk.trace import ReadableSpan  # noqa: PLC0415
        from opentelemetry.trace import Status  # noqa: PLC0415

        attributes, dropped = redact_attributes(dict(span.attributes or {}), self.secrets)
        if dropped:
            attributes[REDACTED_KEYS] = dropped
        return ReadableSpan(
            name=span.name,
            context=span.context,
            parent=span.parent,
            resource=span.resource,
            attributes=attributes,
            kind=span.kind,
            status=Status(span.status.status_code),
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )

    def shutdown(self) -> None:
        """Shut the inner exporter down."""
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = FLUSH_TIMEOUT_MILLIS) -> bool:
        """Flush the inner exporter."""
        return self.inner.force_flush(timeout_millis)
