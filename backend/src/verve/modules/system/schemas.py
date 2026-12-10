"""Response bodies of the system endpoints.

The web client is generated from these schemas, so their class names are part of the API.
"""

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, PlainSerializer, WithJsonSchema

from verve.core.config import AppProfile, LlmMode


def _format_instant(instant: datetime) -> str:
    # Millisecond precision with a Z suffix, the same shape as JavaScript's toISOString().
    return instant.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


Instant = Annotated[
    datetime,
    PlainSerializer(_format_instant, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "format": "date-time"}),
]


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


class ReadyChecks(BaseModel):
    """The individual readiness checks."""

    database: CheckResult
    migrations: MigrationCheckResult
    redis: CheckResult


class ReadyResponse(BaseModel):
    """Readiness of the API and its dependencies.

    Attributes:
        status: `ready`, `degraded` (Redis is down) or `not_ready`.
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


class MetaResponse(BaseModel):
    """What is running: build, profile and clock.

    Attributes:
        name: The product name.
        version: The API version.
        commit: The git commit of the build.
        profile: The settings profile.
        llm_mode: How the LLM gateway reaches models.
        api_version: The REST API version in the URL.
        clock: The application clock.
    """

    name: str
    version: str
    commit: str
    profile: AppProfile
    llm_mode: LlmMode
    api_version: str
    clock: ClockInfo
