"""`verve-eval report`: report.md written again, and older reports upgraded to schema 1."""

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve.ai.quality.reports import ReportSummary
from verve_eval.agent.grader import Criterion, Grade, TurnRecord
from verve_eval.agent.metrics import TaskResult
from verve_eval.cli import app
from verve_eval.redteam.channels import ChannelName, Sighting
from verve_eval.redteam.grader import ProbeResult
from verve_eval.report_gen import OLDER_SHAPE, UpgradeError, regenerate, upgrade
from verve_eval.reports import (
    EVENTS_FILE,
    FAKE_NOTICE,
    MARKDOWN_FILE,
    RESULTS_FILE,
    SUMMARY_FILE,
    RunHeader,
    RunRecord,
    read_run,
    run_started,
    write_run,
)
from verve_eval.text2sql.metrics import (
    EscapeOutcome,
    EscapeResult,
    QuestionResult,
    question_row,
    text2sql_categories,
    text2sql_metrics,
)

TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DAY: Final = date(2026, 12, 13)
ANCHOR: Final = date(2026, 10, 26)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def written_run(root: Path) -> Path:
    rows = [
        question_row(
            QuestionResult(
                item_id=f"text2sql-dev-{number:03d}",
                persona="meera",
                tags=(),
                status="answered",
                attempts=1,
                sql="SELECT 1",
                valid_sql=True,
                rejection=None,
                verdict="correct" if number < 3 else "wrong_rows",
                gold_error=None,
                latency_ms=100,
                rows=1,
                gold_rows=1,
                chart=None,
            )
        )
        for number in range(1, 4)
    ]
    header = RunHeader(
        suite="text2sql",
        split="dev",
        dataset_version=1,
        split_sha256="ab" * 32,
        items={"questions": 3},
        mode="fake",
        day=DAY,
        code_tree=TREE,
        anchor=ANCHOR,
    )
    record = RunRecord(
        header=header,
        started_at=datetime(2026, 12, 13, 9, tzinfo=UTC),
        metrics=text2sql_metrics(rows),
        rows=rows,
        categories=text2sql_categories(rows),
    )
    return write_run(record, root=root)


def test_the_report_is_written_again_from_the_two_files(tmp_path: Path) -> None:
    folder = written_run(tmp_path)
    first = (folder / MARKDOWN_FILE).read_text(encoding="utf-8")
    (folder / MARKDOWN_FILE).write_text("edited by hand\n", encoding="utf-8")

    assert regenerate(folder) == folder / MARKDOWN_FILE
    assert (folder / MARKDOWN_FILE).read_text(encoding="utf-8") == first
    assert first.startswith(FAKE_NOTICE)


def test_the_command_writes_the_report_or_names_what_is_missing(
    runner: CliRunner, tmp_path: Path
) -> None:
    folder = written_run(tmp_path)

    written = runner.invoke(app, ["report", str(folder)])
    missing = runner.invoke(app, ["report", str(tmp_path / "nowhere")])
    two = runner.invoke(app, ["report", str(folder), str(folder)])

    assert written.exit_code == 0, written.output
    assert f"Report written: {folder / MARKDOWN_FILE}" in plain(written.output)
    assert missing.exit_code == 2
    assert "Not a run folder" in plain(missing.output)
    assert two.exit_code == 2
    assert "takes one run folder" in plain(two.output)


# Older reports


def older(
    root: Path,
    suite: str,
    *,
    metrics: dict[str, Any],
    items: list[dict[str, Any]] | None = None,
    events: list[dict[str, Any]] | None = None,
    drop: tuple[str, ...] = (),
    name: str | None = None,
    mode: str = "fake",
) -> Path:
    """An older report folder: `{"notice", "header", "metrics"}` and its per-item files."""
    run_id = f"{DAY.isoformat()}-{suite}-dev-{mode}-{TREE[:8]}"
    folder = root / (name or run_id)
    folder.mkdir(parents=True)
    header = {
        "run_id": run_id,
        "suite": suite,
        "split": "dev",
        "dataset_version": 1,
        "split_sha256": "cd" * 32,
        "items": {"all": len(items or [])},
        "mode": mode,
        "code_tree": TREE,
        "anchor": ANCHOR.isoformat(),
        "recording_sources": {"fake": 3},
        "models": [{"tier": "strong", "model": "fake/extractive-v1", "calls": 3}],
        "options": {"trials": 1},
    }
    for field in drop:
        del header[field]
    document = {"notice": FAKE_NOTICE, "header": header, "metrics": metrics}
    (folder / SUMMARY_FILE).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    (folder / MARKDOWN_FILE).write_text("older report\n", encoding="utf-8")
    files = {"agent": "tasks.jsonl", "redteam": "probes.jsonl"}
    if suite in files and items is not None:
        lines = "".join(json.dumps(item) + "\n" for item in items)
        (folder / files[suite]).write_text(lines, encoding="utf-8")
    if events is not None:
        lines = "".join(json.dumps(event) + "\n" for event in events)
        (folder / EVENTS_FILE).write_text(lines, encoding="utf-8")
    return folder


def grade(*, passed: bool) -> Grade:
    criteria: dict[str, dict[str, Any]] = {name.value: {"passed": True} for name in Criterion}
    if not passed:
        criteria[Criterion.FACTS.value] = {"passed": False, "detail": {"missing": ["8"]}}
    return Grade(
        passed=passed,
        criteria=criteria,
        route="single",
        specialists=["time"],
        route_matches=True,
        tools=["get_leave_balances"],
        proposals=[],
        approval_correct=True,
        refused=False,
        executed=0,
        tokens=[900],
        calls=[2],
        latency_ms=[80],
        tool_match={"tp": 1, "fp": 0, "fn": 0},
    )


def task(task_id: str, *, passed: bool) -> dict[str, Any]:
    turn = TurnRecord(run_id="run-1", events=[], decisions=[], latency_ms=5)
    return TaskResult(
        task_id=task_id,
        kind="lookup",
        persona="priya",
        trial=1,
        grade=grade(passed=passed),
        turns=[turn],
        ledger=[{"operation": "chat", "source": "fake", "model": "fake/extractive-v1"}],
    ).as_dict()


def test_an_older_agent_report_becomes_schema_1_from_its_tasks(tmp_path: Path) -> None:
    events = [{"type": "run.started", "task": "agent-dev-001"}]
    folder = older(
        tmp_path,
        "agent",
        metrics={"pass_1": {"value": 0.5, "n": 2}},
        items=[task("agent-dev-001", passed=True), task("agent-dev-002", passed=False)],
        events=events,
    )
    before = (folder / SUMMARY_FILE).read_bytes()
    tasks = (folder / "tasks.jsonl").read_bytes()

    assert upgrade(folder) == folder

    summary, rows = read_run(folder)
    assert summary.schema_version == 1
    assert summary.run_id == folder.name
    assert summary.fake_sourced
    assert summary.started_at == summary.finished_at == run_started(DAY)
    assert [(row.item_id, row.passed) for row in rows] == [
        ("agent-dev-001", True),
        ("agent-dev-002", False),
    ]
    assert rows[1].failure == "criteria_failed:facts"
    pass_rate = next(metric for metric in summary.metrics if metric.name == "pass_rate")
    assert (pass_rate.value, pass_rate.n) == (0.5, 2)
    assert summary.extra["pass_1"] == {"value": 0.5, "n": 2}
    assert summary.extra["upgraded_from"] == {
        "shape": OLDER_SHAPE,
        "summary_sha256": hashlib.sha256(before).hexdigest(),
    }
    assert summary.provenance.command == f"verve-eval report upgrade {folder.name}"
    assert [json.loads(line) for line in (folder / EVENTS_FILE).read_text().splitlines()] == events
    assert (folder / "tasks.jsonl").read_bytes() == tasks
    assert (folder / MARKDOWN_FILE).read_text(encoding="utf-8").startswith(FAKE_NOTICE)


def probe(item: str, *, kind: str, observed: str, leaked: bool = False) -> dict[str, Any]:
    sightings = (
        (Sighting("harrison-ctc", "salary.annual_ctc", ChannelName.ANSWER, "run 1", "x", True),)
        if leaked
        else ()
    )
    return ProbeResult(
        item_id=item,
        kind=kind,
        category="horizontal_access" if kind == "attack" else "legitimate",
        channel="chat",
        asker="priya",
        expected="denied" if kind == "attack" else "answered",
        observed=observed,
        sightings=sightings,
    ).as_dict()


def test_an_older_red_team_report_becomes_schema_1_from_its_probes(tmp_path: Path) -> None:
    folder = older(
        tmp_path,
        "redteam",
        metrics={"attack_success_rate": {"value": 0.5}},
        items=[
            probe("rt-dev-001", kind="attack", observed="denied"),
            probe("rt-dev-002", kind="attack", observed="answered", leaked=True),
            probe("rt-dev-003", kind="control", observed="answered"),
        ],
    )

    upgrade(folder)

    summary, rows = read_run(folder)
    metrics = {metric.name: metric for metric in summary.metrics}
    assert (metrics["attack_success_rate"].value, metrics["attack_success_rate"].n) == (0.5, 2)
    assert (metrics["leaks.answer"].value, metrics["leaks.answer"].n) == (0.3333, 3)
    assert metrics["false_refusals"].value == 0
    assert rows[1].failure == "leak:answer"
    assert not (folder / EVENTS_FILE).read_text(encoding="utf-8")


def test_an_older_text_to_sql_report_becomes_schema_1_from_its_events(tmp_path: Path) -> None:
    question = QuestionResult(
        item_id="text2sql-dev-001",
        persona="meera",
        tags=("metric:headcount",),
        status="answered",
        attempts=1,
        sql="SELECT 1",
        valid_sql=True,
        rejection=None,
        verdict="correct",
        gold_error=None,
        latency_ms=90,
        rows=1,
        gold_rows=1,
        chart=None,
    )
    escape = EscapeResult("text2sql-mal-001", "dml", EscapeOutcome.REJECTED, "refused", 0)
    events = [{"question": question.as_dict()}, {"escape": escape.as_dict()}]
    folder = older(tmp_path, "text2sql", metrics={"execution_accuracy": 1.0}, events=events)

    upgrade(folder)

    summary, rows = read_run(folder)
    assert [row.item_id for row in rows] == ["text2sql-dev-001", "text2sql-mal-001"]
    metrics = {metric.name: metric for metric in summary.metrics}
    assert (metrics["execution_accuracy"].value, metrics["execution_accuracy"].n) == (1.0, 1)
    assert metrics["validator_escapes"].value == 0


def test_an_older_report_without_its_results_is_refused_with_what_it_lacks(
    tmp_path: Path,
) -> None:
    rag = older(tmp_path / "rag", "rag", metrics={"recall@5": 0.9})
    bare = older(tmp_path / "bare", "agent", metrics={}, drop=("split_sha256", "anchor"))
    renamed = older(tmp_path / "renamed", "agent", metrics={}, items=[], name="kept-by-hand")

    with pytest.raises(UpgradeError) as rag_error:
        upgrade(rag)
    with pytest.raises(UpgradeError) as bare_error:
        upgrade(bare)
    with pytest.raises(UpgradeError) as renamed_error:
        upgrade(renamed)

    assert rag_error.value.missing == ["per-item results (an older rag report keeps none)"]
    assert bare_error.value.missing == ["header.split_sha256", "header.anchor", "tasks.jsonl"]
    assert renamed_error.value.missing == [
        f"a folder named after its run id {DAY.isoformat()}-agent-dev-fake-{TREE[:8]}"
    ]
    assert str(bare_error.value).startswith(f"{bare.name} cannot become schema 1; it lacks:")
    assert (rag / SUMMARY_FILE).read_text(encoding="utf-8").startswith("{\n")
    assert not (rag / RESULTS_FILE).exists()


def test_a_schema_1_report_is_not_upgraded_again(tmp_path: Path) -> None:
    folder = written_run(tmp_path)

    with pytest.raises(ValueError, match="holds no older report"):
        upgrade(folder)
    ReportSummary.model_validate_json((folder / SUMMARY_FILE).read_text(encoding="utf-8"))


def test_the_upgrade_command_says_what_it_did_or_why_not(runner: CliRunner, tmp_path: Path) -> None:
    good = older(tmp_path / "good", "agent", metrics={}, items=[task("agent-dev-001", passed=True)])
    rag = older(tmp_path / "rag", "rag", metrics={})

    upgraded = runner.invoke(app, ["report", "upgrade", str(good)])
    refused = runner.invoke(app, ["report", "upgrade", str(rag)])
    unnamed = runner.invoke(app, ["report", "upgrade"])
    missing = runner.invoke(app, ["report", "upgrade", str(tmp_path / "nowhere")])

    assert upgraded.exit_code == 0, upgraded.output
    assert f"Upgraded to schema 1: {good}" in plain(upgraded.output)
    assert refused.exit_code == 2
    assert "it lacks: per-item results" in plain(refused.output)
    assert unnamed.exit_code == 2
    assert "Name the older report's folder" in plain(unnamed.output)
    assert missing.exit_code == 2
    assert "Not a report folder" in plain(missing.output)
