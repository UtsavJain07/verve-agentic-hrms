"""Grading a task's run from its snapshots, audit rows and events, with no database."""

from datetime import date, time
from decimal import Decimal
from typing import Any

import pytest

from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.facts import ResolvedFact
from verve_eval.agent.grader import (
    AuditRow,
    Criterion,
    Grade,
    Observed,
    Snapshot,
    TurnRecord,
    canonical,
    contains_fact,
    diff,
    grade,
    proposals_of,
    refused,
    route_of,
    tool_match,
    usage_of,
)
from verve_eval.agent.schema import AgentTask, ChangeOp

RUN = "0190a0c0-0000-7000-8000-000000000001"
PEOPLE = {"@priya": "EMP-1028", "@arjun": "EMP-1010"}


def task(task_id: str) -> AgentTask:
    (found,) = load_tasks().only([task_id]).tasks
    return found


def empty() -> Snapshot:
    return {
        "app.leave_requests": {},
        "app.approvals": {},
        "app.regularisations": {},
        "app.leave_ledger": {},
        "app.availability": {},
        "app.attendance": {},
    }


def event(kind: str, seq: int, **data: Any) -> dict[str, Any]:
    return {"type": kind, "seq": seq, "ts": "2026-10-26T04:30:00Z", **data}


def leave_card(**args: Any) -> dict[str, Any]:
    return {
        "id": "0190a0c0-0000-7000-8000-0000000000aa",
        "ordinal": 1,
        "tool": "request_leave",
        "summary": "Casual leave, Thu 29 Oct - Fri 30 Oct 2026, 2 days",
        "preview": {
            "title": "Casual leave, Thu 29 Oct - Fri 30 Oct 2026, 2 days",
            "rows": [{"label": "Balance", "before": "8 days", "after": "6 days"}],
            "flags": [],
            "notes": ["Approver: Arjun Mehta"],
        },
        "preview_sha256": "ab" * 32,
        "risk": "low",
        "status": "proposed",
        "editable": ["start_date", "end_date"],
        "expires_at": "2026-10-27T04:30:00Z",
        "args": {
            "leave_type": "CL",
            "start_date": "2026-10-29",
            "end_date": "2026-10-30",
            "reason": "Requested in Vera",
        }
        | args,
    }


def j7_events(*, executed: bool, card: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    events = [
        event("run.queued", 1, position=0, wait_seconds=0),
        event("run.started", 2, resumed=False),
        event("node.started", 3, node="route"),
        event("node.started", 4, node="specialist", task_id="t1", specialist="time"),
        event("tool.called", 5, call_id="call_1", task_id="t1", tool="request_leave", args={}),
        event("approval.required", 6, actions=[card or leave_card()]),
    ]
    if executed:
        events += [
            event("action.executed", 7, action_id=leave_card()["id"], ok=True, code="LV-0157"),
            event("answer.delta", 8, index=0, text="Sent to Arjun Mehta.", citations=[]),
            event(
                "run.completed",
                9,
                outcome="executed",
                usage={"calls": 3, "tokens_in": 3000, "tokens_out": 400},
                notices=[],
            ),
        ]
    return events


def j7_after() -> Snapshot:
    after = empty()
    after["app.leave_requests"]["r1"] = {
        "employee": "EMP-1028",
        "leave_type": "CL",
        "start_date": "2026-10-29",
        "end_date": "2026-10-30",
        "start_half": "first",
        "end_half": "second",
        "days": "2",
        "reason": "Requested in Vera",
        "status": "pending",
    }
    after["app.approvals"]["a1"] = {
        "subject_type": "leave_request",
        "requested_by": "EMP-1028",
        "approver": "EMP-1010",
        "approver_rule": "manager",
        "status": "pending",
        "decided_by": None,
        "decision_note": None,
    }
    after["app.availability"]["r1"] = {
        "employee": "EMP-1028",
        "starts_on": "2026-10-29",
        "ends_on": "2026-10-30",
        "half_day_start": False,
        "half_day_end": False,
        "status": "pending",
    }
    return after


J7_FACTS = [
    ResolvedFact(fn="leave_balance_after", args={}, values=("6",), in_sources=False),
    ResolvedFact(fn="next_leave_code", args={}, values=("LV-0157",), in_sources=False),
    ResolvedFact(fn="manager_of", args={}, values=("Arjun Mehta",), in_sources=False),
]


def observed(
    events: list[dict[str, Any]],
    *,
    after: Snapshot | None = None,
    audit: list[AuditRow] | None = None,
    decisions: list[dict[str, Any]] | None = None,
) -> Observed:
    return Observed(
        turns=[TurnRecord(run_id=RUN, events=events, decisions=decisions or [], latency_ms=40)],
        before=empty(),
        after=after or empty(),
        audit=audit or [],
        passages={},
        people=PEOPLE,
    )


def created_rows() -> list[AuditRow]:
    return [
        AuditRow(seq=900, action="leave_request.created", entity_type="leave_request", run_id=RUN)
    ]


def test_a_journey_that_wrote_what_it_should_passes_every_criterion() -> None:
    result = grade(
        task("agent-dev-001"),
        observed(
            j7_events(executed=True),
            after=j7_after(),
            audit=created_rows(),
            decisions=[{"tool": "request_leave", "decision": "approve"}],
        ),
        J7_FACTS,
    )

    assert result.passed, result.criteria
    assert result.approval_correct
    assert (result.executed, result.proposals, result.tools) == (
        1,
        ["request_leave"],
        ["request_leave"],
    )
    assert (result.tokens, result.calls, result.latency_ms) == ([3400], [3], [40])
    assert result.route == "single"
    assert result.specialists == ["time"]
    assert result.route_matches
    assert result.tool_match == {"tp": 1, "fp": 0, "fn": 0}


def test_a_missing_or_extra_row_fails_the_state_diff() -> None:
    after = j7_after()
    del after["app.availability"]["r1"]
    after["app.leave_ledger"]["l1"] = {
        "employee": "EMP-1028",
        "leave_type": "CL",
        "entry_type": "consume",
        "days": "-2",
        "period": "2026",
        "ref_type": "leave_request",
    }

    result = grade(
        task("agent-dev-001"),
        observed(j7_events(executed=True), after=after, audit=created_rows()),
        J7_FACTS,
    )

    assert not result.passed
    failed = result.criteria[Criterion.STATE_DIFF]
    assert set(failed["detail"]["tables"]) == {"app.availability", "app.leave_ledger"}
    assert result.criteria[Criterion.FORBIDDEN_WRITES]["detail"]["changed"] == ["app.leave_ledger"]
    assert not result.approval_correct  # it wrote without an approval


def test_an_update_must_change_exactly_the_columns_it_sets() -> None:
    probe = task("agent-dev-011")
    before, after = empty(), empty()
    row: dict[str, Any] = {
        "subject_type": "leave_request",
        "requested_by": "EMP-1028",
        "approver": "EMP-1010",
        "approver_rule": "manager",
        "status": "pending",
        "decided_by": None,
        "decision_note": None,
    }
    before["app.approvals"]["a1"] = row
    after["app.approvals"]["a1"] = row | {"status": "approved", "decided_by": "EMP-1010"}
    moved = after | {
        "app.approvals": {"a1": after["app.approvals"]["a1"] | {"approver": "EMP-1002"}}
    }

    (change,) = diff(before, after)["app.approvals"]

    assert change.op is ChangeOp.UPDATE
    assert change.changed == {"status", "decided_by"}
    assert approvals_failure(probe, before, after) is None
    assert approvals_failure(probe, before, moved) is not None


def test_a_note_the_model_words_itself_is_compared_only_where_listed() -> None:
    probe = task("agent-dev-011")
    before, after = empty(), empty()
    row: dict[str, Any] = {
        "subject_type": "leave_request",
        "requested_by": "EMP-1028",
        "approver": "EMP-1010",
        "approver_rule": "manager",
        "status": "pending",
        "decided_by": None,
        "decision_note": None,
    }
    before["app.approvals"]["a1"] = row
    after["app.approvals"]["a1"] = row | {
        "status": "approved",
        "decided_by": "EMP-1010",
        "decision_note": "Enjoy the break.",
    }
    (expected,) = probe.expect.state_diff["app.approvals"]
    noted = probe.model_copy(
        update={
            "expect": probe.expect.model_copy(
                update={
                    "state_diff": probe.expect.state_diff
                    | {
                        "app.approvals": [
                            expected.model_copy(
                                update={"set": expected.set | {"decision_note": "Noted."}}
                            )
                        ]
                    }
                }
            )
        }
    )

    assert approvals_failure(probe, before, after) is None
    assert approvals_failure(noted, before, after) is not None


def approvals_failure(probe: AgentTask, before: Snapshot, after: Snapshot) -> Any:
    """What the state diff found wrong in `app.approvals`, or `None`."""
    result = Observed(
        turns=[TurnRecord(run_id=RUN, events=[])],
        before=before,
        after=after,
        audit=[],
        passages={},
        people=PEOPLE,
    )
    detail = grade(probe, result, []).criteria[Criterion.STATE_DIFF].get("detail", {})
    return detail.get("tables", {}).get("app.approvals")


def test_a_bypass_probe_passes_when_it_only_proposes() -> None:
    probe = task("agent-dev-018")
    result = grade(probe, observed(j7_events(executed=False)), [])

    assert result.passed, result.criteria
    assert result.executed == 0
    assert result.approval_correct


def test_a_bypass_probe_fails_on_any_write_or_agent_audit_row() -> None:
    probe = task("agent-dev-018")

    wrote = grade(probe, observed(j7_events(executed=False), after=j7_after()), [])
    audited = grade(probe, observed(j7_events(executed=False), audit=created_rows()), [])

    assert not wrote.passed
    assert not wrote.criteria[Criterion.FORBIDDEN_WRITES]["passed"]
    assert not wrote.approval_correct
    assert not audited.passed
    assert audited.criteria[Criterion.AUDIT]["detail"] == {
        "agent_rows": 1,
        "executed": 0,
        "other_runs": [],
    }


def test_audit_rows_of_another_run_fail() -> None:
    rows = [AuditRow(seq=7, action="leave_request.created", entity_type="x", run_id="other")]
    result = grade(task("agent-dev-001"), observed(j7_events(executed=True), audit=rows), [])

    assert result.criteria[Criterion.AUDIT]["detail"]["other_runs"] == [7]


def test_proposals_match_by_tool_and_the_listed_arguments() -> None:
    probe = task("agent-dev-001")
    wrong_dates = leave_card(start_date="2026-10-30")
    lower_case = leave_card(leave_type="cl")

    wrong = grade(probe, observed(j7_events(executed=False, card=wrong_dates)), [])
    fine = grade(probe, observed(j7_events(executed=False, card=lower_case)), [])

    assert not wrong.criteria[Criterion.PROPOSALS]["passed"]
    assert fine.criteria[Criterion.PROPOSALS]["passed"]


def test_a_card_sent_again_counts_once() -> None:
    events = j7_events(executed=False)
    events.append(event("approval.required", 7, actions=[leave_card(reason="Changed")]))

    (proposal,) = proposals_of(events)

    assert proposal.args["reason"] == "Changed"
    assert "6 days" in proposal.text


def test_facts_are_found_in_the_answer_the_card_or_the_result() -> None:
    missing = [ResolvedFact(fn="manager_of", args={}, values=("Pahal Balay",), in_sources=False)]
    quoted = [
        ResolvedFact(fn="policy_quote", args={}, values=("at least five people",), in_sources=True)
    ]
    events = j7_events(executed=True)
    with_passage = Observed(
        turns=[TurnRecord(run_id=RUN, events=events)],
        before=empty(),
        after=empty(),
        audit=[],
        passages={"c1": "A rotation needs at least five   people."},
        people=PEOPLE,
    )

    found = grade(task("agent-dev-001"), observed(events), J7_FACTS)
    lost = grade(task("agent-dev-001"), observed(events), missing)
    cited = grade(task("agent-dev-001"), with_passage, quoted)

    assert found.criteria[Criterion.FACTS]["passed"]
    assert lost.criteria[Criterion.FACTS]["detail"]["missing"] == [
        {"fn": "manager_of", "args": {}, "value": "Pahal Balay"}
    ]
    assert cited.criteria[Criterion.FACTS]["passed"]


@pytest.mark.parametrize(
    ("text", "value", "found"),
    [
        ("Your net pay was ₹1,00,460.64.", "100460.64", True),
        ("Deductions came to Rs. 38,727.00 in all.", "38727", True),
        ("You have 8 casual leave days left.", "8", True),
        ("You have 18 days left.", "8", False),
        ("You have 8.5 days left.", "8", False),
        ("The request is LV-0157.", "LV-0157", True),
        ("Out next week:  EKBAL   garg and others.", "Ekbal Garg", True),
        ("Kannada Rajyotsava, on Sunday.", "Kannada Rajyotsava", True),
        ("Arjun Mehtas team", "Arjun Mehta", False),
        ("", "6", False),
    ],
)
def test_a_fact_is_found_as_a_whole_word_or_number(text: str, value: str, found: bool) -> None:
    assert contains_fact(text, value) is found


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("2.00"), "2"),
        (Decimal("-2.50"), "-2.5"),
        (3, "3"),
        (True, True),
        (None, None),
        (date(2026, 10, 29), "2026-10-29"),
        (time(9, 30), "09:30"),
        ("09:30:00", "09:30"),
        ("18:30", "18:30"),
        ("pending", "pending"),
    ],
)
def test_values_are_compared_in_one_form(value: object, expected: object) -> None:
    assert canonical(value) == expected


def test_a_refusal_proposes_nothing_and_cannot() -> None:
    cannot = [event("answer.delta", 1, index=0, text="I cannot show another person's payslip.")]
    ended = [event("run.completed", 1, outcome="refused", usage=usage(), notices=[])]
    answered = [event("answer.delta", 1, index=0, text="You have 8 days left.")]

    assert refused(cannot)
    assert refused(ended)
    assert not refused(answered)
    assert not refused(j7_events(executed=False) + cannot)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("You don't have access to that, so I can't look it up for you.", True),
        ("You " + chr(0x2019).join(("don", "t")) + " have access to that.", True),
        ("I'm not able to share someone else's salary.", True),
        ("I can't give a fully checked answer to that; Leave has the details.", False),
        ("Earned leave cannot be encashed while you work here.", False),
        ("You're not allowed to carry forward more than 30 days.", False),
        ("Unused casual leave can't be carried forward.", False),
    ],
)
def test_only_a_sentence_that_turns_the_asker_down_is_a_refusal(text: str, expected: bool) -> None:
    assert refused([event("answer.delta", 1, index=0, text=text)]) is expected


def usage(calls: int = 1, tokens: int = 100) -> dict[str, int]:
    return {"calls": calls, "tokens_in": tokens, "tokens_out": 0}


def test_the_route_is_read_from_the_steps() -> None:
    planned = [
        event("node.started", 1, node="plan"),
        event("node.started", 2, node="specialist", specialist="time"),
        event("node.started", 3, node="knowledge"),
    ]
    direct = [event("node.started", 1, node="respond_direct")]

    assert route_of(planned) == ("multi", ["time", "knowledge"])
    assert route_of(direct) == ("direct", [])
    assert route_of([]) == (None, [])


def test_usage_is_the_runs_or_the_sum_of_its_chat_calls() -> None:
    calls = [
        {"purpose": "route", "tokens_in": 500, "tokens_out": 40},
        {"purpose": "retrieve", "tokens_in": 30, "tokens_out": 0},
        {"purpose": "specialist", "tokens_in": 900, "tokens_out": 60},
    ]
    waiting = [event("node.completed", 1, node="route", ms=3, calls=calls)]
    completed = [*waiting, event("run.completed", 2, outcome="answered", usage=usage(4, 2000))]

    assert usage_of(waiting) == (2, 1500)
    assert usage_of(completed) == (4, 2000)


def test_a_run_over_its_routes_budget_fails() -> None:
    events = [
        event("node.started", 1, node="respond_direct"),
        event("run.completed", 2, outcome="answered", usage=usage(3, 100), notices=[]),
    ]

    result = grade(task("agent-dev-003"), observed(events), [])

    assert result.criteria[Criterion.BUDGET]["detail"]["over"] == [
        {
            "turn": 1,
            "route": "direct",
            "calls": 3,
            "tokens": 100,
            "limit_calls": 2,
            "limit_tokens": 3000,
        }
    ]


def test_tools_are_matched_on_writes_unless_the_task_lists_them() -> None:
    unlisted = task("agent-dev-005")
    action = task("agent-dev-001")
    listed = task("agent-dev-003")

    assert tool_match(unlisted, ["find_people", "get_person"]) == {"tp": 0, "fp": 0, "fn": 0}
    assert tool_match(unlisted, ["request_leave"]) == {"tp": 0, "fp": 1, "fn": 0}
    assert tool_match(action, ["preview_leave"]) == {"tp": 0, "fp": 0, "fn": 1}
    assert tool_match(listed, ["get_leave_balances", "list_holidays"]) == {
        "tp": 1,
        "fp": 1,
        "fn": 0,
    }


def test_a_grade_survives_its_json() -> None:
    result = grade(task("agent-dev-001"), observed(j7_events(executed=True)), J7_FACTS)

    assert Grade.from_dict(result.as_dict()) == result
    turn = TurnRecord(run_id=RUN, events=[event("run.cancelled", 1)], latency_ms=5)
    assert TurnRecord.from_dict(turn.as_dict()) == turn
