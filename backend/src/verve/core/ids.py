"""Time-ordered UUIDv7 ids that the application assigns itself.

Ids take their time from the `Clock`. With a frozen clock and a seeded random generator the same
code produces the same ids on every run, which keeps seeds, recordings and evals reproducible.
The database's `uuidv7()` default is only a fallback for rows written outside the application.
"""

import random
import threading
from typing import Final
from uuid import UUID

from verve.core.clock import Clock, unix_ms
from verve.core.config import ClockSettings

DEFAULT_SEED: Final = 42

_VERSION: Final = 0x7
_VARIANT: Final = 0b10
_COUNTER_MAX: Final = 0xFFF
# Each new millisecond restarts the counter at a random value below 2048 (RFC 9562 "counter
# rollover guard"), which leaves room for at least 2048 more ids in the same millisecond.
_COUNTER_START_BITS: Final = 11
_RANDOM_BITS: Final = 62


class IdFactory:
    """Makes RFC 9562 UUIDv7 ids that strictly increase within one factory.

    Each id holds the clock's Unix time in milliseconds (48 bits), the version, a 12-bit counter
    that orders ids made within the same millisecond, the variant, and 62 random bits. The
    factory is thread safe.

    Args:
        clock: Source of the timestamps.
        rng: Random generator for the counter starts and the random bits. Pass a seeded
            `random.Random` for reproducible ids, or `None` for the operating system's randomness.
        stream: Name of the id stream, such as `api`, `worker` or `seed`. Seeded factories in
            different processes use different streams, so their ids never collide.
    """

    def __init__(self, clock: Clock, rng: random.Random | None, stream: str) -> None:
        self._clock = clock
        self._rng = rng if rng is not None else random.SystemRandom()
        self._stream = stream
        self._lock = threading.Lock()
        self._last_ms = -1
        self._counter = 0

    @property
    def stream(self) -> str:
        """The name of this factory's id stream."""
        return self._stream

    def new(self) -> UUID:
        """Return a new id, greater than every id this factory returned before."""
        with self._lock:
            now_ms = unix_ms(self._clock.now())
            if now_ms > self._last_ms:
                self._last_ms = now_ms
                self._counter = self._rng.getrandbits(_COUNTER_START_BITS)
            else:
                # Same millisecond, or the clock stepped back: keep counting after the last id.
                self._counter += 1
                if self._counter > _COUNTER_MAX:
                    # The counter is used up: borrow the next millisecond, as RFC 9562 allows.
                    self._last_ms += 1
                    self._counter = self._rng.getrandbits(_COUNTER_START_BITS)
            random_bits = self._rng.getrandbits(_RANDOM_BITS)
            value = (
                (self._last_ms << 80)
                | (_VERSION << 76)
                | (self._counter << 64)
                | (_VARIANT << 62)
                | random_bits
            )
        return UUID(int=value)

    def __repr__(self) -> str:
        return f"IdFactory(stream={self._stream!r})"


def ids_from_settings(
    settings: ClockSettings, clock: Clock, stream: str, *, seed: int = DEFAULT_SEED
) -> IdFactory:
    """Return an id factory for `stream`: seeded when the clock is frozen, random otherwise.

    Args:
        settings: The process settings, which decide whether the clock is frozen.
        clock: The clock the ids take their time from.
        stream: Name of the id stream (see `IdFactory`).
        seed: Seed of the frozen mode's random generator.

    Returns:
        The id factory.
    """
    if not settings.clock_frozen:
        return IdFactory(clock, None, stream)
    # Predictable on purpose: frozen mode exists to replay the same ids, never to make secrets.
    rng = random.Random(f"{seed}:{stream}")  # noqa: S311
    return IdFactory(clock, rng, stream)
