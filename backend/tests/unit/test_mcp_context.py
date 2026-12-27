"""Work an MCP client does: its context carries the access token's id, and only on its channel."""

import uuid

import pytest

from verve.ai.guardrails.verdicts import GuardCheck
from verve.core.context import (
    MCP_ONLY_MESSAGE,
    Channel,
    RequestContext,
    mcp_context,
    system_context,
)
from verve.core.security import Principal, Role


def principal() -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=Role.EMPLOYEE)


def test_an_mcp_context_acts_as_the_tokens_person_on_the_mcp_channel() -> None:
    person, token_id = principal(), uuid.uuid4()

    context = mcp_context(person, token_id=token_id, request_id="req-1", client_ip="192.0.2.7")

    assert context == RequestContext(
        principal=person,
        channel=Channel.MCP,
        request_id="req-1",
        client_ip="192.0.2.7",
        token_id=token_id,
    )
    assert context.channel.value == "mcp"
    assert context.run_id is None


@pytest.mark.parametrize("channel", [channel for channel in Channel if channel is not Channel.MCP])
def test_only_the_mcp_channel_carries_a_token_id(channel: Channel) -> None:
    with pytest.raises(ValueError, match=MCP_ONLY_MESSAGE):
        RequestContext(principal=principal(), channel=channel, token_id=uuid.uuid4())


def test_other_contexts_carry_no_token_id() -> None:
    assert RequestContext(principal=principal(), channel=Channel.UI).token_id is None
    assert system_context("prune").token_id is None


def test_the_guardrails_check_leakage_secrets_tool_scope_and_safety() -> None:
    added = [GuardCheck.LEAKAGE, GuardCheck.SECRETS, GuardCheck.TOOL_SCOPE, GuardCheck.SAFETY]

    assert [check.value for check in added] == ["leakage", "secrets", "tool_scope", "safety"]
    assert list(GuardCheck)[-4:] == added
    assert [check.value for check in GuardCheck][:5] == [
        "input",
        "numbers",
        "citations",
        "scope",
        "support",
    ]
