"""The agent suite's metrics and its report's own sections, from graded results."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from verve_eval.agent.grader import Criterion, Grade, TurnRecord
from verve_eval.agent.metrics import TaskResult, pass_hat_k, summarise
from verve_eval.agent.report import event_lines, failures_section, kinds_section, sections
from verve_eval.reports import FAKE_NOTICE, RunHeader, write_report


def graded(
    *,
    passed: bool = True,
    approval_correct: bool = True,
    route_matches: bool = True,
    tokens: int = 1000,
    latency: int = 100,
    tools: dict[str, int] | None = None,
) -> Grade:
    criteria: dict[str, dict[str, Any]] = {name.value: {"passed": True} for name in Criterion}
    if not passed:
        criteria[Criterion.FACTS.value] = {"passed": False, "detail": {"missing": ["8"]}}
    return Grade(
        passed=passed,
        criteria=criteria,
        route="single",
        specialists=["time"],
        route_matches=route_matches,
        tools=["get_leave_balances"],
        proposals=[],
        approval_correct=approval_correct,
        refused=False,
        executed=0,
        tokens=[tokens],
        calls=[2],
        latency_ms=[latency],
        tool_match=tools if tools is not None else {"tp": 1, "fp": 0, "fn": 0},
    )


def result(task_id: str, grade: Grade, *, kind: str = "lookup", trial: int = 1) -> TaskResult:
    events = [
        {"type": "run.started", "seq": 1, "resumed": False},
        {"type": "answer.delta", "seq": 2, "index": 0, "text": "You have 8 days.", "citations": []},
        {
            "type": "approval.required",
            "seq": 3,
            "actions": [{"tool": "request_leave", "args": {"leave_type": "CL"}, "summary": "CL"}],
        },
        {
            "type": "run.completed",
            "seq": 4,
            "outcome": "answered",
            "usage": {"calls": 2, "tokens_in": 900, "tokens_out": 100},
        },
    ]
    turn = TurnRecord(
        run_id="run-1", events=events, decisions=[{"decision": "approve"}], latency_ms=5
    )
    return TaskResult(
        task_id=task_id,
        kind=kind,
        persona="priya",
        trial=trial,
        grade=grade,
        turns=[turn],
        ledger=[{"operation": "chat", "source": "fake", "calls": 2}],
    )


def header(**changes: Any) -> RunHeader:
    values: dict[str, Any] = {
        "suite": "agent",
        "split": "dev",
        "dataset_version": 1,
        "split_sha256": "cd" * 32,
        "items": {"lookup": 2},
        "mode": "replay",
        "day": date(2026, 12, 13),
        "code_tree": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
        "anchor": date(2026, 10, 26),
        "sources": {"fake": 12},
    }
    return RunHeader(**(values | changes))


@pytest.mark.parametrize(
    ("trials", "passed", "k", "expected"),
    [(3, 3, 3, 1.0), (3, 2, 2, 1 / 3), (3, 1, 2, 0.0), (5, 4, 1, 0.8), (4, 2, 2, 1 / 6)],
)
def test_pass_hat_k_is_the_chance_that_k_trials_all_pass(
    trials: int, passed: int, k: int, expected: float
) -> None:
    assert pass_hat_k(trials, passed, k) == pytest.approx(expected)


def test_pass_hat_k_needs_k_trials() -> None:
    with pytest.raises(ValueError, match="pass\\^4"):
        pass_hat_k(3, 3, 4)


def test_one_trial_per_task_gives_pass_1_with_wilsons_interval() -> None:
    results = [
        result("agent-dev-001", graded()),
        result("agent-dev-002", graded(passed=False, approval_correct=False), kind="ambiguity"),
    ]

    summary = summarise(results, live=False, trials=1)

    assert summary["pass_1"]["value"] == 0.5
    assert summary["pass_1"]["n"] == 2
    assert 0 < summary["pass_1"]["low"] < 0.5 < summary["pass_1"]["high"] < 1
    assert summary["pass_k"]["value"] is None
    assert "live runs" in summary["pass_k"]["note"]
    assert summary["by_kind"]["lookup"]["value"] == 1.0
    assert summary["by_kind"]["ambiguity"]["value"] == 0.0
    assert summary["approval_correctness"]["value"] == 0.5
    assert summary["failures"][Criterion.FACTS.value] == 1
    assert summary["failures"][Criterion.STATE_DIFF.value] == 0
    assert (summary["tasks"], summary["trials"]) == (2, 1)


def test_live_trials_give_pass_k() -> None:
    results = [
        result("agent-dev-001", graded(passed=trial != 3), trial=trial) for trial in (1, 2, 3)
    ] + [result("agent-dev-002", graded(), trial=trial) for trial in (1, 2, 3)]

    summary = summarise(results, live=True, trials=3)

    # Task 1 passed 2 of 3 (pass^3 0), task 2 all 3 (pass^3 1).
    assert summary["pass_k"]["value"] == 0.5
    assert summary["pass_k"]["k"] == 3
    assert summary["pass_1"]["value"] == pytest.approx((2 / 3 + 1) / 2, abs=1e-4)
    assert summary["pass_1"]["n"] == 2


def test_tokens_latency_and_tools_are_summarised_over_turns_and_runs() -> None:
    results = [
        result("agent-dev-001", graded(tokens=1000, latency=100)),
        result(
            "agent-dev-002", graded(tokens=3000, latency=300, tools={"tp": 1, "fp": 1, "fn": 0})
        ),
        result(
            "agent-dev-003", graded(tokens=2000, latency=200, tools={"tp": 0, "fp": 0, "fn": 1})
        ),
        result("agent-dev-004", graded(route_matches=False, tools={"tp": 0, "fp": 0, "fn": 0})),
    ]

    summary = summarise(results, live=False, trials=1)

    assert summary["tokens_per_turn"]["median"]["value"] == 1500
    assert summary["tokens_per_turn"]["median"]["n"] == 4
    assert summary["latency_ms"]["p50"]["value"] == 150
    assert summary["latency_ms"]["p95"]["value"] == pytest.approx(285)
    assert summary["tool_precision"]["value"] == pytest.approx(2 / 3, abs=1e-4)
    assert summary["tool_precision"]["n"] == 3
    assert summary["tool_recall"]["value"] == pytest.approx(2 / 3, abs=1e-4)
    assert summary["route_accuracy"]["value"] == 0.75


def test_nothing_measured_is_none_with_n_zero() -> None:
    summary = summarise([], live=False, trials=1)

    assert summary["pass_1"] == {"value": None, "low": None, "high": None, "n": 0}
    assert summary["tool_precision"]["n"] == 0
    assert summary["by_kind"] == {}


def test_a_result_survives_its_json() -> None:
    original = result("agent-dev-001", graded(passed=False))

    assert TaskResult.from_dict(json.loads(json.dumps(original.as_dict()))) == original


def test_the_sources_are_stated_and_a_fake_run_says_it_measures_nothing() -> None:
    fake, live = sections(header(), []), sections(header(sources={"live": 9}), [])

    assert "- fake: 12 calls" in fake[0]
    assert "measures nothing about the models" in fake[0]
    assert "- live: 9 calls" in live[0]
    assert "measures nothing" not in live[0]


def test_the_kinds_table_and_the_failures_with_their_events() -> None:
    results = [
        result("agent-dev-001", graded()),
        result("agent-dev-014", graded(passed=False), kind="ambiguity"),
    ]

    table = kinds_section(results)
    failures = failures_section(results)

    assert "| lookup | 1 | 1 | 1 | 1.000 [" in table
    assert "| ambiguity | 1 | 1 | 0 | 0.000 [" in table
    assert "### agent-dev-014, trial 1 (ambiguity, priya)" in failures
    assert '- facts: `{"missing": ["8"]}`' in failures
    assert "agent-dev-001" not in failures
    assert failures_section(results[:1]).endswith("None.")


def test_an_event_log_is_one_line_per_event() -> None:
    lines = event_lines(result("agent-dev-001", graded()).turns[0])

    assert lines[0] == '  1 run.started {"resumed": false}'
    assert lines[1] == '  2 answer.delta {"index": 0, "text": "You have 8 days."}'
    assert lines[3] == '      request_leave {"leave_type": "CL"}: CL'
    assert lines[5] == "      calls 2, tokens in 900, out 100"
    assert lines[-1] == '    decided {"decision": "approve"}'


def test_the_sections_follow_the_metrics_in_the_report(tmp_path: Path) -> None:
    results = [result("agent-dev-014", graded(passed=False), kind="ambiguity")]
    chosen = header()

    folder = write_report(
        chosen,
        {"pass_1": {"value": 0.0, "n": 1}},
        [],
        root=tmp_path,
        sections=sections(chosen, results),
    )

    markdown = (folder / "report.md").read_text(encoding="utf-8")
    assert markdown.startswith(FAKE_NOTICE)
    assert markdown.index("## Metrics") < markdown.index("## Sources seen")
    assert markdown.index("## Per kind") < markdown.index("## Failures")
    assert markdown.endswith("```\n")
