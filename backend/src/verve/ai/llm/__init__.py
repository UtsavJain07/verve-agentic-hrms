"""The AI gateway: the only code that talks to a model.

Callers build an `LLMRequest` (chat) or a `CallContext` (embedding, reranking), call a `Gateway`
and degrade on its errors: `QuotaExhausted`, `BudgetExceeded`, `ProviderUnavailable` and
`ModelOutputError`. `CassetteMiss`, `PromptError` and `FakeScriptMissing` always propagate.
"""

from verve.ai.llm.errors import (
    BudgetExceeded,
    BudgetScope,
    CassetteMiss,
    DeadlineExceeded,
    FakeScriptMissing,
    GatewayError,
    ModelOutputError,
    PromptError,
    ProviderUnavailable,
    QuotaExhausted,
    StructuredOutputError,
)
from verve.ai.llm.gateway import Gateway, GatewayDep, gateway_from_settings
from verve.ai.llm.types import (
    BudgetClass,
    CallContext,
    EmbedKind,
    LLMRequest,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    Tier,
)

__all__ = [
    "BudgetClass",
    "BudgetExceeded",
    "BudgetScope",
    "CallContext",
    "CassetteMiss",
    "DeadlineExceeded",
    "EmbedKind",
    "FakeScriptMissing",
    "Gateway",
    "GatewayDep",
    "GatewayError",
    "LLMRequest",
    "Message",
    "MessageRole",
    "ModelOutputError",
    "PromptError",
    "PromptRef",
    "ProviderUnavailable",
    "Purpose",
    "QuotaExhausted",
    "StructuredOutputError",
    "Tier",
    "gateway_from_settings",
]
