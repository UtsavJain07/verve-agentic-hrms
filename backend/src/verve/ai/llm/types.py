"""What callers hand the gateway, and what it hands back.

A caller builds an `LLMRequest` (a prompt and its variables, a purpose, a tier or a model, a
budget class) for chat, or a `CallContext` for embedding and reranking. The gateway answers with
an `LLMResponse`, a stream of `StreamDelta`s that ends with one `StreamEnd`, a `Structured`
value, an `EmbedResult` or a `RerankResult`. Callers never see a provider.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from verve.ai.llm.budgets import RunBudget
from verve.core.config import LlmMode, RecordSource

MODEL_ID_MAX: Final = 100


class Purpose(StrEnum):
    """Why a model is called; the usage log records it with every call."""

    ANSWER = "answer"
    REWRITE = "rewrite"
    INGEST = "ingest"
    RETRIEVE = "retrieve"
    GROUND = "ground"
    # The assistant's graph: routing a question, planning tasks, a specialist's tool rounds,
    # writing the answer, and checking it.
    ROUTE = "route"
    PLAN = "plan"
    SPECIALIST = "specialist"
    SYNTHESIZE = "synthesize"
    VERIFY = "verify"
    # Recruiting and analytics: reading a resume into a profile, drafting a rubric and scoring a
    # resume against it (both `screen`), writing SQL over the analytics views, and the guard
    # model's score of a text for instructions aimed at an AI.
    PARSE = "parse"
    SCREEN = "screen"
    SQL = "sql"
    GUARD = "guard"
    # The safety classifier's verdict on what a flagged message asks to disclose.
    SAFETY = "safety"
    # An evaluation's judge grading a recorded answer against its rubric.
    JUDGE = "judge"


class Tier(StrEnum):
    """A group of models that can stand in for each other: a call fails over within its tier."""

    FAST = "fast"
    STRONG = "strong"
    GUARD = "guard"
    SAFETY = "safety"
    JUDGE = "judge"
    EMBED = "embed"
    RERANK = "rerank"


class BudgetClass(StrEnum):
    """Whose share of the daily limits a call uses: background and eval calls leave people 40%."""

    INTERACTIVE = "interactive"
    BACKGROUND = "background"
    EVAL = "eval"


class EmbedKind(StrEnum):
    """What a text to embed is: a passage to be found, or a question to find passages with."""

    DOCUMENT = "document"
    QUERY = "query"


class MessageRole(StrEnum):
    """Who speaks in a message."""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class _Value(BaseModel):
    """An immutable value that refuses fields it does not know."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class ToolCall(_Value):
    """A tool the model asks to call.

    Attributes:
        id: The call's id, which the tool's answer refers to.
        name: The tool's name.
        args: Its arguments, a JSON object.
    """

    id: str
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class Message(_Value):
    """One message of a conversation with a model.

    Attributes:
        role: Who speaks.
        content: What is said.
        tool_call_id: The call a tool's message answers.
        tool_calls: The tools an assistant's message asks to call.
    """

    role: MessageRole
    content: str
    tool_call_id: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)


class PromptRef(_Value):
    """Which prompt to render, and with what.

    Attributes:
        id: The prompt's id, such as `knowledge.answer`.
        version: The prompt version the caller was written for.
        variables: The values of the prompt's placeholders.
    """

    id: str = Field(min_length=1, max_length=MODEL_ID_MAX)
    version: int = Field(ge=1)
    variables: dict[str, str] = Field(default_factory=dict)


class ToolSpec(_Value):
    """A tool the model may call.

    Attributes:
        name: Its name.
        description: What it does, for the model.
        parameters: The JSON schema of its arguments.
    """

    name: str = Field(min_length=1, max_length=64)
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class LLMRequest(_Value):
    """A chat call: the prompt, the model or tier, and what the call may spend.

    Attributes:
        purpose: Why the model is called.
        tier: The tier to pick a model from; exactly one of `tier` and `model` is given.
        model: A pinned model: no failover, it waits for its own quota.
        prompt: The prompt and its variables.
        messages: Messages after the rendered prompt, such as history or a repair turn.
        tools: Tools the model may call.
        temperature: The sampling temperature.
        max_output_tokens: The longest answer, in tokens.
        deadline: When the answer must have come, in `Ticker.monotonic()` seconds; `None` for
            the operation's own timeout.
        budget_class: Whose share of the daily limits the call uses.
        run_id: The run the call belongs to, such as an answer's id.
        user_id: The person the call is for, if any.
        run_budget: What the run may still spend, shared by its calls.
        replica: Which repeat of an otherwise identical request this is: 0 for the first, 1 for
            a second answer to the same prompt (the fairness audit's unchanged re-score). It
            enters the recording's digest only above 0, so a repeat is recorded apart from the
            first and every earlier recording keeps its digest; it is never sent to a provider.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    purpose: Purpose
    tier: Tier | None = None
    model: str | None = Field(default=None, min_length=1, max_length=MODEL_ID_MAX)
    prompt: PromptRef
    messages: list[Message] = Field(default_factory=list)
    tools: list[ToolSpec] = Field(default_factory=list)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=1024, ge=1)
    deadline: float | None = None
    budget_class: BudgetClass
    run_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    run_budget: RunBudget | None = None
    replica: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _tier_or_model(self) -> Self:
        if (self.tier is None) == (self.model is None):
            raise ValueError("Give exactly one of tier and model.")
        return self


class CallContext(_Value):
    """Who an embedding or rerank call is for, and why.

    Attributes:
        purpose: Why the call is made.
        budget_class: Whose share of the daily limits it uses.
        user_id: The person it is for, if any.
        run_id: The run it belongs to, if any.
        deadline: When it must be answered, in `Ticker.monotonic()` seconds; `None` for the
            operation's own timeout.
    """

    purpose: Purpose
    budget_class: BudgetClass
    user_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    deadline: float | None = None


class Usage(_Value):
    """The tokens a chat call used.

    Attributes:
        input_tokens: Tokens sent.
        output_tokens: Tokens answered.
    """

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class LLMResponse(_Value):
    """A model's answer, and how it came.

    Attributes:
        text: The answer.
        tool_calls: The tools it asks to call.
        finish_reason: Why the model stopped, such as `stop` or `length`.
        usage: The tokens used.
        model: The model that served it.
        provider: That model's provider, such as `groq` or `fake`.
        cassette: `hit` when replayed from a recording, `recorded` when it was recorded, else
            `none`.
        source: Who answered the recording, on a hit or a record: the live providers or the fake.
        retries: How many times the call was tried again.
        failover_from: The model that failed before this one served the call, if any.
        latency_ms: How long the call took.
        first_token_ms: How long the first piece of a stream took; `None` for a whole answer.
        request_sha256: The digest of the request that was answered, the key its recording is
            filed under; `None` for an answer made outside the gateway.
    """

    text: str
    tool_calls: list[ToolCall] = Field(default_factory=list)
    finish_reason: str
    usage: Usage
    model: str
    provider: str
    cassette: Literal["none", "hit", "recorded"] = "none"
    source: RecordSource | None = None
    retries: int = Field(default=0, ge=0)
    failover_from: str | None = None
    latency_ms: int = Field(ge=0)
    first_token_ms: int | None = Field(default=None, ge=0)
    request_sha256: str | None = None


class StreamDelta(_Value):
    """The next piece of a streamed answer.

    Attributes:
        text: The piece.
    """

    text: str


class StreamEnd(_Value):
    """The end of a streamed answer: the whole response.

    Attributes:
        response: The answer, its text being the pieces joined.
    """

    response: LLMResponse


@dataclass(frozen=True, slots=True)
class Structured[ModelT: BaseModel]:
    """An answer validated against a schema.

    Attributes:
        value: The answer as the schema's model.
        response: The response it came in (the repair's, when one was needed).
        repaired: Whether a repair call was needed.
        cached: Whether the answer came from the gateway's route cache, with no call made.
    """

    value: ModelT
    response: LLMResponse
    repaired: bool
    cached: bool = False


class EmbedResult(_Value):
    """Vectors of texts, one per text, in their order.

    Attributes:
        vectors: The vectors.
        model: The id the vectors are stored under, with its pooling when it has one.
        cached: How many came from the embedding cache.
        neurons: The provider's units the call used (none for the fake provider).
        replayed_from: Who answered the recordings replayed: the live providers, the fake one,
            or both; empty when no recording was replayed.
    """

    vectors: list[list[float]]
    model: str
    cached: int = Field(default=0, ge=0)
    neurons: float = Field(default=0.0, ge=0.0)
    replayed_from: frozenset[RecordSource] = frozenset()


class RerankResult(_Value):
    """How well each passage answers a query, in the passages' order.

    Attributes:
        scores: One score per passage, from 0 to 1.
        model: The reranker that scored them.
        neurons: The provider's units the call used (none for the fake provider).
        replayed_from: Who answered the recordings replayed: the live providers, the fake one,
            or both; empty when no recording was replayed.
    """

    scores: list[Annotated[float, Field(ge=0.0, le=1.0)]]
    model: str
    neurons: float = Field(default=0.0, ge=0.0)
    replayed_from: frozenset[RecordSource] = frozenset()


class BreakerState(StrEnum):
    """Where a model endpoint's circuit breaker stands.

    `closed` lets calls through; `open` turns them away after repeated failures; `half_open`
    lets one probe through to learn whether the endpoint has recovered.
    """

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class ModelStatus(_Value):
    """What the gateway knows right now about one model.

    Attributes:
        model: The model's id.
        provider: Its provider.
        tiers: The tiers it serves; the fake models name the tiers they stand in for.
        limits: The limits in force by name (`rpm`, `rpd`, `tpm`, `tpd`): the registry's, or
            lower ones a provider reported in its headers.
        limits_source: Where the registry's limits come from, with the date they were read.
        available: Whether calls may go to it: `false` once it answered 404, or while its
            provider refuses the credentials.
        requests_left: The requests its minute window still admits; `None` without a minute
            limit or while quotas do not apply.
        tokens_left: The tokens its minute window still admits; `None` likewise.
        breaker: The state of its endpoint's circuit breaker.
        requests_left_today: The requests its day window still admits, lowered to what the
            provider reports remaining for the day (so it counts other use of the same
            credentials too); `None` without a day limit or while quotas do not apply.
    """

    model: str
    provider: str
    tiers: list[Tier] = Field(default_factory=list)
    limits: dict[str, int] = Field(default_factory=dict)
    limits_source: str | None = None
    available: bool = True
    requests_left: int | None = None
    tokens_left: int | None = None
    breaker: BreakerState = BreakerState.CLOSED
    requests_left_today: int | None = None


class GatewayStatus(_Value):
    """What a gateway knows right now, for the AI usage card.

    Attributes:
        mode: How it reaches models.
        record_source: Who answers a call that is not recorded yet, while recording.
        day: The UTC day its daily limits count, from its ticker.
        embedding_model: The id vectors are stored under.
        reranker_model: The reranker's id; `None` while reranking is off.
        models: Every model it knows, in the registry's order.
        daily_neurons: The Workers AI account's neurons a day; `None` when no provider has such
            a limit.
        interactive_reserve: The share of every daily limit kept for interactive calls.
    """

    mode: LlmMode
    record_source: RecordSource
    day: date
    embedding_model: str
    reranker_model: str | None
    models: list[ModelStatus] = Field(default_factory=list)
    daily_neurons: float | None = None
    interactive_reserve: float = Field(default=0.4, ge=0.0, lt=1.0)
