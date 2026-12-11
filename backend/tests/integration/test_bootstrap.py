"""`verve db bootstrap`: least-privilege roles, extensions and database grants."""

from typing import Final

import psycopg
import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from testkit.databases import Database, Roles, execute, fetch_all
from verve import cli
from verve.core.db import libpq_url
from verve.ops.bootstrap import bootstrap, ensure_roles

ROLE_ATTRIBUTES: Final = (
    "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolcanlogin "
    "FROM pg_roles WHERE rolname = ANY(%s) ORDER BY rolname"
)
VERVE_ROLES: Final = ["analytics_owner", "verve_analytics", "verve_app", "verve_owner"]
SAFE_ROLES: Final = [
    ("analytics_owner", False, False, False, False, False),
    ("verve_analytics", False, False, False, False, False),
    ("verve_app", False, False, False, False, True),
    ("verve_owner", False, False, False, False, True),
]


def role_attributes(admin_url: str) -> list[tuple[object, ...]]:
    return fetch_all(admin_url, ROLE_ATTRIBUTES, (VERVE_ROLES,))


@pytest.mark.usefixtures("roles")
def test_roles_are_least_privilege(admin_url: str) -> None:
    assert role_attributes(admin_url) == SAFE_ROLES


@pytest.mark.usefixtures("roles")
def test_role_memberships_and_search_path(admin_url: str) -> None:
    memberships = fetch_all(
        admin_url,
        "SELECT r.rolname, m.rolname, am.inherit_option, am.set_option, am.admin_option "
        "FROM pg_auth_members am "
        "JOIN pg_roles r ON r.oid = am.roleid JOIN pg_roles m ON m.oid = am.member "
        "WHERE m.rolname IN ('verve_owner', 'verve_app') ORDER BY r.rolname",
    )
    (search_path,) = fetch_all(
        admin_url, "SELECT rolconfig FROM pg_roles WHERE rolname = 'verve_app'"
    )

    assert memberships == [
        ("analytics_owner", "verve_owner", True, True, False),
        ("verve_analytics", "verve_app", False, True, False),
    ]
    assert search_path == (["search_path=app, ai, procrastinate, langgraph, public"],)


@pytest.mark.usefixtures("roles")
def test_passwords_are_stored_as_scram_verifiers(admin_url: str) -> None:
    rows = fetch_all(
        admin_url,
        "SELECT rolpassword FROM pg_authid WHERE rolname IN ('verve_owner', 'verve_app')",
    )

    assert len(rows) == 2
    assert all(str(password).startswith("SCRAM-SHA-256$") for (password,) in rows)


def test_passwords_are_scram_even_when_the_server_default_is_md5(
    admin_url: str, roles: Roles
) -> None:
    with psycopg.connect(libpq_url(admin_url)) as conn, conn.transaction():
        conn.execute("SET password_encryption = 'md5'")
        ensure_roles(conn, owner_password=roles.owner_password, app_password=roles.app_password)

    rows = fetch_all(
        admin_url,
        "SELECT rolpassword FROM pg_authid WHERE rolname IN ('verve_owner', 'verve_app')",
    )
    assert all(str(password).startswith("SCRAM-SHA-256$") for (password,) in rows)


def test_the_app_role_logs_in_with_its_password(database: Database) -> None:
    assert fetch_all(database.app_url, "SELECT current_user") == [("verve_app",)]


def test_extensions_and_database_grants(database: Database) -> None:
    extensions = fetch_all(database.admin_url, "SELECT extname, extversion FROM pg_extension")
    grants = fetch_all(
        database.admin_url,
        "SELECT has_database_privilege('verve_owner', current_database(), 'CREATE'), "
        "has_database_privilege('verve_app', current_database(), 'CONNECT'), "
        "has_database_privilege('verve_app', current_database(), 'CREATE'), "
        "has_schema_privilege('verve_owner', 'public', 'CREATE'), "
        "has_schema_privilege('verve_app', 'public', 'CREATE')",
    )

    installed = dict(extensions)
    assert {"vector", "btree_gist", "pg_trgm", "citext"} <= set(installed)
    assert tuple(int(part) for part in installed["vector"].split(".")[:2]) >= (0, 8)
    assert grants == [(True, True, False, True, False)]


def test_bootstrap_is_idempotent_and_repairs_drifted_roles(
    database: Database, roles: Roles
) -> None:
    execute(database.admin_url, "ALTER ROLE verve_app CREATEDB BYPASSRLS")
    execute(database.admin_url, "ALTER ROLE verve_analytics LOGIN")

    bootstrap(database.admin_url, roles.owner_password, roles.app_password)
    bootstrap(database.admin_url, roles.owner_password, roles.app_password)

    assert role_attributes(database.admin_url) == SAFE_ROLES
    assert fetch_all(database.app_url, "SELECT current_user") == [("verve_app",)]


def test_cli_bootstrap(database: Database, roles: Roles) -> None:
    env = {
        "DATABASE_ADMIN_URL": database.admin_url,
        "VERVE_OWNER_PASSWORD": roles.owner_password,
        "VERVE_APP_PASSWORD": roles.app_password,
    }

    result = CliRunner().invoke(cli.app, ["db", "bootstrap"], env=env)

    assert result.exit_code == 0, result.output
    assert "Roles, extensions and grants are in place." in plain(result.stdout)
    assert fetch_all(database.owner_url, "SELECT current_user") == [("verve_owner",)]
