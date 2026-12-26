"""What the validator lets each role read, over generated questions' SQL.

Statements are drawn from the catalogue as the model writes them: one view or two joined on a key
both declare, projected or grouped, filtered by each column's kind, perhaps limited. Whatever a
manager may ask reads only the views a manager may use, never the payroll view, and renders to a
statement the validator accepts unchanged; an employee may ask none of it; and what HR asks of the
payroll view stays HR's. The same statements run as Arjun against an oracle of their scope in
`backend/tests/integration/test_analytics_scope.py`.

The default profile runs a quick sample; `HYPOTHESIS_PROFILE=gate` runs a thousand of each.
"""

import re
from typing import Final

from hypothesis import given, settings

from testkit.analytics import analytics_queries
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.validate import MAX_ROWS, SqlRejection, ValidatedSql, validate_sql
from verve.core.security import Role

CATALOGUE: Final = Catalogue.load()
PAYROLL: Final = "payroll_monthly"
VIEW_NAME: Final = re.compile(r"\banalytics\.(\w+)\b")
# A schema a statement must never name, whatever it reads.
OTHER_SCHEMA: Final = re.compile(r"\b(app|ai|audit|pg_catalog|information_schema|public)\.")


def views_of(role: Role) -> set[str]:
    """Return the names of the views `role` may use."""
    return {view.name for view in CATALOGUE.views_for(role)}


# The first example parses the catalogue's schema for sqlglot, which is slow once.
@settings(deadline=None)
@given(sql=analytics_queries(CATALOGUE, Role.MANAGER))
def test_what_a_manager_may_ask_reads_only_their_views(sql: str) -> None:
    validated = validate_sql(sql, CATALOGUE, role=Role.MANAGER)

    assert isinstance(validated, ValidatedSql), (sql, validated)
    assert set(validated.views) <= views_of(Role.MANAGER)
    assert PAYROLL not in validated.views
    assert set(VIEW_NAME.findall(validated.sql)) == set(validated.views)
    assert not OTHER_SCHEMA.search(validated.sql)
    assert validated.limit <= MAX_ROWS
    assert validated.sql.endswith(f"LIMIT {validated.limit}")
    again = validate_sql(validated.sql, CATALOGUE, role=Role.MANAGER)
    assert isinstance(again, ValidatedSql)
    assert again.sql == validated.sql


@settings(deadline=None)
@given(sql=analytics_queries(CATALOGUE, Role.MANAGER))
def test_an_employee_may_ask_none_of_it(sql: str) -> None:
    rejected = validate_sql(sql, CATALOGUE, role=Role.EMPLOYEE)

    assert isinstance(rejected, SqlRejection)
    assert rejected.reason == "not_available"


@settings(deadline=None)
@given(sql=analytics_queries(CATALOGUE, Role.HR))
def test_what_hr_asks_of_payroll_stays_theirs(sql: str) -> None:
    validated = validate_sql(sql, CATALOGUE, role=Role.HR)
    assert isinstance(validated, ValidatedSql), (sql, validated)

    for role in (Role.MANAGER, Role.ADMIN):
        other = validate_sql(sql, CATALOGUE, role=role)
        if PAYROLL in validated.views:
            assert isinstance(other, SqlRejection)
            assert other.reason == "not_available"
        else:
            assert isinstance(other, ValidatedSql)
            assert other.sql == validated.sql
            assert set(other.views) <= views_of(role)
