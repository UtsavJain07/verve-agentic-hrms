"""What the gateway does after a failed attempt: wait and retry, move on, or give up.

Per model attempt:

- a 429 whose `retry-after` is at most `retry_after_max` (10 s) and fits the call's slack is
  retried on the same model after that wait; a longer one moves to the next model, and the model
  cools down until its `retry-after` has passed;
- a 5xx, a timeout, a connection error or an empty 200 backs off
  `min(cap, base * 2 ** attempt) * U(0, 1)` (full jitter, from the gateway's seeded random
  generator) and retries, at most `max` times on one model, then moves on;
- a 400, 413 or 422 is the request's own fault: no retry, `ModelOutputError`;
- a 401 or 403 means the credentials are refused: `ProviderUnavailable`, and the provider is
  parked for 5 minutes;
- a 404 means the model is gone: it is disabled for the process and the tier moves on.

A pinned request never moves to another model.
"""

import random
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from verve.ai.llm.providers.base import FailureKind, ProviderFailure
from verve.ai.llm.registry import RetrySettings

PROVIDER_PARK_SECONDS: Final = 300.0
# Failures that mean the endpoint is struggling, which back off and count for its breaker.
TRANSIENT: Final = frozenset(
    {FailureKind.SERVER_ERROR, FailureKind.TIMEOUT, FailureKind.CONNECTION, FailureKind.EMPTY}
)


class Action(StrEnum):
    """What to do after a failed attempt."""

    RETRY = "retry"  # wait, then try the same model again
    NEXT_MODEL = "next_model"  # move to the next model of the tier
    COOL_DOWN = "cool_down"  # move on, and keep the model off until its retry-after has passed
    DISABLE_MODEL = "disable_model"  # move on, and never call the model again in this process
    PARK_PROVIDER = "park_provider"  # give up: the provider refuses the credentials
    INVALID_REQUEST = "invalid_request"  # give up: the request itself is wrong


@dataclass(frozen=True, slots=True)
class Decision:
    """What to do after a failed attempt, and how long to wait first.

    Attributes:
        action: What to do.
        wait: Seconds to wait before retrying, or the cool-down's length.
    """

    action: Action
    wait: float = 0.0


class RetryPolicy:
    """Decides what follows a failed attempt.

    Args:
        settings: The registry's retry settings.
        rng: The gateway's random generator, for the jitter.
    """

    def __init__(self, settings: RetrySettings, rng: random.Random) -> None:
        self._settings = settings
        self._rng = rng

    def backoff(self, attempt: int) -> float:
        """Return the seconds to wait before retry number `attempt + 1` (full jitter)."""
        ceiling = min(self._settings.backoff_cap, self._settings.backoff_base * 2.0**attempt)
        jitter = self._rng.random()
        return ceiling * jitter

    def decide(self, failure: ProviderFailure, *, retries: int, slack: float) -> Decision:
        """Return what follows a failed attempt.

        Args:
            failure: What went wrong.
            retries: How many times this model was already retried for the call.
            slack: The seconds the call may still wait before its deadline.
        """
        kind = failure.kind
        if kind is FailureKind.RATE_LIMITED:
            return self._after_rate_limit(failure, retries=retries, slack=slack)
        if kind in TRANSIENT:
            wait = self.backoff(retries)
            if retries < self._settings.max and wait <= slack:
                return Decision(Action.RETRY, wait)
            return Decision(Action.NEXT_MODEL)
        final = {
            FailureKind.NOT_FOUND: Decision(Action.DISABLE_MODEL),
            FailureKind.REFUSED: Decision(Action.PARK_PROVIDER, PROVIDER_PARK_SECONDS),
        }
        return final.get(kind, Decision(Action.INVALID_REQUEST))

    def _after_rate_limit(
        self, failure: ProviderFailure, *, retries: int, slack: float
    ) -> Decision:
        # Without a `retry-after`, a 429 backs off like a 5xx would.
        wait = failure.retry_after if failure.retry_after is not None else self.backoff(retries)
        fits = wait <= min(self._settings.retry_after_max, slack)
        if fits and retries < self._settings.max:
            return Decision(Action.RETRY, wait)
        return Decision(Action.COOL_DOWN, wait)
