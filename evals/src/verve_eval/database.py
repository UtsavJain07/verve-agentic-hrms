"""The database of one eval run: created on `VERVE_EVAL_ADMIN_URL`, migrated, and dropped after.

Each run gets its own database, `verve_eval_<hex>`, set up the way `verve db bootstrap` sets up
Verve's: the roles, the extensions and the grants, then every migration. The roles live on the
whole server, so their passwords are set for the run: the ones given (`VERVE_OWNER_PASSWORD` and
`VERVE_APP_PASSWORD`, so a server shared with a running stack keeps working), or new random ones,
which a stack on the same server would then have to be given again.
"""

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Final

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from verve.core.db import CONNECT_TIMEOUT_SECONDS, libpq_url, url_with_credentials
from verve.ops.bootstrap import APP_ROLE, OWNER_ROLE, ensure_roles, prepare_database
from verve.ops.migrations import run_migrations

NAME_PREFIX: Final = "verve_eval_"
NAME_HEX_BYTES: Final = 4
PASSWORD_BYTES: Final = 24


@dataclass(frozen=True, slots=True)
class EvalDatabase:
    """A run's database, with a URL for each role that uses it.

    Attributes:
        name: The database's name.
        admin_url: The admin's URL of it.
        owner_url: The schema owner's URL, for migrations and the seed.
        app_url: The app role's URL, which row-level security applies to.
    """

    name: str
    # The URLs carry passwords: kept out of the repr, so no report or traceback shows them.
    admin_url: str = field(repr=False)
    owner_url: str = field(repr=False)
    app_url: str = field(repr=False)


def create_eval_database(
    admin_url: str, *, owner_password: str | None = None, app_password: str | None = None
) -> EvalDatabase:
    """Create, prepare and migrate a database for one run.

    Args:
        admin_url: A superuser's URL, or a role's with CREATEROLE and CREATEDB.
        owner_password: The password `verve_owner` keeps; a random one when omitted.
        app_password: The password `verve_app` keeps; a random one when omitted.

    Returns:
        The database.
    """
    owner_password = owner_password or secrets.token_urlsafe(PASSWORD_BYTES)
    app_password = app_password or secrets.token_urlsafe(PASSWORD_BYTES)
    name = NAME_PREFIX + secrets.token_hex(NAME_HEX_BYTES)
    with _connect(admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    database_admin_url = (
        make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    )
    database = EvalDatabase(
        name=name,
        admin_url=database_admin_url,
        owner_url=url_with_credentials(database_admin_url, OWNER_ROLE, owner_password),
        app_url=url_with_credentials(database_admin_url, APP_ROLE, app_password),
    )
    try:
        with _connect(database_admin_url) as conn, conn.transaction():
            ensure_roles(conn, owner_password=owner_password, app_password=app_password)
            prepare_database(conn)
        run_migrations(database.owner_url)
    except BaseException:
        drop_eval_database(admin_url, name)
        raise
    return database


def drop_eval_database(admin_url: str, name: str) -> None:
    """Drop a run's database, closing any connection still open to it.

    Raises:
        ValueError: If the name is not an eval run's.
    """
    if not name.startswith(NAME_PREFIX):
        raise ValueError(f"{name!r} is not an eval run's database.")
    with _connect(admin_url, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


@contextmanager
def eval_database(
    admin_url: str, *, owner_password: str | None = None, app_password: str | None = None
) -> Iterator[EvalDatabase]:
    """Yield a run's database, and drop it afterwards, whatever happened."""
    database = create_eval_database(
        admin_url, owner_password=owner_password, app_password=app_password
    )
    try:
        yield database
    finally:
        drop_eval_database(admin_url, database.name)


def _connect(url: str, *, autocommit: bool = False) -> psycopg.Connection:
    return psycopg.connect(
        libpq_url(url), autocommit=autocommit, connect_timeout=CONNECT_TIMEOUT_SECONDS
    )
