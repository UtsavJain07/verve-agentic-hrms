"""A run's events: numbered in order, validated by type, masked for viewers other than the asker.

Also the Inspector's reading of the events into steps, and the recorded results a replay answers
its tool calls from.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any, Final, cast

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.copilot.events import (
    HIDDEN_PAY,
    HIDDEN_PAY_SENTENCE,
    EventLog,
    RecordedResults,
    event_of,
    masked_card,
    stored_data,
)
from verve.ai.copilot.inspector import steps_of
from verve.ai.copilot.models import AgentEventRow, RunEventType
from verve.ai.copilot.schemas import RUN_EVENTS, RunEvent
from verve.ai.tools.base import Provenance, ToolResult
from verve.core.clock import FrozenClock
from verve.core.security import Principal, Role

AT: Final = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
ASKER: Final = Principal(uuid.uuid4(), uuid.uuid4(), Role.EMPLOYEE)
NO_SESSION: Final = cast(AsyncSession, None)


async def test_an_in_memory_log_numbers_each_runs_events_from_one() -> None:
    log = EventLog(FrozenClock(date(2026, 10, 26)))
    first, second = uuid.uuid4(), uuid.uuid4()

    numbers = [
        await log.append(first, RunEventType.RUN_STARTED, {"resumed": False}),
        await log.append(second, RunEventType.RUN_STARTED, {"resumed": False}),
        await log.append(first, RunEventType.ANSWER_DELTA, sentence(0, "Hello.")),
        await log.append(first, RunEventType.ANSWER_DELTA, sentence(1, "Bye.")),
    ]
    recorded = await log.record(first, RunEventType.RUN_COMPLETED, completed())

    assert numbers == [1, 1, 2, 3]
    assert (recorded.seq, recorded.stored, recorded.cancel_requested) == (4, False, False)
    after = await log.read_after(NO_SESSION, first, 2, viewer=ASKER)
    assert [(event.seq, event.type) for event in after] == [
        (3, "answer.delta"),
        (4, "run.completed"),
    ]
    assert await log.read_after(NO_SESSION, second, 1, viewer=ASKER) == []


async def test_an_event_that_does_not_fit_its_type_is_refused() -> None:
    log = EventLog(FrozenClock(date(2026, 10, 26)))
    run_id = uuid.uuid4()

    with pytest.raises(ValidationError):
        await log.append(run_id, RunEventType.ANSWER_DELTA, {"index": -1, "text": "Hi."})
    with pytest.raises(ValidationError):
        await log.append(run_id, RunEventType.RUN_QUEUED, {"position": 1})

    assert await log.read_after(NO_SESSION, run_id, 0, viewer=ASKER) == []


def test_stored_data_keeps_the_fields_without_the_envelope() -> None:
    stored = stored_data(RunEventType.ANSWER_DELTA, sentence(0, "Two days [1]."), AT)

    assert stored == {"index": 0, "text": "Two days [1].", "citations": []}
    assert not {"type", "seq", "ts"} & set(stored)


PAY_RETURNED: Final = {"call_id": "c1", "ok": True, "summary": "Net pay 85000", "ms": 3}
PAY_SENTENCE: Final = {"index": 0, "text": "Your net pay is 85000.", "citations": [1]}
PAY_CALLED: Final = {
    "call_id": "c1",
    "task_id": "t1",
    "tool": "explain_payslip",
    "args": {"month": "2026-09"},
}


@pytest.mark.parametrize(
    ("kind", "data", "field", "hidden"),
    [
        (RunEventType.TOOL_RETURNED, PAY_RETURNED, "summary", HIDDEN_PAY),
        (RunEventType.ANSWER_DELTA, PAY_SENTENCE, "text", HIDDEN_PAY_SENTENCE),
        (RunEventType.TOOL_CALLED, PAY_CALLED, "args", {}),
    ],
)
def test_a_sensitive_event_is_masked_for_others_and_whole_for_its_asker(
    kind: RunEventType, data: dict[str, Any], field: str, hidden: object
) -> None:
    row = event_row(kind, data)

    masked = event_of(row, masked=True)
    whole = event_of(row, masked=False)

    assert masked is not None
    assert whole is not None
    assert getattr(masked, field) == hidden
    assert getattr(whole, field) == data[field]
    assert (masked.seq, masked.type) == (whole.seq, whole.type)


def test_a_citation_is_dropped_for_others() -> None:
    row = event_row(
        RunEventType.CITATION,
        {"n": 1, "kind": "tool", "title": "Payslip, September 2026", "tool": "explain_payslip"},
    )

    assert event_of(row, masked=True) is None
    assert event_of(row, masked=False) is not None


def test_a_chart_of_pay_is_dropped_for_others() -> None:
    row = event_row(
        RunEventType.CHART,
        {
            "task_id": "t1",
            "question": "Total net pay by department last month",
            "sql": "SELECT department, net_pay FROM payroll_monthly",
            "chart": {
                "type": "bar",
                "title": "Net pay by department",
                "x": "department",
                "y": ["net_pay"],
            },
            "columns": [
                {"name": "department", "kind": "text"},
                {"name": "net_pay", "kind": "number"},
            ],
            "rows": [["Engineering", 850000]],
            "row_count": 1,
        },
    )

    assert event_of(row, masked=True) is None
    assert event_of(row, masked=False) is not None


def test_a_masked_card_hides_its_preview_and_arguments() -> None:
    card = {
        "action_id": str(uuid.uuid4()),
        "tool": "explain_payslip",
        "args": {"month": "2026-09"},
        "preview": {"title": "Payslip", "rows": [{"label": "Net", "before": None, "after": "1"}]},
        "summary": "Payslip",
    }

    masked = masked_card(card)

    assert masked["args"] == {}
    assert masked["preview"] != card["preview"]
    assert "1" not in str(masked["preview"])
    assert masked["action_id"] == card["action_id"]


def test_recorded_results_answer_only_the_calls_the_run_made() -> None:
    provenance = Provenance(
        tool="get_leave_balances", args_sha256="ab" * 32, result_sha256="0" * 64
    )
    result = ToolResult(
        tool="get_leave_balances", args={}, ok=True, text="CL 8 days", provenance=provenance
    )
    recorded = RecordedResults({("get_leave_balances", "ab" * 32): result})

    assert recorded.answer("get_leave_balances", "ab" * 32) is result
    assert recorded.answer("get_leave_balances", "cd" * 32) is None
    assert recorded.answer("list_my_payslips", "ab" * 32) is None


def test_steps_are_read_from_the_events_with_their_tools_and_failed_checks() -> None:
    events = numbered(
        ("node.started", {"node": "load_context", "task_id": None, "specialist": None}),
        ("node.completed", completed_node("load_context")),
        ("node.started", {"node": "specialist", "task_id": "t1", "specialist": "time"}),
        ("node.started", {"node": "specialist", "task_id": "t2", "specialist": "people"}),
        ("tool.called", {"call_id": "c1", "task_id": "t2", "tool": "find_people", "args": {}}),
        ("tool.called", {"call_id": "c2", "task_id": "t1", "tool": "who_is_out", "args": {}}),
        ("tool.returned", {"call_id": "c2", "ok": True, "summary": "2 out", "ms": 4}),
        ("tool.returned", {"call_id": "c1", "ok": False, "summary": "", "ms": 2, "error": "x"}),
        ("node.completed", completed_node("specialist", "t1")),
        ("node.completed", completed_node("specialist", "t2")),
        ("node.started", {"node": "synthesize", "task_id": None, "specialist": None}),
        ("guard.flagged", {"check": "numbers", "action": "regenerate", "detail": "12 is new"}),
    )

    steps = steps_of(events)

    assert [(step.node, step.task_id) for step in steps] == [
        ("load_context", None),
        ("specialist", "t1"),
        ("specialist", "t2"),
        ("synthesize", None),
    ]
    assert [step.ended_seq for step in steps] == [2, 9, 10, None]
    assert [(tool.call_id, tool.ok, tool.summary) for tool in steps[1].tools] == [
        ("c2", True, "2 out")
    ]
    assert [(tool.tool, tool.error) for tool in steps[2].tools] == [("find_people", "x")]
    assert [(verdict.check, verdict.ok) for verdict in steps[3].verdicts] == [("numbers", False)]
    assert steps[0].ms == 5


def sentence(index: int, text: str) -> dict[str, Any]:
    return {"index": index, "text": text, "citations": []}


def completed() -> dict[str, Any]:
    return {
        "outcome": "answered",
        "usage": {"calls": 0, "tokens_in": 0, "tokens_out": 0, "active_ms": 0},
    }


def completed_node(node: str, task_id: str | None = None) -> dict[str, Any]:
    return {
        "node": node,
        "task_id": task_id,
        "ms": 5,
        "calls": [],
        "outcome": None,
        "cached": False,
    }


def event_row(kind: RunEventType, data: dict[str, Any]) -> AgentEventRow:
    return AgentEventRow(
        run_id=uuid.uuid4(),
        seq=7,
        type=kind,
        data=data,
        at=AT,
        user_id=ASKER.user_id,
        sensitive=True,
    )


def numbered(*events: tuple[str, dict[str, Any]]) -> list[RunEvent]:
    return [
        RUN_EVENTS.validate_python({**data, "type": kind, "seq": seq, "ts": AT})
        for seq, (kind, data) in enumerate(events, start=1)
    ]
