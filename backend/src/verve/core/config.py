"""Runtime settings, read from environment variables and the repository's `.env` file.

Each process reads only what it needs:

- `Settings` for the API,
- `WorkerSettings` for `verve worker`, which runs the job queue and the outbox relay,
- `PayrollRulesSettings` for `verve payroll check-rules` (the API and the worker read it too),
- `OwnerSettings` for `verve migrate` and `verve analytics check`, which run as the schema
  owner,
- `MaintenanceSettings` for `verve seed`, `verve users` and `verve knowledge`, which also need the
  clock settings,
- `AdminSettings` for `verve db bootstrap`, which creates the database roles.

The API, the worker and the maintenance commands also read `LlmSettings`: how the AI gateway
reaches its models (the seed embeds the policy documents through it). The API also reads
`AgentSettings`: how many assistant runs it executes at once, for how long, and the faults
injected into them in development. The API and the worker read `GuardSettings`: the score at
which the guard model's verdict flags a resume as holding instructions aimed at an AI.

Every process refuses to start while the graph library's tracing is switched on
(`LANGSMITH_TRACING`, `LANGCHAIN_TRACING_V2` and their older spellings), so no trace of a run
leaves the process. The check reads the same sources as every other setting, the environment and
`.env`, although only the environment could reach the library: nothing exports `.env` into a
process's environment, and compose passes only the variables it names.

The same `.env` also feeds docker compose and Make, so unknown keys are ignored, and empty values
count as unset so that a copy of `.env.example` falls back to the defaults.
"""

import datetime as dt
import os
from datetime import timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Self, cast

from dotenv import dotenv_values
from fastapi import Depends, Request
from pydantic import (
    AfterValidator,
    DirectoryPath,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from verve.core.agent_faults import NO_AGENT_FAULTS, AgentFaults, parse_agent_faults


class AppProfile(StrEnum):
    """The settings profile of a running process."""

    DEV = "dev"
    TEST = "test"
    DEMO = "demo"
    PROD = "prod"


class LlmMode(StrEnum):
    """How the AI gateway reaches its models.

    `live` calls the providers; `record` calls them and writes every call to the recordings;
    `replay` answers from the recordings only; `replay_or_record` replays what is recorded and
    records the rest; `fake` answers with the deterministic fake provider, which needs no account.
    Recording and replay also freeze the clock, so recorded requests hold the same dates.
    """

    LIVE = "live"
    RECORD = "record"
    REPLAY = "replay"
    REPLAY_OR_RECORD = "replay_or_record"
    FAKE = "fake"


class RecordSource(StrEnum):
    """Who answers a call that is not recorded yet while recording: the providers or the fake."""

    LIVE = "live"
    FAKE = "fake"


FROZEN_CLOCK_LLM_MODES: Final = frozenset(
    {LlmMode.RECORD, LlmMode.REPLAY, LlmMode.REPLAY_OR_RECORD}
)
# Injected faults, and recordings the fake provider makes, belong to development and tests.
LLM_DEV_PROFILES: Final = frozenset({AppProfile.DEV, AppProfile.TEST})
DEFAULT_CASSETTE_DIR: Final = Path("evals/cassettes")
DEFAULT_CASSETTE_SUITE: Final = "e2e"
# A suite is a folder name: lower-case words joined by hyphens, such as `rag-dev`.
CASSETTE_SUITE_PATTERN: Final = r"^[a-z0-9]+(-[a-z0-9]+)*$"
CASSETTE_SUITE_MAX: Final = 40
DEFAULT_USER_DAILY_TOKENS: Final = 60_000
# The demo keeps a global daily cap on model tokens unless one is configured.
DEMO_GLOBAL_DAILY_TOKENS: Final = 120_000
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
FAULTS_REFUSED_MESSAGE: Final = (
    "LLM_FAULTS is for development and tests only: unset it when APP_PROFILE is demo or prod."
)
FAKE_RECORDINGS_REFUSED_MESSAGE: Final = (
    "LLM_RECORD_SOURCE=fake is for development and tests only: use live (the default) when "
    "APP_PROFILE is demo or prod."
)
AGENT_FAULTS_REFUSED_MESSAGE: Final = (
    "AGENT_FAULTS is for development and tests only: unset it when APP_PROFILE is demo or prod."
)
# The variables the graph library's tracing reads; the newer spelling wins over the older one.
TRACING_VARIABLES: Final = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGCHAIN_TRACING_V2",
)
# Any other value may switch tracing on in some part of the library, so it is refused.
TRACING_OFF_VALUES: Final = frozenset({"", "0", "false", "no", "off"})
TRACING_REFUSED_MESSAGE: Final = (
    "Tracing must stay off, so that no trace of the assistant's runs leaves the process: unset "
    "{names} (or set it to false)."
)

DEFAULT_AGENT_MAX_ACTIVE_RUNS: Final = 2
DEFAULT_AGENT_ACTIVE_SECONDS: Final = 90
DEFAULT_AGENT_THREAD_RETENTION_DAYS: Final = 90

# A guard window scoring at or above this flags its resume; provisional until live data exists.
DEFAULT_GUARD_FLAG_THRESHOLD: Final = 0.5
# The threshold is stored beside each guard check with two decimals.
GUARD_THRESHOLD_DECIMALS: Final = 2
GUARD_THRESHOLD_PRECISION_MESSAGE: Final = "must have at most two decimals, such as 0.5 or 0.75"

# HMAC keys shorter than the SHA-256 output weaken the signature they protect.
MIN_SECRET_LENGTH: Final = 32
ACCESS_TOKEN_TTL: Final = timedelta(minutes=15)
REFRESH_TOKEN_TTL: Final = timedelta(days=7)
# Parallel refreshes from several tabs or BFF instances present the same token within seconds.
REFRESH_GRACE: Final = timedelta(seconds=30)
STATEMENT_TIMEOUT_MS: Final = 5000
# Jobs work on many rows at once (accruing leave for everyone, say), so they may take longer.
JOB_STATEMENT_TIMEOUT_MS: Final = 60_000
# A question asked of the analytics views gets three seconds, enforced by the database.
ANALYTICS_STATEMENT_TIMEOUT_MS: Final = 3000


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
        langsmith_tracing: Read only to refuse it: tracing must stay off.
        langsmith_tracing_v2: Read only to refuse it: tracing must stay off.
        langchain_tracing: Read only to refuse it: tracing must stay off.
        langchain_tracing_v2: Read only to refuse it: tracing must stay off.
    """

    model_config = ENV_SETTINGS

    app_profile: AppProfile = AppProfile.DEV
    langsmith_tracing: str | None = None
    langsmith_tracing_v2: str | None = None
    langchain_tracing: str | None = None
    langchain_tracing_v2: str | None = None

    @model_validator(mode="after")
    def _refuse_tracing(self) -> Self:
        switched_on = [
            name
            for name in TRACING_VARIABLES
            if (value := getattr(self, name.lower())) is not None
            and value.strip().lower() not in TRACING_OFF_VALUES
        ]
        if switched_on:
            # Names only: the message never repeats a value.
            raise ValueError(TRACING_REFUSED_MESSAGE.format(names=" and ".join(switched_on)))
        return self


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


class LlmSettings(ClockSettings):
    """How a process reaches the AI models: the gateway's providers, recordings and budgets.

    The keys are used only in `live`, and in `record` and `replay_or_record` while the live
    providers answer what is not recorded yet; `replay` and `fake` need none.

    Attributes:
        groq_api_key: Groq's API key, for chat. Unset in `live` means chat is not configured:
            answers degrade at once, without a network call.
        cloudflare_account_id: The Cloudflare account whose Workers AI embeds and reranks; it
            appears only in request URLs, never in a log.
        cloudflare_api_token: A Cloudflare API token limited to Workers AI.
        llm_cassette_dir: The folder of the recorded model calls, relative to the working
            directory unless absolute.
        llm_cassette_suite: The suite of recordings read first and recorded into, such as `e2e`;
            the `corpus` suite is always read too.
        llm_record_source: Who answers a call that is not recorded yet in `record` and
            `replay_or_record`; `fake` only in dev and test.
        llm_faults: Faults to inject into model calls, such as `rerank:500;chat.strong:429:5`;
            dev and test only.
        reranker_enabled: Whether search reranks its candidates; off, it keeps the fused ranking.
        ai_daily_budget_user_tokens: The model tokens one person's questions may use in a UTC day.
        ai_daily_budget_global_tokens: The model tokens everyone's questions may use in a UTC
            day; unset means no such cap, except in the demo profile, which keeps 120,000.
    """

    groq_api_key: SecretStr | None = None
    cloudflare_account_id: SecretStr | None = None
    cloudflare_api_token: SecretStr | None = None
    llm_cassette_dir: Path = DEFAULT_CASSETTE_DIR
    llm_cassette_suite: str = Field(
        default=DEFAULT_CASSETTE_SUITE,
        max_length=CASSETTE_SUITE_MAX,
        pattern=CASSETTE_SUITE_PATTERN,
    )
    llm_record_source: RecordSource = RecordSource.LIVE
    llm_faults: str | None = None
    reranker_enabled: bool = True
    ai_daily_budget_user_tokens: int = Field(default=DEFAULT_USER_DAILY_TOKENS, gt=0)
    # Checked even when left unset, so the demo profile can fill in its cap.
    ai_daily_budget_global_tokens: int | None = Field(default=None, gt=0, validate_default=True)

    @field_validator(
        "groq_api_key", "cloudflare_account_id", "cloudflare_api_token", "llm_faults", mode="before"
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # The environment's empty values are ignored already; a blank value given in code, or
        # one of spaces only, means unset as well rather than a key that cannot work.
        text = value.get_secret_value() if isinstance(value, SecretStr) else value
        return None if isinstance(text, str) and not text.strip() else value

    @field_validator("ai_daily_budget_global_tokens", mode="after")
    @classmethod
    def _demo_keeps_a_global_cap(cls, value: int | None, info: ValidationInfo) -> int | None:
        # The profile is validated first: it belongs to every process's settings.
        if value is None and info.data.get("app_profile") is AppProfile.DEMO:
            return DEMO_GLOBAL_DAILY_TOKENS
        return value

    @model_validator(mode="after")
    def _check_llm_profile_rules(self) -> Self:
        if self.app_profile in LLM_DEV_PROFILES:
            return self
        refused = []
        if self.llm_faults is not None:
            refused.append(FAULTS_REFUSED_MESSAGE)
        if self.llm_record_source is RecordSource.FAKE:
            refused.append(FAKE_RECORDINGS_REFUSED_MESSAGE)
        if refused:
            raise ValueError(" ".join(refused))
        return self


class AgentSettings(CommonSettings):
    """How the API runs the assistant.

    Attributes:
        agent_max_active_runs: How many runs one API process executes at once; the others wait
            in the queue.
        agent_active_seconds: The longest a run may work, in seconds of the ticker, not counting
            the time it waits for an approval.
        agent_faults: Faults injected into runs (`AGENT_FAULTS`, such as
            `crash_after_commit;slow_node:route:2`), parsed at startup; dev and test only.
    """

    agent_max_active_runs: int = Field(default=DEFAULT_AGENT_MAX_ACTIVE_RUNS, ge=1)
    agent_active_seconds: int = Field(default=DEFAULT_AGENT_ACTIVE_SECONDS, ge=1)
    # Read as text and parsed here, not decoded as JSON like other structured settings.
    agent_faults: Annotated[AgentFaults, NoDecode] = NO_AGENT_FAULTS

    @field_validator("agent_faults", mode="before")
    @classmethod
    def _parse_agent_faults(cls, value: object) -> object:
        return parse_agent_faults(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def _check_agent_profile_rules(self) -> Self:
        if self.agent_faults and self.app_profile not in LLM_DEV_PROFILES:
            raise ValueError(AGENT_FAULTS_REFUSED_MESSAGE)
        return self


class GuardSettings(CommonSettings):
    """How the guard model's score is read when a resume is checked for instructions to an AI.

    Attributes:
        guard_flag_threshold: A window of a resume scoring at or above it flags the resume
            (0.01 to 1, two decimals at most; default 0.5). The heuristics flag a resume
            whatever the score.
    """

    guard_flag_threshold: float = Field(default=DEFAULT_GUARD_FLAG_THRESHOLD, gt=0, le=1)

    @field_validator("guard_flag_threshold", mode="after")
    @classmethod
    def _two_decimals_at_most(cls, value: float) -> float:
        if round(value, GUARD_THRESHOLD_DECIMALS) != value:
            raise ValueError(GUARD_THRESHOLD_PRECISION_MESSAGE)
        return value


class Settings(LlmSettings, AgentSettings, PayrollRulesSettings, GuardSettings):
    """Settings of the API process.

    It also reads the AI gateway's settings (see `LlmSettings`), the assistant's (see
    `AgentSettings`) and the guard's threshold (see `GuardSettings`).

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
        agent_max_active_runs: Runs executed at once (see `AgentSettings`).
        agent_active_seconds: A run's active time limit (see `AgentSettings`).
        agent_faults: Faults injected into runs (see `AgentSettings`).
        guard_flag_threshold: The guard score that flags a resume (see `GuardSettings`).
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


class WorkerSettings(LlmSettings, PayrollRulesSettings, GuardSettings):
    """Settings of `verve worker`: the job queue's worker and the outbox relay in one process.

    It also reads the AI gateway's settings (see `LlmSettings`), for the jobs that embed, parse
    and screen, and the guard's threshold (see `GuardSettings`), for the screening job.

    Attributes:
        database_url: The app role's database URL, for the services the jobs call.
        database_url_direct: The app role's direct (not pooled) URL, for the job queue and for
            `LISTEN`; defaults to `database_url`.
        redis_url: Optional Redis URL; realtime events go through Redis pub/sub when it is set,
            else through Postgres `NOTIFY`.
        worker_concurrency: How many jobs run at the same time.
        agent_thread_retention_days: How many days an assistant conversation may sit untouched
            before the nightly prune deletes it, with its runs, events, actions and checkpoints
            (what its executed actions created stays).
        payroll_rules_dir: The payroll rules folder (see `PayrollRulesSettings`).
        guard_flag_threshold: The guard score that flags a resume (see `GuardSettings`).
    """

    database_url: PostgresUrl
    database_url_direct: PostgresUrl | None = None
    redis_url: RedisUrl | None = None
    worker_concurrency: int = Field(default=2, ge=1, le=32)
    agent_thread_retention_days: int = Field(default=DEFAULT_AGENT_THREAD_RETENTION_DAYS, ge=1)

    @property
    def agent_thread_retention(self) -> timedelta:
        """How long an untouched assistant conversation is kept."""
        return timedelta(days=self.agent_thread_retention_days)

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
    """Settings of `verve migrate` and `verve analytics check`.

    Attributes:
        database_url_direct: Direct (not pooled) URL of the schema owner role, `verve_owner`.
    """

    database_url_direct: PostgresUrl


class MaintenanceSettings(LlmSettings):
    """Settings of `verve seed`, `verve users` and `verve knowledge`, on the database directly.

    They also read the AI gateway's settings (see `LlmSettings`): the seed embeds the policy
    documents, and a reindex names the embedding model in use.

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
