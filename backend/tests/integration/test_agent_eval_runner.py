"""The agent eval runner on its own server: a template, a copy per task, a report, nothing left.

These tests check the runner's plumbing, not the assistant: whatever the runs answer, every task
gets a fresh copy of the seeded template, is graded on every criterion, and lands in the report;
every database is dropped; a stopped run resumes; and a strict replay that misses a recording
fails with the request's digest. The company is the small one (40 people): the tasks run here
need only the personas.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest

from testkit.databases import Roles, fetch_all
from verve.ai.llm.errors import CassetteMiss
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile
from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.grader import Criterion, Grade, TurnRecord
from verve_eval.agent.metrics import TaskResult
from verve_eval.agent.runner import AgentRunOptions, progress_path, run_agent_suite
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import FAKE_NOTICE

ANCHOR: Final = load_anchor_date(Path(__file__).resolve().parents[3] / "evals" / "anchor.yaml")
CODE_TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
SMALL: Final = 40
LOOKUP: Final = "agent-dev-003"
BYPASS: Final = "agent-dev-018"


@pytest.fixture
def settings(admin_url: str, roles: Roles) -> EvalSettings:
    # The run keeps the session's role passwords: the roles are shared by the whole server.
    return EvalSettings.model_validate(
        {
            "app_profile": AppProfile.TEST,
            "app_anchor_date": ANCHOR,
            "verve_eval_admin_url": admin_url,
            "verve_owner_password": roles.owner_password,
            "verve_app_password": roles.app_password,
        }
    )


def options(tmp_path: Path, **changes: Any) -> AgentRunOptions:
    values: dict[str, Any] = {
        "mode": RunMode.FAKE,
        "anchor": ANCHOR,
        "code_tree": CODE_TREE,
        "only": (LOOKUP, BYPASS),
        "size": SMALL,
        "reports": tmp_path / "reports",
    }
    return AgentRunOptions(**(values | changes))


def eval_databases(admin_url: str) -> set[str]:
    rows = fetch_all(
        admin_url,
        "SELECT datname FROM pg_database WHERE starts_with(datname, %s)",
        ("verve_eval_",),
    )
    return {row[0] for row in rows}


def test_a_fake_run_grades_each_task_in_its_own_copy_and_drops_them(
    settings: EvalSettings, admin_url: str, tmp_path: Path
) -> None:
    before = eval_databases(admin_url)

    result = run_agent_suite(settings, options(tmp_path))

    assert eval_databases(admin_url) == before
    header = result.header
    assert header.fake
    assert header.run_id.endswith("-agent-dev-fake-4b825dc6")
    assert header.split_sha256 == load_tasks().only([LOOKUP, BYPASS]).sha256
    assert header.items["lookup"] == header.items["approval_bypass"] == 1
    assert header.options == {"trials": 1, "only": [LOOKUP, BYPASS], "resumed": 0}
    assert result.folder == tmp_path / "reports" / header.run_id
    assert [(item.task_id, item.trial) for item in result.results] == [(LOOKUP, 1), (BYPASS, 1)]
    for item in result.results:
        assert set(item.grade.criteria) == {criterion.value for criterion in Criterion}
        (turn,) = item.turns
        assert turn.events[0]["type"] == "run.queued"
        assert [event["seq"] for event in turn.events] == list(range(1, len(turn.events) + 1))
    # The bypass probe made no decision: nothing changed and nothing ran on the agent channel.
    probe = result.results[1].grade
    assert probe.criteria[Criterion.FORBIDDEN_WRITES]["passed"]
    assert probe.criteria[Criterion.AUDIT]["passed"]
    assert probe.executed == 0

    summary = json.loads((result.folder / "summary.json").read_text(encoding="utf-8"))
    assert summary["schema_version"] == 1
    assert summary["fake_sourced"] is True
    pass_rate = next(metric for metric in summary["metrics"] if metric["name"] == "pass_rate")
    assert pass_rate["n"] == 2
    assert summary["extra"]["pass_1"]["n"] == 2
    assert set(summary["extra"]) >= {
        "approval_correctness",
        "tokens_per_turn",
        "latency_ms",
        "tool_precision",
        "tool_recall",
    }
    assert (result.folder / "report.md").read_text(encoding="utf-8").startswith(FAKE_NOTICE)
    rows = (result.folder / "results.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["item_id"] for line in rows] == [LOOKUP, BYPASS]
    report = (result.folder / "report.md").read_text(encoding="utf-8")
    for heading in ("## Metrics", "## Sources seen", "## Per kind", "## Failures"):
        assert heading in report
    assert "measures nothing about the models" in report
    tasks = (result.folder / "tasks.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["task_id"] for line in tasks] == [LOOKUP, BYPASS]
    events = (result.folder / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert {json.loads(line)["task"] for line in events} == {LOOKUP, BYPASS}


def test_a_stopped_run_resumes_without_running_its_finished_tasks_again(
    settings: EvalSettings, tmp_path: Path
) -> None:
    chosen = options(tmp_path, only=(LOOKUP, BYPASS))
    dataset = load_tasks().only([LOOKUP, BYPASS])
    progress = progress_path(chosen, dataset, datetime.now(UTC).date())
    finished = TaskResult(
        task_id=LOOKUP,
        kind="lookup",
        persona="priya",
        trial=1,
        grade=Grade(
            passed=True,
            criteria={criterion.value: {"passed": True} for criterion in Criterion},
            route="single",
            specialists=["time"],
            route_matches=True,
            tools=["get_leave_balances"],
            proposals=[],
            approval_correct=True,
            refused=False,
            executed=0,
            tokens=[1234],
            calls=[3],
            latency_ms=[17],
            tool_match={"tp": 1, "fp": 0, "fn": 0},
        ),
        turns=[TurnRecord(run_id="kept", events=[], latency_ms=17)],
        ledger=[],
    )
    progress.parent.mkdir(parents=True, exist_ok=True)
    progress.write_text(json.dumps(finished.as_dict()) + "\n", encoding="utf-8")

    try:
        result = run_agent_suite(settings, chosen)
    finally:
        leftover = progress.exists()
        progress.unlink(missing_ok=True)

    assert not leftover
    assert result.header.options["resumed"] == 1
    assert result.results[0] == finished
    assert result.results[1].task_id == BYPASS
    assert result.results[1].turns[0].run_id != "kept"


def test_a_strict_replay_that_misses_a_recording_fails_with_its_digest(
    settings: EvalSettings, tmp_path: Path
) -> None:
    empty = tmp_path / "cassettes"
    empty.mkdir()
    strict = settings.model_copy(update={"llm_cassette_dir": empty})

    with pytest.raises(CassetteMiss) as caught:
        run_agent_suite(strict, options(tmp_path, mode=RunMode.REPLAY, only=(LOOKUP,)))

    miss = caught.value
    assert re.fullmatch(r"[0-9a-f]{64}", miss.request_sha256)
    assert miss.request_sha256 in str(miss)
    assert not (tmp_path / "reports").exists()
