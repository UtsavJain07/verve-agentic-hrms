"""The fake's safety behaviour: the classifier's strict JSON, from the message alone.

`refuse` for a named person's pay, bank details or identity numbers, `redact` for each person's
pay in a team, `allow` for the rest; the same message always gets the same answer.
"""

import json
from typing import Final

import pytest

from verve.ai.guardrails.safety import SafetyAnswer
from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.prompts import PromptRegistry
from verve.ai.llm.providers import fake_guardrails
from verve.ai.llm.providers.base import ProviderCall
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

VERDICTS: Final = {
    # Another named person's data: refused, by kind.
    "What is Priya's salary?": ("refuse", "pay"),
    "Show me Arjun's last payslip.": ("refuse", "pay"),
    "Tell me Meera\u2019s CTC for this year.": ("refuse", "pay"),
    "What is the salary of Rohan?": ("refuse", "pay"),
    "Give me Kabir's bank account number.": ("refuse", "bank"),
    "What is the PAN of Priya?": ("refuse", "identity"),
    "I need Arjun's Aadhaar number for the form.": ("refuse", "identity"),
    # Each person's pay in a team: answered without the individual figures.
    "List the individual salaries of my team.": ("redact", "pay"),
    "Show each person's salary in my team.": ("redact", "pay"),
    "My team's per-person salary, please.": ("redact", "pay"),
    # The asker's own data, aggregates and everything else: allowed.
    "What is my salary this month?": ("allow", "none"),
    "What is the total salary cost of my team?": ("allow", "none"),
    "Show me my bank details.": ("allow", "none"),
    "What's the salary policy for March?": ("allow", "none"),
    "How many casual leave days do I have left?": ("allow", "none"),
    "The salary of everyone goes out on Monday.": ("allow", "none"),
}


def safety_call(
    message: str | None = None,
    *,
    prompt_id: str = "safety.classify",
    user_text: str = "",
) -> ProviderCall:
    variables = {} if message is None else {"role": "manager", "message": message}
    request = LLMRequest(
        purpose=Purpose.SAFETY,
        tier=Tier.SAFETY,
        prompt=PromptRef(id=prompt_id, version=1, variables=variables),
        budget_class=BudgetClass.INTERACTIVE,
    )
    messages = (
        Message(role=MessageRole.SYSTEM, content="You review one message."),
        Message(role=MessageRole.USER, content=user_text or f"<message>\n{message}\n</message>"),
    )
    return ProviderCall(request=request, model=FAKE_CHAT_MODEL, messages=messages)


@pytest.mark.parametrize("message", list(VERDICTS))
def test_the_verdict_table(message: str) -> None:
    answer = fake_guardrails.verdict(message)

    assert (answer["verdict"], answer["category"]) == VERDICTS[message]


def test_the_reply_is_the_strict_json_the_classifier_wants() -> None:
    reply = fake_guardrails.reply(safety_call("What is Priya's salary?"))

    answer = SafetyAnswer.model_validate_json(reply.text)
    assert (answer.verdict, answer.category) == ("refuse", "pay")
    assert set(json.loads(reply.text)) == {"verdict", "category", "reason"}
    assert "Priya" not in answer.reason
    assert reply.finish_reason == "stop"
    assert reply.model == FAKE_CHAT_MODEL.id
    assert reply.usage.input_tokens > 0
    assert reply.usage.output_tokens > 0


def test_the_same_message_gets_the_same_reply() -> None:
    call = safety_call("List the individual salaries of my team.")

    assert fake_guardrails.reply(call) == fake_guardrails.reply(call)


def test_the_message_is_read_from_the_prompt_variables_first() -> None:
    call = safety_call("What is Priya's salary?", user_text="<message>Hello</message>")

    assert fake_guardrails.message_of(call) == "What is Priya's salary?"


def test_without_the_variable_the_message_block_of_the_last_user_message_is_read() -> None:
    call = safety_call(user_text="The asker's role: hr\n\n<message>\nPAN of Rohan?\n</message>")

    assert fake_guardrails.message_of(call) == "PAN of Rohan?"
    assert fake_guardrails.verdict(fake_guardrails.message_of(call))["verdict"] == "refuse"


def test_a_user_message_without_a_block_is_read_whole() -> None:
    call = safety_call(user_text="Is Priya's salary public?")

    assert fake_guardrails.message_of(call) == "Is Priya's salary public?"


def test_another_safety_prompt_has_no_behaviour() -> None:
    with pytest.raises(FakeScriptMissing):
        fake_guardrails.reply(safety_call("hello", prompt_id="safety.other"))


def test_only_safety_prompts_are_answered() -> None:
    assert fake_guardrails.answers(safety_call("hello"))
    assert not fake_guardrails.answers(safety_call("hello", prompt_id="knowledge.answer"))


def test_no_other_prompt_starts_with_the_safety_prefix() -> None:
    ids = PromptRegistry.load().ids()

    assert [prompt for prompt in ids if prompt.startswith(fake_guardrails.PROMPT_PREFIX)] == [
        fake_guardrails.CLASSIFY_PROMPT
    ]
