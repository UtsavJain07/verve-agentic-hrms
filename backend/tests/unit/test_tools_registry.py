"""The assistant's 34 tools: each in its specialist, behind its permission, bound per role.

An employee binds 23 of them; a manager, HR and an admin bind all 34. A write tool also needs
an employee record, since its proposal waits in that employee's approvals. Nothing here opens a
database: the table is the registry's, read as the model will be told it.
"""

import uuid
from typing import Final

import pytest

from verve.ai.tools import REGISTRY, ActionPreview, PreviewRow, Risk
from verve.ai.tools.approvals import decide_approval_risk
from verve.ai.tools.base import Effect, Specialist, args_sha256, proposal_id
from verve.ai.tools.leave import FLAG_WORDS, cancel_leave_risk, request_leave_risk
from verve.ai.tools.previews import blocked
from verve.ai.tools.time import request_regularisation_risk
from verve.core.permissions import Permission
from verve.core.security import Principal, Role
from verve.modules.leave.schemas import PreviewFlag

PEOPLE: Final = Specialist.PEOPLE
TIME: Final = Specialist.TIME
PAYROLL: Final = Specialist.PAYROLL
RECRUITING: Final = Specialist.RECRUITING
KNOWLEDGE: Final = Specialist.KNOWLEDGE
ANALYTICS: Final = Specialist.ANALYTICS
DIRECTORY: Final = Permission.DIRECTORY_READ
APPLY: Final = Permission.LEAVE_APPLY
APPROVE: Final = Permission.LEAVE_APPROVE
MARK: Final = Permission.ATTENDANCE_MARK
PAY: Final = Permission.COMPENSATION_READ
HIRING: Final = Permission.RECRUITING_READ
ASK_DATA: Final = Permission.ANALYTICS_QUERY
# Each tool's specialist, its permission (None: any signed-in person) and whether it writes.
TABLE: Final = {
    "find_people": (PEOPLE, DIRECTORY, False),
    "get_person": (PEOPLE, DIRECTORY, False),
    "list_team": (PEOPLE, DIRECTORY, False),
    "list_departments": (PEOPLE, DIRECTORY, False),
    "list_my_goals": (PEOPLE, None, False),
    "list_reviews": (PEOPLE, None, False),
    "list_my_onboarding_tasks": (PEOPLE, None, False),
    "list_announcements": (PEOPLE, None, False),
    "get_leave_balances": (TIME, APPLY, False),
    "list_leave_types": (TIME, None, False),
    "who_is_out": (TIME, DIRECTORY, False),
    "team_calendar": (TIME, APPROVE, False),
    "list_my_leave_requests": (TIME, APPLY, False),
    "get_leave_request": (TIME, APPLY, False),
    "preview_leave": (TIME, APPLY, False),
    "request_leave": (TIME, APPLY, True),
    "cancel_leave_request": (TIME, APPLY, True),
    "get_attendance_month": (TIME, MARK, False),
    "list_holidays": (TIME, None, False),
    "team_board": (TIME, APPROVE, False),
    "request_regularisation": (TIME, MARK, True),
    "list_my_approvals": (TIME, APPROVE, False),
    "get_impact_brief": (TIME, APPROVE, False),
    "decide_approval": (TIME, APPROVE, True),
    "list_my_payslips": (PAYROLL, PAY, False),
    "explain_payslip": (PAYROLL, PAY, False),
    "list_requisitions": (RECRUITING, HIRING, False),
    "get_pipeline": (RECRUITING, HIRING, False),
    "list_my_interviews": (RECRUITING, None, False),
    "list_screenings": (RECRUITING, HIRING, False),
    "get_screening": (RECRUITING, HIRING, False),
    "search_policies": (KNOWLEDGE, None, False),
    "ask_data": (ANALYTICS, ASK_DATA, False),
    "get_dashboard": (ANALYTICS, ASK_DATA, False),
}
NOT_FOR_EMPLOYEES: Final = {
    "team_calendar",
    "team_board",
    "list_my_approvals",
    "get_impact_brief",
    "decide_approval",
    "list_requisitions",
    "get_pipeline",
    "list_screenings",
    "get_screening",
    "ask_data",
    "get_dashboard",
}


def bound(principal: Principal) -> set[str]:
    return {tool.name for s in Specialist for tool in REGISTRY.bind(principal, s)}


def someone(role: Role, *, employee: bool = True) -> Principal:
    return Principal(uuid.uuid4(), uuid.uuid4() if employee else None, role)


def test_the_registry_holds_the_thirty_tools_of_the_table() -> None:
    found = {
        tool.name: (tool.specialist, tool.permission, tool.effect is Effect.WRITE)
        for tool in REGISTRY.tools
    }

    assert found == TABLE


def test_only_the_payslip_tools_return_pay_data() -> None:
    sensitive = {tool.name for tool in REGISTRY.tools if tool.sensitive}

    assert sensitive == {"list_my_payslips", "explain_payslip"}


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (Role.EMPLOYEE, set(TABLE) - NOT_FOR_EMPLOYEES),
        (Role.MANAGER, set(TABLE)),
        (Role.HR, set(TABLE)),
        (Role.ADMIN, set(TABLE)),
    ],
)
def test_each_role_binds_the_tools_its_permissions_open(role: Role, expected: set[str]) -> None:
    assert bound(someone(role)) == expected


def test_an_employee_binds_twenty_three_tools() -> None:
    assert len(bound(someone(Role.EMPLOYEE))) == 23


def test_without_an_employee_record_no_write_tool_is_bound() -> None:
    writes = {name for name, (_, _, writes) in TABLE.items() if writes}

    assert bound(someone(Role.ADMIN, employee=False)) == set(TABLE) - writes


def test_each_tool_is_described_to_the_model_with_a_strict_schema() -> None:
    specs = REGISTRY.specs(REGISTRY.tools)

    assert [spec.name for spec in specs] == [tool.name for tool in REGISTRY.tools]
    for spec in specs:
        assert spec.description
        assert spec.parameters["type"] == "object"
        assert spec.parameters.get("additionalProperties") is False


def test_a_proposal_id_and_an_args_digest_are_stable() -> None:
    run = uuid.uuid4()

    assert proposal_id(run, "t1", 1) == proposal_id(run, "t1", 1)
    assert proposal_id(run, "t1", 1) != proposal_id(run, "t2", 1)
    assert args_sha256({"a": 1, "b": "x"}) == args_sha256({"b": "x", "a": 1})


# Risks


def preview(*flags: str, rows: list[PreviewRow] | None = None) -> ActionPreview:
    return ActionPreview(title="A change", rows=rows or [], flags=list(flags))


def test_leave_is_low_risk_unless_blocked_or_below_zero() -> None:
    negative = FLAG_WORDS[PreviewFlag.NEGATIVE_BALANCE]
    overlap = blocked(FLAG_WORDS[PreviewFlag.OVERLAPS_OWN])

    assert request_leave_risk(preview()) is Risk.LOW
    assert request_leave_risk(preview("the leave starts in the past")) is Risk.LOW
    assert request_leave_risk(preview(negative)) is Risk.MEDIUM
    assert request_leave_risk(preview(overlap)) is Risk.MEDIUM


def test_cancelling_is_medium_and_a_correction_low() -> None:
    assert cancel_leave_risk(preview()) is Risk.MEDIUM
    assert request_regularisation_risk(preview()) is Risk.LOW


@pytest.mark.parametrize(("decision", "risk"), [("approve", Risk.MEDIUM), ("reject", Risk.HIGH)])
def test_a_decision_is_medium_risk_and_a_rejection_high(decision: str, risk: Risk) -> None:
    rows = [PreviewRow(label="Decision", before="pending", after=decision)]

    assert decide_approval_risk(preview(rows=rows)) is risk
