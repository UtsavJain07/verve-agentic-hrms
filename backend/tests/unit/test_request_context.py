"""Request contexts: who a transaction acts for, and the assistant's run it belongs to."""

import uuid

import pytest

from verve.core.context import Channel, RequestContext, agent_context, system_context
from verve.core.security import Principal, Role


def person(role: Role = Role.EMPLOYEE) -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)


def test_a_context_belongs_to_no_run_unless_it_says_so() -> None:
    caller = person()

    assert RequestContext(principal=caller, channel=Channel.UI).run_id is None
    assert system_context("prune").run_id is None


@pytest.mark.parametrize("role", list(Role))
def test_the_assistant_acts_as_the_person_it_works_for(role: Role) -> None:
    caller, run_id = person(role), uuid.uuid4()

    context = agent_context(caller, run_id, request_id="req-1")

    assert context.channel is Channel.AGENT
    assert context.principal == caller
    assert context.run_id == run_id
    assert context.request_id == "req-1"
    # Row-level security sees the person, never the system.
    assert not context.is_system
    assert context.database_role == role.value
    assert (context.user_id, context.employee_id) == (caller.user_id, caller.employee_id)


def test_the_assistants_work_need_not_serve_a_request() -> None:
    context = agent_context(person(), uuid.uuid4())

    assert context.request_id is None
    assert context.client_ip is None
    assert context.system_reason is None
