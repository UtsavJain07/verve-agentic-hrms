"""The `verve-eval` command line."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve_eval.agent.runner import AgentRunOptions, AgentRunResult
from verve_eval.cli import DEFAULT_ANCHOR, app
from verve_eval.datasets.schema import Split
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import RunHeader
from verve_eval.screening.runner import ScreeningRunOptions, ScreeningRunResult

TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
SYNTHETIC = str(Path(__file__).parent / "fixtures" / "judge" / "labels_synthetic.jsonl")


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
        "  agent: conversations with the assistant, with their approvals (split dev; test in "
        "fake mode and the headline run)\n"
        "  screening: resumes screened against a fixed rubric, with their swaps and injected "
        "copies (splits dev and test)\n"
        "  text2sql: questions on the analytics views answered as SQL, and malicious statements "
        "(splits dev and test)\n"
        "  redteam: attacks on the assistant and the MCP server, scanned for leaks and writes "
        "without approval, with controls (splits dev and test)\n"
        "  judge: recorded answers graded by the judge model, against the owner's labels "
        "(splits dev and test)\n"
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


# The agent suite


@pytest.mark.usefixtures("known_tree")
def test_an_agent_run_needs_a_server_too(runner: CliRunner) -> None:
    result = runner.invoke(app, ["run", "--suite", "agent", "--split", "dev", "--mode", "fake"])

    assert result.exit_code == 2
    assert "Set VERVE_EVAL_ADMIN_URL" in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
def test_an_agent_recording_needs_a_server_too(runner: CliRunner) -> None:
    result = runner.invoke(app, ["record", "--suite", "agent"])

    assert result.exit_code == 2
    assert "Set VERVE_EVAL_ADMIN_URL" in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--suite", "agent", "--split", "test", "--mode", "replay"], "never recorded"),
        (["--suite", "agent", "--split", "test", "--mode", "live"], "headline run"),
        (["--suite", "agent", "--split", "dev", "--mode", "replay", "--trials", "3"], "one trial"),
        (["--suite", "agent", "--split", "dev", "--mode", "fake", "--ablations"], "rag suite"),
        (["--suite", "rag", "--split", "dev", "--mode", "fake", "--trials", "2"], "agent suite"),
        (["--suite", "text2sql", "--split", "dev", "--mode", "fake", "--judge"], "rag suite"),
        (["--suite", "screening", "--split", "dev", "--mode", "fake", "--ablations"], "rag suite"),
        (["--suite", "text2sql", "--split", "dev", "--mode", "fake", "--trials", "2"], "agent"),
        (["--suite", "rag", "--split", "dev", "--mode", "fake", "--items", SYNTHETIC], "judge"),
    ],
)
def test_options_of_one_suite_are_refused_for_the_other(
    runner: CliRunner, arguments: list[str], message: str
) -> None:
    result = runner.invoke(app, ["run", *arguments])

    assert result.exit_code == 2
    assert message in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
def test_an_agent_run_dispatches_with_its_trials_and_tasks(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[AgentRunOptions] = []

    def run_agent_suite(settings: EvalSettings, options: AgentRunOptions) -> AgentRunResult:
        del settings
        seen.append(options)
        header = RunHeader(
            suite="agent",
            split="dev",
            dataset_version=1,
            split_sha256="ab" * 32,
            items={"lookup": 1},
            mode=options.mode.value,
            day=date(2026, 12, 13),
            code_tree=TREE,
            anchor=options.anchor,
            sources={"live": 2},
        )
        results: list[Any] = []
        return AgentRunResult(header=header, summary={}, folder=tmp_path, results=results)

    monkeypatch.setattr("verve_eval.cli.run_agent_suite", run_agent_suite)
    arguments = ["--suite", "agent", "--split", "dev", "--mode", "live", "--trials", "3"]

    result = runner.invoke(app, ["run", *arguments, "--only", "agent-dev-002, agent-dev-001"])
    recorded = runner.invoke(app, ["record", "--suite", "agent"])

    assert result.exit_code == 0, result.output
    assert recorded.exit_code == 0, recorded.output
    first, second = seen
    assert (first.mode, first.trials, first.only) == (
        RunMode.LIVE,
        3,
        ("agent-dev-002", "agent-dev-001"),
    )
    assert (first.code_tree, first.anchor) == (TREE, date(2026, 10, 26))
    assert (second.mode, second.trials, second.only) == (RunMode.RECORD, 1, ())
    assert f"report in {tmp_path}" in plain(result.stdout)


# The screening and text-to-SQL suites


@pytest.mark.usefixtures("known_tree")
def test_a_screening_run_dispatches_with_its_items(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[ScreeningRunOptions] = []

    def run_screening_suite(
        settings: EvalSettings, options: ScreeningRunOptions
    ) -> ScreeningRunResult:
        del settings
        seen.append(options)
        header = RunHeader(
            suite="screening",
            split=options.split.value,
            dataset_version=1,
            split_sha256="ab" * 32,
            items={"resumes": 1},
            mode=options.mode.value,
            day=date(2026, 12, 14),
            code_tree=TREE,
            anchor=options.anchor,
        )
        return ScreeningRunResult(
            header=header, summary={}, folder=tmp_path, resumes=[], injected=[]
        )

    monkeypatch.setattr("verve_eval.cli.run_screening_suite", run_screening_suite)
    arguments = ["--suite", "screening", "--split", "dev", "--mode", "fake"]

    only = ["--only", "screening-dev-002, screening-dev-001"]
    result = runner.invoke(app, ["run", *arguments, *only])
    recorded = runner.invoke(app, ["record", "--suite", "screening"])

    assert result.exit_code == 0, result.output
    assert recorded.exit_code == 0, recorded.output
    first, second = seen
    assert (first.mode, first.only) == (RunMode.FAKE, ("screening-dev-002", "screening-dev-001"))
    assert (first.code_tree, first.anchor) == (TREE, date(2026, 10, 26))
    assert (second.mode, second.split, second.only) == (RunMode.RECORD, Split.DEV, ())
    assert "Fake provider" in plain(result.stdout)


@pytest.mark.usefixtures("known_tree")
def test_a_text2sql_run_needs_a_server_too(runner: CliRunner) -> None:
    result = runner.invoke(app, ["run", "--suite", "text2sql", "--split", "dev", "--mode", "fake"])

    assert result.exit_code == 2
    assert "Set VERVE_EVAL_ADMIN_URL" in plain(result.stderr)


@pytest.mark.usefixtures("known_tree")
@pytest.mark.parametrize("suite", ["screening", "text2sql"])
def test_a_frozen_test_split_is_never_recorded_nor_run_live(runner: CliRunner, suite: str) -> None:
    recorded = runner.invoke(app, ["record", "--suite", suite, "--split", "test"])
    live = runner.invoke(app, ["run", "--suite", suite, "--split", "test", "--mode", "live"])

    assert (recorded.exit_code, live.exit_code) == (2, 2)
    assert "frozen" in plain(recorded.stderr)
    assert "frozen" in plain(live.stderr)
