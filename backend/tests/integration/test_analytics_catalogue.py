"""The catalogue against the migrated database: the views, their columns, owners and policies."""

from testkit.analytics import BASE_TABLES, VIEWS, live_columns
from testkit.databases import Database, fetch_all
from verve.ai.analytics.catalogue import Catalogue


def test_every_view_and_column_of_the_catalogue_is_in_the_database(database: Database) -> None:
    live = live_columns(database.owner_url)

    assert Catalogue.load().differences(live) == []
    assert sorted(live) == sorted(VIEWS)


def test_the_views_are_barriers_owned_by_the_analytics_owner(database: Database) -> None:
    rows = fetch_all(
        database.owner_url,
        "SELECT c.relname::text, pg_get_userbyid(c.relowner)::text, "
        "coalesce(c.reloptions, '{}')::text[] "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'analytics' AND c.relkind = 'v' ORDER BY 1",
    )

    assert [row[0] for row in rows] == sorted(VIEWS)
    for _, owner, options in rows:
        assert owner == "analytics_owner"
        assert "security_barrier=true" in options
        assert not any(option.startswith("security_invoker") for option in options)


def test_only_the_analytics_role_may_read_the_views(database: Database) -> None:
    # Grantee 0 is PUBLIC.
    rows = fetch_all(
        database.owner_url,
        "SELECT c.relname::text, CASE WHEN a.grantee = 0 THEN 'PUBLIC' "
        "ELSE pg_get_userbyid(a.grantee)::text END, a.privilege_type::text "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "CROSS JOIN LATERAL aclexplode(c.relacl) a "
        "WHERE n.nspname = 'analytics' AND c.relkind = 'v' AND a.grantee <> c.relowner "
        "ORDER BY 1, 2, 3",
    )

    assert rows == [(view, "verve_analytics", "SELECT") for view in sorted(VIEWS)]


def test_the_analytics_role_has_no_privilege_on_any_base_table(database: Database) -> None:
    rows = fetch_all(
        database.owner_url,
        "SELECT schemaname || '.' || tablename FROM pg_tables "
        "WHERE schemaname IN ('app', 'ai', 'audit') "
        "AND (has_table_privilege('verve_analytics', schemaname || '.' || tablename, 'SELECT') "
        "OR has_any_column_privilege('verve_analytics', schemaname || '.' || tablename, "
        "'SELECT'))",
    )

    assert rows == []


def test_every_base_table_a_view_reads_has_an_analytics_policy(database: Database) -> None:
    rows = fetch_all(
        database.owner_url,
        "SELECT tablename::text, policyname::text, cmd::text, roles::text[], permissive::text "
        "FROM pg_policies WHERE schemaname = 'app' AND policyname LIKE '%%_analytics_select' "
        "ORDER BY 1",
    )

    assert [row[0] for row in rows] == sorted(BASE_TABLES)
    for table, name, command, policy_roles, permissive in rows:
        assert name == f"{table}_analytics_select"
        assert (command, policy_roles, permissive) == ("SELECT", ["analytics_owner"], "PERMISSIVE")


def test_the_views_owner_reads_only_the_granted_columns(database: Database) -> None:
    rows = fetch_all(
        database.owner_url,
        "SELECT table_name::text, column_name::text FROM information_schema.column_privileges "
        "WHERE grantee = 'analytics_owner' AND table_schema = 'app' "
        "AND privilege_type = 'SELECT' ORDER BY 1, 2",
    )
    granted: dict[str, set[str]] = {}
    for table, column in rows:
        granted.setdefault(table, set()).add(column)

    assert sorted(granted) == sorted(BASE_TABLES)
    assert "reason" not in granted["leave_requests"]
    private = fetch_all(
        database.owner_url,
        "SELECT count(*) FROM information_schema.role_table_grants "
        "WHERE grantee = 'analytics_owner' AND table_schema IN ('app', 'ai', 'audit')",
    )
    assert private == [(0,)]
