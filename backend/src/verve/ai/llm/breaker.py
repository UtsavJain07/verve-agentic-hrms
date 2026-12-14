"""Circuit breakers, one per provider endpoint: a `(provider, model)` pair.

A breaker opens after a number of consecutive failures (5xx answers, timeouts, connection errors,
empty bodies; a 429 or another 4xx is the provider working as it should, not failing). While open,
the gateway skips the endpoint as if it were saturated. Once the open time has passed, the
breaker is half-open: it lets one probe through, closes when the probe succeeds and opens again
when it fails. One endpoint's breaker leaves every other endpoint alone, so a failing reranker
does not stop embeddings on the same account.
"""

from verve.ai.llm.registry import BreakerSettings
from verve.ai.llm.types import BreakerState
from verve.core.clock import Ticker


class Breaker:
    """The breaker of one endpoint.

    Args:
        settings: How many failures open it, and for how long.
        ticker: The real time its open period runs on.
    """

    def __init__(self, settings: BreakerSettings, ticker: Ticker) -> None:
        self._settings = settings
        self._ticker = ticker
        self._failures = 0
        self._opened_at: float | None = None
        self._probing = False

    @property
    def state(self) -> BreakerState:
        """The breaker's state now."""
        if self._opened_at is None:
            return BreakerState.CLOSED
        if self._ticker.monotonic() < self._opened_at + self._settings.open_seconds:
            return BreakerState.OPEN
        return BreakerState.HALF_OPEN

    def reopens_in(self) -> float:
        """Return the seconds until an open breaker lets a probe through; 0 when it would now."""
        if self._opened_at is None:
            return 0.0
        opens = self._opened_at + self._settings.open_seconds
        return max(0.0, opens - self._ticker.monotonic())

    def allow(self) -> bool:
        """Return whether a call may go to the endpoint now, taking the probe when half-open."""
        state = self.state
        if state is BreakerState.CLOSED:
            return True
        if state is BreakerState.OPEN or self._probing:
            return False
        self._probing = True
        return True

    def succeeded(self) -> None:
        """Record a successful call: the breaker closes."""
        self._failures = 0
        self._opened_at = None
        self._probing = False

    def failed(self) -> None:
        """Record a failed call: a half-open breaker opens again, a closed one counts it."""
        if self._probing or self.state is not BreakerState.CLOSED:
            self._open()
            return
        self._failures += 1
        if self._failures >= self._settings.failures:
            self._open()

    def released(self) -> None:
        """Record a call that neither succeeded nor failed, such as a 429: a probe is freed."""
        self._probing = False

    def _open(self) -> None:
        self._opened_at = self._ticker.monotonic()
        self._failures = 0
        self._probing = False


class Breakers:
    """Every endpoint's breaker, made when first needed.

    Args:
        settings: How many failures open a breaker, and for how long.
        ticker: The real time their open periods run on.
    """

    def __init__(self, settings: BreakerSettings, ticker: Ticker) -> None:
        self._settings = settings
        self._ticker = ticker
        self._breakers: dict[tuple[str, str], Breaker] = {}

    def of(self, provider: str, model: str) -> Breaker:
        """Return the breaker of the endpoint `(provider, model)`."""
        key = (provider, model)
        if key not in self._breakers:
            self._breakers[key] = Breaker(self._settings, self._ticker)
        return self._breakers[key]

    def state(self, provider: str, model: str) -> BreakerState:
        """Return the state of an endpoint's breaker; closed for one never used."""
        breaker = self._breakers.get((provider, model))
        return BreakerState.CLOSED if breaker is None else breaker.state
