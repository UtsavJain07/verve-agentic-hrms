"""Runtime settings, read from environment variables and the repository's `.env` file.

Each process reads only what it needs:

- `Settings` for the API,
- `WorkerSettings` for `verve worker`, which runs the job queue and the outbox relay,
- `PayrollRulesSettings` for `verve payroll check-rules` (the API and the worker read it too),
- `OwnerSettings` for `verve migrate` and `verve analytics check`, which run as the schema
  owner,
- `MaintenanceSettings` for `verve seed`, `verve users`, `verve knowledge` and `verve evals load`,
  which also need the clock settings,
- `AdminSettings` for `verve db bootstrap`, which creates the database roles.

The API, the worker and the maintenance commands also read `LlmSettings`: how the AI gateway
reaches its models (the seed embeds the policy documents through it). The API also reads
`AgentSettings`: how many assistant runs it executes at once, for how long, and the faults
injected into them in development. The API and the worker read `GuardSettings`: the score at
which the guard model's verdict flags a resume as holding instructions aimed at an AI. The API
also reads `McpSettings`: whether its MCP server is on, the public addresses of the API and the
web app, and the hosts and origins an MCP request may name. The API, the worker and the
evaluations read `TracingSettings`: the folder their spans are written to, if any, and the API and
the worker read its export settings there too (Langfuse's project and keys, the daily span cap,
and whether metrics are served). The API also reads `BulkheadSettings`: the AI requests' own
connection pool and how many of them run at once. The API and the worker read
`InfraFaultSettings` (`INFRA_FAULTS`), and they and the evaluations read `PlantedSettings`
(`VERVE_PLANTED`): faults and planted regressions for development and tests, refused elsewhere.

Every process refuses to start while the graph library's tracing is switched on
(`LANGSMITH_TRACING`, `LANGCHAIN_TRACING_V2` and their older spellings), so no trace of a run
leaves the process. The check reads the same sources as every other setting, the environment and
`.env`, although only the environment could reach the library: nothing exports `.env` into a
process's environment, and compose passes only the variables it names.

The same `.env` also feeds docker compose and Make, so unknown keys are ignored, and empty values
count as unset so that a copy of `.env.example` falls back to the defaults.
"""

import datetime as dt
import ipaddress
import os
import re
from datetime import timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Self, cast
from urllib.parse import urlsplit

from dotenv import dotenv_values
from fastapi import Depends, Request
from pydantic import (
    AfterValidator,
    BeforeValidator,
    DirectoryPath,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from verve.core.agent_faults import NO_AGENT_FAULTS, AgentFaults, parse_agent_faults
from verve.core.infra_faults import NO_INFRA_FAULTS, InfraFaults, parse_infra_faults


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
INFRA_FAULTS_REFUSED_MESSAGE: Final = (
    "INFRA_FAULTS is for development and tests only: unset it when APP_PROFILE is demo or prod."
)
PLANTED_REFUSED_MESSAGE: Final = (
    "VERVE_PLANTED is for development and tests only: unset it when APP_PROFILE is demo or prod."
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

# Langfuse export needs all four of these, or none.
LANGFUSE_VARIABLES: Final = (
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_BASE_URL",
    "LANGFUSE_PROJECT_ID",
)
LANGFUSE_PARTIAL_MESSAGE: Final = (
    "Langfuse export needs LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL and "
    "LANGFUSE_PROJECT_ID together: set {missing} too, or unset the others."
)
# Plain http only reaches a Langfuse on the same machine.
LANGFUSE_LOCAL_HOSTS: Final = frozenset({"localhost", "127.0.0.1"})
LANGFUSE_URL_MESSAGE: Final = (
    "must be an https address (http only for localhost or 127.0.0.1) with a host and nothing "
    "after it but an optional path, without a trailing slash, such as https://cloud.langfuse.com"
)
# A project id goes into a header and a link, so it keeps to letters, digits, `-` and `_`.
LANGFUSE_PROJECT_PATTERN: Final = r"^[A-Za-z0-9_-]{1,100}$"
# About 45,000 spans a month per process, under the free plan's 50,000 units.
DEFAULT_LANGFUSE_MAX_SPANS_PER_DAY: Final = 1500
DEFAULT_WORKER_METRICS_PORT: Final = 9101
# The worker's metrics server answers this machine only, unless told otherwise (compose: the
# container's every interface, on the stack's own network).
DEFAULT_WORKER_METRICS_HOST: Final = "127.0.0.1"
METRICS_UNGUARDED_MESSAGE: Final = (
    "METRICS_TOKEN is required when METRICS_ENABLED is true and APP_PROFILE is demo or prod."
)
# The AI requests' own pool, beside the main pool's 5 + 5 (`core/db.py`).
DEFAULT_AI_DB_POOL_SIZE: Final = 3
DEFAULT_AI_DB_MAX_OVERFLOW: Final = 2
DEFAULT_AI_MAX_CONCURRENT: Final = 8
DEFAULT_AI_QUEUE_WAIT_SECONDS: Final = 2.0

DEFAULT_AGENT_MAX_ACTIVE_RUNS: Final = 2
DEFAULT_AGENT_ACTIVE_SECONDS: Final = 90
DEFAULT_AGENT_THREAD_RETENTION_DAYS: Final = 90

# A guard window scoring at or above this flags its resume; provisional until live data exists.
DEFAULT_GUARD_FLAG_THRESHOLD: Final = 0.5
# The threshold is stored beside each guard check with two decimals.
GUARD_THRESHOLD_DECIMALS: Final = 2
GUARD_THRESHOLD_PRECISION_MESSAGE: Final = "must have at most two decimals, such as 0.5 or 0.75"

# The API's and the web app's addresses as the local stack publishes them.
DEFAULT_PUBLIC_API_URL: Final = "http://localhost:8000"
DEFAULT_PUBLIC_WEB_URL: Final = "http://localhost:3000"
# The hosts an MCP request may name besides the public API URL's own.
DEFAULT_MCP_ALLOWED_HOSTS: Final = ("localhost:8000", "127.0.0.1:8000")
PUBLIC_URL_SCHEMES: Final = frozenset({"http", "https"})
# `host[:port]`, lower case: a DNS name, an IPv4 address or a bracketed IPv6 address.
HOST_PATTERN: Final = re.compile(
    r"(?:\[[0-9a-f:.]+\]|[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*)"
    r"(?::[0-9]{1,5})?"
)
PUBLIC_URL_MESSAGE: Final = (
    "must be an http or https address with a host and nothing after it but an optional path, "
    "without a trailing slash, such as http://localhost:8000"
)
HOST_MESSAGE: Final = "must list host or host:port entries separated by commas, such as {example}"
ORIGIN_MESSAGE: Final = (
    "must list origins separated by commas, each a scheme, a host and an optional port with "
    "nothing after them, such as https://editor.example.com"
)

# HMAC keys shorter than the SHA-256 output weaken the signature they protect.
MIN_SECRET_LENGTH: Final = 32
METRICS_TOKEN_SHORT_MESSAGE: Final = (
    f"METRICS_TOKEN must be at least {MIN_SECRET_LENGTH} characters long when APP_PROFILE is demo "
    "or prod."
)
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


def comma_list(value: object) -> object:
    """Split a comma-separated setting into its trimmed, non-empty items; other values pass."""
    if isinstance(value, str):
        return tuple(item.strip() for item in value.split(",") if item.strip())
    return value


def _require_public_url(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme not in PUBLIC_URL_SCHEMES
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or value.endswith("/")
    ):
        raise ValueError(PUBLIC_URL_MESSAGE)
    return value


def _require_hosts(value: tuple[str, ...]) -> tuple[str, ...]:
    hosts = tuple(host.lower() for host in value)
    if not all(HOST_PATTERN.fullmatch(host) for host in hosts):
        raise ValueError(HOST_MESSAGE.format(example=",".join(DEFAULT_MCP_ALLOWED_HOSTS)))
    return hosts


def _require_origins(value: tuple[str, ...]) -> tuple[str, ...]:
    origins = tuple(origin.lower() for origin in value)
    for origin in origins:
        scheme, separator, host = origin.partition("://")
        if scheme not in PUBLIC_URL_SCHEMES or not separator or not HOST_PATTERN.fullmatch(host):
            raise ValueError(ORIGIN_MESSAGE)
    return origins


def _require_langfuse_url(value: str) -> str:
    parts = urlsplit(value)
    local_http = parts.scheme == "http" and parts.hostname in LANGFUSE_LOCAL_HOSTS
    if (
        not (parts.scheme == "https" or local_http)
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or value.endswith("/")
    ):
        raise ValueError(LANGFUSE_URL_MESSAGE)
    return value


def public_host(url: str) -> str:
    """Return the `host[:port]` of a public URL, in lower case, as a client's `Host` names it."""
    return urlsplit(url).netloc.lower()


PublicUrl = Annotated[str, AfterValidator(_require_public_url)]
LangfuseUrl = Annotated[str, AfterValidator(_require_langfuse_url)]
HostList = Annotated[tuple[str, ...], NoDecode, BeforeValidator(comma_list)]
OriginList = Annotated[tuple[str, ...], NoDecode, BeforeValidator(comma_list)]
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


class TracingSettings(CommonSettings):
    """Where a process writes its spans, and what it exports: spans to Langfuse, metrics.

    Every export is off by default. Langfuse export needs its four settings together; a partial
    set refuses to start, naming what is missing.

    Attributes:
        trace_dir: The folder the spans go to, as JSON lines; created when missing. Unset means
            no tracing at all: the tracing library is not even loaded.
        langfuse_public_key: The Langfuse project's public key.
        langfuse_secret_key: The Langfuse project's secret key.
        langfuse_base_url: The Langfuse address, such as `https://cloud.langfuse.com`, without a
            trailing slash; plain http only for `localhost` and `127.0.0.1`.
        langfuse_project_id: The Langfuse project's id, for its header and the trace links.
        langfuse_max_spans_per_day: The spans one process exports in a UTC day; past it spans
            are dropped and counted.
        metrics_enabled: Whether metrics are kept and served; off, `/metrics` answers 404 and no
            metrics module is loaded.
        metrics_token: The bearer token a scrape must present; required when metrics are on in
            `demo` and `prod`, optional elsewhere.
        worker_metrics_port: The port the worker serves its metrics on, inside its container.
        worker_metrics_host: The address the worker's metrics server binds, an IP address:
            `127.0.0.1` by default; compose sets `0.0.0.0` inside the worker's container, where
            only the stack's network reaches it.
    """

    trace_dir: Path | None = None
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: LangfuseUrl | None = None
    langfuse_project_id: str | None = Field(default=None, pattern=LANGFUSE_PROJECT_PATTERN)
    langfuse_max_spans_per_day: int = Field(default=DEFAULT_LANGFUSE_MAX_SPANS_PER_DAY, gt=0)
    metrics_enabled: bool = False
    metrics_token: SecretStr | None = None
    worker_metrics_port: int = Field(default=DEFAULT_WORKER_METRICS_PORT, ge=1, le=65535)
    worker_metrics_host: str = DEFAULT_WORKER_METRICS_HOST

    @field_validator("worker_metrics_host")
    @classmethod
    def _host_is_an_address(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value)
        except ValueError:
            raise ValueError("must be an IP address, such as 127.0.0.1") from None
        return value

    @field_validator(
        "langfuse_public_key",
        "langfuse_secret_key",
        "langfuse_base_url",
        "langfuse_project_id",
        "metrics_token",
        mode="before",
    )
    @classmethod
    def _blank_export_setting_is_unset(cls, value: object) -> object:
        # As for the model keys: a blank value given in code, or one of spaces only, is unset.
        text = value.get_secret_value() if isinstance(value, SecretStr) else value
        return None if isinstance(text, str) and not text.strip() else value

    @property
    def langfuse_enabled(self) -> bool:
        """Whether spans are exported to Langfuse: all four of its settings are set."""
        return all(getattr(self, name.lower()) is not None for name in LANGFUSE_VARIABLES)

    @model_validator(mode="after")
    def _check_export_settings(self) -> Self:
        given = [name for name in LANGFUSE_VARIABLES if getattr(self, name.lower()) is not None]
        problems = []
        if given and len(given) < len(LANGFUSE_VARIABLES):
            missing = [name for name in LANGFUSE_VARIABLES if name not in given]
            # Names only: the message never repeats a value.
            problems.append(LANGFUSE_PARTIAL_MESSAGE.format(missing=" and ".join(missing)))
        if self.metrics_enabled and self.app_profile in DEPLOYED_PROFILES:
            if self.metrics_token is None:
                problems.append(METRICS_UNGUARDED_MESSAGE)
            elif len(self.metrics_token.get_secret_value()) < MIN_SECRET_LENGTH:
                # A short token could be guessed, and failed scrapes are not rate limited.
                problems.append(METRICS_TOKEN_SHORT_MESSAGE)
        if problems:
            raise ValueError(" ".join(problems))
        return self


class BulkheadSettings(CommonSettings):
    """How the API keeps its AI requests from starving the rest.

    Attributes:
        ai_db_pool_size: The connections the AI requests' own pool keeps.
        ai_db_max_overflow: The connections that pool may open beyond them.
        ai_max_concurrent: The model-backed requests one API process serves at once.
        ai_queue_wait_seconds: How long a model-backed request waits for a free place, or the AI
            pool for a free connection, before it is refused as busy.
    """

    ai_db_pool_size: int = Field(default=DEFAULT_AI_DB_POOL_SIZE, ge=1)
    ai_db_max_overflow: int = Field(default=DEFAULT_AI_DB_MAX_OVERFLOW, ge=0)
    ai_max_concurrent: int = Field(default=DEFAULT_AI_MAX_CONCURRENT, ge=1)
    ai_queue_wait_seconds: float = Field(default=DEFAULT_AI_QUEUE_WAIT_SECONDS, gt=0)


class InfraFaultSettings(CommonSettings):
    """Infrastructure faults a process acts out, in development and tests only.

    Attributes:
        infra_faults: `INFRA_FAULTS`, such as `redis:down;db:latency=200`, parsed at startup
            (see `core/infra_faults.py`); refused, as written, outside dev and test.
    """

    # Read as text and parsed here, not decoded as JSON like other structured settings.
    infra_faults: Annotated[InfraFaults, NoDecode] = NO_INFRA_FAULTS

    @field_validator("infra_faults", mode="before")
    @classmethod
    def _parse_infra_faults(cls, value: object, info: ValidationInfo) -> object:
        if not isinstance(value, str):
            return value
        if not value.strip():
            return NO_INFRA_FAULTS
        # The profile is validated first: it belongs to every process's settings. The text is
        # refused as written, whatever it parses to.
        if info.data.get("app_profile") not in LLM_DEV_PROFILES:
            raise ValueError(INFRA_FAULTS_REFUSED_MESSAGE)
        return parse_infra_faults(value)

    @model_validator(mode="after")
    def _check_infra_fault_profile(self) -> Self:
        if self.infra_faults and self.app_profile not in LLM_DEV_PROFILES:
            raise ValueError(INFRA_FAULTS_REFUSED_MESSAGE)
        return self


class PlantedSettings(CommonSettings):
    """The planted regressions a process switches on, in development and tests only.

    Attributes:
        verve_planted: `VERVE_PLANTED`, plant names separated by commas, such as
            `sql_validator_off` (see `core/planted.py`); refused outside dev and test.
    """

    # Read as text and parsed here, not decoded as JSON like other structured settings.
    verve_planted: Annotated[tuple[str, ...], NoDecode] = ()

    @field_validator("verve_planted", mode="before")
    @classmethod
    def _parse_planted(cls, value: object) -> object:
        # Imported here: the plants' module reads these settings.
        from verve.core.planted import parse_planted  # noqa: PLC0415

        names = comma_list(value)
        return parse_planted(names) if isinstance(names, tuple) else names

    @model_validator(mode="after")
    def _check_planted_profile(self) -> Self:
        if self.verve_planted and self.app_profile not in LLM_DEV_PROFILES:
            raise ValueError(PLANTED_REFUSED_MESSAGE)
        return self


class McpSettings(CommonSettings):
    """How the API serves MCP clients, such as an editor's agent holding a personal access token.

    Attributes:
        mcp_enabled: Whether `/mcp` and its metadata routes are served; off, they answer 404.
        public_api_url: The API's address as clients reach it, without a trailing slash; the MCP
            URL is this address followed by `/mcp`.
        public_web_url: The web app's address as people reach it, without a trailing slash; the
            links in MCP results point there.
        mcp_allowed_hosts: The `host[:port]` values an MCP request's `Host` may name (others get
            421). The public API URL's own host is always added to the list given.
        mcp_allowed_origins: The origins an MCP request's `Origin` may name; empty, the default,
            refuses every request that carries one (editors send none, and the web app never
            calls `/mcp`).
    """

    mcp_enabled: bool = True
    # Declared before the hosts: their validator reads it.
    public_api_url: PublicUrl = DEFAULT_PUBLIC_API_URL
    public_web_url: PublicUrl = DEFAULT_PUBLIC_WEB_URL
    # Checked even when left unset, so the public API URL's host joins the default list too.
    mcp_allowed_hosts: HostList = Field(default=DEFAULT_MCP_ALLOWED_HOSTS, validate_default=True)
    mcp_allowed_origins: OriginList = ()

    @field_validator("mcp_allowed_hosts", mode="after")
    @classmethod
    def _add_the_public_host(cls, value: tuple[str, ...], info: ValidationInfo) -> tuple[str, ...]:
        hosts = _require_hosts(value)
        url = info.data.get("public_api_url")
        # An invalid public URL is reported on its own field; it adds nothing here.
        extra = (public_host(url),) if isinstance(url, str) else ()
        return tuple(dict.fromkeys(hosts + extra))

    @field_validator("mcp_allowed_origins", mode="after")
    @classmethod
    def _check_origins(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _require_origins(value)

    @property
    def mcp_url(self) -> str:
        """The address MCP clients connect to: the public API URL followed by `/mcp`."""
        return f"{self.public_api_url}/mcp"


class Settings(
    LlmSettings,
    AgentSettings,
    PayrollRulesSettings,
    GuardSettings,
    McpSettings,
    TracingSettings,
    BulkheadSettings,
    InfraFaultSettings,
    PlantedSettings,
):
    """Settings of the API process.

    It also reads the AI gateway's settings (see `LlmSettings`), the assistant's (see
    `AgentSettings`), the guard's threshold (see `GuardSettings`), the MCP server's (see
    `McpSettings`), the tracing folder and the export settings (see `TracingSettings`), the AI
    requests' pool and limit (see `BulkheadSettings`), and the faults and plants of development
    and tests (see `InfraFaultSettings` and `PlantedSettings`).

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
        mcp_enabled: Whether the MCP server is on (see `McpSettings`).
        public_api_url: The API's public address (see `McpSettings`).
        public_web_url: The web app's public address (see `McpSettings`).
        mcp_allowed_hosts: The hosts an MCP request may name (see `McpSettings`).
        mcp_allowed_origins: The origins an MCP request may name (see `McpSettings`).
        trace_dir: The folder spans are written to (see `TracingSettings`).
        langfuse_public_key: Langfuse's public key (see `TracingSettings`).
        langfuse_secret_key: Langfuse's secret key (see `TracingSettings`).
        langfuse_base_url: Langfuse's address (see `TracingSettings`).
        langfuse_project_id: Langfuse's project (see `TracingSettings`).
        langfuse_max_spans_per_day: The daily span cap (see `TracingSettings`).
        metrics_enabled: Whether metrics are served (see `TracingSettings`).
        metrics_token: The scrape's bearer token (see `TracingSettings`).
        worker_metrics_port: The worker's metrics port (see `TracingSettings`).
        worker_metrics_host: The worker's metrics address (see `TracingSettings`).
        ai_db_pool_size: The AI pool's size (see `BulkheadSettings`).
        ai_db_max_overflow: The AI pool's overflow (see `BulkheadSettings`).
        ai_max_concurrent: The AI requests served at once (see `BulkheadSettings`).
        ai_queue_wait_seconds: How long an AI request waits for room (see `BulkheadSettings`).
        infra_faults: Infrastructure faults (see `InfraFaultSettings`).
        verve_planted: Planted regressions (see `PlantedSettings`).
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


class WorkerSettings(
    LlmSettings,
    PayrollRulesSettings,
    GuardSettings,
    TracingSettings,
    InfraFaultSettings,
    PlantedSettings,
):
    """Settings of `verve worker`: the job queue's worker and the outbox relay in one process.

    It also reads the AI gateway's settings (see `LlmSettings`), for the jobs that embed, parse
    and screen, the guard's threshold (see `GuardSettings`), for the screening job, the tracing
    folder and the export settings (see `TracingSettings`), and the faults and plants of
    development and tests (see `InfraFaultSettings` and `PlantedSettings`).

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
        trace_dir: The folder spans are written to (see `TracingSettings`).
        langfuse_public_key: Langfuse's public key (see `TracingSettings`).
        langfuse_secret_key: Langfuse's secret key (see `TracingSettings`).
        langfuse_base_url: Langfuse's address (see `TracingSettings`).
        langfuse_project_id: Langfuse's project (see `TracingSettings`).
        langfuse_max_spans_per_day: The daily span cap (see `TracingSettings`).
        metrics_enabled: Whether metrics are served (see `TracingSettings`).
        metrics_token: The scrape's bearer token (see `TracingSettings`).
        worker_metrics_port: The port metrics are served on (see `TracingSettings`).
        worker_metrics_host: The address metrics are served on (see `TracingSettings`).
        infra_faults: Infrastructure faults (see `InfraFaultSettings`).
        verve_planted: Planted regressions (see `PlantedSettings`).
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
    """Settings of `verve seed`, `verve users`, `verve knowledge` and `verve evals load`.

    They work on the database directly.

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


def variables_named(prefix: str) -> list[str]:
    """Return the names of the variables starting with `prefix` that hold a value, sorted.

    The environment and `.env` are both read, as the settings classes read them; names are
    compared in upper case, and a blank value counts as unset. Values are never returned.

    Args:
        prefix: The start of the names, in upper case, such as `LANGFUSE_`.

    Returns:
        The names, upper-cased, each once.
    """
    found = {
        name.upper()
        for source in (os.environ, dotenv_values(ENV_FILE))
        for name, value in source.items()
        if name.upper().startswith(prefix) and value is not None and value.strip()
    }
    return sorted(found)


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
