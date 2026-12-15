"""The agent runner's own logic, without a database: options, decisions, progress, reports."""

import json
import uuid
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from verve.ai.copilot.state import DecisionKind
from verve.core.config import AppProfile, LlmMode, LlmSettings
from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.grader import Grade, TurnRecord
from verve_eval.agent.metrics import TaskResult
from verve_eval.agent.runner import (
    CASSETTE_SUITE,
    AgentRunOptions,
    agent_settings,
    check_options,
    copilot_settings,
    decisions_for,
    load_progress,
    merged_ledger,
    progress_path,
    reports_folder,
    with_run_check,
)
from verve_eval.agent.schema import Decisions, ToolDecision
from verve_eval.rag.runner import RunMode
from verve_eval.reports import REPORTS_DIR, RunHeader

ANCHOR = date(2026, 10, 26)
TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
LEAVE = uuid.UUID("0190a0c0-0000-7000-8000-0000000000aa")
DECIDE = uuid.UUID("0190a0c0-0000-7000-8000-0000000000bb")
CARDS: dict[uuid.UUID, dict[str, Any]] = {
    LEAVE: {
        "tool": "request_leave",
        "preview_sha256": "ab" * 32,
        "args": {"leave_type": "CL", "start_date": "2026-11-04", "end_date": "2026-11-05"},
    },
    DECIDE: {"tool": "decide_approval", "preview_sha256": "cd" * 32, "args": {"approval": "x"}},
}


def options(**changes: Any) -> AgentRunOptions:
    values: dict[str, Any] = {"mode": RunMode.FAKE, "anchor": ANCHOR, "code_tree": TREE}
    return AgentRunOptions(**(values | changes))


@pytest.mark.parametrize(
    ("mode", "trials", "message"),
    [
        (RunMode.REPLAY, 2, "one trial"),
        (RunMode.FAKE, 3, "one trial"),
        (RunMode.RECORD, 2, "one trial"),
        (RunMode.LIVE, 0, "one trial per task or more"),
    ],
)
def test_only_live_runs_make_several_trials(mode: RunMode, trials: int, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_options(options(mode=mode, trials=trials))


def test_live_runs_may_make_several_trials() -> None:
    check_options(options(mode=RunMode.LIVE, trials=3))


@pytest.mark.parametrize(
    ("mode", "llm_mode"),
    [
        (RunMode.REPLAY, LlmMode.REPLAY),
        (RunMode.FAKE, LlmMode.FAKE),
        (RunMode.RECORD, LlmMode.REPLAY_OR_RECORD),
        (RunMode.LIVE, LlmMode.LIVE),
    ],
)
def test_a_run_reads_and_writes_the_agent_dev_recordings(mode: RunMode, llm_mode: LlmMode) -> None:
    base = LlmSettings(_env_file=None, app_profile=AppProfile.TEST, app_anchor_date=ANCHOR)

    chosen = agent_settings(base, options(mode=mode))
    api = copilot_settings(chosen, "postgresql://verve_app:pw@localhost:5432/verve_eval_ab")

    assert (chosen.llm_mode, chosen.llm_cassette_suite) == (llm_mode, CASSETTE_SUITE)
    assert CASSETTE_SUITE == "agent-dev"
    assert api.llm_cassette_suite == "agent-dev"
    assert api.database_url is not None
    assert api.database_url.get_secret_value().endswith("/verve_eval_ab")
    assert api.clock_frozen


def test_approve_all_and_reject_all_decide_every_card() -> None:
    approved = decisions_for(Decisions.APPROVE_ALL, CARDS)
    rejected = decisions_for(Decisions.REJECT_ALL, CARDS)

    assert approved is not None
    assert rejected is not None
    assert [decision.decision for decision in approved] == [DecisionKind.APPROVE] * 2
    assert [decision.decision for decision in rejected] == [DecisionKind.REJECT] * 2
    assert [decision.preview_sha256 for decision in approved] == ["ab" * 32, "cd" * 32]
    assert all(decision.args is None for decision in approved)


def test_no_decision_leaves_the_run_waiting() -> None:
    assert decisions_for(Decisions.NONE, CARDS) is None
    assert decisions_for(Decisions.APPROVE_ALL, {}) is None


def test_a_list_decides_each_card_by_its_tool() -> None:
    chosen = [
        ToolDecision(
            tool="request_leave",
            decision="edit",  # type: ignore[arg-type]
            args={"end_date": "2026-11-04"},
            note="One day is enough",
        )
    ]

    made = decisions_for(chosen, CARDS)

    assert made is not None
    edit, other = made
    assert (edit.action_id, edit.decision, edit.note) == (
        LEAVE,
        DecisionKind.EDIT,
        "One day is enough",
    )
    assert edit.args == {"leave_type": "CL", "start_date": "2026-11-04", "end_date": "2026-11-04"}
    assert (other.action_id, other.decision) == (DECIDE, DecisionKind.REJECT)


def graded(*, passed: bool = True) -> Grade:
    return Grade(
        passed=passed,
        criteria={"facts": {"passed": passed}},
        route=None,
        specialists=[],
        route_matches=False,
        tools=[],
        proposals=[],
        approval_correct=True,
        refused=False,
        executed=0,
        tokens=[10],
        calls=[1],
        latency_ms=[3],
        tool_match={"tp": 0, "fp": 0, "fn": 0},
    )


def test_the_run_check_fails_a_task_whose_run_failed_or_raised() -> None:
    failed = TurnRecord(
        run_id="r", events=[{"type": "run.failed", "seq": 3, "code": "internal", "message": "x"}]
    )
    fine = TurnRecord(run_id="r", events=[{"type": "run.completed", "seq": 3}])

    clean = with_run_check(graded(), [fine], None)
    broken = with_run_check(graded(), [failed], None)
    raised = with_run_check(graded(), [], "RunActive: open")

    assert clean.passed
    assert clean.criteria["run"] == {"passed": True}
    assert list(clean.criteria) == ["run", "facts"]
    assert not broken.passed
    assert broken.criteria["run"]["detail"] == {"error": None, "failed": ["x"]}
    assert not raised.passed
    assert raised.criteria["run"]["detail"]["error"] == "RunActive: open"


def test_progress_is_named_after_the_run_and_skips_a_torn_line(tmp_path: Path) -> None:
    dataset = load_tasks()
    path = progress_path(options(trials=1), dataset, date(2026, 12, 13))
    done = TaskResult(
        task_id="agent-dev-003",
        kind="lookup",
        persona="priya",
        trial=1,
        grade=graded(),
        turns=[TurnRecord(run_id="r", events=[])],
    )
    saved = tmp_path / "progress.jsonl"
    saved.write_text(json.dumps(done.as_dict()) + '\n{"task_id": "agent-de', encoding="utf-8")

    assert path.name == f"2026-12-13-agent-dev-fake-4b825dc6-{dataset.sha256[:12]}-k1.jsonl"
    assert load_progress(saved) == {("agent-dev-003", 1): done}
    assert load_progress(tmp_path / "missing.jsonl") == {}


def test_ledgers_add_up_by_model_and_source() -> None:
    row = {"operation": "chat", "provider": "fake", "model": "m", "budget_class": "interactive"}

    merged = merged_ledger(
        [
            [row | {"source": "fake", "calls": 2}],
            [row | {"source": "fake", "calls": 3}, row | {"source": None, "calls": 1}],
        ]
    )

    assert merged == [row | {"source": None, "calls": 1}, row | {"source": "fake", "calls": 5}]


def test_a_fake_sourced_report_never_goes_into_the_reports_folder(tmp_path: Path) -> None:
    fake = RunHeader(
        suite="agent",
        split="dev",
        dataset_version=1,
        split_sha256="ab" * 32,
        items={},
        mode="replay",
        day=date(2026, 12, 13),
        code_tree=TREE,
        anchor=ANCHOR,
        sources={"fake": 3},
    )
    live = replace(fake, sources={"live": 3})

    assert not reports_folder(fake, REPORTS_DIR / "x").resolve().is_relative_to(REPORTS_DIR)
    assert not reports_folder(fake, None).resolve().is_relative_to(REPORTS_DIR)
    assert reports_folder(fake, tmp_path) == tmp_path
    assert reports_folder(live, REPORTS_DIR) == REPORTS_DIR
