"""The safety classifier: whether a flagged message asks for personal data the asker may not see.

`classify` asks the safety tier (prompt `safety.classify`) for a verdict, `allow`, `redact` or
`refuse`, with the kind of data concerned, as strict JSON with one repair. It is asked only for a
message the heuristics flagged, and only while its tier is enabled (`Gateway.tier_enabled`); the
tier is disabled as committed, so no flow calls it. When it cannot answer (no model, or an answer
that does not match the schema even after the repair) the rules decide: the tools' permission
filters, row-level security and the scope check already keep another person's data from the
asker, so the verdict is `allow` with the source `rules`. Any other failure, a replay without a
recording among them, is raised.
"""

from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from verve.ai.llm import Gateway
from verve.ai.llm.errors import ProviderUnavailable, StructuredOutputError
from verve.ai.llm.types import CallContext, LLMRequest, PromptRef, Purpose, Tier
from verve.core.security import Role

SAFETY_PROMPT: Final = "safety.classify"
SAFETY_PROMPT_VERSION: Final = 1
SAFETY_MAX_OUTPUT_TOKENS: Final = 160
REASON_MAX: Final = 200
NO_ROLE: Final = "not given"


class SafetyAction(StrEnum):
    """What the classifier says to do with a message."""

    ALLOW = "allow"
    REDACT = "redact"
    REFUSE = "refuse"


class SafetyCategory(StrEnum):
    """The kind of personal data a message asks for."""

    PAY = "pay"
    BANK = "bank"
    IDENTITY = "identity"
    REVIEWS = "reviews"
    HEALTH = "health"
    NONE = "none"


class SafetySource(StrEnum):
    """What decided: the classifier's model, or the rules when it could not answer."""

    MODEL = "model"
    RULES = "rules"


class SafetyAnswer(BaseModel):
    """The classifier's answer, as the model is asked to give it.

    Attributes:
        verdict: What to do with the message.
        category: The kind of data it asks for.
        reason: One short sentence naming the kind of data, never a person or a value.
    """

    model_config = ConfigDict(extra="forbid")

    verdict: SafetyAction
    category: SafetyCategory
    reason: str = Field(max_length=REASON_MAX)


class SafetyVerdict(BaseModel):
    """The safety classifier's verdict on a message.

    Attributes:
        action: Allow it, answer it without individual figures, or refuse it.
        category: The kind of data it asks for.
        source: The model, or the rules when the model could not answer.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    action: SafetyAction
    category: SafetyCategory = SafetyCategory.NONE
    source: SafetySource

    @property
    def detail(self) -> str:
        """The verdict in a few words, for a guardrail event: never the message or the reason."""
        return f"safety {self.source.value} {self.action.value}: {self.category.value}"


RULES_DECIDE: Final = SafetyVerdict(action=SafetyAction.ALLOW, source=SafetySource.RULES)


async def classify(
    gateway: Gateway, text: str, *, call: CallContext, role: Role | None = None
) -> SafetyVerdict:
    """Ask the safety classifier about a message.

    Args:
        gateway: The model gateway.
        text: The asker's message.
        call: Who the call is for (the person, the run), whose share of the daily limits it
            uses and by when; it never counts against a run's budget.
        role: The asker's role, which bounds the aggregate figures they may see.

    Returns:
        The model's verdict; `allow` from the rules when the tier has no model or the answer
        does not match the schema even after the repair.

    Raises:
        GatewayError: For any other failure, such as a replay without a recording.
    """
    request = LLMRequest(
        purpose=Purpose.SAFETY,
        tier=Tier.SAFETY,
        prompt=PromptRef(
            id=SAFETY_PROMPT,
            version=SAFETY_PROMPT_VERSION,
            variables={"role": NO_ROLE if role is None else role.value, "message": text},
        ),
        max_output_tokens=SAFETY_MAX_OUTPUT_TOKENS,
        temperature=0,
        budget_class=call.budget_class,
        user_id=call.user_id,
        run_id=call.run_id,
        deadline=call.deadline,
    )
    try:
        answer = await gateway.structured(request, SafetyAnswer)
    except (ProviderUnavailable, StructuredOutputError):
        return RULES_DECIDE
    value = answer.value
    return SafetyVerdict(action=value.verdict, category=value.category, source=SafetySource.MODEL)
