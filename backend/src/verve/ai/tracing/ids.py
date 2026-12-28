"""Trace ids: a run's trace is its run id, an MCP request's its call id; any other is random.

`root_span` sets `opening_root(trace_id)` for the moment its span starts, and the provider's id
generator (`RootIdGenerator`) gives that span the id's 128-bit integer as its trace id, so a run
links to its trace from the run id alone, and a resumed run's segments, each a root span with the
same id, land in one trace. Nothing stores a trace id. The generator also remembers the last few
thousand trace ids it gave root spans (`RootTraces`), so the Langfuse exporter can tell a run's
or a request's spans from those of a trace some other work started on its own (a worker job's
model call), which are never exported.

The generator keeps the SDK's id generator interface without subclassing it, so this module
loads without the SDK.
"""

import random
import threading
import uuid
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final

# How many root trace ids are remembered: far more than the runs and requests whose spans can
# still be waiting for export at once.
ROOT_TRACES_KEPT: Final = 4096
TRACE_ID_BITS: Final = 128
SPAN_ID_BITS: Final = 64

_opening: ContextVar[int | None] = ContextVar("verve_opening_root_trace", default=None)


@contextmanager
def opening_root(trace_id: uuid.UUID) -> Iterator[None]:
    """Give the span started inside the block, if it has no parent, `trace_id` as its trace id.

    Args:
        trace_id: The run's or the MCP call's id.

    Yields:
        Nothing; the id applies only inside the block.
    """
    token = _opening.set(trace_id.int)
    try:
        yield
    finally:
        _opening.reset(token)


class RootTraces:
    """The trace ids given to root spans most recently, safe to read from any thread.

    Args:
        kept: How many ids are remembered; the oldest is forgotten first.
    """

    def __init__(self, kept: int = ROOT_TRACES_KEPT) -> None:
        self._kept = kept
        self._ids: OrderedDict[int, None] = OrderedDict()
        self._lock = threading.Lock()

    def add(self, trace_id: int) -> None:
        """Remember a root span's trace id (again, for a resumed run)."""
        with self._lock:
            self._ids[trace_id] = None
            self._ids.move_to_end(trace_id)
            while len(self._ids) > self._kept:
                self._ids.popitem(last=False)

    def discard(self, trace_id: int) -> None:
        """Forget a trace id, if it is remembered: its spans are then never exported."""
        with self._lock:
            self._ids.pop(trace_id, None)

    def __contains__(self, trace_id: object) -> bool:
        with self._lock:
            return trace_id in self._ids

    def __len__(self) -> int:
        with self._lock:
            return len(self._ids)


ROOT_TRACES: Final = RootTraces()
"""The process's root trace ids, shared by its id generator and its Langfuse exporter."""


class RootIdGenerator:
    """Makes trace and span ids: a root span's trace id from `opening_root`, the rest random.

    The SDK asks for a trace id only for a span without a parent; a span inside a trace takes
    its parent's. Random ids are never zero, which OpenTelemetry reserves for "no id".

    Args:
        roots: Where the trace ids given to root spans are remembered.
    """

    def __init__(self, roots: RootTraces = ROOT_TRACES) -> None:
        self.roots = roots
        # Ids need no secrecy, only uniqueness: the SDK's own generator uses `random` too.
        self._random = random.Random()  # noqa: S311

    def generate_trace_id(self) -> int:
        """Return the trace id of a span that starts a trace."""
        opening = _opening.get()
        if opening:
            self.roots.add(opening)
            return opening
        return self._nonzero(TRACE_ID_BITS)

    def generate_span_id(self) -> int:
        """Return a new span's id."""
        return self._nonzero(SPAN_ID_BITS)

    def is_trace_id_random(self) -> bool:
        """Say that trace ids are not all random: a root span's is its run's or call's id.

        The SDK asks after each new trace id, to set W3C's random-trace-id flag; no span
        context leaves the process, so the flag stays off, as the SDK's interface defaults.
        """
        return False

    def _nonzero(self, bits: int) -> int:
        while not (value := self._random.getrandbits(bits)):
            pass
        return value
