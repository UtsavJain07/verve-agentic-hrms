"""Throwaway databases on a test PostgreSQL server, set up the way `verve db bootstrap` does."""

import secrets
from dataclasses import dataclass, field
from typing import Any, LiteralString

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from verve.core.db import libpq_url, url_with_credentials
from verve.ops.bootstrap import APP_ROLE, OWNER_ROLE, ensure_roles, prepare_database


@dataclass(frozen=True, slots=True)
class Roles:
    """The passwords the tests gave `verve_owner` and `verve_app`."""

    # Kept out of the repr, so a failing test's report never shows them.
    owner_password: str = field(repr=False)
    app_password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Database:
    """A database of the test server, with a URL for each role that uses it."""

    name: str
    # The URLs carry passwords: kept out of the repr, so a failing test's report never shows them.
    admin_url: str = field(repr=False)
    owner_url: str = field(repr=False)
    app_url: str = field(repr=False)


def set_role_passwords(admin_url: str, roles: Roles) -> None:
    """Create the Verve roles if needed and give them the tests' passwords."""
    with psycopg.connect(libpq_url(admin_url)) as conn, conn.transaction():
        ensure_roles(conn, owner_password=roles.owner_password, app_password=roles.app_password)


def create_database(admin_url: str, roles: Roles) -> Database:
    """Create an empty database with the extensions and grants, but no migrations."""
    name = f"verve_test_{secrets.token_hex(4)}"
    with psycopg.connect(libpq_url(admin_url), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    database_admin_url = (
        make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    )
    with psycopg.connect(libpq_url(database_admin_url)) as conn, conn.transaction():
        prepare_database(conn)
    return _database(admin_url, roles, name)


def _database(admin_url: str, roles: Roles, name: str) -> Database:
    database_admin_url = (
        make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    )
    return Database(
        name=name,
        admin_url=database_admin_url,
        owner_url=url_with_credentials(database_admin_url, OWNER_ROLE, roles.owner_password),
        app_url=url_with_credentials(database_admin_url, APP_ROLE, roles.app_password),
    )


def copy_database(admin_url: str, roles: Roles, template: str) -> Database:
    """Create a database as a copy of `template`, which must have no open connections."""
    name = f"verve_test_{secrets.token_hex(4)}"
    with psycopg.connect(libpq_url(admin_url), autocommit=True) as conn:
        conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template)
            )
        )
    return _database(admin_url, roles, name)


def drop_database(admin_url: str, name: str) -> None:
    """Drop a database the tests created, closing any connection still open to it."""
    with psycopg.connect(libpq_url(admin_url), autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


def fetch_all(
    url: str, query: LiteralString, params: tuple[Any, ...] = ()
) -> list[tuple[Any, ...]]:
    """Run one query on `url` and return its rows."""
    with psycopg.connect(libpq_url(url)) as conn:
        return conn.execute(query, params).fetchall()


def execute(url: str, query: LiteralString) -> None:
    """Run one statement on `url` and commit it."""
    with psycopg.connect(libpq_url(url), autocommit=True) as conn:
        conn.execute(query)
