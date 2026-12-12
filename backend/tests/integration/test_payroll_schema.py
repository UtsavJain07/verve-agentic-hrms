"""The payroll schema: models mirror tables, guards run as the caller, revisions undo exactly."""

from typing import Final

import pytest
from alembic import command
from sqlalchemy import Column
from sqlalchemy.dialects import postgresql

from testkit.databases import Database, fetch_all
from testkit.payroll import CHECK_VIOLATION, owner_attempt
from verve.core.models import Base
from verve.modules.org.models import Compensation
from verve.modules.payroll.models import (
    BankChangeRequest,
    PayrollAnomaly,
    PayrollRun,
    PayrollRunTotals,
    Payslip,
    PayslipLine,
    SalaryStructure,
)
from verve.ops.migrations import alembic_config

UNIQUE_VIOLATION: Final = "23505"
MODELS: Final = (
    SalaryStructure,
    Compensation,
    PayrollRun,
    PayrollRunTotals,
    Payslip,
    PayslipLine,
    PayrollAnomaly,
    BankChangeRequest,
)
# How Postgres's format_type() spells each type these models compile to.
POSTGRES_TYPES: Final = {
    "BOOLEAN": "boolean",
    "CHAR(2)": "character(2)",
    "CHAR(3)": "character(3)",
    "CHAR(7)": "character(7)",
    "DATE": "date",
    "INTEGER": "integer",
    "JSONB": "jsonb",
    "NUMERIC(12, 2)": "numeric(12,2)",
    "NUMERIC(14, 2)": "numeric(14,2)",
    "NUMERIC(4, 1)": "numeric(4,1)",
    "NUMERIC(5, 4)": "numeric(5,4)",
    "NUMERIC(8, 1)": "numeric(8,1)",
    "SMALLINT": "smallint",
    "TEXT": "text",
    "TIMESTAMP WITH TIME ZONE": "timestamp with time zone",
    "UUID": "uuid",
    "VARCHAR": "text",
}
COLUMNS: Final = (
    "SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull "
    "FROM pg_attribute a WHERE a.attrelid = %s::regclass AND a.attnum > 0 AND NOT a.attisdropped"
)
GUARDS: Final = ("payroll_guard_results", "payroll_guard_run")
# Everything a revision can create in the protected schemas, as comparable text.
CATALOG: Final = """
SELECT 'relation', n.nspname || '.' || c.relname || ':' || c.relkind::text || ':'
    || c.relrowsecurity::text
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname IN ('app', 'audit')
UNION ALL
SELECT 'column', table_schema || '.' || table_name || '.' || column_name || ':' || data_type
    || ':' || is_nullable || ':' || coalesce(column_default, '')
FROM information_schema.columns WHERE table_schema IN ('app', 'audit')
UNION ALL
SELECT 'constraint', conrelid::regclass::text || '.' || conname || ':' || pg_get_constraintdef(oid)
FROM pg_constraint WHERE connamespace IN ('app'::regnamespace, 'audit'::regnamespace)
UNION ALL
SELECT 'index', indexdef FROM pg_indexes WHERE schemaname IN ('app', 'audit')
UNION ALL
SELECT 'policy', schemaname || '.' || tablename || '.' || policyname || ':' || cmd || ':'
    || roles::text || ':' || coalesce(qual, '') || ':' || coalesce(with_check, '')
FROM pg_policies WHERE schemaname IN ('app', 'audit')
UNION ALL
SELECT 'function', p.oid::regprocedure::text || ':' || md5(p.prosrc)
FROM pg_proc p WHERE p.pronamespace IN ('app'::regnamespace, 'audit'::regnamespace)
UNION ALL
SELECT 'trigger', t.tgrelid::regclass::text || '.' || t.tgname
FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
WHERE NOT t.tgisinternal AND c.relnamespace IN ('app'::regnamespace, 'audit'::regnamespace)
UNION ALL
SELECT 'grant', table_schema || '.' || table_name || ':' || grantee || ':' || privilege_type
FROM information_schema.role_table_grants WHERE table_schema IN ('app', 'audit')
"""
STRUCTURE: Final = (
    "INSERT INTO app.salary_structures (name, basic_pct, hra_pct_of_basic, employer_pf_in_ctc, "
    "is_default, active, created_at, updated_at, version) "
    "VALUES (:name, :basic, :hra, true, :default, :active, now(), now(), 1)"
)


def postgres_type(column: Column[object]) -> str:
    return POSTGRES_TYPES[column.type.compile(dialect=postgresql.dialect())]


def catalog(url: str) -> set[tuple[str, str]]:
    return {(kind, item) for kind, item in fetch_all(url, CATALOG)}


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__tablename__)
def test_the_payroll_models_mirror_their_tables(database: Database, model: type[Base]) -> None:
    table = model.__table__
    in_database = {
        name: (type_name, nullable)
        for name, type_name, nullable in fetch_all(database.admin_url, COLUMNS, (table.fullname,))
    }

    assert set(in_database) == {column.name for column in table.columns}
    for column in table.columns:
        assert in_database[column.name] == (postgres_type(column), column.nullable), column.name


def test_the_guards_run_as_the_caller_with_a_fixed_search_path(database: Database) -> None:
    rows = fetch_all(
        database.admin_url,
        "SELECT p.proname, p.prosecdef, p.proconfig, p.prosrc ILIKE '%%now()%%' FROM pg_proc p "
        "WHERE p.pronamespace = 'app'::regnamespace AND p.proname = ANY(%s) ORDER BY 1",
        (list(GUARDS),),
    )

    assert rows == [(name, False, ["search_path=pg_catalog, app"], False) for name in GUARDS]


def test_each_result_table_and_the_runs_have_their_guard(database: Database) -> None:
    triggers = fetch_all(
        database.admin_url,
        "SELECT c.relname, t.tgname, p.proname, t.tgtype FROM pg_trigger t "
        "JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_proc p ON p.oid = t.tgfoid "
        "WHERE NOT t.tgisinternal AND p.proname = ANY(%s) ORDER BY 1",
        (list(GUARDS),),
    )

    # tgtype bits: 1 row, 2 before, 4 insert, 8 delete, 16 update.
    results, run = 1 | 2 | 4 | 8 | 16, 1 | 2 | 8 | 16
    assert triggers == [
        ("payroll_anomalies", "payroll_anomalies_guard", "payroll_guard_results", results),
        ("payroll_run_totals", "payroll_run_totals_guard", "payroll_guard_results", results),
        ("payroll_runs", "payroll_runs_guard", "payroll_guard_run", run),
        ("payslip_lines", "payslip_lines_guard", "payroll_guard_results", results),
        ("payslips", "payslips_guard", "payroll_guard_results", results),
    ]


@pytest.mark.parametrize(
    ("table", "privileges"),
    [
        ("app.salary_structures", (True, True, True, False)),
        ("app.payroll_runs", (True, True, True, False)),
        ("app.payroll_run_totals", (True, True, True, True)),
        ("app.payslips", (True, True, True, True)),
        ("app.payslip_lines", (True, True, True, True)),
        ("app.payroll_anomalies", (True, True, True, True)),
        ("app.bank_change_requests", (True, True, True, False)),
    ],
)
def test_the_app_role_never_deletes_structures_runs_or_bank_changes(
    database: Database, table: str, privileges: tuple[bool, ...]
) -> None:
    (row,) = fetch_all(
        database.admin_url,
        "SELECT has_table_privilege('verve_app', %s, 'SELECT'), "
        "has_table_privilege('verve_app', %s, 'INSERT'), "
        "has_table_privilege('verve_app', %s, 'UPDATE'), "
        "has_table_privilege('verve_app', %s, 'DELETE'), "
        "has_table_privilege('verve_app', %s, 'TRUNCATE')",
        (table,) * 5,
    )

    # Results are replaced by each compute; nothing of payroll is ever truncated by the app.
    assert row == (*privileges, False)


@pytest.mark.parametrize(
    ("values", "violated"),
    [
        # Basic plus HRA must leave room for the special allowance.
        ({"basic": "0.6", "hra": "0.7", "default": False, "active": True}, CHECK_VIOLATION),
        ({"basic": "0", "hra": "0.4", "default": False, "active": True}, CHECK_VIOLATION),
        ({"basic": "0.5", "hra": "-0.1", "default": False, "active": True}, CHECK_VIOLATION),
        # The default is always active.
        ({"basic": "0.5", "hra": "0.4", "default": True, "active": False}, CHECK_VIOLATION),
        ({"basic": "0.5", "hra": "0.4", "default": False, "active": True}, None),
    ],
)
async def test_a_structure_leaves_room_for_the_special_allowance(
    database: Database, values: dict[str, object], violated: str | None
) -> None:
    params = {"name": "Probe structure"} | values

    assert await owner_attempt(database.owner_url, STRUCTURE, params) == violated


async def test_there_is_at_most_one_default_structure(database: Database) -> None:
    two_defaults = (
        "WITH earlier AS ("
        + STRUCTURE.replace(":name", "'First default'")
        + " RETURNING id) "
        + STRUCTURE.replace(":name", "'Second default'")
    )
    params = {"basic": "0.5", "hra": "0.4", "default": True, "active": True}

    assert await owner_attempt(database.owner_url, two_defaults, params) == UNIQUE_VIOLATION


def test_going_down_to_0009_removes_exactly_what_payroll_added(fresh_database: Database) -> None:
    url = fresh_database.owner_url
    config = alembic_config(url)
    command.upgrade(config, "0009")
    before = catalog(url)
    command.upgrade(config, "0011")
    with_payroll = catalog(url)

    command.downgrade(config, "0009")
    after_downgrade = catalog(url)
    command.upgrade(config, "0011")

    assert after_downgrade == before
    assert catalog(url) == with_payroll
    added = {item for kind, item in with_payroll - before if kind == "relation"}
    assert {"app.salary_structures:r:true", "app.payroll_runs:r:true"} <= added
