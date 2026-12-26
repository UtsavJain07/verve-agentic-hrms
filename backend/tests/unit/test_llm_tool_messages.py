"""Tool turns in a conversation: how Groq is sent them, and how the recordings find them.

An assistant's message carries the tool calls it asked for, and a tool's message the id of the
call it answers, both in the chat-completions shape Groq takes. The recordings' digest of a
message gains those two fields only when they are present, so every recording made before tool
turns existed is still found under its digest (checked here against every committed suite).
"""

import json
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from pydantic import SecretStr

from verve.ai.llm.cassettes import (
    canonical_message,
    chat_files,
    chat_request,
    chat_request_sha256,
    read_chat_file,
)
from verve.ai.llm.providers.base import ProviderCall
from verve.ai.llm.providers.groq import GroqChat
from verve.ai.llm.registry import load_registry
from verve.ai.llm.types import (
    BudgetClass,
    LLMRequest,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    Tier,
    ToolCall,
    ToolSpec,
)

REPOSITORY: Final = Path(__file__).resolve().parents[3]
CASSETTES: Final = REPOSITORY / "evals" / "cassettes"
# The suites recorded before the assistant's tool turns existed (`e2e` now holds J7's and J8's
# tool turns and the fairness audit's repeats as well).
EARLIER_SUITES: Final = ("rag-dev", "e2e", "memory")
MODEL: Final = load_registry().models["openai/gpt-oss-120b"]
BALANCES: Final = ToolCall(id="call_1", name="get_leave_balances", args={"person": "me"})
CONVERSATION: Final = (
    Message(role=MessageRole.SYSTEM, content="Work on the task with your tools."),
    Message(role=MessageRole.USER, content="How many casual leave days do I have left?"),
    Message(role=MessageRole.ASSISTANT, content="", tool_calls=[BALANCES]),
    Message(
        role=MessageRole.TOOL,
        content='{"ok": true, "text": "Casual leave: 6 days", "tool": "get_leave_balances"}',
        tool_call_id="call_1",
    ),
)


def specialist_request(**fields: Any) -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.SPECIALIST,
        tier=Tier.FAST,
        prompt=PromptRef(id="copilot.specialist", version=1),
        tools=[
            ToolSpec(
                name="get_leave_balances",
                description="The asker's leave balances.",
                parameters={"type": "object"},
            )
        ],
        budget_class=BudgetClass.INTERACTIVE,
        **fields,
    )


async def test_groq_is_sent_the_tool_calls_and_the_id_each_result_answers() -> None:
    sent: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        body = {
            "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 1},
        }
        return httpx.Response(200, json=body)

    groq = GroqChat(
        base_url="https://groq.test/openai/v1",
        api_key=SecretStr("not-a-real-key"),
        transport=httpx.MockTransport(answer),
    )
    call = ProviderCall(
        request=specialist_request(), model=MODEL, messages=CONVERSATION, timeout=10.0
    )

    await groq.chat(call)
    await groq.aclose()

    [body] = sent
    assert body["messages"][2:] == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "get_leave_balances", "arguments": '{"person": "me"}'},
                }
            ],
        },
        {
            "role": "tool",
            "content": CONVERSATION[3].content,
            "tool_call_id": "call_1",
        },
    ]
    assert body["messages"][:2] == [
        {"role": "system", "content": "Work on the task with your tools."},
        {"role": "user", "content": "How many casual leave days do I have left?"},
    ]


def test_a_message_without_tools_keeps_its_two_fields() -> None:
    plain = Message(role=MessageRole.USER, content="Hello")

    assert canonical_message(plain) == {"role": "user", "content": "Hello"}


def test_the_digest_holds_the_calls_and_the_ids_they_answer() -> None:
    canonical = chat_request(specialist_request(), prompt_sha256="0" * 64, messages=CONVERSATION)

    assert canonical["messages"][2:] == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call_1", "name": "get_leave_balances", "args": {"person": "me"}}
            ],
        },
        {"role": "tool", "content": CONVERSATION[3].content, "tool_call_id": "call_1"},
    ]


def test_another_call_or_another_answered_id_is_another_digest() -> None:
    def digest(*messages: Message) -> str:
        return chat_request_sha256(specialist_request(), prompt_sha256="0" * 64, messages=messages)

    other_args = BALANCES.model_copy(update={"args": {"person": "EMP-0042"}})
    other_call = CONVERSATION[2].model_copy(update={"tool_calls": [other_args]})
    other_answer = CONVERSATION[3].model_copy(update={"tool_call_id": "call_2"})

    digests = {
        digest(*CONVERSATION),
        digest(*CONVERSATION[:2], other_call, CONVERSATION[3]),
        digest(*CONVERSATION[:3], other_answer),
    }

    assert len(digests) == 3


def recorded_chats() -> list[Path]:
    return [path for suite in EARLIER_SUITES for path in chat_files(CASSETTES / suite)]


@pytest.mark.parametrize(
    "path", recorded_chats(), ids=lambda path: f"{path.parts[-3]}/{path.stem[:12]}"
)
def test_every_earlier_recording_is_found_under_its_digest(path: Path) -> None:
    stored = read_chat_file(path).request
    request = LLMRequest(
        purpose=Purpose(stored["purpose"]),
        tier=None if stored["tier"] is None else Tier(stored["tier"]),
        model=stored["model"],
        prompt=PromptRef(id=stored["prompt"]["id"], version=stored["prompt"]["version"]),
        tools=[ToolSpec.model_validate(tool) for tool in stored["tools"]],
        temperature=stored["temperature"],
        max_output_tokens=stored["max_output_tokens"],
        budget_class=BudgetClass.INTERACTIVE,
        replica=stored.get("replica", 0),
    )
    messages = [Message.model_validate(message) for message in stored["messages"]]

    digest = chat_request_sha256(
        request,
        prompt_sha256=stored["prompt"]["sha256"],
        messages=messages,
        response_schema=stored["response_schema"],
    )

    assert digest == path.stem


def test_the_earlier_suites_are_all_there() -> None:
    assert all(chat_files(CASSETTES / suite) for suite in EARLIER_SUITES)
