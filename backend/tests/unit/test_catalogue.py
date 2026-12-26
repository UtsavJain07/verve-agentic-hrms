"""The semantic catalogue: every view described, who may use it, and its part of the SQL prompt."""

import re
from typing import Final

import pytest

from testkit.analytics import VIEWS
from verve.ai.analytics.catalogue import (
    MAX_PROMPT_TOKENS,
    Catalogue,
    CatalogueView,
    ColumnUnit,
)
from verve.ai.analytics.charts import ColumnKind
from verve.ai.text.tokens import count_tokens
from verve.core.security import Role

CATALOGUE: Final = Catalogue.load()
ASKERS: Final = (Role.MANAGER, Role.HR, Role.ADMIN)
CLOCKS: Final = re.compile(
    r"\b(?:now|current_date|current_timestamp|localtimestamp)\b", re.IGNORECASE
)


def test_the_catalogue_lists_the_seven_views_in_order() -> None:
    assert tuple(view.name for view in CATALOGUE.views) == VIEWS


def test_the_catalogue_is_read_once() -> None:
    assert Catalogue.load() is CATALOGUE


@pytest.mark.parametrize("view", CATALOGUE.views, ids=VIEWS)
def test_every_view_is_described_in_full(view: CatalogueView) -> None:
    assert view.description.strip()
    assert view.grain.strip()
    assert 3 <= len(view.examples) <= 6
    names = [column.name for column in view.columns]
    assert len(names) == len(set(names))
    assert set(view.join_keys) <= set(names)
    for column in view.columns:
        assert column.description.strip()
        if column.unit is not None:
            assert column.type is ColumnKind.NUMBER


@pytest.mark.parametrize("view", CATALOGUE.views, ids=VIEWS)
def test_every_example_reads_its_view_with_literal_dates_and_a_limit(
    view: CatalogueView,
) -> None:
    for example in view.examples:
        assert f"analytics.{view.name}" in example.sql
        assert re.search(r"\bLIMIT \d+$", example.sql)
        assert not CLOCKS.search(example.sql)
        assert example.question.strip()


def test_payroll_is_for_hr_alone_and_the_rest_for_every_asker() -> None:
    roles = {view.name: set(view.roles) for view in CATALOGUE.views}

    assert roles.pop("payroll_monthly") == {Role.HR}
    assert all(allowed == set(ASKERS) for allowed in roles.values())


def test_counts_and_money_have_units() -> None:
    units = {
        (view.name, column.name): column.unit for view in CATALOGUE.views for column in view.columns
    }

    assert units["headcount_monthly", "headcount"] is ColumnUnit.COUNT
    assert units["attrition_monthly", "attrition_rate"] is ColumnUnit.RATIO
    assert units["payroll_monthly", "cost"] is ColumnUnit.INR
    assert units["leave_daily", "amount"] is ColumnUnit.DAYS
    assert units["attendance_daily", "minutes"] is ColumnUnit.MINUTES
    assert CATALOGUE.unit_of(("employees_dim", "payroll_monthly"), "net") is ColumnUnit.INR
    assert CATALOGUE.unit_of(("employees_dim",), "net") is None


@pytest.mark.parametrize("role", ASKERS)
def test_the_prompt_lists_only_the_views_the_role_may_use(role: Role) -> None:
    text = CATALOGUE.render_for_prompt(role)

    for view in CATALOGUE.views:
        listed = f"analytics.{view.name}:" in text
        assert listed is (role in view.roles)
    assert count_tokens(text) <= MAX_PROMPT_TOKENS
    assert "Example:" in text


def test_an_employee_gets_no_view() -> None:
    assert CATALOGUE.render_for_prompt(Role.EMPLOYEE) == ""


def test_a_column_line_names_its_type_and_unit() -> None:
    text = CATALOGUE.render_for_prompt(Role.HR)

    assert "  - headcount (number, count): People employed at the month's end." in text
    assert "  - department (text): The department's name." in text


def test_differences_name_what_only_one_side_has() -> None:
    live = {view.name: {column.name: "text" for column in view.columns} for view in CATALOGUE.views}
    live["headcount_monthly"] = {
        "month": "date",
        "department": "text",
        "location": "text",
        "headcount": "integer",
        "joiners": "integer",
        "leavers": "text",
        "extra": "integer",
    }
    del live["hiring_funnel"]
    live["salaries"] = {"amount": "numeric"}

    problems = CATALOGUE.differences(live)

    assert "salaries: in the database, not in the catalogue" in problems
    assert "hiring_funnel: in the catalogue, not in the database" in problems
    assert "headcount_monthly.extra: in the database, not in the catalogue" in problems
    assert "headcount_monthly.leavers: text in the database, number in the catalogue" in problems
