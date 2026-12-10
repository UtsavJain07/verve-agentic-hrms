"""Runtime settings, read from environment variables and the repository's `.env` file.

Each process reads only what it needs:

- `Settings` for the API,
- `OwnerSettings` for `verve migrate`, which runs as the schema owner,
- `AdminSettings` for `verve db bootstrap`, which creates the database roles.

The same `.env` also feeds docker compose and Make, so unknown keys are ignored, and empty values
count as unset so that a copy of `.env.example` falls back to the defaults.
"""

import datetime as dt
import os
from enum import StrEnum
from typing import Annotated, Final, Self, cast

from dotenv import dotenv_values
from fastapi import Depends, Request
from pydantic import AfterValidator, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppProfile(StrEnum):
    """The settings profile of a running process."""

    DEV = "dev"
    TEST = "test"
    DEMO = "demo"
    PROD = "prod"


class LlmMode(StrEnum):
    """How the LLM gateway reaches models. Until the gateway exists it only freezes the clock."""

    LIVE = "live"
    RECORD = "record"
    REPLAY = "replay"
    REPLAY_OR_RECORD = "replay_or_record"
    FAKE = "fake"


FROZEN_CLOCK_LLM_MODES: Final = frozenset(
    {LlmMode.RECORD, LlmMode.REPLAY, LlmMode.REPLAY_OR_RECORD}
)
DATABASE_REQUIRED_PROFILES: Final = frozenset({AppProfile.DEMO, AppProfile.PROD})
DOCS_PROFILES: Final = frozenset({AppProfile.DEV, AppProfile.TEST})
HTTPS_PROFILES: Final = frozenset({AppProfile.DEMO, AppProfile.PROD})
POSTGRES_URL_SCHEMES: Final = frozenset({"postgresql", "postgres", "postgresql+psycopg"})
REDIS_URL_SCHEMES: Final = frozenset({"redis", "rediss", "unix"})

ANCHOR_REQUIRED_MESSAGE: Final = (
    "APP_ANCHOR_DATE is required when the clock is frozen (APP_PROFILE=test, or LLM_MODE "
    "record, replay or replay_or_record). Set it to the anchor_date in evals/anchor.yaml."
)
DATABASE_REQUIRED_MESSAGE: Final = "DATABASE_URL is required when APP_PROFILE is demo or prod."


def url_scheme(url: str) -> str | None:
    """Return the scheme of `url` (the part before `://`), or `None` if it has none."""
    scheme, separator, _ = url.partition("://")
    return scheme.lower() if separator else None


def _require_postgres_url(value: SecretStr) -> SecretStr:
    if url_scheme(value.get_secret_value()) not in POSTGRES_URL_SCHEMES:
        raise ValueError("must be a PostgreSQL URL such as postgresql://user:password@host/db")
    return value


def _require_redis_url(value: SecretStr) -> SecretStr:
    if url_scheme(value.get_secret_value()) not in REDIS_URL_SCHEMES:
        raise ValueError("must be a Redis URL such as redis://host:6379/0")
    return value


PostgresUrl = Annotated[SecretStr, AfterValidator(_require_postgres_url)]
RedisUrl = Annotated[SecretStr, AfterValidator(_require_redis_url)]

ENV_FILE: Final = ".env"
ENV_SETTINGS: Final = SettingsConfigDict(
    env_file=ENV_FILE,
    env_file_encoding="utf-8",
    extra="ignore",
    env_ignore_empty=True,
    hide_input_in_errors=True,
    frozen=True,
)


class CommonSettings(BaseSettings):
    """Settings every Verve process reads.

    Attributes:
        app_profile: `dev`, `test`, `demo` or `prod`.
    """

    model_config = ENV_SETTINGS

    app_profile: AppProfile = AppProfile.DEV


class Settings(CommonSettings):
    """Settings of the API process.

    Attributes:
        llm_mode: How the LLM gateway reaches models; record and replay modes freeze the clock.
        app_anchor_date: Start date of the frozen clock (from `evals/anchor.yaml`).
        app_commit: Short git commit of the build, shown by `/api/v1/meta`.
        database_url: The app role's database URL. Required in `demo` and `prod`; without it the
            API still starts and readiness reports the database as not configured.
        redis_url: Optional Redis URL; unset means Redis is disabled.
        web_concurrency: Number of uvicorn worker processes.
    """

    llm_mode: LlmMode = LlmMode.LIVE
    app_anchor_date: dt.date | None = None
    app_commit: str = "unknown"
    database_url: PostgresUrl | None = None
    redis_url: RedisUrl | None = None
    web_concurrency: int = Field(default=1, ge=1)

    @property
    def clock_frozen(self) -> bool:
        """Whether time is frozen at the anchor date and ids are seeded."""
        return self.app_profile is AppProfile.TEST or self.llm_mode in FROZEN_CLOCK_LLM_MODES

    @property
    def frozen_clock_anchor(self) -> dt.date | None:
        """The anchor date when the clock is frozen, else `None` (real time is used)."""
        return self.app_anchor_date if self.clock_frozen else None

    @property
    def docs_enabled(self) -> bool:
        """Whether `/docs` and `/openapi.json` are served (dev and test only)."""
        return self.app_profile in DOCS_PROFILES

    @property
    def hsts_enabled(self) -> bool:
        """Whether responses carry `Strict-Transport-Security` (demo and prod serve HTTPS)."""
        return self.app_profile in HTTPS_PROFILES

    @model_validator(mode="after")
    def _check_profile_rules(self) -> Self:
        if self.clock_frozen and self.app_anchor_date is None:
            raise ValueError(ANCHOR_REQUIRED_MESSAGE)
        if self.app_profile in DATABASE_REQUIRED_PROFILES and self.database_url is None:
            raise ValueError(DATABASE_REQUIRED_MESSAGE)
        return self


class OwnerSettings(CommonSettings):
    """Settings of `verve migrate`.

    Attributes:
        database_url_direct: Direct (not pooled) URL of the schema owner role, `verve_owner`.
    """

    database_url_direct: PostgresUrl


class AdminSettings(CommonSettings):
    """Settings of `verve db bootstrap`. The API never holds these credentials.

    Attributes:
        database_admin_url: URL of a superuser, or of a role with CREATEROLE and CREATEDB.
        verve_owner_password: Password to set for `verve_owner`.
        verve_app_password: Password to set for `verve_app`.
    """

    database_admin_url: PostgresUrl
    verve_owner_password: SecretStr
    verve_app_password: SecretStr


def read_secret(name: str) -> SecretStr | None:
    """Read one variable the way the settings classes do: environment first, then `.env`.

    Args:
        name: Name of the variable, for example `NEON_PREFLIGHT_URL`.

    Returns:
        The value, or `None` when the variable is unset or empty.
    """
    value = os.environ.get(name) or dotenv_values(ENV_FILE).get(name)
    return SecretStr(value) if value else None


def get_settings(request: Request) -> Settings:
    """FastAPI dependency returning the settings the app was created with."""
    return cast("Settings", request.app.state.settings)


SettingsDep = Annotated[Settings, Depends(get_settings)]
