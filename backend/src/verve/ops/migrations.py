"""Alembic migrations run from code, and the revision lookups that readiness uses.

Migrations run as the schema owner, `verve_owner`, over a direct (not pooled) connection. The
package is installed from its source tree, so `alembic.ini` and `migrations/` are found next to
`src/`.
"""

from functools import cache
from pathlib import Path
from typing import Final

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Column, MetaData, String, Table, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

BACKEND_DIR: Final = Path(__file__).resolve().parents[3]
ALEMBIC_INI: Final = BACKEND_DIR / "alembic.ini"
VERSION_TABLE: Final = "alembic_version"
VERSION_TABLE_SCHEMA: Final = "public"

_VERSION_TABLE_EXISTS: Final = text("SELECT to_regclass(:name) IS NOT NULL")
_version_table: Final = Table(
    VERSION_TABLE, MetaData(), Column("version_num", String(32)), schema=VERSION_TABLE_SCHEMA
)


def alembic_config(url: str | None = None) -> Config:
    """Return Alembic's configuration, pointed at `url` when given.

    Args:
        url: The database URL to migrate. Without it, `migrations/env.py` reads
            `DATABASE_URL_DIRECT`.

    Returns:
        The configuration.
    """
    config = Config(ALEMBIC_INI)
    if url is not None:
        config.attributes["database_url"] = url
    return config


def run_migrations(url: str, revision: str = "head") -> None:
    """Upgrade the database at `url` to `revision` (the latest by default).

    Alembic runs its own event loop here, so call this from synchronous code.

    Args:
        url: The schema owner's direct database URL.
        revision: The revision to upgrade to.
    """
    command.upgrade(alembic_config(url), revision)


@cache
def head_revision() -> str:
    """Return the id of the latest migration."""
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError(f"No migrations found under {BACKEND_DIR / 'migrations'}")
    return head


@cache
def known_revisions() -> frozenset[str]:
    """Return the ids of every migration this code knows."""
    script = ScriptDirectory.from_config(alembic_config())
    return frozenset(migration.revision for migration in script.walk_revisions())


async def current_revision(conn: AsyncConnection) -> str | None:
    """Return the revision the database is at, or `None` if it was never migrated."""
    version_table = f"{VERSION_TABLE_SCHEMA}.{VERSION_TABLE}"
    if not await conn.scalar(_VERSION_TABLE_EXISTS, {"name": version_table}):
        return None
    result = await conn.execute(select(_version_table.c.version_num))
    revision: str | None = result.scalar_one_or_none()
    return revision
