"""A one-shot check that a PostgreSQL server can host Verve, run before the first deploy.

It checks the server (PostgreSQL 18 or newer, `uuidv7()`, pgvector 0.8 or newer, btree_gist),
then rehearses the real setup: it bootstraps the roles with throwaway random passwords, migrates
as the owner and checks readiness as the app role. Run `verve db bootstrap` with the real
passwords afterwards. The report never contains a secret.
"""

import asyncio
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, LiteralString

import psycopg
from alembic.util import CommandError
from sqlalchemy.exc import SQLAlchemyError

from verve.core.clock import SystemClock
from verve.core.db import CONNECT_TIMEOUT_SECONDS, libpq_url, make_engine, url_with_credentials
from verve.core.logging import redact_text
from verve.core.redis import RedisConnector
from verve.modules.system.schemas import CheckStatus, ReadyChecks
from verve.modules.system.service import EngineDatabase, check_readiness
from verve.ops.bootstrap import APP_ROLE, OWNER_ROLE, bootstrap
from verve.ops.migrations import head_revision, known_revisions, run_migrations

MIN_SERVER_VERSION_NUM: Final = 180000
MIN_VECTOR_VERSION: Final = (0, 8, 0)


@dataclass(frozen=True, slots=True)
class PreflightCheck:
    """One preflight step.

    Attributes:
        name: What was checked.
        ok: Whether it passed.
        detail: What was found, or why it failed.
    """

    name: str
    ok: bool
    detail: str


@dataclass(frozen=True, slots=True)
class PreflightReport:
    """All preflight steps, in the order they ran."""

    checks: tuple[PreflightCheck, ...]

    @property
    def ok(self) -> bool:
        """Whether every step passed."""
        return all(check.ok for check in self.checks)


class PreflightError(Exception):
    """A rehearsal step ran but found a problem."""


def run_preflight(admin_url: str) -> PreflightReport:
    """Check the server behind `admin_url`, then rehearse bootstrap, migrations and readiness.

    The rehearsal resets the passwords of `verve_owner` and `verve_app` to random values that
    are never shown.

    Args:
        admin_url: URL of a superuser, or of a role with CREATEROLE and CREATEDB.

    Returns:
        The report; the rehearsal only runs when the server checks pass.
    """
    with psycopg.connect(
        libpq_url(admin_url), autocommit=True, connect_timeout=CONNECT_TIMEOUT_SECONDS
    ) as conn:
        checks = [
            _check_server_version(conn),
            _check_uuidv7(conn),
            _check_vector(conn),
            _check_btree_gist(conn),
        ]
    if not all(check.ok for check in checks):
        return PreflightReport(tuple(checks))

    owner_password = secrets.token_urlsafe(32)
    app_password = secrets.token_urlsafe(32)
    owner_url = url_with_credentials(admin_url, OWNER_ROLE, owner_password)
    app_url = url_with_credentials(admin_url, APP_ROLE, app_password)

    def migrate() -> str:
        run_migrations(owner_url)
        return f"upgraded to {head_revision()} as {OWNER_ROLE}"

    def check_app() -> str:
        ready = asyncio.run(_readiness_checks(app_url))
        if ready.database.status is not CheckStatus.OK:
            raise PreflightError(f"database check: {ready.database.detail}")
        if ready.migrations.status is not CheckStatus.OK:
            raise PreflightError(f"migrations check: {ready.migrations.detail}")
        return f"{APP_ROLE} connects with a safe role and sees the latest migration"

    for name, step in (
        ("bootstrap", lambda: _bootstrap(admin_url, owner_password, app_password)),
        ("migrations", migrate),
        ("app readiness", check_app),
    ):
        check = _run_step(name, step)
        checks.append(check)
        if not check.ok:
            break
    return PreflightReport(tuple(checks))


def _check_server_version(conn: psycopg.Connection) -> PreflightCheck:
    version_num = int(_scalar(conn, "SHOW server_version_num"))
    version = str(_scalar(conn, "SHOW server_version"))
    ok = version_num >= MIN_SERVER_VERSION_NUM
    return PreflightCheck("server version", ok, f"PostgreSQL {version}; 18 or newer is required")


def _check_uuidv7(conn: psycopg.Connection) -> PreflightCheck:
    try:
        _scalar(conn, "SELECT uuidv7()")
    except psycopg.Error:
        return PreflightCheck("uuidv7()", ok=False, detail="uuidv7() is not available")
    return PreflightCheck("uuidv7()", ok=True, detail="uuidv7() works")


def _check_vector(conn: psycopg.Connection) -> PreflightCheck:
    row = conn.execute(
        "SELECT coalesce(installed_version, default_version) FROM pg_available_extensions "
        "WHERE name = 'vector'"
    ).fetchone()
    if row is None:
        return PreflightCheck("pgvector", ok=False, detail="the vector extension is not available")
    version = str(row[0])
    ok = _version_tuple(version) >= MIN_VECTOR_VERSION
    return PreflightCheck("pgvector", ok, f"vector {version}; 0.8.0 or newer is required")


def _check_btree_gist(conn: psycopg.Connection) -> PreflightCheck:
    available = _scalar(
        conn, "SELECT count(*) > 0 FROM pg_available_extensions WHERE name = 'btree_gist'"
    )
    detail = "available" if available else "the btree_gist extension is not available"
    return PreflightCheck("btree_gist", ok=bool(available), detail=detail)


def _bootstrap(admin_url: str, owner_password: str, app_password: str) -> str:
    bootstrap(admin_url, owner_password, app_password)
    return "roles, extensions and grants are in place (passwords reset to random values)"


async def _readiness_checks(app_url: str) -> ReadyChecks:
    engine = make_engine(app_url)
    try:
        report = await check_readiness(
            database=EngineDatabase(engine),
            redis=RedisConnector(None),
            clock=SystemClock(),
            head=head_revision(),
            known_revisions=known_revisions(),
        )
    finally:
        await engine.dispose()
    return report.checks


def _run_step(name: str, step: Callable[[], str]) -> PreflightCheck:
    try:
        detail = step()
    except (PreflightError, psycopg.Error, SQLAlchemyError, CommandError, OSError) as exc:
        return PreflightCheck(name, ok=False, detail=_describe(exc))
    return PreflightCheck(name, ok=True, detail=detail)


def _describe(exc: Exception) -> str:
    # SQLAlchemy appends the SQL and its parameters to its messages; the driver's error is enough.
    cause = getattr(exc, "orig", None) or exc
    message = str(cause).strip()
    first_line = message.splitlines()[0] if message else ""
    return redact_text(f"{type(cause).__name__}: {first_line}")


def _scalar(conn: psycopg.Connection, query: LiteralString) -> Any:
    row = conn.execute(query).fetchone()
    return None if row is None else row[0]


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version)[:3])
