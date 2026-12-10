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
from verve.core.security import Principal, encode_access_token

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


def access_token(app: FastAPI, principal: Principal) -> str:
    """Return an access token for `principal` that `app` accepts, made with its key and clock."""
    token, _ = encode_access_token(
        principal,
        clock=app.state.clock,
        ids=app.state.ids,
        secret=app.state.jwt_secret.get_secret_value(),
    )
    return token


def bearer(app: FastAPI, principal: Principal) -> dict[str, str]:
    """Return the `Authorization` header that signs in as `principal` on `app`."""
    return {"Authorization": f"Bearer {access_token(app, principal)}"}


async def sign_in_as(client: httpx.AsyncClient, persona: str) -> dict[str, str]:
    """Sign in as a demo persona (`priya`, `arjun`, `meera`, `rohan` or `kabir`).

    Returns:
        The `Authorization` header of the new session.
    """
    response = await client.post("/api/v1/auth/persona", json={"persona": persona})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
