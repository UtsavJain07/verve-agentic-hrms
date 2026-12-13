"""Runtime settings, read from environment variables and the repository's `.env` file.

Each process reads only what it needs:

- `Settings` for the API,
- `WorkerSettings` for `verve worker`, which runs the job queue and the outbox relay,
- `PayrollRulesSettings` for `verve payroll check-rules` (the API and the worker read it too),
- `OwnerSettings` for `verve migrate`, which runs as the schema owner,
- `MaintenanceSettings` for `verve seed` and `verve users`, which also need the clock settings,
- `AdminSettings` for `verve db bootstrap`, which creates the database roles.

The same `.env` also feeds docker compose and Make, so unknown keys are ignored, and empty values
count as unset so that a copy of `.env.example` falls back to the defaults.
"""

import datetime as dt
import os
from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Final, Self, cast

from dotenv import dotenv_values
from fastapi import Depends, Request
from pydantic import AfterValidator, DirectoryPath, Field, SecretStr, model_validator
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
# Deployed profiles need a database and a fixed JWT secret (a random one would end every session
# on restart and differ between worker processes).
DEPLOYED_PROFILES: Final = frozenset({AppProfile.DEMO, AppProfile.PROD})
DOCS_PROFILES: Final = frozenset({AppProfile.DEV, AppProfile.TEST})
HTTPS_PROFILES: Final = frozenset({AppProfile.DEMO, AppProfile.PROD})
# The role picker signs people in as a demo persona without a password, so it never runs in prod.
PERSONA_LOGIN_PROFILES: Final = frozenset({AppProfile.DEV, AppProfile.TEST, AppProfile.DEMO})
POSTGRES_URL_SCHEMES: Final = frozenset({"postgresql", "postgres", "postgresql+psycopg"})
REDIS_URL_SCHEMES: Final = frozenset({"redis", "rediss", "unix"})

ANCHOR_REQUIRED_MESSAGE: Final = (
    "APP_ANCHOR_DATE is required when the clock is frozen (APP_PROFILE=test, or LLM_MODE "
    "record, replay or replay_or_record). Set it to the anchor_date in evals/anchor.yaml."
)
DATABASE_REQUIRED_MESSAGE: Final = "DATABASE_URL is required when APP_PROFILE is demo or prod."
JWT_KEY_REQUIRED_MESSAGE: Final = "JWT_SECRET is required when APP_PROFILE is demo or prod."

# HMAC keys shorter than the SHA-256 output weaken the signature they protect.
MIN_SECRET_LENGTH: Final = 32
ACCESS_TOKEN_TTL: Final = timedelta(minutes=15)
REFRESH_TOKEN_TTL: Final = timedelta(days=7)
# Parallel refreshes from several tabs or BFF instances present the same token within seconds.
REFRESH_GRACE: Final = timedelta(seconds=30)
STATEMENT_TIMEOUT_MS: Final = 5000
# Jobs work on many rows at once (accruing leave for everyone, say), so they may take longer.
JOB_STATEMENT_TIMEOUT_MS: Final = 60_000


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


def _require_long_secret(value: SecretStr) -> SecretStr:
    if len(value.get_secret_value()) < MIN_SECRET_LENGTH:
        raise ValueError(f"must be at least {MIN_SECRET_LENGTH} characters long")
    return value


PostgresUrl = Annotated[SecretStr, AfterValidator(_require_postgres_url)]
RedisUrl = Annotated[SecretStr, AfterValidator(_require_redis_url)]
LongSecret = Annotated[SecretStr, AfterValidator(_require_long_secret)]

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


class ClockSettings(CommonSettings):
    """Settings that decide how a process tells time.

    Attributes:
        llm_mode: How the LLM gateway reaches models; record and replay modes freeze the clock.
        app_anchor_date: Start date of the frozen clock (from `evals/anchor.yaml`).
    """

    llm_mode: LlmMode = LlmMode.LIVE
    app_anchor_date: dt.date | None = None

    @property
    def clock_frozen(self) -> bool:
        """Whether time is frozen at the anchor date and ids are seeded."""
        return self.app_profile is AppProfile.TEST or self.llm_mode in FROZEN_CLOCK_LLM_MODES

    @property
    def frozen_clock_anchor(self) -> dt.date | None:
        """The anchor date when the clock is frozen, else `None` (real time is used)."""
        return self.app_anchor_date if self.clock_frozen else None

    @model_validator(mode="after")
    def _check_anchor(self) -> Self:
        if self.clock_frozen and self.app_anchor_date is None:
            raise ValueError(ANCHOR_REQUIRED_MESSAGE)
        return self


class PayrollRulesSettings(CommonSettings):
    """Where a process finds the payroll rules files.

    Attributes:
        payroll_rules_dir: An existing folder of `FY*.yaml` rules files; unset means the rules
            the package ships. Tests and local stacks may point it at test fixture rules.
    """

    payroll_rules_dir: DirectoryPath | None = None


class Settings(ClockSettings, PayrollRulesSettings):
    """Settings of the API process.

    Attributes:
        app_commit: Short git commit of the build, shown by `/api/v1/meta`.
        database_url: The app role's database URL. Required in `demo` and `prod`; without it the
            API still starts and readiness reports the database as not configured.
        redis_url: Optional Redis URL; unset means Redis is disabled.
        web_concurrency: Number of uvicorn worker processes.
        jwt_secret: Key that signs access tokens and derives refresh-token successors. Required
            in `demo` and `prod`; elsewhere the API makes a random one at startup.
        bff_shared_secret: Key the web app's server signs `X-Verve-Client-IP` with. Unset means
            the header is ignored and the peer address is used.
        database_url_direct: The app role's direct (not pooled) URL, for `LISTEN` when realtime
            events go through Postgres (no Redis). Defaults to `database_url`.
        run_worker_in_process: Reserved for the single-process demo; ignored, with a log line.
        careers_sandbox: Whether the public careers form is a sandbox: its pages say so, and it
            accepts only addresses at the reserved example domains. On unless turned off.
        company_name: The company's name on the careers pages, in offer letters and in the
            emails to candidates.
        payroll_rules_dir: The payroll rules folder (see `PayrollRulesSettings`).
    """

    app_commit: str = "unknown"
    database_url: PostgresUrl | None = None
    redis_url: RedisUrl | None = None
    web_concurrency: int = Field(default=1, ge=1)
    jwt_secret: LongSecret | None = None
    bff_shared_secret: LongSecret | None = None
    database_url_direct: PostgresUrl | None = None
    run_worker_in_process: bool = False
    careers_sandbox: bool = True
    company_name: str = Field(default="Azulejo Labs", min_length=1, max_length=100)

    @property
    def docs_enabled(self) -> bool:
        """Whether `/docs` and `/openapi.json` are served (dev and test only)."""
        return self.app_profile in DOCS_PROFILES

    @property
    def hsts_enabled(self) -> bool:
        """Whether responses carry `Strict-Transport-Security` (demo and prod serve HTTPS)."""
        return self.app_profile in HTTPS_PROFILES

    @property
    def persona_login_enabled(self) -> bool:
        """Whether the demo personas may sign in without a password (dev, test and demo)."""
        return self.app_profile in PERSONA_LOGIN_PROFILES

    @property
    def access_token_ttl(self) -> timedelta:
        """How long an access token is valid."""
        return ACCESS_TOKEN_TTL

    @property
    def refresh_token_ttl(self) -> timedelta:
        """How long a refresh token is valid."""
        return REFRESH_TOKEN_TTL

    @property
    def refresh_grace(self) -> timedelta:
        """How long a just-rotated refresh token still returns the same successor."""
        return REFRESH_GRACE

    @property
    def statement_timeout_ms(self) -> int:
        """The longest a single SQL statement of a request may run, in milliseconds."""
        return STATEMENT_TIMEOUT_MS

    @model_validator(mode="after")
    def _check_profile_rules(self) -> Self:
        if self.app_profile not in DEPLOYED_PROFILES:
            return self
        missing = []
        if self.database_url is None:
            missing.append(DATABASE_REQUIRED_MESSAGE)
        if self.jwt_secret is None:
            missing.append(JWT_KEY_REQUIRED_MESSAGE)
        if missing:
            raise ValueError(" ".join(missing))
        return self


class WorkerSettings(ClockSettings, PayrollRulesSettings):
    """Settings of `verve worker`: the job queue's worker and the outbox relay in one process.

    Attributes:
        database_url: The app role's database URL, for the services the jobs call.
        database_url_direct: The app role's direct (not pooled) URL, for the job queue and for
            `LISTEN`; defaults to `database_url`.
        redis_url: Optional Redis URL; realtime events go through Redis pub/sub when it is set,
            else through Postgres `NOTIFY`.
        worker_concurrency: How many jobs run at the same time.
        payroll_rules_dir: The payroll rules folder (see `PayrollRulesSettings`).
    """

    database_url: PostgresUrl
    database_url_direct: PostgresUrl | None = None
    redis_url: RedisUrl | None = None
    worker_concurrency: int = Field(default=2, ge=1, le=32)

    @property
    def direct_url(self) -> str:
        """The direct URL, or the regular one when no direct URL is set."""
        url = self.database_url_direct or self.database_url
        return url.get_secret_value()

    @property
    def statement_timeout_ms(self) -> int:
        """The longest a single SQL statement of a job may run, in milliseconds."""
        return JOB_STATEMENT_TIMEOUT_MS


class OwnerSettings(CommonSettings):
    """Settings of `verve migrate`.

    Attributes:
        database_url_direct: Direct (not pooled) URL of the schema owner role, `verve_owner`.
    """

    database_url_direct: PostgresUrl


class MaintenanceSettings(ClockSettings):
    """Settings of `verve seed` and `verve users`, which work on the database directly.

    Attributes:
        database_url_direct: Direct (not pooled) database URL; the seed needs the schema owner.
        verve_seed_anchor_date: Anchor date of the seeded history; defaults to `APP_ANCHOR_DATE`
            when the clock is frozen, else today in the company time zone.
    """

    database_url_direct: PostgresUrl
    verve_seed_anchor_date: dt.date | None = None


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
