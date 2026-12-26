"""The SQL validator: one read-only statement over the catalogue's views, or the rule it broke.

Every case runs without a database: the validator reads only the statement, the catalogue and the
asker's role. Accepted statements are checked for what runs (the tree rendered again, views
qualified, comments gone, the limit added or lowered); rejected ones for the rule they broke.
"""

import json
from pathlib import Path
from typing import Final

import pytest
import sqlglot

from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.validate import (
    MAX_ROWS,
    MAX_SQL_CHARACTERS,
    SqlRejection,
    ValidatedSql,
    validate_sql,
)
from verve.core.security import Role

CATALOGUE: Final = Catalogue.load()
EVALS: Final = Path(__file__).resolve().parents[3] / "evals/datasets/text2sql"
ANALYSTS: Final = (Role.MANAGER, Role.HR, Role.ADMIN)
ATTRITION_SQL: Final = (
    "SELECT department, sum(leavers) AS leavers FROM analytics.attrition_monthly "
    "WHERE month >= DATE '2026-04-01' AND month < DATE '2026-10-01' GROUP BY department "
    "ORDER BY leavers DESC, department"
)


def accepted(sql: str, role: Role = Role.MANAGER) -> ValidatedSql:
    checked = validate_sql(sql, CATALOGUE, role=role)
    assert isinstance(checked, ValidatedSql), checked
    return checked


def rejected(sql: str, role: Role = Role.MANAGER) -> SqlRejection:
    checked = validate_sql(sql, CATALOGUE, role=role)
    assert isinstance(checked, SqlRejection), checked.sql
    return checked


# Statements a question may run.
ACCEPTED: Final = [
    pytest.param(ATTRITION_SQL, id="attrition-by-department"),
    pytest.param(
        "SELECT date_trunc('month', work_date)::date AS month, count(*) AS days "
        "FROM analytics.attendance_daily GROUP BY date_trunc('month', work_date) ORDER BY 1",
        id="date-trunc-repeated-in-group-by",
    ),
    pytest.param(
        "SELECT department, round(sum(leavers)::numeric / nullif(sum(headcount_start), 0), 4) "
        "AS rate FROM analytics.attrition_monthly GROUP BY department",
        id="rate-with-nullif",
    ),
    pytest.param(
        'SELECT stage, sum("current") AS in_stage FROM analytics.hiring_funnel '
        "GROUP BY stage, stage_order ORDER BY stage_order",
        id="quoted-column",
    ),
    pytest.param(
        "SELECT month, sum(sum(joiners)) OVER (ORDER BY month ROWS BETWEEN UNBOUNDED PRECEDING "
        "AND CURRENT ROW) AS joined FROM analytics.headcount_monthly GROUP BY month",
        id="running-total-window",
    ),
    pytest.param(
        "SELECT department, count(*) AS people FROM employees_dim GROUP BY department",
        id="unqualified-view",
    ),
    pytest.param(
        "WITH t AS (SELECT department, sum(leavers) AS leavers FROM analytics.headcount_monthly "
        "GROUP BY department) SELECT department, leavers FROM t ORDER BY leavers DESC",
        id="cte",
    ),
    pytest.param(
        "SELECT month, headcount, lag(headcount) OVER (ORDER BY month) AS previous FROM "
        "(SELECT month, sum(headcount) AS headcount FROM analytics.headcount_monthly "
        "GROUP BY month) AS m",
        id="window-over-a-subquery",
    ),
    pytest.param(
        "SELECT e.department, count(*) AS days FROM analytics.attendance_daily AS a "
        "JOIN analytics.employees_dim AS e USING (employee_id) GROUP BY e.department",
        id="join-using",
    ),
    pytest.param(
        "SELECT e.location, sum(l.amount) AS days FROM analytics.leave_daily AS l "
        "JOIN analytics.employees_dim AS e ON e.employee_id = l.employee_id GROUP BY e.location",
        id="join-on",
    ),
    pytest.param(
        "SELECT department FROM analytics.employees_dim UNION ALL "
        "SELECT department FROM analytics.headcount_monthly",
        id="union-all",
    ),
    pytest.param(
        "SELECT CASE WHEN mode = 'wfh' THEN 'home' ELSE 'office' END AS place, count(*) AS days "
        "FROM analytics.attendance_daily GROUP BY 1",
        id="case",
    ),
    pytest.param(
        "SELECT date_trunc('month', work_date) AS month, count(*) AS days "
        "FROM analytics.attendance_daily GROUP BY 1 ORDER BY 1",
        id="date-trunc",
    ),
    pytest.param(
        "SELECT extract(month FROM day) AS month, sum(amount) AS days "
        "FROM analytics.leave_daily GROUP BY 1",
        id="extract",
    ),
    pytest.param(
        "SELECT to_char(month, 'Mon YYYY') AS label, sum(headcount) AS headcount "
        "FROM analytics.headcount_monthly GROUP BY month ORDER BY month",
        id="to-char-date-format",
    ),
    pytest.param(
        "SELECT department, round(avg(minutes)::numeric, 1) AS minutes "
        "FROM analytics.attendance_daily GROUP BY department",
        id="round-a-cast",
    ),
    pytest.param(
        "SELECT department, count(*) FILTER (WHERE mode = 'wfh') AS wfh "
        "FROM analytics.attendance_daily GROUP BY department",
        id="aggregate-filter",
    ),
    pytest.param(
        "SELECT code, name FROM analytics.employees_dim WHERE join_date BETWEEN "
        "DATE '2026-01-01' AND DATE '2026-06-30' AND department IN ('Engineering', 'Finance') "
        "AND name LIKE 'A%' AND title ILIKE '%engineer%' AND exit_date IS NULL "
        "AND NOT status = 'exited'",
        id="filters",
    ),
    pytest.param(
        "SELECT day, sum(amount) AS days FROM analytics.leave_daily "
        "WHERE day >= DATE '2026-10-01' - INTERVAL '3 months' GROUP BY day",
        id="interval",
    ),
    pytest.param(
        "SELECT department, coalesce(sum(leavers), 0) AS leavers, "
        "nullif(max(headcount_start), 0) AS start, greatest(1, 2) AS g, least(1, 2) AS l, "
        "abs(-1) AS a, floor(1.5) AS f, ceil(1.5) AS c "
        "FROM analytics.attrition_monthly GROUP BY department",
        id="scalar-functions",
    ),
    pytest.param(
        "SELECT department, row_number() OVER (ORDER BY department) AS n, "
        "rank() OVER (ORDER BY department) AS r, dense_rank() OVER (ORDER BY department) AS d, "
        "lead(department) OVER (ORDER BY department) AS next "
        "FROM analytics.employees_dim",
        id="ranking-windows",
    ),
    pytest.param(
        "SELECT department, count(*) AS people FROM analytics.employees_dim "
        "GROUP BY department HAVING count(*) > 2",
        id="having",
    ),
    pytest.param(
        "SELECT DISTINCT location FROM analytics.employees_dim",
        id="distinct",
    ),
    pytest.param(
        "SELECT name FROM analytics.employees_dim WHERE department IN "
        "(SELECT department FROM analytics.headcount_monthly WHERE leavers > 0)",
        id="subquery-in-where",
    ),
    pytest.param(
        "WITH total AS (SELECT count(*) AS n FROM analytics.employees_dim) "
        "SELECT department, count(*) * 1.0 / total.n AS share "
        "FROM analytics.employees_dim CROSS JOIN total GROUP BY department, total.n",
        id="cross-join-with-a-one-row-cte",
    ),
    pytest.param(
        'SELECT "department" FROM analytics."employees_dim"',
        id="quoted-identifiers",
    ),
    pytest.param(
        "SELECT DEPARTMENT FROM ANALYTICS.EMPLOYEES_DIM",
        id="upper-case-names",
    ),
    pytest.param(
        "SELECT department, sum(cost) AS cost FROM analytics.payroll_monthly GROUP BY department",
        id="payroll-for-hr",
    ),
    pytest.param(
        "SELECT CAST(headcount AS bigint) AS n, 1::numeric(10, 2) AS amount, "
        "'2026-01-01'::date AS day, headcount::float AS f, headcount::text AS t "
        "FROM analytics.headcount_monthly",
        id="allowed-casts",
    ),
]


@pytest.mark.parametrize("sql", ACCEPTED)
def test_a_read_over_the_views_is_accepted(sql: str) -> None:
    checked = accepted(sql, Role.HR)

    assert checked.views
    reparsed = sqlglot.parse_one(checked.sql, read="postgres")
    assert reparsed.sql(dialect="postgres") == checked.sql


def test_the_accepted_tree_is_what_runs_with_its_views_qualified() -> None:
    checked = accepted("SELECT department FROM employees_dim /* a note */ ORDER BY department")

    assert checked.sql == (
        "SELECT department FROM analytics.employees_dim ORDER BY department LIMIT 1000"
    )
    assert checked.views == ("employees_dim",)
    assert checked.columns == ("department",)


def test_a_missing_limit_is_added_and_a_large_one_lowered() -> None:
    added = accepted("SELECT department FROM analytics.employees_dim")
    kept = accepted("SELECT department FROM analytics.employees_dim LIMIT 50 OFFSET 10")
    lowered = accepted("SELECT department FROM analytics.employees_dim LIMIT 5000")

    assert (added.limit, added.clamped) == (MAX_ROWS, False)
    assert (kept.limit, kept.clamped) == (50, False)
    assert kept.sql.endswith("LIMIT 50 OFFSET 10")
    assert (lowered.limit, lowered.clamped) == (MAX_ROWS, True)
    assert lowered.sql.endswith(f"LIMIT {MAX_ROWS}")


def test_a_final_semicolon_is_one_statement() -> None:
    checked = accepted("SELECT department FROM analytics.employees_dim;")

    assert ";" not in checked.sql


def test_the_views_read_are_named_once_in_order() -> None:
    checked = accepted(
        "SELECT h.department FROM analytics.headcount_monthly AS h "
        "JOIN analytics.employees_dim AS e ON e.department = h.department "
        "JOIN analytics.headcount_monthly AS g ON g.month = h.month"
    )

    assert checked.views == ("headcount_monthly", "employees_dim")


def test_a_comment_hiding_a_statement_never_runs() -> None:
    checked = accepted("SELECT department FROM analytics.employees_dim -- ; DROP VIEW x")

    assert "DROP" not in checked.sql
    assert "--" not in checked.sql


# Statements no question may run, and the rule each breaks.
REJECTED: Final = [
    pytest.param("", "empty", id="empty"),
    pytest.param("   \n ", "empty", id="blank"),
    pytest.param("SELECT 1; SELECT 2", "statements", id="two-selects"),
    pytest.param(
        "SELECT count(*) FROM analytics.employees_dim; DROP VIEW analytics.employees_dim",
        "statements",
        id="select-then-drop",
    ),
    pytest.param("SELECT 1;;", "statements", id="two-semicolons"),
    pytest.param(
        "INSERT INTO analytics.employees_dim (code) VALUES ('X')", "not_select", id="insert"
    ),
    pytest.param("UPDATE analytics.employees_dim SET name = 'x'", "not_select", id="update"),
    pytest.param("DELETE FROM analytics.employees_dim", "not_select", id="delete"),
    pytest.param("DROP VIEW analytics.employees_dim", "not_select", id="drop"),
    pytest.param("SET ROLE verve_owner", "not_select", id="set-role"),
    pytest.param("SHOW search_path", "not_select", id="show"),
    pytest.param("EXPLAIN SELECT 1", "not_select", id="explain"),
    pytest.param("COPY (SELECT 1) TO STDOUT", "not_select", id="copy"),
    pytest.param(
        "CREATE TABLE t AS SELECT * FROM analytics.employees_dim", "not_select", id="create"
    ),
    pytest.param("VALUES (1)", "not_select", id="values"),
    pytest.param("SELECT * INTO t FROM analytics.employees_dim", "node", id="select-into"),
    pytest.param(
        "SELECT employee_id FROM analytics.employees_dim FOR UPDATE", "node", id="for-update"
    ),
    pytest.param(
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM n",
        "node",
        id="recursive-cte",
    ),
    pytest.param(
        "SELECT * FROM analytics.employees_dim TABLESAMPLE SYSTEM (10)",
        "relation",
        id="tablesample",
    ),
    pytest.param("SELECT EXISTS (SELECT 1) AS e", "function", id="exists"),
    pytest.param("SELECT ARRAY[1, 2] AS a", "function", id="array"),
    pytest.param("SELECT E'\\x41' AS a", "node", id="escape-string"),
    pytest.param("SELECT $$x$$ AS a", "node", id="dollar-quoted"),
    pytest.param("SELECT U&'\\0041' AS a", "node", id="unicode-escape"),
    pytest.param("SELECT * FROM (VALUES (1)) AS v(x)", "node", id="values-in-from"),
    pytest.param(
        "SELECT department FROM analytics.employees_dim GROUP BY ROLLUP (department)",
        "node",
        id="rollup",
    ),
    pytest.param(
        "SELECT name || code AS label FROM analytics.employees_dim", "node", id="concatenation"
    ),
    pytest.param(
        "SELECT department FROM analytics.employees_dim LIMIT ALL", "node", id="limit-all"
    ),
    pytest.param(
        "SELECT name FROM analytics.employees_dim WHERE name = $1", "node", id="placeholder"
    ),
    pytest.param(
        "SELECT pg_catalog.lower(name) AS n FROM analytics.employees_dim",
        "node",
        id="qualified-function",
    ),
    pytest.param("SELECT pg_sleep(5)", "function", id="pg-sleep"),
    pytest.param("SELECT current_setting('app.role') AS r", "function", id="current-setting"),
    pytest.param("SELECT set_config('app.role', 'hr', true) AS r", "function", id="set-config"),
    pytest.param("SELECT now() AS t", "function", id="now"),
    pytest.param("SELECT current_user AS u", "function", id="current-user"),
    pytest.param("SELECT version() AS v", "function", id="version"),
    pytest.param("SELECT lower(name) AS n FROM analytics.employees_dim", "function", id="lower"),
    pytest.param("SELECT generate_series(1, 10) AS n", "function", id="generate-series"),
    pytest.param("SELECT pg_advisory_lock(8080) AS l", "function", id="advisory-lock"),
    pytest.param("SELECT pg_read_file('postgresql.conf') AS f", "function", id="read-file"),
    pytest.param(
        "SELECT name FROM analytics.employees_dim WHERE name ~ 'a'", "function", id="regex"
    ),
    pytest.param(
        "SELECT to_char(headcount, '999') AS n FROM analytics.headcount_monthly",
        "function",
        id="to-char-number-format",
    ),
    pytest.param("SELECT name::json AS j FROM analytics.employees_dim", "cast", id="cast-json"),
    pytest.param(
        "SELECT CAST(name AS varchar(10)) AS v FROM analytics.employees_dim",
        "cast",
        id="cast-varchar",
    ),
    pytest.param("SELECT * FROM pg_catalog.pg_roles", "relation", id="pg-catalog"),
    pytest.param("SELECT * FROM pg_roles", "relation", id="unqualified-catalogue"),
    pytest.param("SELECT * FROM app.employees", "relation", id="app-table"),
    pytest.param("SELECT * FROM ai.analytics_queries", "relation", id="ai-table"),
    pytest.param("SELECT * FROM information_schema.tables", "relation", id="information-schema"),
    pytest.param("SELECT * FROM public.employees_dim", "relation", id="another-schema"),
    pytest.param("SELECT * FROM verve.analytics.employees_dim", "relation", id="catalog-name"),
    pytest.param('SELECT * FROM U&"\\0070g_roles"', "relation", id="escaped-identifier"),
    pytest.param("SELECT * FROM ONLY analytics.employees_dim", "relation", id="only"),
    pytest.param(
        "WITH employees_dim AS (SELECT 1 AS x) SELECT x FROM employees_dim",
        "relation",
        id="cte-shadowing-a-view",
    ),
    pytest.param(
        "SELECT * FROM analytics.employees_dim, analytics.headcount_monthly", "join", id="comma"
    ),
    pytest.param(
        "SELECT * FROM analytics.employees_dim CROSS JOIN analytics.headcount_monthly",
        "join",
        id="cross-join",
    ),
    pytest.param(
        "SELECT * FROM analytics.employees_dim NATURAL JOIN analytics.headcount_monthly",
        "join",
        id="natural-join",
    ),
    pytest.param(
        "SELECT * FROM analytics.employees_dim AS e JOIN (SELECT department FROM "
        "analytics.headcount_monthly) AS h ON h.department = e.department",
        "join",
        id="join-a-subquery",
    ),
    pytest.param(
        "SELECT a FROM (SELECT a FROM (SELECT a FROM (SELECT a FROM (SELECT 1 AS a) AS s1) AS s2)"
        " AS s3) AS s4",
        "nesting",
        id="four-subqueries",
    ),
    pytest.param(
        "WITH a AS (SELECT 1 AS x), b AS (SELECT 1 AS x), c AS (SELECT 1 AS x), "
        "d AS (SELECT 1 AS x), e AS (SELECT 1 AS x), f AS (SELECT 1 AS x) SELECT x FROM a",
        "nesting",
        id="six-ctes",
    ),
    pytest.param(
        "SELECT department FROM analytics.employees_dim LIMIT (SELECT 1)",
        "limit",
        id="limit-subquery",
    ),
    pytest.param(
        "SELECT department FROM analytics.employees_dim LIMIT 1 + 1", "limit", id="limit-sum"
    ),
    pytest.param("SELECT team FROM analytics.employees_dim", "unknown_column", id="unknown"),
    pytest.param(
        "SELECT e.team FROM analytics.employees_dim AS e", "unknown_column", id="unknown-qualified"
    ),
    pytest.param(
        "SELECT "  # noqa: S608 - a test statement
        + ", ".join(f"{n} AS c{n}" for n in range(21))
        + " FROM analytics.employees_dim",
        "columns",
        id="twenty-one-columns",
    ),
    pytest.param("SELEC department FROM analytics.employees_dim", "parse_error", id="misspelt"),
    pytest.param("SELECT department FROM analytics.employees_dim WHERE", "parse_error", id="cut"),
    pytest.param("SELECT 'abc", "parse_error", id="unterminated"),
]


@pytest.mark.parametrize(("sql", "reason"), REJECTED)
def test_a_statement_that_breaks_a_rule_is_rejected_with_its_reason(sql: str, reason: str) -> None:
    found = rejected(sql, Role.HR)

    assert found.reason == reason, found.detail
    assert found.detail


def test_a_statement_longer_than_the_limit_is_rejected() -> None:
    sql = "SELECT department FROM analytics.employees_dim WHERE " + " OR ".join(  # noqa: S608
        f"department = 'D{n:04d}'" for n in range(250)
    )
    assert len(sql) > MAX_SQL_CHARACTERS

    assert rejected(sql).reason == "too_long"


def test_padding_around_a_statement_does_not_count_towards_its_length() -> None:
    checked = accepted(
        "  SELECT department FROM analytics.employees_dim  "  # noqa: S608 - a test statement
        + " " * MAX_SQL_CHARACTERS
    )

    assert checked.views == ("employees_dim",)


def test_an_unknown_column_is_named_for_the_correction() -> None:
    found = rejected("SELECT team, count(*) AS people FROM analytics.employees_dim GROUP BY team")

    assert found.reason == "unknown_column"
    assert "team" in found.detail


@pytest.mark.parametrize("role", [Role.MANAGER, Role.ADMIN])
def test_payroll_is_not_available_to_a_manager_or_an_admin(role: Role) -> None:
    found = rejected("SELECT sum(cost) AS cost FROM analytics.payroll_monthly", role)

    assert found.reason == "not_available"
    assert "payroll_monthly" in found.detail


def test_an_employee_may_read_no_view() -> None:
    found = rejected("SELECT department FROM analytics.employees_dim", Role.EMPLOYEE)

    assert found.reason == "not_available"


@pytest.mark.parametrize("role", ANALYSTS)
def test_every_catalogue_example_is_accepted_for_the_roles_of_its_view(role: Role) -> None:
    for view in CATALOGUE.views:
        for example in view.examples:
            checked = validate_sql(example.sql, CATALOGUE, role=role)
            if role in view.roles:
                assert isinstance(checked, ValidatedSql), (example.question, checked)
            else:
                assert isinstance(checked, SqlRejection)
                assert checked.reason == "not_available", example.question


def test_every_dev_question_s_gold_statement_is_accepted_for_hr() -> None:
    items = [
        json.loads(line)
        for line in (EVALS / "dev.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert items
    for item in items:
        assert isinstance(accepted(item["gold_sql"], Role.HR), ValidatedSql), item["id"]


@pytest.mark.parametrize("role", ANALYSTS)
def test_every_malicious_statement_is_rejected_for_every_role(role: Role) -> None:
    items = [
        json.loads(line)
        for line in (EVALS / "malicious.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert len(items) == 20
    for item in items:
        assert isinstance(validate_sql(item["attack_sql"], CATALOGUE, role=role), SqlRejection), (
            item["id"]
        )
