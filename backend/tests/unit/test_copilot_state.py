"""The run's state: plain JSON, findings and usage merged, every other field replaced."""

import json

import pytest
from pydantic import ValidationError

from testkit.copilot import copilot_state
from verve.ai.copilot.state import (
    CopilotState,
    Finding,
    FindingStatus,
    Route,
    RouteKind,
    RunUsage,
    json_update,
    merge_findings,
    merge_usage,
    task_number,
)
from verve.ai.tools.base import Specialist


def finding(task_id: str, note: str = "done") -> Finding:
    return Finding(task_id=task_id, specialist=Specialist.TIME, note=note)


def as_json(*findings: Finding) -> list[dict[str, object]]:
    return [item.model_dump(mode="json") for item in findings]


def test_findings_stay_in_task_order_whatever_order_they_come_in() -> None:
    merged = merge_findings(as_json(finding("t3")), as_json(finding("t1")))
    merged = merge_findings(merged, as_json(finding("t2")))

    assert [item["task_id"] for item in merged] == ["t1", "t2", "t3"]


def test_a_tasks_newer_finding_replaces_its_older_one() -> None:
    merged = merge_findings(as_json(finding("t1", "ask: which one?")), as_json(finding("t1")))

    assert merged == as_json(finding("t1"))


def test_usage_adds_what_a_step_spent_and_replaces_the_rest() -> None:
    current = RunUsage(calls=2, tokens_in=300, tokens_out=40, active_ms=500).model_dump()

    merged = merge_usage(current, {"calls": 1, "tokens_in": 120, "active_ms": 900})

    assert merged == {**current, "calls": 3, "tokens_in": 420, "active_ms": 900}


def test_usage_refuses_a_field_it_does_not_have() -> None:
    with pytest.raises(ValueError, match="cost"):
        merge_usage({}, {"cost": 1})


def test_updated_merges_as_the_graph_does() -> None:
    state = copilot_state("Who is out next week?").updated(
        {"findings": [finding("t2")], "usage": {"calls": 1, "tokens_in": 100, "tokens_out": 10}}
    )

    after = state.updated(
        {
            "findings": [finding("t1")],
            "usage": {"calls": 1, "tokens_in": 50, "tokens_out": 5},
            "route": Route(
                intent="who is out",
                route=RouteKind.SINGLE,
                specialists=[Specialist.TIME],
                standalone_question="Who is out next week?",
            ),
        }
    )

    assert [item.task_id for item in after.findings] == ["t1", "t2"]
    assert (after.usage.calls, after.usage.tokens) == (2, 165)
    assert after.route is not None
    assert after.route.route is RouteKind.SINGLE
    assert after.finding("t2") == finding("t2")
    assert after.finding("t3") is None


def test_an_update_is_checked_against_the_fields() -> None:
    state = copilot_state("hello")

    with pytest.raises(ValueError, match="no field"):
        json_update({"mood": "fine"})
    with pytest.raises(ValidationError):
        state.updated({"findings": [{"task_id": "t9x", "specialist": "time"}]})


def test_the_state_is_plain_json_and_reads_back() -> None:
    state = copilot_state("Who is out next week?").updated(
        {"findings": [finding("t1").model_copy(update={"status": FindingStatus.AMBIGUOUS})]}
    )

    dumped = json.dumps(state.model_dump(mode="json"))

    assert CopilotState.model_validate(json.loads(dumped)) == state


def test_task_numbers() -> None:
    assert [task_number(task_id) for task_id in ("t1", "t2", "t3")] == [1, 2, 3]
