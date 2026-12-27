"""Which of the fake provider's behaviours answers a call: by prompt id, unless a script does."""

from typing import Final

import pytest

from verve.ai.llm.providers import fake_chat, fake_guardrails
from verve.ai.llm.providers.base import ProviderCall, ProviderReply
from verve.ai.llm.providers.fake_chat import FakeChat
from verve.ai.llm.registry import FAKE_CHAT_MODEL
from verve.ai.llm.types import (
    BudgetClass,
    LLMRequest,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    Tier,
)

VERDICT: Final = '{"safe": true}'


def safety_call(prompt_id: str = "safety.classify") -> ProviderCall:
    request = LLMRequest(
        purpose=Purpose.SAFETY,
        tier=Tier.SAFETY,
        prompt=PromptRef(id=prompt_id, version=1),
        budget_class=BudgetClass.INTERACTIVE,
    )
    messages = (Message(role=MessageRole.USER, content="<message>How much leave?</message>"),)
    return ProviderCall(request=request, model=FAKE_CHAT_MODEL, messages=messages)


def test_safety_prompts_belong_to_the_guardrail_behaviour() -> None:
    assert fake_guardrails.answers(safety_call())
    assert not fake_guardrails.answers(safety_call("knowledge.answer"))
    assert fake_guardrails.PROMPT_PREFIX == "safety."


async def test_a_safety_call_is_answered_by_the_guardrail_behaviour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answered: list[ProviderCall] = []
    sentinel = object()

    def reply(call: ProviderCall) -> object:
        answered.append(call)
        return sentinel

    monkeypatch.setattr(fake_chat.fake_guardrails, "reply", reply)
    call = safety_call()

    assert await FakeChat().chat(call) is sentinel
    assert answered == [call]


async def test_a_script_for_the_safety_purpose_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(call: ProviderCall) -> ProviderReply:
        raise AssertionError(call)

    monkeypatch.setattr(fake_chat.fake_guardrails, "reply", refuse)

    reply = await FakeChat({Purpose.SAFETY: VERDICT}).chat(safety_call())

    assert reply.text == VERDICT
