"""The `verve-eval` command line."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve_eval.cli import DEFAULT_ANCHOR, app


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_info_shows_the_anchor_date(runner: CliRunner) -> None:
    result = runner.invoke(app, ["info"])

    assert result.exit_code == 0, result.output
    assert plain(result.stdout) == "Anchor date: 2026-10-26\nNo eval suites are registered yet.\n"


def test_the_default_anchor_is_the_repository_file() -> None:
    assert DEFAULT_ANCHOR.name == "anchor.yaml"
    assert DEFAULT_ANCHOR.parent.name == "evals"
    assert DEFAULT_ANCHOR.is_file()


def test_info_reads_another_anchor_file(runner: CliRunner, tmp_path: Path) -> None:
    anchor = tmp_path / "anchor.yaml"
    anchor.write_text("anchor_date: 2027-03-01\n", encoding="utf-8")

    result = runner.invoke(app, ["info", "--anchor", str(anchor)])

    assert result.exit_code == 0, result.output
    assert plain(result.stdout).startswith("Anchor date: 2027-03-01\n")


def test_info_explains_an_invalid_anchor_file(runner: CliRunner, tmp_path: Path) -> None:
    anchor = tmp_path / "anchor.yaml"
    anchor.write_text("anchor_date: soon\n", encoding="utf-8")

    result = runner.invoke(app, ["info", "--anchor", str(anchor)])

    assert result.exit_code == 2
    assert "Invalid anchor file" in plain(result.stderr)


def test_info_refuses_a_missing_anchor_file(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(app, ["info", "--anchor", str(tmp_path / "missing.yaml")])

    assert result.exit_code == 2
    assert "does not exist" in plain(result.stderr)
