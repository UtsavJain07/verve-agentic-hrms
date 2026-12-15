"""Routing answers kept in this process for a while, so the same question is routed once.

The gateway keeps one only in live mode: a recording or the fake answers the same request the
same way at no cost, and a cache there would hide calls the recordings must hold. An answer is
found by its request's digest (`cassettes.chat_request`), which is the whole rendered request, so
only an exact repeat is answered from the cache. Entries live 10 minutes on the gateway's ticker;
the oldest goes first when the cache is full.
"""

from collections import OrderedDict
from typing import Final

from verve.ai.llm.types import LLMResponse
from verve.core.clock import Ticker

ROUTE_CACHE_SECONDS: Final = 600.0
ROUTE_CACHE_SIZE: Final = 1_000


class RouteCache:
    """Answers by request digest, each kept for a while.

    Args:
        ticker: Real time, which entries expire on.
        enabled: Whether answers are kept; a disabled cache finds and keeps nothing.
        seconds: How long an answer is kept.
        size: How many answers are kept at most.
    """

    def __init__(
        self,
        ticker: Ticker,
        *,
        enabled: bool,
        seconds: float = ROUTE_CACHE_SECONDS,
        size: int = ROUTE_CACHE_SIZE,
    ) -> None:
        self._ticker = ticker
        self.enabled = enabled
        self._seconds = seconds
        self._size = size
        self._entries: OrderedDict[str, tuple[float, LLMResponse]] = OrderedDict()

    def get(self, digest: str | None) -> LLMResponse | None:
        """Return the answer kept for a digest, or `None` when there is none or it expired."""
        if digest is None or not self.enabled:
            return None
        entry = self._entries.get(digest)
        if entry is None:
            return None
        expires, response = entry
        if self._ticker.monotonic() >= expires:
            del self._entries[digest]
            return None
        return response

    def put(self, digest: str | None, response: LLMResponse) -> None:
        """Keep an answer for a digest; a disabled cache, or no digest, keeps nothing."""
        if digest is None or not self.enabled:
            return
        self._entries[digest] = (self._ticker.monotonic() + self._seconds, response)
        self._entries.move_to_end(digest)
        while len(self._entries) > self._size:
            self._entries.popitem(last=False)
