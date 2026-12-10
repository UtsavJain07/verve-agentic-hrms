"""Database roles, extensions and grants, set up by `verve db bootstrap` with an admin connection.

The work is split in two so a test harness can create a fresh database in between:

- `ensure_roles` works on the whole server (roles exist in every database),
- `prepare_database` works on the database the connection is attached to.

Both are idempotent and set passwords again on every run. They only change role attributes that
differ from the wanted ones, because PostgreSQL lets a non-superuser admin (as on managed hosts)
create safe roles but not restate attributes such as `NOSUPERUSER`. Passwords travel in plain
text over the connection, because Neon accepts nothing else, and the server stores only their
SCRAM-SHA-256 verifier. Keep `log_statement` below `ddl` on the server, or its log would
record them.
"""

from dataclasses import dataclass
from typing import Final, LiteralString

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from verve.core.db import CONNECT_TIMEOUT_SECONDS, libpq_url

OWNER_ROLE: Final = "verve_owner"
APP_ROLE: Final = "verve_app"
ANALYTICS_OWNER_ROLE: Final = "analytics_owner"
ANALYTICS_ROLE: Final = "verve_analytics"
EXTENSIONS: Final = ("vector", "btree_gist", "pg_trgm", "citext")
APP_SEARCH_PATH: Final = ("app", "ai", "procrastinate", "langgraph", "public")


@dataclass(frozen=True, slots=True)
class _Attribute:
    column: LiteralString
    granted: LiteralString
    revoked: LiteralString


# Least privilege: no Verve role is a superuser, bypasses row-level security or manages roles.
_ATTRIBUTES: Final = (
    _Attribute("rolsuper", "SUPERUSER", "NOSUPERUSER"),
    _Attribute("rolbypassrls", "BYPASSRLS", "NOBYPASSRLS"),
    _Attribute("rolcreaterole", "CREATEROLE", "NOCREATEROLE"),
    _Attribute("rolcreatedb", "CREATEDB", "NOCREATEDB"),
    _Attribute("rolcanlogin", "LOGIN", "NOLOGIN"),
)
_ROLE_ATTRIBUTES_QUERY: Final = sql.SQL("SELECT {} FROM pg_roles WHERE rolname = %s").format(
    sql.SQL(", ").join(sql.Identifier(attribute.column) for attribute in _ATTRIBUTES)
)


def ensure_roles(conn: psycopg.Connection, *, owner_password: str, app_password: str) -> None:
    """Create or update the four Verve roles and their memberships.

    Args:
        conn: An admin connection (superuser, or CREATEROLE and CREATEDB).
        owner_password: Password for `verve_owner`, which runs migrations.
        app_password: Password for `verve_app`, which the API uses.
    """
    # Whatever the server's default, the passwords set below are stored as SCRAM-SHA-256.
    conn.execute("SET LOCAL password_encryption = 'scram-sha-256'")
    _ensure_role(conn, ANALYTICS_OWNER_ROLE, login=False)
    _ensure_role(conn, ANALYTICS_ROLE, login=False)
    _ensure_role(conn, OWNER_ROLE, login=True, password=owner_password)
    _ensure_role(conn, APP_ROLE, login=True, password=app_password)
    # The owner creates the analytics schema and its views on behalf of analytics_owner.
    conn.execute(
        sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET TRUE").format(
            sql.Identifier(ANALYTICS_OWNER_ROLE), sql.Identifier(OWNER_ROLE)
        )
    )
    # The app may switch to the analytics reader with SET ROLE but never inherits its rights.
    conn.execute(
        sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
            sql.Identifier(ANALYTICS_ROLE), sql.Identifier(APP_ROLE)
        )
    )
    conn.execute(
        sql.SQL("ALTER ROLE {} SET search_path = {}").format(
            sql.Identifier(APP_ROLE),
            sql.SQL(", ").join(sql.Identifier(schema) for schema in APP_SEARCH_PATH),
        )
    )


def prepare_database(conn: psycopg.Connection) -> None:
    """Install the extensions and grant the roles access to the connection's database.

    Args:
        conn: An admin connection to the database Verve will use.
    """
    for extension in EXTENSIONS:
        conn.execute(sql.SQL("CREATE EXTENSION IF NOT EXISTS {}").format(sql.Identifier(extension)))
    database = sql.Identifier(conn.info.dbname)
    conn.execute(
        sql.SQL("GRANT CONNECT, CREATE, TEMPORARY ON DATABASE {} TO {}").format(
            database, sql.Identifier(OWNER_ROLE)
        )
    )
    conn.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, sql.Identifier(APP_ROLE))
    )
    # Alembic keeps its version table in public, and the owner creates it.
    conn.execute(
        sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(sql.Identifier(OWNER_ROLE))
    )


def bootstrap(admin_url: str, owner_password: str, app_password: str) -> None:
    """Run `ensure_roles` and `prepare_database` in one transaction on the admin URL's database.

    Args:
        admin_url: URL of a superuser, or of a role with CREATEROLE and CREATEDB.
        owner_password: Password for `verve_owner`.
        app_password: Password for `verve_app`.
    """
    with (
        psycopg.connect(libpq_url(admin_url), connect_timeout=CONNECT_TIMEOUT_SECONDS) as conn,
        conn.transaction(),
    ):
        ensure_roles(conn, owner_password=owner_password, app_password=app_password)
        prepare_database(conn)


def _ensure_role(
    conn: psycopg.Connection, name: str, *, login: bool, password: str | None = None
) -> None:
    role = sql.Identifier(name)
    with conn.cursor(row_factory=dict_row) as cursor:
        current = cursor.execute(_ROLE_ATTRIBUTES_QUERY, (name,)).fetchone()
    if current is None:
        conn.execute(
            sql.SQL("CREATE ROLE {} WITH {}").format(role, sql.SQL("LOGIN" if login else "NOLOGIN"))
        )
    else:
        wanted = {attribute.column: False for attribute in _ATTRIBUTES} | {"rolcanlogin": login}
        changes = [
            attribute.granted if wanted[attribute.column] else attribute.revoked
            for attribute in _ATTRIBUTES
            if current[attribute.column] != wanted[attribute.column]
        ]
        if changes:
            conn.execute(
                sql.SQL("ALTER ROLE {} WITH {}").format(
                    role, sql.SQL(" ").join(sql.SQL(change) for change in changes)
                )
            )
    if password is not None:
        conn.execute(sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(role, sql.Literal(password)))
