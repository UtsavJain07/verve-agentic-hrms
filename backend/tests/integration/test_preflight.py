"""`verve db preflight` against a real server, on a database made for each test."""

import pytest
from alembic.util import CommandError
from typer.testing import CliRunner

from testkit.cli import plain
from testkit.databases import Database
from verve import cli
from verve.ops import preflight
from verve.ops.preflight import run_preflight

SERVER_CHECKS = ["server version", "uuidv7()", "pgvector", "btree_gist"]


def names(report: preflight.PreflightReport) -> list[str]:
    return [check.name for check in report.checks]


def fail_to_migrate(_url: str) -> None:
    raise CommandError("Can't locate revision identified by '9999'")


@pytest.mark.usefixtures("restore_role_passwords")
def test_a_server_with_everything_passes(fresh_database: Database) -> None:
    report = run_preflight(fresh_database.admin_url)

    assert names(report) == [*SERVER_CHECKS, "bootstrap", "migrations", "app readiness"]
    assert report.ok, report.checks
    assert report.checks[0].detail.startswith("PostgreSQL 18")
    assert "@" not in " ".join(check.detail for check in report.checks)


def test_an_old_server_stops_before_the_rehearsal(
    admin_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preflight, "MIN_SERVER_VERSION_NUM", 990_000)

    report = run_preflight(admin_url)

    assert names(report) == SERVER_CHECKS
    assert not report.ok
    assert not report.checks[0].ok


@pytest.mark.usefixtures("restore_role_passwords")
def test_a_failing_step_ends_the_rehearsal(
    fresh_database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preflight, "run_migrations", fail_to_migrate)

    report = run_preflight(fresh_database.admin_url)

    assert names(report)[-2:] == ["bootstrap", "migrations"]
    assert report.checks[-1].detail == "CommandError: Can't locate revision identified by '9999'"
    assert not report.ok


@pytest.mark.usefixtures("restore_role_passwords")
def test_the_app_must_see_the_latest_migration(
    fresh_database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preflight, "head_revision", lambda: "0002")

    report = run_preflight(fresh_database.admin_url)

    assert names(report)[-1] == "app readiness"
    assert report.checks[-1].detail == "PreflightError: migrations check: migrations pending"
    assert not report.ok


@pytest.mark.usefixtures("restore_role_passwords")
def test_cli_preflight(fresh_database: Database) -> None:
    result = CliRunner().invoke(
        cli.app,
        ["db", "preflight", "--url-env", "VERVE_TEST_PREFLIGHT_URL"],
        env={"VERVE_TEST_PREFLIGHT_URL": fresh_database.admin_url},
    )

    assert result.exit_code == 0, result.output
    lines = plain(result.stdout).splitlines()
    assert len(lines) == 7
    assert all(line.startswith("ok  ") for line in lines)
    assert fresh_database.admin_url not in plain(result.output)
