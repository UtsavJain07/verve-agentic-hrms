"""Response bodies of the system endpoints.

The web client is generated from these schemas, so their class names are part of the API.
"""

from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from verve.core.config import AppProfile, LlmMode, RecordSource
from verve.core.schemas import Instant


class LiveResponse(BaseModel):
    """The process is up."""

    status: Literal["ok"] = "ok"


class ReadyStatus(StrEnum):
    """Overall readiness: `degraded` still serves traffic, `not_ready` does not."""

    READY = "ready"
    DEGRADED = "degraded"
    NOT_READY = "not_ready"


class CheckStatus(StrEnum):
    """Outcome of one readiness check."""

    OK = "ok"
    ERROR = "error"
    DISABLED = "disabled"
    PENDING = "pending"
    UNKNOWN = "unknown"
    DEGRADED = "degraded"


class CheckResult(BaseModel):
    """Outcome of one readiness check.

    Attributes:
        status: The outcome.
        latency_ms: How long the check took, or `null` when it did not run.
        detail: A short generic reason when the status is not `ok`; never an error message.
    """

    status: CheckStatus
    latency_ms: float | None
    detail: str | None


class MigrationCheckResult(CheckResult):
    """Outcome of the migrations check.

    Attributes:
        current: The revision the database is at, or `null` if unknown or never migrated.
        head: The latest revision this build knows.
    """

    current: str | None
    head: str


class JobsCheckResult(CheckResult):
    """Outcome of the background jobs check: is a worker running?

    `ok` when a worker sent a heartbeat within the last minute, `degraded` when none did (jobs
    then wait in the database until a worker runs), `unknown` when the database could not say.

    Attributes:
        last_heartbeat_at: The latest heartbeat of any worker, or `null` if none is registered.
        workers: How many workers sent a heartbeat within the last minute.
    """

    last_heartbeat_at: Instant | None
    workers: int


class ReadyChecks(BaseModel):
    """The individual readiness checks."""

    database: CheckResult
    migrations: MigrationCheckResult
    redis: CheckResult
    jobs: JobsCheckResult


class ReadyResponse(BaseModel):
    """Readiness of the API and its dependencies.

    Attributes:
        status: `ready`, `degraded` (Redis is down or no worker is running) or `not_ready`.
        checked_at: When the checks ran, from the application clock.
        checks: The individual checks.
    """

    status: ReadyStatus
    checked_at: Instant
    checks: ReadyChecks


class ClockInfo(BaseModel):
    """The application clock as the API sees it.

    Attributes:
        frozen: Whether time is frozen at an anchor date (tests, recordings, evals).
        now: The current instant.
        today: Today's date in the company time zone.
        timezone: The company time zone.
    """

    frozen: bool
    now: Instant
    today: date
    timezone: str


class AiInfo(BaseModel):
    """How the AI features reach their models, for the notes the pages show beside answers.

    Attributes:
        mode: How the gateway reaches models: `fake` answers come from demo models, `replay`
            ones from recordings.
        record_source: Who answers a call that is not recorded yet, while recording.
        reranker_enabled: Whether search reranks its candidates.
    """

    mode: LlmMode
    record_source: RecordSource
    reranker_enabled: bool


class MetaResponse(BaseModel):
    """What is running: build, profile, clock and AI models.

    Attributes:
        name: The product name.
        version: The API version.
        commit: The git commit of the build.
        profile: The settings profile.
        llm_mode: How the AI gateway reaches models (also `ai.mode`).
        api_version: The REST API version in the URL.
        clock: The application clock.
        ai: How the AI features reach their models.
    """

    name: str
    version: str
    commit: str
    profile: AppProfile
    llm_mode: LlmMode
    api_version: str
    clock: ClockInfo
    ai: AiInfo
