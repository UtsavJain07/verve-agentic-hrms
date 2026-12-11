"""The migrations: schemas, owners, the app role's privileges, and going down and up."""

from typing import Final

import psycopg
import pytest
from alembic import command
from psycopg import sql
from psycopg.errors import InsufficientPrivilege
from typer.testing import CliRunner

from testkit.cli import plain
from testkit.databases import Database, fetch_all
from verve import cli
from verve.core.db import libpq_url
from verve.ops.migrations import alembic_config, run_migrations

SCHEMAS: Final = ("ai", "analytics", "app", "audit", "langgraph", "procrastinate")
APP_SCHEMAS: Final = ("ai", "app", "audit", "langgraph", "procrastinate")
SCHEMA_OWNERS: Final = (
    "SELECT nspname, pg_get_userbyid(nspowner) FROM pg_namespace "
    "WHERE nspname = ANY(%s) ORDER BY nspname"
)
REVISION: Final = "SELECT version_num FROM public.alembic_version"
HEAD: Final = [("0009",)]


def schema_owners(url: str) -> list[tuple[object, ...]]:
    return fetch_all(url, SCHEMA_OWNERS, (list(SCHEMAS),))


def test_the_database_is_at_the_latest_revision(database: Database) -> None:
    assert fetch_all(database.app_url, REVISION) == HEAD


def test_schemas_belong_to_the_owner_roles(database: Database) -> None:
    owners = dict(schema_owners(database.admin_url))

    assert owners == dict.fromkeys(APP_SCHEMAS, "verve_owner") | {"analytics": "analytics_owner"}


def test_the_app_role_uses_its_schemas_and_never_analytics(database: Database) -> None:
    usage = fetch_all(
        database.admin_url,
        "SELECT nspname, has_schema_privilege('verve_app', nspname, 'USAGE'), "
        "has_schema_privilege('verve_app', nspname, 'CREATE'), "
        "has_schema_privilege('verve_analytics', nspname, 'USAGE') "
        "FROM pg_namespace WHERE nspname = ANY(%s) ORDER BY nspname",
        (list(SCHEMAS),),
    )

    expected = [(schema, True, False, False) for schema in SCHEMAS]
    expected[SCHEMAS.index("analytics")] = ("analytics", False, False, True)
    assert usage == expected


def test_new_tables_get_the_app_roles_privileges(database: Database) -> None:
    with psycopg.connect(libpq_url(database.owner_url)) as conn:
        for schema in ("app", "audit"):
            conn.execute(
                sql.SQL("CREATE TABLE {}.privilege_probe (id bigint)").format(
                    sql.Identifier(schema)
                )
            )
        conn.execute("CREATE SEQUENCE app.privilege_probe_seq")
        privileges = conn.execute(
            "SELECT "
            "has_table_privilege('verve_app', 'app.privilege_probe', "
            "'SELECT, INSERT, UPDATE, DELETE'), "
            "has_table_privilege('verve_app', 'audit.privilege_probe', 'SELECT, INSERT'), "
            "has_table_privilege('verve_app', 'audit.privilege_probe', 'UPDATE'), "
            "has_table_privilege('verve_app', 'audit.privilege_probe', 'DELETE'), "
            "has_sequence_privilege('verve_app', 'app.privilege_probe_seq', 'USAGE, SELECT')"
        ).fetchone()
        conn.rollback()

    assert privileges == (True, True, False, False, True)


def test_the_app_role_cannot_create_tables(database: Database) -> None:
    with (
        psycopg.connect(libpq_url(database.app_url)) as conn,
        pytest.raises(InsufficientPrivilege),
    ):
        conn.execute("CREATE TABLE app.not_allowed (id bigint)")


def test_migrations_go_down_and_up_again(fresh_database: Database) -> None:
    url = fresh_database.owner_url

    run_migrations(url)
    assert fetch_all(url, REVISION) == HEAD
    command.downgrade(alembic_config(url), "base")
    assert schema_owners(url) == []
    assert fetch_all(url, REVISION) == []
    run_migrations(url)

    assert fetch_all(url, REVISION) == HEAD
    assert len(schema_owners(url)) == len(SCHEMAS)


def test_alembic_reads_the_owner_url_from_the_environment(
    fresh_database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL_DIRECT", fresh_database.owner_url)

    command.upgrade(alembic_config(), "head")

    assert fetch_all(fresh_database.owner_url, REVISION) == HEAD


def test_cli_migrate(fresh_database: Database) -> None:
    result = CliRunner().invoke(
        cli.app, ["migrate"], env={"DATABASE_URL_DIRECT": fresh_database.owner_url}
    )

    assert result.exit_code == 0, result.output
    assert "The database is at the latest migration, 0009." in plain(result.stdout)
    assert fetch_all(fresh_database.app_url, REVISION) == HEAD
