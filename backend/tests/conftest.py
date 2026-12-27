"""Fixtures shared by every backend test, and the guard that keeps tests off local configuration.

A developer's `.env` can point at real services, so no test may read it. For the whole session
the settings classes read no env file, the variables they and `verve db preflight` read by default
are removed from the environment, and the working directory is an empty temporary folder, so even
a relative `.env` lookup finds nothing. Tests build settings from explicit values with
`make_settings`, and point preflight at test-only variables such as `VERVE_TEST_PREFLIGHT_URL`.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date
from io import StringIO
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import AppRunner, LogCapture, SettingsMaker
from verve.cli import DEFAULT_PREFLIGHT_URL_ENV
from verve.core.clock import load_anchor_date
from verve.core.config import (
    AdminSettings,
    AgentSettings,
    AppProfile,
    ClockSettings,
    CommonSettings,
    GuardSettings,
    LlmSettings,
    MaintenanceSettings,
    McpSettings,
    OwnerSettings,
    PayrollRulesSettings,
    Settings,
    TracingSettings,
    WorkerSettings,
)
from verve.core.logging import configure_logging
from verve.main import create_app

ANCHOR_FILE: Final = Path(__file__).resolve().parents[2] / "evals" / "anchor.yaml"
SETTINGS_CLASSES: Final = (
    CommonSettings,
    ClockSettings,
    LlmSettings,
    AgentSettings,
    Settings,
    OwnerSettings,
    MaintenanceSettings,
    AdminSettings,
    WorkerSettings,
    PayrollRulesSettings,
    GuardSettings,
    McpSettings,
    TracingSettings,
)
CONFIGURATION_VARIABLES: Final = frozenset(
    {field.upper() for settings_class in SETTINGS_CLASSES for field in settings_class.model_fields}
    | {DEFAULT_PREFLIGHT_URL_ENV}
)


@pytest.fixture(scope="session", autouse=True)
def _no_local_configuration(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        for settings_class in SETTINGS_CLASSES:
            patch.setitem(settings_class.model_config, "env_file", None)
        for name in CONFIGURATION_VARIABLES:
            patch.delenv(name, raising=False)
        patch.chdir(tmp_path_factory.mktemp("cwd"))
        yield


@pytest.fixture(autouse=True)
def _quiet_logging() -> None:
    # Code under test configures logging to stdout; each test starts from a silent setup.
    configure_logging(AppProfile.TEST, stream=StringIO())


@pytest.fixture
def logs() -> LogCapture:
    """Captures the log lines of the test."""
    capture = LogCapture()
    capture.start()
    return capture


@pytest.fixture
def anchor() -> date:
    """The frozen clock's anchor date, from `evals/anchor.yaml`."""
    return load_anchor_date(ANCHOR_FILE)


@pytest.fixture
def make_settings() -> SettingsMaker:
    """Build `Settings` from the given values and the defaults, never from an env file."""

    def make(**values: Any) -> Settings:
        return Settings(_env_file=None, **values)

    return make


@pytest.fixture
def settings(make_settings: SettingsMaker, anchor: date) -> Settings:
    """Test-profile settings: frozen clock at the anchor date, no database, no Redis."""
    return make_settings(app_profile=AppProfile.TEST, app_anchor_date=anchor)


@pytest.fixture
def app(settings: Settings, logs: LogCapture) -> FastAPI:
    """The API built from `settings`, logging into `logs`."""
    application = create_app(settings)
    logs.start(settings.app_profile)
    return application


@asynccontextmanager
async def _running(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
    ):
        yield client


@pytest.fixture
def run_app() -> AppRunner:
    """Run an app's lifespan and yield an HTTP client that calls it in process."""
    return _running


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client for `app`, with the app's lifespan running."""
    async with _running(app) as http:
        yield http
