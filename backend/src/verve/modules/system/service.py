"""Liveness, readiness and build metadata.

Readiness answers "can this process serve requests?": it needs a database connection under a
safe role and a schema at the latest migration. Redis is optional: when it is down the API is
`degraded` but still serves. Every check has a timeout and reports a short generic reason, never
an exception message, because the endpoint is public.

A safe role is what row-level security relies on: not a superuser, without BYPASSRLS, and owning
no table in the protected schemas (an owner is not subject to its tables' policies). The API
refuses to start under an unsafe role; if the database is unreachable at startup, it starts and
readiness keeps reporting the role's safety.
"""

import asyncio
import time
from dataclasses import dataclass
from typing import Final, Protocol

import structlog
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from verve import __version__
from verve.core.clock import COMPANY_TZ, Clock, FrozenClock
from verve.core.config import Settings
from verve.core.redis import RedisPing
from verve.modules.system.schemas import (
    CheckResult,
    CheckStatus,
    ClockInfo,
    LiveResponse,
    MetaResponse,
    MigrationCheckResult,
    ReadyChecks,
    ReadyResponse,
    ReadyStatus,
)
from verve.ops.migrations import current_revision

DATABASE_TIMEOUT_SECONDS: Final = 2.0
API_VERSION: Final = "v1"
PROTECTED_SCHEMAS: Final = ("app", "audit", "ai")

NOT_CONFIGURED: Final = "not configured"
UNREACHABLE: Final = "unreachable"
TIMED_OUT: Final = "timed out"
UNSAFE_ROLE: Final = "unsafe role"
DATABASE_UNAVAILABLE: Final = "database unavailable"
MIGRATIONS_PENDING: Final = "migrations pending"
UNKNOWN_REVISION: Final = "unknown revision"
CHECK_FAILED: Final = "check failed"

# Membership counts as ownership: a member of the owner role gets the owner's rights.
_ROLE_QUERY: Final = text(
    "SELECT current_user AS role_name, r.rolsuper, r.rolbypassrls, "
    "EXISTS (SELECT 1 FROM pg_catalog.pg_class c "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = ANY(:schemas) AND c.relkind IN ('r', 'p') "
    "AND pg_catalog.pg_has_role(current_user, c.relowner, 'MEMBER')) AS owns_protected_tables "
    "FROM pg_catalog.pg_roles r WHERE r.rolname = current_user"
)

log = structlog.get_logger(__name__)


class UnsafeDatabaseRoleError(RuntimeError):
    """The API's database role would bypass row-level security; the API must not serve."""


@dataclass(frozen=True, slots=True)
class RoleFlags:
    """The privileges of the role the API connects as.

    Attributes:
        role_name: The role (`current_user`).
        is_superuser: Whether it is a superuser.
        bypasses_rls: Whether it has BYPASSRLS.
        owns_protected_tables: Whether it owns, or is a member of a role that owns, a table in
            the `app`, `audit` or `ai` schema.
    """

    role_name: str
    is_superuser: bool
    bypasses_rls: bool
    owns_protected_tables: bool = False

    @property
    def unsafe(self) -> bool:
        """Whether row-level security would not apply to this role."""
        return self.is_superuser or self.bypasses_rls or self.owns_protected_tables


class ReadinessDatabase(Protocol):
    """The two database reads readiness needs."""

    async def role_flags(self) -> RoleFlags:
        """Connect and read the privileges of the current role."""

    async def current_revision(self) -> str | None:
        """Read the migration revision the database is at."""


class RedisProbe(Protocol):
    """Anything that can report Redis health."""

    async def ping(self) -> RedisPing:
        """Report Redis health without raising."""


class EngineDatabase:
    """`ReadinessDatabase` over the API's engine.

    Args:
        engine: The engine to check.
    """

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def role_flags(self) -> RoleFlags:
        """Connect and read the privileges of the current role."""
        async with self._engine.connect() as conn:
            row = (await conn.execute(_ROLE_QUERY, {"schemas": list(PROTECTED_SCHEMAS)})).one()
        return RoleFlags(row.role_name, row.rolsuper, row.rolbypassrls, row.owns_protected_tables)

    async def current_revision(self) -> str | None:
        """Read the migration revision the database is at."""
        async with self._engine.connect() as conn:
            return await current_revision(conn)


async def refuse_unsafe_role(database: ReadinessDatabase) -> None:
    """Startup check: raise if the API's database role would bypass row-level security.

    A database that cannot be reached within the timeout does not stop the API from starting;
    readiness keeps checking the role once it is reachable.

    Args:
        database: The database the API will use.

    Raises:
        UnsafeDatabaseRoleError: If the role is a superuser, has BYPASSRLS or owns a protected
            table.
    """
    try:
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            flags = await database.role_flags()
    except (TimeoutError, SQLAlchemyError, OSError) as exc:
        log.warning("startup_role_check_skipped", reason=UNREACHABLE, error=str(exc))
        return
    if flags.unsafe:
        log.critical(
            "unsafe_database_role",
            role=flags.role_name,
            superuser=flags.is_superuser,
            bypasses_rls=flags.bypasses_rls,
            owns_protected_tables=flags.owns_protected_tables,
        )
        raise UnsafeDatabaseRoleError(
            f"The database role {flags.role_name!r} bypasses row-level security: connect as "
            "a role that is not a superuser, has NOBYPASSRLS and owns no protected table."
        )


def live() -> LiveResponse:
    """Report that the process is up; touches no dependency."""
    return LiveResponse()


async def check_readiness(
    *,
    database: ReadinessDatabase | None,
    redis: RedisProbe,
    clock: Clock,
    head: str,
    known_revisions: frozenset[str],
) -> ReadyResponse:
    """Run the readiness checks; the database and Redis are checked concurrently.

    Args:
        database: The database to check, or `None` when `DATABASE_URL` is not set.
        redis: The Redis connector.
        clock: The application clock, for `checked_at`.
        head: The latest migration revision.
        known_revisions: Every revision this build knows.

    Returns:
        The readiness report.
    """
    checked_at = clock.now()
    async with asyncio.TaskGroup() as checks:
        database_task = checks.create_task(
            _check_database_and_migrations(database, head, known_revisions)
        )
        redis_task = checks.create_task(redis.ping())
    database_result, migrations_result = database_task.result()
    ping = redis_task.result()
    ready_checks = ReadyChecks(
        database=database_result,
        migrations=migrations_result,
        redis=CheckResult(
            status=CheckStatus(ping.status.value), latency_ms=ping.latency_ms, detail=ping.detail
        ),
    )
    return ReadyResponse(
        status=overall_status(ready_checks), checked_at=checked_at, checks=ready_checks
    )


def overall_status(checks: ReadyChecks) -> ReadyStatus:
    """Combine the checks: the database and migrations must be ok; Redis only degrades."""
    if checks.database.status is not CheckStatus.OK:
        return ReadyStatus.NOT_READY
    if checks.migrations.status is not CheckStatus.OK:
        return ReadyStatus.NOT_READY
    if checks.redis.status is CheckStatus.ERROR:
        return ReadyStatus.DEGRADED
    return ReadyStatus.READY


def build_meta(settings: Settings, clock: Clock) -> MetaResponse:
    """Describe the running build, its profile and its clock."""
    return MetaResponse(
        name="Verve",
        version=__version__,
        commit=settings.app_commit,
        profile=settings.app_profile,
        llm_mode=settings.llm_mode,
        api_version=API_VERSION,
        clock=ClockInfo(
            frozen=isinstance(clock, FrozenClock),
            now=clock.now(),
            today=clock.today(),
            timezone=COMPANY_TZ.key,
        ),
    )


async def _check_database_and_migrations(
    database: ReadinessDatabase | None,
    head: str,
    known_revisions: frozenset[str],
) -> tuple[CheckResult, MigrationCheckResult]:
    database_result = await _check_database(database)
    # An unsafe role still connects, so the migration state is worth reporting.
    reachable = database_result.status is CheckStatus.OK or database_result.detail == UNSAFE_ROLE
    if database is None or not reachable:
        migrations_result = MigrationCheckResult(
            status=CheckStatus.UNKNOWN,
            latency_ms=None,
            detail=DATABASE_UNAVAILABLE,
            current=None,
            head=head,
        )
    else:
        migrations_result = await _check_migrations(database, head, known_revisions)
    return database_result, migrations_result


async def _check_database(database: ReadinessDatabase | None) -> CheckResult:
    if database is None:
        return CheckResult(status=CheckStatus.ERROR, latency_ms=None, detail=NOT_CONFIGURED)
    started = time.perf_counter()
    try:
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            flags = await database.role_flags()
    except TimeoutError:
        log.warning("readiness_check_failed", check="database", reason=TIMED_OUT)
        return CheckResult(status=CheckStatus.ERROR, latency_ms=_ms(started), detail=TIMED_OUT)
    except (SQLAlchemyError, OSError) as exc:
        log.warning("readiness_check_failed", check="database", error=str(exc))
        return CheckResult(status=CheckStatus.ERROR, latency_ms=_ms(started), detail=UNREACHABLE)
    if flags.unsafe:
        log.error("readiness_unsafe_role", role=flags.role_name)
        return CheckResult(status=CheckStatus.ERROR, latency_ms=_ms(started), detail=UNSAFE_ROLE)
    return CheckResult(status=CheckStatus.OK, latency_ms=_ms(started), detail=None)


async def _check_migrations(
    database: ReadinessDatabase, head: str, known_revisions: frozenset[str]
) -> MigrationCheckResult:
    started = time.perf_counter()
    try:
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            current = await database.current_revision()
    except TimeoutError:
        log.warning("readiness_check_failed", check="migrations", reason=TIMED_OUT)
        return _migrations(CheckStatus.ERROR, started, TIMED_OUT, None, head)
    except (SQLAlchemyError, OSError) as exc:
        log.warning("readiness_check_failed", check="migrations", error=str(exc))
        return _migrations(CheckStatus.ERROR, started, CHECK_FAILED, None, head)
    if current == head:
        return _migrations(CheckStatus.OK, started, None, current, head)
    if current is None or current in known_revisions:
        return _migrations(CheckStatus.PENDING, started, MIGRATIONS_PENDING, current, head)
    # The database is ahead of this build, for example after a rollback of the code.
    return _migrations(CheckStatus.ERROR, started, UNKNOWN_REVISION, current, head)


def _migrations(
    status: CheckStatus, started: float, detail: str | None, current: str | None, head: str
) -> MigrationCheckResult:
    return MigrationCheckResult(
        status=status, latency_ms=_ms(started), detail=detail, current=current, head=head
    )


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)
