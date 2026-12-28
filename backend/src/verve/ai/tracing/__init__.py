"""Tracing: spans around MCP requests, runs, nodes, tool calls, model calls and retrieval.

Code marks a piece of work with `with span("tool.call", **{"verve.tool": name}) as handle:` and
adds what it learns on the way with `handle.set(...)` or `handle.error(...)`. Spans go to JSON-lines
files under `TRACE_DIR`, to Langfuse when its four settings are set, or to both, through Verve's
own tracer provider, which is never installed as OpenTelemetry's global one, so no library adds
spans of its own. Attributes come only from an allow-list (`redact.ALLOWED_ATTRIBUTES`) and pass
a redaction pass before they leave. Without either destination tracing is off: `span` does
nothing and the OpenTelemetry SDK is never imported.

`span` makes its span the current one, so spans opened inside the block are its children.
`leaf_span` opens a span that is never current, for work that may pause inside the block: its
parent is whatever span was current when it opened, and the context of whoever resumes the work
is left alone. `record_span` records work that has already finished (a model call, from its
ledger row), ending now. `root_span` opens the span that starts a trace of its own (a run, an MCP
request), whose trace id the caller gives: the run's or the call's id, so the Inspector can link
a run to its trace from the run alone (`trace_link`). None of them changes what the work does: a
span only reads values.
"""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Final, Literal

from verve.ai.tracing.ids import ROOT_TRACES, opening_root
from verve.ai.tracing.provider import (
    Tracing,
    TracingService,
    active_tracer,
    configure_tracing,
    trace_link,
)
from verve.ai.tracing.redact import SpanValue, allowed_attributes

if TYPE_CHECKING:
    from opentelemetry.trace import Span

SpanName = Literal[
    "mcp.request",
    "copilot.run",
    "copilot.node",
    "tool.call",
    "llm.call",
    "rag.retrieve",
    "analytics.answer",
]
"""The spans Verve records, one per kind of work."""

ERROR_CLASS: Final = "verve.error_class"
NANOS_PER_MILLI: Final = 1_000_000


class SpanHandle:
    """The span a `with span(...)` block holds open: what the work learns goes on it."""

    def set(self, **attributes: SpanValue) -> None:
        """Add attributes to the span; keys outside the allow-list are dropped.

        Args:
            attributes: The attributes, such as `**{"verve.status": "ok"}`.
        """

    def error(self, error_class: str) -> None:
        """Mark the span as failed.

        Args:
            error_class: The error's class name, such as `ProviderUnavailable`; never its
                message, which may hold personal data.
        """


class _LiveSpan(SpanHandle):
    """The handle of a span that is recorded: tracing is on."""

    def __init__(self, live: "Span") -> None:
        self._span = live

    def set(self, **attributes: SpanValue) -> None:
        kept = allowed_attributes(attributes)
        if kept:
            self._span.set_attributes(kept)

    def error(self, error_class: str) -> None:
        from opentelemetry.trace import Status, StatusCode  # noqa: PLC0415 - loaded with tracing

        # The status carries no description: an error's message may hold personal data.
        self._span.set_status(Status(StatusCode.ERROR))
        self.set(**{ERROR_CLASS: error_class})


_NO_SPAN: Final = SpanHandle()


@contextmanager
def span(name: SpanName, **attributes: SpanValue) -> Iterator[SpanHandle]:
    """Open a span around the work of a `with` block.

    The span ends when the block does; an exception leaving the block marks it as failed with the
    exception's class. A key outside the allow-list is dropped here, before anything is kept.

    Args:
        name: What kind of work the block does.
        attributes: The span's first attributes, such as `**{"verve.run_id": str(run_id)}`.

    Yields:
        The span's handle.
    """
    tracer = active_tracer()
    if tracer is None:
        yield _NO_SPAN
        return
    with tracer.start_as_current_span(
        name,
        attributes=allowed_attributes(attributes),
        record_exception=False,
        set_status_on_exception=False,
    ) as live:
        handle = _LiveSpan(live)
        try:
            yield handle
        except Exception as error:
            handle.error(type(error).__name__)
            raise


@contextmanager
def leaf_span(name: SpanName, **attributes: SpanValue) -> Iterator[SpanHandle]:
    """Open a span that is never made the current one, around work that may pause.

    It behaves as `span` does, except that spans opened inside the block are not its children,
    so the block may hold an `await` or a `yield` that resumes in another context.

    Args:
        name: What kind of work the block does.
        attributes: The span's first attributes.

    Yields:
        The span's handle.
    """
    tracer = active_tracer()
    if tracer is None:
        yield _NO_SPAN
        return
    live = tracer.start_span(
        name,
        attributes=allowed_attributes(attributes),
        record_exception=False,
        set_status_on_exception=False,
    )
    handle = _LiveSpan(live)
    try:
        yield handle
    except Exception as error:
        handle.error(type(error).__name__)
        raise
    finally:
        live.end()


@contextmanager
def root_span(
    name: SpanName, *, trace_id: uuid.UUID, **attributes: SpanValue
) -> Iterator[SpanHandle]:
    """Open the span that starts a trace of its own, around the work of a `with` block.

    The span has no parent, whatever span is current, and its trace id is `trace_id`'s 128-bit
    integer; spans opened inside the block are its children, as with `span`. A run resumed later
    opens another root span with the same id, so all its segments are one trace.

    Args:
        name: What kind of work the block does.
        trace_id: The trace's id: the run's or the MCP call's id.
        attributes: The span's first attributes.

    Yields:
        The span's handle.
    """
    tracer = active_tracer()
    if tracer is None:
        yield _NO_SPAN
        return
    from opentelemetry import context, trace  # noqa: PLC0415 - loaded with tracing

    with opening_root(trace_id):
        # An empty context: no parent, so the provider's id generator names the trace.
        live = tracer.start_span(
            name,
            context=context.Context(),
            attributes=allowed_attributes(attributes),
            record_exception=False,
            set_status_on_exception=False,
        )
    # The status is set by the handle, from the error's class: never from its message.
    with trace.use_span(
        live, end_on_exit=True, record_exception=False, set_status_on_exception=False
    ):
        handle = _LiveSpan(live)
        try:
            yield handle
        except Exception as error:
            handle.error(type(error).__name__)
            raise


def forget_root(trace_id: uuid.UUID) -> None:
    """Keep a trace out of the Langfuse export, its root span included; its files keep it.

    An MCP request refused before its token held opens a root span like any other; forgotten,
    it costs nothing of the daily cap and pushes no live run out of the remembered roots.

    Args:
        trace_id: The id the root span was opened with.
    """
    ROOT_TRACES.discard(trace_id.int)


def record_span(
    name: SpanName, *, duration_ms: int, error_class: str | None = None, **attributes: SpanValue
) -> None:
    """Record a span for work that has just finished: it ends now and lasted `duration_ms`.

    Its parent is the span current when it is recorded.

    Args:
        name: What kind of work it was.
        duration_ms: How long it took, in whole milliseconds.
        error_class: Why it failed, when it did (a class or a ledger's error class, never a
            message).
        attributes: Its attributes; keys outside the allow-list are dropped.
    """
    tracer = active_tracer()
    if tracer is None:
        return
    end = time.time_ns()
    live = tracer.start_span(
        name,
        attributes=allowed_attributes(attributes),
        start_time=end - max(duration_ms, 0) * NANOS_PER_MILLI,
        record_exception=False,
        set_status_on_exception=False,
    )
    if error_class is not None:
        _LiveSpan(live).error(error_class)
    live.end(end_time=end)


__all__ = [
    "SpanHandle",
    "SpanName",
    "SpanValue",
    "Tracing",
    "TracingService",
    "configure_tracing",
    "forget_root",
    "leaf_span",
    "record_span",
    "root_span",
    "span",
    "trace_link",
]
