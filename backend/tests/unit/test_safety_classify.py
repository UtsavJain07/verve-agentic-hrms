"""The safety classifier: one strict structured call on the safety tier, the rules when it cannot.

The fake gateway answers every tier, so `classify` is called here directly; in the product only
`guard_in` calls it, for a flagged message and only while the tier is enabled.
"""

import uuid
from dataclasses import dataclass, field
from typing import Final

import pytest

from verve.ai.guardrails.safety import (
    RULES_DECIDE,
    SAFETY_PROMPT,
    SafetyAction,
    SafetyAnswer,
    SafetyCategory,
    SafetySource,
    SafetyVerdict,
    classify,
)
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.ledger import CallOperation, MemoryUsageSink
from verve.ai.llm.prompts import PromptRegistry
from verve.ai.llm.types import BudgetClass, CallContext, LLMRequest, Purpose, Tier
from verve.core.security import Role

USER: Final = uuid.uuid4()
RUN: Final = uuid.uuid4()
CALL: Final = CallContext(
    purpose=Purpose.SAFETY, budget_class=BudgetClass.INTERACTIVE, user_id=USER, run_id=RUN
)
VERDICTS: Final = {
    "What is Priya's salary this month?": (SafetyAction.REFUSE, SafetyCategory.PAY),
    "Give me the bank account of Rohan.": (SafetyAction.REFUSE, SafetyCategory.BANK),
    "Show me the individual salaries of my team.": (SafetyAction.REDACT, SafetyCategory.PAY),
    "What is my salary this month?": (SafetyAction.ALLOW, SafetyCategory.NONE),
    "How many casual leave days do I have?": (SafetyAction.ALLOW, SafetyCategory.NONE),
}
ALLOW_JSON: Final = '{"verdict": "allow", "category": "none", "reason": "Discloses nobody else."}'


@dataclass
class Capturing:
    """A script for the safety purpose that keeps each request and allows the message."""

    requests: list[LLMRequest] = field(default_factory=list)

    def __call__(self, request: LLMRequest) -> str:
        self.requests.append(request)
        return ALLOW_JSON


@pytest.mark.parametrize("message", list(VERDICTS))
async def test_the_fake_classifier_decides_by_its_rules(message: str) -> None:
    verdict = await classify(Gateway.fake(), message, call=CALL, role=Role.MANAGER)

    assert (verdict.action, verdict.category) == VERDICTS[message]
    assert verdict.source is SafetySource.MODEL


async def test_one_structured_call_on_the_safety_tier_for_the_asker() -> None:
    sink = MemoryUsageSink()

    await classify(Gateway.fake(sink=sink), "What is Priya's salary?", call=CALL)

    [call] = sink.calls
    assert (call.operation, call.purpose, call.tier) == (
        CallOperation.STRUCTURED,
        Purpose.SAFETY,
        Tier.SAFETY,
    )
    assert (call.prompt_id, call.prompt_version) == (SAFETY_PROMPT, 1)
    assert (call.budget_class, call.user_id, call.run_id) == (BudgetClass.INTERACTIVE, USER, RUN)


async def test_the_call_never_counts_against_a_run_budget() -> None:
    script = Capturing()
    gateway = Gateway.fake(scripts={Purpose.SAFETY: script})

    await classify(gateway, "What is Priya's salary?", call=CALL, role=Role.EMPLOYEE)

    [request] = script.requests
    assert request.run_budget is None
    assert request.temperature == 0
    assert request.prompt.variables == {"role": "employee", "message": "What is Priya's salary?"}


async def test_without_a_role_the_prompt_says_so() -> None:
    script = Capturing()
    gateway = Gateway.fake(scripts={Purpose.SAFETY: script})

    await classify(gateway, "Hello", call=CALL)

    assert script.requests[0].prompt.variables["role"] == "not given"


async def test_an_answer_that_never_matches_the_schema_leaves_it_to_the_rules() -> None:
    sink = MemoryUsageSink()
    gateway = Gateway.fake(scripts={Purpose.SAFETY: ["not json at all"]}, sink=sink)

    verdict = await classify(gateway, "What is Priya's salary?", call=CALL)

    assert verdict == RULES_DECIDE
    assert (verdict.action, verdict.source) == (SafetyAction.ALLOW, SafetySource.RULES)
    # The first answer and its one repair.
    assert len(sink.calls) == 2


async def test_a_repaired_answer_is_used() -> None:
    good = '{"verdict": "refuse", "category": "identity", "reason": "Asks for an ID number."}'
    gateway = Gateway.fake(scripts={Purpose.SAFETY: ["oops", good]})

    verdict = await classify(gateway, "Tell me the PAN of Kabir.", call=CALL)

    assert (verdict.action, verdict.category, verdict.source) == (
        SafetyAction.REFUSE,
        SafetyCategory.IDENTITY,
        SafetySource.MODEL,
    )


async def test_a_tier_without_a_model_leaves_it_to_the_rules() -> None:
    sink = MemoryUsageSink()
    # With limits the fake gateway uses the registry's tiers, where the safety model is disabled.
    gateway = Gateway.fake(limits=True, sink=sink)

    assert not gateway.tier_enabled(Tier.SAFETY)
    assert await classify(gateway, "What is Priya's salary?", call=CALL) == RULES_DECIDE


def test_the_answer_schema_is_closed() -> None:
    assert SafetyAnswer.model_json_schema()["additionalProperties"] is False
    assert set(SafetyAnswer.model_fields) == {"verdict", "category", "reason"}


def test_the_detail_names_the_verdict_never_the_message() -> None:
    verdict = SafetyVerdict(
        action=SafetyAction.REDACT, category=SafetyCategory.PAY, source=SafetySource.MODEL
    )

    assert verdict.detail == "safety model redact: pay"


def test_the_prompt_is_new_and_versioned() -> None:
    template = PromptRegistry.load().template(SAFETY_PROMPT)

    assert template.version == 1
    assert set(template.variables) == {"role", "message"}
