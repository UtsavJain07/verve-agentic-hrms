"""The application clock: real time in dev and demo, a deterministic frozen clock elsewhere.

Application code never reads the system time directly, and SQL never calls `now()`: both ask
the `Clock`. A frozen clock starts at a fixed anchor date, so tests, recordings and evals see the
same dates on every run, and "next week" or "this month's payroll" always mean the same days.

Business time is the `Clock`'s. What happens on the wire runs on real seconds whatever the
business date is: a model provider's minute and daily quotas, its circuit breakers and the waits
between retries read a `Ticker` instead. `SystemClock` and `SystemTicker` are the only readers
of real time.
"""

import asyncio
import threading
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from time import monotonic as monotonic_seconds
from typing import Annotated, Final, Protocol, cast
from zoneinfo import ZoneInfo

import yaml
from fastapi import Depends, Request

from verve.core.config import ClockSettings

COMPANY_TZ: Final = ZoneInfo("Asia/Kolkata")
UNIX_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
# Frozen time starts mid-morning on the anchor date, during working hours in the company zone.
FROZEN_START_TIME: Final = time(10, 0)


class Clock(Protocol):
    """Source of the current time for everything the application does."""

    def now(self) -> datetime:
        """Return the current instant as a timezone-aware datetime in UTC."""

    def today(self) -> date:
        """Return today's date in the company time zone."""


class SystemClock:
    """The real clock."""

    def now(self) -> datetime:
        """Return the current instant in UTC."""
        return datetime.now(UTC)

    def today(self) -> date:
        """Return today's date in the company time zone."""
        return datetime.now(COMPANY_TZ).date()


class FrozenClock:
    """A deterministic clock that starts at 10:00 company time on an anchor date.

    Every call to `now()` returns the current instant and then moves the clock forward by
    `step`, so instants are unique and strictly increasing. The clock is thread safe.

    Args:
        anchor: The date the clock starts on.
        step: How far each call to `now()` moves the clock; must be positive.
    """

    def __init__(self, anchor: date, *, step: timedelta = timedelta(milliseconds=1)) -> None:
        if step <= timedelta(0):
            raise ValueError("step must be positive")
        start = datetime.combine(anchor, FROZEN_START_TIME, tzinfo=COMPANY_TZ)
        self._instant = start.astimezone(UTC)
        self._step = step
        self._lock = threading.Lock()

    def now(self) -> datetime:
        """Return the current instant, then move the clock forward by one step."""
        with self._lock:
            instant = self._instant
            self._instant += self._step
        return instant

    def today(self) -> date:
        """Return the company-time date of the current instant without moving the clock."""
        with self._lock:
            return self._instant.astimezone(COMPANY_TZ).date()

    def advance(self, delta: timedelta) -> None:
        """Move the clock forward by `delta`, for tests that need time to pass."""
        if delta < timedelta(0):
            raise ValueError("a frozen clock only moves forward")
        with self._lock:
            self._instant += delta


class Ticker(Protocol):
    """Source of real time for what happens on the wire, even while business time is frozen."""

    def monotonic(self) -> float:
        """Return seconds from an arbitrary start; the value never goes back."""

    def utc_day(self) -> date:
        """Return today's date in UTC, the day a provider's daily limits count."""

    async def sleep(self, seconds: float) -> None:
        """Wait `seconds` (nothing for zero or less)."""


class SystemTicker:
    """The real ticker."""

    def monotonic(self) -> float:
        """Return the system's monotonic time in seconds."""
        return monotonic_seconds()

    def utc_day(self) -> date:
        """Return today's date in UTC."""
        return datetime.now(UTC).date()

    async def sleep(self, seconds: float) -> None:
        """Wait `seconds` of real time."""
        await asyncio.sleep(max(seconds, 0.0))


def unix_ms(instant: datetime) -> int:
    """Return the Unix time of an aware `instant` in whole milliseconds."""
    return (instant - UNIX_EPOCH) // timedelta(milliseconds=1)


def clock_from_settings(settings: ClockSettings) -> Clock:
    """Return a frozen clock when the settings freeze time, else the system clock."""
    anchor = settings.frozen_clock_anchor
    return SystemClock() if anchor is None else FrozenClock(anchor)


def load_anchor_date(path: Path) -> date:
    """Read the `anchor_date` of an anchor file such as `evals/anchor.yaml`.

    Args:
        path: The YAML file to read.

    Returns:
        The anchor date.

    Raises:
        ValueError: If the file is not valid YAML or does not set `anchor_date` to a date.
    """
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} is not valid YAML") from exc
    value = content.get("anchor_date") if isinstance(content, dict) else None
    # YAML turns an unquoted 2026-10-26 into a date, and a value with a time into a datetime
    # (a subclass of date), which is not a valid anchor.
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise ValueError(f"{path} must set anchor_date to a date such as 2026-10-26")


def get_clock(request: Request) -> Clock:
    """FastAPI dependency returning the app's clock."""
    return cast("Clock", request.app.state.clock)


ClockDep = Annotated[Clock, Depends(get_clock)]
