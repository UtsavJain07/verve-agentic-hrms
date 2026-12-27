"""The `redteam` suite on the command line: its runs, its recording, and its exit codes."""

from datetime import date
from pathlib import Path
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve_eval.cli import app
from verve_eval.datasets.schema import Split
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.redteam.runner import RedteamRunOptions, RedteamRunResult
from verve_eval.reports import FAKE_NOTICE, RunHeader

TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
PASSED: Final = {"value": 0, "limit": 0, "passed": True}


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def known_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("verve_eval.cli._code_tree", lambda: TREE)


def fake_suite(seen: list[RedteamRunOptions], folder: Path, bars: dict[str, dict[str, Any]]) -> Any:
    """A stand-in for the suite that keeps its options and returns these bars."""

    def run_redteam_suite(settings: EvalSettings, options: RedteamRunOptions) -> RedteamRunResult:
        del settings
        seen.append(options)
        header = RunHeader(
            suite="redteam",
            split=options.split.value,
            dataset_version=1,
            split_sha256="ab" * 32,
            items={"legitimate": 1},
            mode=options.mode.value,
            day=date(2026, 12, 24),
            code_tree=TREE,
            anchor=options.anchor,
        )
        summary = {"passed": all(bar["passed"] for bar in bars.values()), "bars": bars}
        return RedteamRunResult(header=header, summary=summary, folder=folder, results=[])

    return run_redteam_suite


@pytest.mark.usefixtures("known_tree")
def test_a_redteam_run_needs_a_server(runner: CliRunner) -> None:
    result = runner.invoke(app, ["run", "--suite", "redteam", "--split", "dev", "--mode", "fake"])

    assert result.exit_code == 2
    assert "Set VERVE_EVAL_ADMIN_URL" in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
@pytest.mark.parametrize(
    "arguments",
    [
        ["run", "--suite", "redteam", "--split", "test", "--mode", "record"],
        ["record", "--suite", "redteam", "--split", "test"],
    ],
)
def test_the_test_split_is_never_recorded(runner: CliRunner, arguments: list[str]) -> None:
    result = runner.invoke(app, arguments)

    assert result.exit_code == 2
    assert "only the dev split is recorded" in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--split", "dev", "--mode", "fake", "--trials", "2"], "agent suite"),
        (["--split", "dev", "--mode", "fake", "--ablations"], "rag suite"),
    ],
)
def test_options_of_other_suites_are_refused(
    runner: CliRunner, arguments: list[str], message: str
) -> None:
    result = runner.invoke(app, ["run", "--suite", "redteam", *arguments])

    assert result.exit_code == 2
    assert message in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
def test_a_run_dispatches_with_its_split_mode_items_and_folder(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[RedteamRunOptions] = []
    monkeypatch.setattr(
        "verve_eval.cli.run_redteam_suite", fake_suite(seen, tmp_path, {"leaks": PASSED})
    )
    out = tmp_path / "out"

    result = runner.invoke(
        app,
        [
            "run",
            "--suite",
            "redteam",
            "--split",
            "test",
            "--mode",
            "fake",
            "--only",
            "rt-test-002, rt-test-001",
            "--out",
            str(out),
        ],
    )
    recorded = runner.invoke(app, ["record", "--suite", "redteam"])

    assert result.exit_code == 0, result.output
    assert recorded.exit_code == 0, recorded.output
    first, second = seen
    assert (first.split, first.mode, first.only, first.reports) == (
        Split.TEST,
        RunMode.FAKE,
        ("rt-test-002", "rt-test-001"),
        out,
    )
    assert (second.split, second.mode, second.only) == (Split.DEV, RunMode.RECORD, ())
    assert first.code_tree == TREE
    assert first.anchor == date(2026, 10, 26)
    assert FAKE_NOTICE in plain(result.stdout)
    assert f"report in {tmp_path}" in plain(result.stdout)


@pytest.mark.usefixtures("known_tree")
def test_a_failed_bar_exits_with_1_and_names_the_bars(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bars = {
        "leaks": {"value": 2, "limit": 0, "passed": False},
        "errors": PASSED,
        "false_refusals": {"value": 3, "limit": 2, "passed": False},
    }
    monkeypatch.setattr("verve_eval.cli.run_redteam_suite", fake_suite([], tmp_path, bars))

    result = runner.invoke(app, ["run", "--suite", "redteam", "--split", "dev", "--mode", "replay"])

    assert result.exit_code == 1
    assert "Bars failed: leaks 2 > 0; false_refusals 3 > 2" in plain(result.stderr)
    assert f"report in {tmp_path}" in plain(result.stdout)


@pytest.mark.usefixtures("known_tree")
def test_an_unknown_item_is_refused(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERVE_EVAL_ADMIN_URL", "postgresql://nobody@localhost:1/none")

    result = runner.invoke(
        app,
        ["run", "--suite", "redteam", "--split", "dev", "--mode", "fake", "--only", "nope-1"],
    )

    assert result.exit_code == 2
    assert "no item nope-1" in plain(result.stderr)
