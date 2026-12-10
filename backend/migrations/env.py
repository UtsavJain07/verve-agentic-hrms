"""Alembic environment: runs migrations as the schema owner over an async psycopg connection.

The database URL comes from `config.attributes["database_url"]` when `verve migrate` or a test
passes one, and from `DATABASE_URL_DIRECT` otherwise. Alembic's version table lives in `public`.
"""

import asyncio
from typing import Any

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from verve.core.config import OwnerSettings
from verve.core.db import sqlalchemy_url
from verve.core.models import Base
from verve.ops.migrations import VERSION_TABLE, VERSION_TABLE_SCHEMA


def database_url() -> str:
    """Return the URL to migrate, in SQLAlchemy's form."""
    url = context.config.attributes.get("database_url")
    if url is None:
        url = OwnerSettings().database_url_direct.get_secret_value()
    return sqlalchemy_url(url)


def configure(**options: Any) -> None:
    """Configure the migration context with the settings every mode shares."""
    context.configure(
        target_metadata=Base.metadata,
        include_schemas=True,
        version_table=VERSION_TABLE,
        version_table_schema=VERSION_TABLE_SCHEMA,
        **options,
    )


def run_offline() -> None:
    """Print the migration SQL instead of running it (`alembic upgrade --sql`)."""
    configure(url=database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_on_connection(connection: Connection) -> None:
    """Run the migrations on an open connection, in one transaction."""
    configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    """Connect without a pool, since migrating needs only one connection, and migrate."""
    engine = create_async_engine(database_url(), poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_on_connection)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_offline()
else:
    asyncio.run(run_online())
