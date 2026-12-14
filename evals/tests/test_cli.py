"""The `verve-eval` command line."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve_eval.cli import DEFAULT_ANCHOR, app

TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def known_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("verve_eval.cli._code_tree", lambda: TREE)


def test_info_shows_the_anchor_date_and_the_suites(runner: CliRunner) -> None:
    result = runner.invoke(app, ["info"])

    assert result.exit_code == 0, result.output
    assert plain(result.stdout) == (
        "Anchor date: 2026-10-26\n"
        "Eval suites:\n"
        "  rag: questions on the policy library (splits dev and test)\n"
    )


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


@pytest.mark.usefixtures("known_tree")
def test_a_run_needs_a_server_for_its_database(runner: CliRunner) -> None:
    result = runner.invoke(app, ["run", "--split", "dev", "--mode", "fake"])

    assert result.exit_code == 2
    assert "Set VERVE_EVAL_ADMIN_URL" in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
def test_a_recording_needs_a_server_too(runner: CliRunner) -> None:
    result = runner.invoke(app, ["record"])

    assert result.exit_code == 2
    assert "Set VERVE_EVAL_ADMIN_URL" in plain(result.stderr)


def test_a_run_refuses_an_unknown_mode(runner: CliRunner) -> None:
    result = runner.invoke(app, ["run", "--split", "dev", "--mode", "guess"])

    assert result.exit_code == 2
    assert "guess" in plain(result.stderr)


def test_calibration_never_reads_the_test_split(runner: CliRunner) -> None:
    result = runner.invoke(app, ["calibrate", "--mode", "fake", "--split", "test"])

    assert result.exit_code == 2
    assert plain(result.stderr) == (
        "Calibration tunes on the dev split only; the test split is never read.\n"
    )


def test_calibration_runs_only_on_recordings_or_the_fake_provider(runner: CliRunner) -> None:
    result = runner.invoke(app, ["calibrate", "--mode", "live"])

    assert result.exit_code == 2
    assert "live" in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
def test_calibration_needs_a_server_too(runner: CliRunner, tmp_path: Path) -> None:
    calibration = tmp_path / "calibration.yaml"

    result = runner.invoke(app, ["calibrate", "--mode", "fake", "--file", str(calibration)])

    assert result.exit_code == 2
    assert "Set VERVE_EVAL_ADMIN_URL" in plain(result.stderr)
    assert not calibration.exists()


def test_the_cassettes_commands_are_listed(runner: CliRunner) -> None:
    result = runner.invoke(app, ["cassettes", "--help"])

    assert result.exit_code == 0, result.output
    assert "tidy" in plain(result.stdout)
