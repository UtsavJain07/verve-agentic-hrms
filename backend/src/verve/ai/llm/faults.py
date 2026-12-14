"""Injected faults: failures the gateway acts out before provider calls, in tests and development.

A fault names what goes wrong (a 429, a 500, a timeout, a slow first token, an empty or invalid
answer, a provider that cannot be reached), which calls it hits and for how long. Tests hand
faults to `Gateway.fake`; development reads them from `LLM_FAULTS` (`parse_faults`), which the
settings refuse outside the dev and test profiles. `FaultInjector` decides which fault each
provider call acts out; the gateway acts it out instead of (or, for a bad answer, after) the call.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from verve.core.clock import Ticker

# The `retry-after` an injected 429 carries unless the fault says otherwise.
DEFAULT_RETRY_AFTER_SECONDS: Final = 30.0
ANY_TARGET: Final = "*"


class FaultKind(StrEnum):
    """What goes wrong."""

    RATE_LIMITED = "429"
    SERVER_ERROR = "500"
    TIMEOUT = "timeout"
    SLOW_FIRST_TOKEN = "slow_first_token"  # noqa: S105 - the name of a fault, not a secret
    EMPTY = "empty"
    BAD_JSON = "bad_json"
    BAD_TOOL_ARGS = "bad_tool_args"
    UNAVAILABLE = "unavailable"


class FaultOperation(StrEnum):
    """Which calls a fault hits."""

    CHAT = "chat"
    EMBED = "embed"
    RERANK = "rerank"
    ANY = "any"


@dataclass(frozen=True, slots=True)
class Fault:
    """A failure to act out before provider calls.

    Attributes:
        kind: What goes wrong.
        operation: Which calls it hits.
        target: A tier, a model or a provider it hits, or `*` for any.
        count: How many calls it hits; `None` for every one.
        window: How many seconds of ticker time it lasts from the first call it hits; `None`
            for as long as it is in place.
        retry_after: The seconds an injected 429 asks the caller to wait.
    """

    kind: FaultKind
    operation: FaultOperation = FaultOperation.ANY
    target: str = ANY_TARGET
    count: int | None = None
    window: float | None = None
    retry_after: float = DEFAULT_RETRY_AFTER_SECONDS


class FaultInjector:
    """Decides, before each provider call, which fault (if any) the call acts out.

    A fault hits a call when its operation is the call's (or `any`) and its target is `*`, the
    call's tier, model or provider. A fault with a count stops after that many hits; one with a
    window stops that many ticker seconds after its first hit. The first fault that hits wins.

    Args:
        faults: The faults, in the order they are tried.
        ticker: The time the windows run on.
    """

    def __init__(self, faults: Sequence[Fault], ticker: Ticker) -> None:
        self._faults = tuple(faults)
        self._ticker = ticker
        self._hits = [0] * len(self._faults)
        self._started: list[float | None] = [None] * len(self._faults)

    def __bool__(self) -> bool:
        return bool(self._faults)

    def next_fault(
        self, operation: FaultOperation, *, tier: str | None, model: str, provider: str
    ) -> Fault | None:
        """Return the fault the next call acts out, counting the hit; `None` for no fault.

        Args:
            operation: The call's operation (`chat`, `embed` or `rerank`).
            tier: The tier the call was made for, if any.
            model: The model it goes to.
            provider: That model's provider.
        """
        targets = {ANY_TARGET, model, provider} | ({tier} if tier else set())
        now = self._ticker.monotonic()
        for index, fault in enumerate(self._faults):
            if fault.operation not in {operation, FaultOperation.ANY}:
                continue
            if fault.target not in targets or not self._active(index, now):
                continue
            self._hits[index] += 1
            if self._started[index] is None:
                self._started[index] = now
            return fault
        return None

    def _active(self, index: int, now: float) -> bool:
        fault = self._faults[index]
        if fault.count is not None and self._hits[index] >= fault.count:
            return False
        started = self._started[index]
        return fault.window is None or started is None or now < started + fault.window


def parse_faults(text: str | None) -> tuple[Fault, ...]:
    """Read `LLM_FAULTS`: `operation[.target]:kind[:count]` items separated by `;`.

    For example `rerank:500;embed:timeout;chat.strong:429:5`. The target is everything after
    the first `.` of the head, so model ids with dots work: `chat.qwen/qwen3.8-27b:500`.

    Args:
        text: The setting; `None` or blank for no fault.

    Returns:
        The faults, in the setting's order.

    Raises:
        ValueError: If an item does not follow the format; the message quotes it.
    """
    if text is None:
        return ()
    return tuple(_fault(item.strip()) for item in text.split(";") if item.strip())


def _fault(item: str) -> Fault:
    parts = item.split(":")
    if len(parts) not in {2, 3}:
        raise ValueError(f"The fault {item!r} is not operation[.target]:kind[:count].")
    head, kind_text, *count_text = parts
    operation_text, _, target = head.partition(".")
    try:
        operation = FaultOperation(operation_text)
        kind = FaultKind(kind_text)
    except ValueError as exc:
        raise ValueError(f"The fault {item!r} names an unknown operation or kind.") from exc
    count = None
    if count_text:
        if not count_text[0].isdigit() or int(count_text[0]) < 1:
            raise ValueError(f"The fault {item!r} needs a count of 1 or more.")
        count = int(count_text[0])
    return Fault(kind=kind, operation=operation, target=target or ANY_TARGET, count=count)
