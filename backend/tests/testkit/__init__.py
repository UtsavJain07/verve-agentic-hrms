"""Helpers shared by the backend tests."""

import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import date, datetime
from io import StringIO
from typing import Any

import httpx
from fastapi import FastAPI

from verve.core.config import AppProfile, Settings
from verve.core.logging import configure_logging

type SettingsMaker = Callable[..., Settings]
"""Builds `Settings` from keyword values, never from an env file (the `make_settings` fixture)."""

type AppRunner = Callable[[FastAPI], AbstractAsyncContextManager[httpx.AsyncClient]]
"""Runs an app's lifespan and yields an in-process HTTP client (the `run_app` fixture)."""


class LogCapture:
    """The log lines written while a test runs, formatted exactly as in production."""

    def __init__(self) -> None:
        self._stream = StringIO()

    def start(self, profile: AppProfile = AppProfile.TEST) -> None:
        """Send every log record to this capture from now on."""
        configure_logging(profile, stream=self._stream)

    @property
    def text(self) -> str:
        """Everything written so far."""
        return self._stream.getvalue()

    def records(self) -> list[dict[str, Any]]:
        """Every line written so far, parsed from JSON."""
        return [json.loads(line) for line in self.text.splitlines() if line]

    def events(self, event: str) -> list[dict[str, Any]]:
        """The records whose `event` is `event`."""
        return [record for record in self.records() if record.get("event") == event]


class StoppedClock:
    """A clock that always reads the same instant, to make many ids in one millisecond."""

    def __init__(self, instant: datetime) -> None:
        self._instant = instant

    def now(self) -> datetime:
        """Return the instant."""
        return self._instant

    def today(self) -> date:
        """Return the instant's date."""
        return self._instant.date()
