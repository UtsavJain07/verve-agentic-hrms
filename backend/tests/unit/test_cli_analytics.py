"""`verve analytics check`: the analytics catalogue against the database's views."""

import secrets
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve import cli
from verve.ai.analytics import catalogue
from verve.ai.analytics.catalogue import Catalogue, CatalogueColumn, CatalogueView
from verve.ai.analytics.charts import ColumnKind
from verve.core.security import Role

HEADCOUNT: Final = CatalogueView(
    name="headcount_monthly",
    description="People at each month's end.",
    roles=(Role.HR, Role.ADMIN, Role.MANAGER),
    grain="One row per month, department and office.",
    columns=(
        CatalogueColumn(name="month", type=ColumnKind.DATE, description="The month."),
        CatalogueColumn(name="department", type=ColumnKind.TEXT, description="The department."),
        CatalogueColumn(name="headcount", type=ColumnKind.NUMBER, description="People."),
    ),
)
LIVE_HEADCOUNT: Final = {
    "headcount_monthly": {"month": "date", "department": "text", "headcount": "bigint"}
}


def postgres_url() -> str:
    return f"postgresql://verve_owner:{secrets.token_hex(8)}@db.example.com:5432/verve"


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def check(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    documented: Catalogue,
    live: dict[str, dict[str, str]],
) -> tuple[int, str]:
    """Run the check with `documented` as the catalogue and `live` as the database's views."""
    urls: list[Any] = []

    def columns(url: str) -> dict[str, dict[str, str]]:
        urls.append(url)
        return live

    monkeypatch.setattr(cli, "analytics_columns", columns)
    monkeypatch.setattr(catalogue, "_shipped", lambda: documented)
    url = postgres_url()

    result = runner.invoke(cli.app, ["analytics", "check"], env={"DATABASE_URL_DIRECT": url})

    assert urls == [url]
    return result.exit_code, plain(result.stdout)


def test_before_the_views_exist_the_check_says_so_and_passes(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, output = check(runner, monkeypatch, Catalogue(), {})

    assert code == 0
    assert "The analytics views do not exist yet, and the catalogue lists none." in output


def test_a_catalogue_that_matches_the_views_passes(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, output = check(runner, monkeypatch, Catalogue(views=(HEADCOUNT,)), LIVE_HEADCOUNT)

    assert code == 0
    assert "ok    headcount_monthly: 3 columns" in output


def test_every_difference_is_named_and_fails_the_check(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = {
        "headcount_monthly": {"month": "date", "department": "integer", "joiners": "bigint"},
        "payroll_monthly": {"month": "date"},
    }

    code, output = check(runner, monkeypatch, Catalogue(views=(HEADCOUNT,)), live)

    assert code == 1
    assert output.splitlines() == [
        "FAIL  payroll_monthly: in the database, not in the catalogue",
        "FAIL  headcount_monthly.joiners: in the database, not in the catalogue",
        "FAIL  headcount_monthly.headcount: in the catalogue, not in the database",
        "FAIL  headcount_monthly.department: integer in the database, text in the catalogue",
    ]


def test_a_view_only_the_catalogue_lists_fails_the_check(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, output = check(runner, monkeypatch, Catalogue(views=(HEADCOUNT,)), {})

    assert code == 1
    assert "FAIL  headcount_monthly: in the catalogue, not in the database" in output


def test_the_check_needs_the_owner_url(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["analytics", "check"])

    assert result.exit_code == 2
    assert "DATABASE_URL_DIRECT: Field required" in plain(result.stderr)


@pytest.mark.parametrize(
    ("data_type", "kind"),
    [
        ("smallint", ColumnKind.NUMBER),
        ("integer", ColumnKind.NUMBER),
        ("bigint", ColumnKind.NUMBER),
        ("numeric", ColumnKind.NUMBER),
        ("double precision", ColumnKind.NUMBER),
        ("text", ColumnKind.TEXT),
        ("uuid", ColumnKind.TEXT),
        ("character varying", ColumnKind.TEXT),
        ("date", ColumnKind.DATE),
        ("timestamp with time zone", ColumnKind.DATE),
        ("boolean", ColumnKind.BOOLEAN),
    ],
)
def test_postgres_types_are_read_as_the_catalogues_kinds(data_type: str, kind: ColumnKind) -> None:
    assert catalogue.POSTGRES_KINDS[data_type] is kind


def test_a_type_the_catalogue_has_no_kind_for_is_a_difference() -> None:
    live = {"headcount_monthly": LIVE_HEADCOUNT["headcount_monthly"] | {"month": "interval"}}

    assert Catalogue(views=(HEADCOUNT,)).differences(live) == [
        "headcount_monthly.month: interval in the database, date in the catalogue"
    ]


def test_the_shipped_catalogue_is_read_once() -> None:
    assert Catalogue.load() is Catalogue.load()
    assert all(view.columns for view in Catalogue.load().views)
