"""What the gateway raises: plain exceptions that callers degrade on, or let through.

None of them becomes a problem a route answers with. Callers degrade on `QuotaExhausted`,
`BudgetExceeded`, `ProviderUnavailable` (with `DeadlineExceeded`) and `ModelOutputError` (with
`StructuredOutputError`): a question gets a retrieval-only answer, an ingestion leaves passages
to embed later. `CassetteMiss`, `PromptError` and `FakeScriptMissing` are mistakes in the code or
in the recordings and always propagate, so a stack replaying the wrong recordings fails loudly.
Messages never carry a key or a URL.
"""

import math
from enum import StrEnum


class GatewayError(Exception):
    """A model call gave no usable answer."""


class QuotaExhausted(GatewayError):
    """Every model that could serve the call is at one of its limits.

    Args:
        retry_after: Seconds until the soonest of them admits the call.
    """

    def __init__(self, retry_after: float) -> None:
        self.retry_after = retry_after
        super().__init__(
            "Every model that could serve the call is at its limit; try again in "
            f"{math.ceil(retry_after)} seconds."
        )


class BudgetScope(StrEnum):
    """The budget a call would go over."""

    RUN = "run"
    USER = "user"
    GLOBAL = "global"


class BudgetExceeded(GatewayError):
    """The call would go over a budget: its run's, its user's for the day, or everyone's.

    Args:
        scope: Which budget.
        retry_after: Seconds until the budget starts again (the next UTC midnight for the daily
            ones); `None` for a run's budget, which never does.
    """

    def __init__(self, scope: BudgetScope, retry_after: float | None = None) -> None:
        self.scope = scope
        self.retry_after = retry_after
        super().__init__(f"The {scope.value} budget for model calls is used up.")


class ProviderUnavailable(GatewayError):
    """A provider cannot be called now.

    It is not configured, its breaker is open, it refused the credentials, the network is down,
    the test profile allows no network call, or the reranker is turned off.

    Args:
        provider: The provider, such as `groq`.
        reason: Why, in a few words.
    """

    def __init__(self, provider: str, reason: str) -> None:
        self.provider = provider
        self.reason = reason
        super().__init__(f"The {provider} provider is unavailable: {reason}.")


class DeadlineExceeded(ProviderUnavailable):
    """The call's deadline passed before the answer came.

    Args:
        provider: The provider that was waited for.
        reason: Why, in a few words.
    """

    def __init__(self, provider: str, reason: str = "the deadline passed") -> None:
        super().__init__(provider, reason)


class ModelOutputError(GatewayError):
    """The model's answer cannot be used, or the provider refused the request as invalid."""


class StructuredOutputError(ModelOutputError):
    """The answer did not match its schema, even after one repair."""


class CassetteMiss(GatewayError):
    """A call to replay has no recording.

    Args:
        operation: `chat`, `embed` or `rerank`.
        request_sha256: The digest the recording was looked up by.
        detail: How the request differs from the nearest recording, or what it was about.
    """

    def __init__(self, operation: str, request_sha256: str, detail: str) -> None:
        self.operation = operation
        self.request_sha256 = request_sha256
        self.detail = detail
        super().__init__(f"No recording of this {operation} call ({request_sha256}). {detail}")


class PromptError(GatewayError):
    """A prompt reference, or its variables, do not match the prompt files."""


class FakeScriptMissing(GatewayError):
    """The fake provider was asked for a purpose it has neither an answer nor a script for.

    Args:
        purpose: The request's purpose.
    """

    def __init__(self, purpose: str) -> None:
        self.purpose = purpose
        super().__init__(f"The fake provider has no script for the purpose {purpose!r}.")
