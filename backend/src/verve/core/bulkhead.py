"""The AI bulkhead: a cap on the model-backed requests one API process serves at once.

Starting or resuming an assistant run, asking about the policies, asking the analytics views and
an MCP call of a model-backed tool each hold a place while they are served (`AiBulkhead.slot`).
At most `AI_MAX_CONCURRENT` places are held at once; a request that finds none free waits up to
`AI_QUEUE_WAIT_SECONDS` and is then refused with 503 `ai-busy` (`AiBusy`, `Retry-After: 5`), so
a burst of model work cannot take the whole API down with it. Routes take a place through
`ai_slot(kind)`, after the caller is known and the rate limits have counted the request.

The places held and the refusals are counted (`verve_ai_bulkhead_in_use`,
`verve_ai_bulkhead_rejected`), and each refusal is logged as `ai_bulkhead_rejected` with its kind.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from enum import StrEnum
from typing import Any, Final, cast

import structlog
from fastapi import Depends, Request

from verve.core.config import BulkheadSettings
from verve.core.context import CurrentPrincipal
from verve.core.errors import AiBusy
from verve.metrics import metrics

BUSY_MESSAGE: Final = "Every place for an AI request is taken. Try again in a few seconds."

log = structlog.get_logger(__name__)


class AiKind(StrEnum):
    """What a model-backed request is, for the bulkhead's counts."""

    COPILOT = "copilot"
    POLICY_ANSWER = "policy_answer"
    ANALYTICS = "analytics"
    MCP_TOOL = "mcp_tool"


class AiBulkhead:
    """The places for model-backed requests in one API process.

    Args:
        settings: How many places there are (`AI_MAX_CONCURRENT`) and how long a request waits
            for one (`AI_QUEUE_WAIT_SECONDS`).
    """

    def __init__(self, settings: BulkheadSettings) -> None:
        self.capacity = settings.ai_max_concurrent
        self.wait_seconds = settings.ai_queue_wait_seconds
        # Created here, bound to the event loop that first waits on it.
        self._free = asyncio.Semaphore(self.capacity)
        self._held = 0

    @property
    def in_use(self) -> int:
        """How many places are held now."""
        return self._held

    @asynccontextmanager
    async def slot(self, kind: AiKind) -> AsyncIterator[None]:
        """Hold a place for a model-backed request while the block runs.

        Args:
            kind: What the request is.

        Yields:
            Nothing; the place is given back when the block ends, however it ends.

        Raises:
            AiBusy: No place came free within `AI_QUEUE_WAIT_SECONDS` (503, `Retry-After: 5`).
        """
        started = time.monotonic()
        try:
            async with asyncio.timeout(self.wait_seconds):
                await self._free.acquire()
        except TimeoutError:
            metrics().bulkhead_rejected()
            log.warning(
                "ai_bulkhead_rejected",
                kind=kind.value,
                capacity=self.capacity,
                waited_ms=round((time.monotonic() - started) * 1000),
            )
            raise AiBusy(BUSY_MESSAGE) from None
        self._held += 1
        metrics().bulkhead_in_use(1)
        try:
            yield
        finally:
            self._held -= 1
            metrics().bulkhead_in_use(-1)
            self._free.release()


def get_bulkhead(request: Request) -> AiBulkhead:
    """FastAPI dependency returning the app's AI bulkhead."""
    return cast("AiBulkhead", request.app.state.bulkhead)


def ai_slot(kind: AiKind) -> Any:
    """Return a route dependency that holds a bulkhead place for the rest of the request.

    It needs the signed-in caller, so it never takes a place for a request answered 401.

    Args:
        kind: What the route's requests are.

    Returns:
        The `Depends(...)` marker to list in a route's `dependencies`.
    """

    async def hold(request: Request, _principal: CurrentPrincipal) -> AsyncIterator[None]:
        async with get_bulkhead(request).slot(kind):
            yield

    return Depends(hold)
