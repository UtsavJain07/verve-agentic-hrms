"""The one way to a model: `Gateway`, and the ways to build one.

Every model call goes through a `Gateway`: chat (`complete`, `stream`, `structured`), `embed`
and `rerank`. A caller builds a request; the gateway renders the prompt, checks the budgets,
answers from the recordings when its mode replays, else picks the model and reaches it through
quotas, retries, failover and breakers (`dispatch.Dispatcher`), records the answer when its mode
records, writes one usage-ledger row per model call and answers in its own types, so callers
never see a provider.

The modes (`LLM_MODE`):

- `live`: Groq for chat, Workers AI (through the embedding cache) for vectors and scores, with
  quotas and breakers;
- `record`: the record source (`LLM_RECORD_SOURCE`, the live providers or the fake one) answers,
  and every call is recorded;
- `replay`: the recordings answer; a call without one raises `CassetteMiss`, unless no enabled
  model could take it: then it raises `ProviderUnavailable`, as it did when it was recorded;
- `replay_or_record`: a recorded call is replayed, any other answered by the record source and
  recorded;
- `fake`: the fake provider answers, without quotas unless `Gateway.fake(limits=True)`.

In the test profile no provider is ever reached over the network: a call that would be raises
`ProviderUnavailable("network calls are off in the test profile")`. Without `GROQ_API_KEY` (or
the Cloudflare account and token) a live call raises `ProviderUnavailable("not configured")` at
once.

`gateway_from_settings` builds the gateway of a process (the API's lifespan, the worker, the
seed); `Gateway.fake` builds one on the fake provider for tests.
"""

import asyncio
import contextlib
import random
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Annotated, Any, Final, NamedTuple, Self, cast

from fastapi import Depends, Request
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm.breaker import Breakers
from verve.ai.llm.budgets import DailyBudgets
from verve.ai.llm.cassettes import (
    CassetteStore,
    ChatRecording,
    FileCassetteStore,
    Recordings,
    answered_by,
    canonical_sha256,
    chat_request,
)
from verve.ai.llm.dispatch import (
    HANG_MARGIN_SECONDS,
    Dispatcher,
    GuardedEmbedder,
    GuardedReranker,
    Plan,
    Refusing,
    Served,
    Trace,
)
from verve.ai.llm.embedding_cache import DatabaseEmbeddingCache, EmbeddingCache
from verve.ai.llm.embeddings import embed_texts
from verve.ai.llm.errors import (
    BudgetExceeded,
    CassetteMiss,
    DeadlineExceeded,
    ModelOutputError,
    ProviderUnavailable,
    QuotaExhausted,
    StructuredOutputError,
)
from verve.ai.llm.faults import Fault, FaultInjector, FaultKind, FaultOperation, parse_faults
from verve.ai.llm.ledger import (
    CallOperation,
    CallRecord,
    CallStatus,
    CassetteUse,
    DatabaseUsageSink,
    ErrorClass,
    MemoryUsageSink,
    UsageSink,
)
from verve.ai.llm.prompts import PromptRegistry
from verve.ai.llm.providers.base import (
    ChatProvider,
    Closable,
    EmbedProvider,
    FailureKind,
    ProviderCall,
    ProviderDelta,
    ProviderFailure,
    ProviderReply,
    RerankProvider,
)
from verve.ai.llm.providers.fake_chat import FakeChat, Script
from verve.ai.llm.providers.fake_vectors import FakeEmbedder, FakeReranker
from verve.ai.llm.providers.groq import GroqChat
from verve.ai.llm.providers.workers_ai import WorkersAiEmbedder, WorkersAiReranker
from verve.ai.llm.quota import (
    Estimate,
    FallbackQuotaStore,
    MemoryQuotaStore,
    QuotaScheduler,
    QuotaStore,
    RedisQuotaStore,
    WallTime,
    chat_estimate,
)
from verve.ai.llm.registry import (
    FAKE_CHAT_MODEL,
    FAKE_EMBED_MODEL,
    FAKE_RERANK_MODEL,
    ModelRegistry,
    ModelSpec,
    Operation,
    Timeouts,
    load_registry,
)
from verve.ai.llm.reranking import rerank_pairs
from verve.ai.llm.retry import RetryPolicy
from verve.ai.llm.route_cache import RouteCache
from verve.ai.llm.structured import (
    repair_request,
    strict_schema,
    tool_repair_request,
    validation_detail,
)
from verve.ai.llm.types import (
    BreakerState,
    BudgetClass,
    CallContext,
    EmbedKind,
    EmbedResult,
    GatewayStatus,
    LLMRequest,
    LLMResponse,
    Message,
    ModelStatus,
    Purpose,
    RerankResult,
    StreamDelta,
    StreamEnd,
    Structured,
    Tier,
)
from verve.ai.tracing import record_span
from verve.core.clock import SystemTicker, Ticker
from verve.core.config import AppProfile, LlmMode, LlmSettings, RecordSource
from verve.core.redis import RedisConnector
from verve.metrics import metrics

RERANKER_OFF: Final = "reranker disabled"
OFFLINE: Final = "network calls are off in the test profile"
NOT_CONFIGURED: Final = "not configured"
REPLAY_ONLY: Final = "replay answers from recordings only"
NO_MODEL: Final = "no model of the call is available"
# The finish reason of an answer whose tool calls were still not valid after their repair.
TOOL_ARGS_INVALID: Final = "tool_args_invalid"
# A bad JSON fault answers with this: JSON cut off in the middle.
BAD_JSON_TEXT: Final = '{"answer": '
BAD_TOOL_ARGS: Final = "the arguments are not JSON"
TOKENS_PER_MILLION: Final = 1_000_000
RECORDING_MODES: Final = frozenset({LlmMode.RECORD, LlmMode.REPLAY_OR_RECORD})
REPLAYING_MODES: Final = frozenset({LlmMode.REPLAY, LlmMode.REPLAY_OR_RECORD})
CHAT_TIERS: Final = (Tier.FAST, Tier.STRONG, Tier.GUARD, Tier.SAFETY, Tier.JUDGE)
GROQ: Final = "groq"
WORKERS_AI: Final = "workers_ai"
ACCOUNT_PLACEHOLDER: Final = "{account_id}"
# The metrics' model label of a call no model was chosen for.
UNCHOSEN_MODEL: Final = "none"
# A call refused for its provider's rate or quota, as the metrics count it.
RATE_LIMIT_CLASSES: Final = frozenset({ErrorClass.RATE_LIMITED, ErrorClass.QUOTA_EXHAUSTED})
MILLIS_PER_SECOND: Final = 1000


@dataclass(frozen=True, slots=True, kw_only=True)
class GatewayParts:
    """Everything a gateway is made of; `gateway_from_settings` and `Gateway.fake` fill it in.

    Attributes:
        mode: How models are reached.
        registry: The models, tiers, limits and settings.
        prompts: The prompt files.
        chat: The chat provider.
        embedder: The embedding provider.
        reranker: The rerank provider.
        ticker: Real time: latencies, waits, timeouts and the quota day.
        sink: The usage ledger.
        embed_model: The model vectors come from.
        rerank_model: The model scores come from.
        fake_chat: Whether the fake chat model answers every tier and pinned model (the fake
            provider's own answers); otherwise the registry's tiers are used.
        record_source: Who answers a call that is not recorded yet, while recording.
        quota: The quota scheduler; `None` when no quota applies.
        breakers: The endpoints' breakers; `None` when none applies.
        faults: Faults to act out before provider calls.
        cassettes: The recordings; `None` outside the record and replay modes.
        embedding_cache: The embedding cache, for vectors a live provider makes.
        daily_budgets: Each person's and everyone's daily tokens; `None` for no such budget.
        reranker_enabled: Whether `rerank` may be called.
        rng: The random generator retries jitter with.
        pins: The one model each pinned tier calls, with no failover, as a request's own
            `model` would; `None` pins nothing. A pin never enters a request's digest.
    """

    mode: LlmMode
    registry: ModelRegistry
    prompts: PromptRegistry
    chat: ChatProvider
    embedder: EmbedProvider
    reranker: RerankProvider
    ticker: Ticker
    sink: UsageSink
    embed_model: ModelSpec
    rerank_model: ModelSpec
    fake_chat: bool
    record_source: RecordSource = RecordSource.LIVE
    quota: QuotaScheduler | None = None
    breakers: Breakers | None = None
    faults: Sequence[Fault] = ()
    cassettes: CassetteStore | None = None
    embedding_cache: EmbeddingCache | None = None
    daily_budgets: DailyBudgets | None = None
    reranker_enabled: bool = True
    rng: random.Random = field(default_factory=lambda: random.Random(0))  # noqa: S311 - jitter
    pins: Mapping[Tier, str] | None = None


@dataclass(frozen=True, slots=True)
class _Prepared:
    """A chat call made ready: its messages, digest, estimate, candidates and deadline."""

    request: LLMRequest
    operation: CallOperation
    prompt_sha256: str
    messages: tuple[Message, ...]
    schema: Mapping[str, Any] | None
    canonical: dict[str, Any]
    request_sha256: str
    estimate: int
    models: tuple[ModelSpec, ...]
    started: float
    deadline: float


@dataclass(frozen=True, slots=True)
class _Answer:
    """A chat call's response, with the tool calls its arguments made unusable."""

    response: LLMResponse
    bad_tool_calls: tuple[str, ...] = ()


@dataclass(slots=True)
class _Opened:
    """A provider stream that has given its first item."""

    items: AsyncIterator[ProviderDelta | ProviderReply]
    first: ProviderDelta | ProviderReply


@dataclass(slots=True)
class _StreamState:
    """What a stream has given so far."""

    trace: Trace = field(default_factory=Trace)
    pieces: list[str] = field(default_factory=list)
    first_token_ms: int | None = None
    response: LLMResponse | None = None
    written: bool = False


class Gateway:
    """Calls the models for the rest of the application.

    Build one with `gateway_from_settings` or `Gateway.fake`, and close it with `aclose`.

    Args:
        parts: What the gateway is made of.

    Raises:
        ValueError: If a pin names a model the registry has no chat model for.
    """

    def __init__(self, parts: GatewayParts) -> None:
        self._parts = parts
        self._registry = parts.registry
        self._ticker = parts.ticker
        self._chat = parts.chat
        self._wall = WallTime(parts.ticker)
        self._dispatcher = Dispatcher(
            ticker=parts.ticker,
            quota=parts.quota,
            breakers=parts.breakers,
            faults=FaultInjector(parts.faults, parts.ticker),
            policy=RetryPolicy(parts.registry.retries, parts.rng),
            first_token_timeout=parts.registry.timeouts.first_token,
        )
        self._recordings = (
            None
            if parts.cassettes is None
            else Recordings.for_mode(parts.cassettes, parts.mode, parts.record_source)
        )
        self._route_cache = RouteCache(parts.ticker, enabled=parts.mode is LlmMode.LIVE)
        # A pin that names no chat model fails here, not at the first call of its tier.
        for model_id in (parts.pins or {}).values():
            self._pinned_model(model_id)

    @classmethod
    def fake(  # noqa: PLR0913 - keyword-only: the contract's four, then what tests add
        cls,
        *,
        faults: Sequence[Fault] = (),
        ticker: Ticker | None = None,
        limits: bool = False,
        scripts: Mapping[Purpose, Script] | None = None,
        prompts: PromptRegistry | None = None,
        sink: UsageSink | None = None,
        quota_store: QuotaStore | None = None,
        user_daily_tokens: int | None = None,
        global_daily_tokens: int | None = None,
    ) -> Self:
        """Return a gateway on the fake provider, for tests.

        Without limits, the fake models answer every tier, as in `fake` mode. With limits (the
        resilience tests), the registry's chat tiers are used, every model answered by the fake
        chat provider under its own id and limits, and the fake vector models stand in for the
        embed and rerank tiers' models with their limits and neuron rates (so their vectors stay
        comparable with those of a gateway without limits); quotas and breakers apply.

        Args:
            faults: Failures to act out before provider calls.
            ticker: Real time: a test's own ticker, or the system's when omitted.
            limits: Whether the models' quotas and breakers apply.
            scripts: Answers for purposes the fake has none for, or to replace its own.
            prompts: The prompts; the package's prompt files when omitted.
            sink: The usage ledger; a new one in memory when omitted.
            quota_store: Where the quotas are kept, with limits; a new one in memory when
                omitted.
            user_daily_tokens: A person's daily budget; `None` for none.
            global_daily_tokens: Everyone's daily interactive budget; `None` for none.

        Returns:
            The gateway, in `fake` mode.
        """
        clock = ticker or SystemTicker()
        registry = load_registry()
        if limits:
            registry = limits_registry(registry)
        usage = sink or MemoryUsageSink()
        daily = None
        if user_daily_tokens is not None or global_daily_tokens is not None:
            daily = DailyBudgets(
                usage, user_tokens=user_daily_tokens, global_tokens=global_daily_tokens
            )
        return cls(
            GatewayParts(
                mode=LlmMode.FAKE,
                registry=registry,
                prompts=prompts if prompts is not None else PromptRegistry.load(),
                chat=FakeChat(scripts),
                embedder=FakeEmbedder(),
                reranker=FakeReranker(),
                ticker=clock,
                sink=usage,
                embed_model=registry.models[FAKE_EMBED_MODEL.id],
                rerank_model=registry.models[FAKE_RERANK_MODEL.id],
                fake_chat=not limits,
                quota=(
                    QuotaScheduler(registry, quota_store or MemoryQuotaStore(), clock)
                    if limits
                    else None
                ),
                breakers=Breakers(registry.breaker, clock) if limits else None,
                faults=faults,
                daily_budgets=daily,
            )
        )

    @property
    def ticker(self) -> Ticker:
        """The gateway's real time.

        A request's `deadline` is a reading of it: `gateway.ticker.monotonic() + 30` gives a
        call 30 seconds, in virtual time too when a test hands the gateway a manual ticker.
        """
        return self._ticker

    @property
    def quota(self) -> QuotaScheduler | None:
        """The quota scheduler, when quotas apply; tests read its limits and windows."""
        return self._dispatcher.quota

    def tier_enabled(self, tier: Tier) -> bool:
        """Whether the registry holds an enabled model in `tier`, whatever the mode.

        The fake answers every tier in `fake` mode, so the mode says nothing about whether a
        tier is in use: callers ask this before a call that only an enabled tier makes (the
        guard model, the safety classifier), so a disabled tier costs no call in any mode.
        """
        return bool(self._registry.tier_models(tier))

    async def complete(self, request: LLMRequest) -> LLMResponse:
        """Return the model's whole answer to a request.

        Tool calls that could not be used (arguments that are not a JSON object, or that the
        provider found do not match the tool's parameters) get one repair call; if the repaired
        answer still has such calls, it is returned with only its valid calls and the finish
        reason `tool_args_invalid`. A replay makes the repair call its recording run made, and
        that call is answered from its own recording.
        """
        answer = await self._chat_call(request, CallOperation.CHAT)
        if not answer.bad_tool_calls:
            return answer.response
        repair = tool_repair_request(request, answer.response.text, answer.bad_tool_calls)
        repaired = await self._chat_call(repair, CallOperation.CHAT)
        if not repaired.bad_tool_calls:
            return repaired.response
        return repaired.response.model_copy(update={"finish_reason": TOOL_ARGS_INVALID})

    async def stream(self, request: LLMRequest) -> AsyncIterator[StreamDelta | StreamEnd]:
        """Yield the answer piece by piece, then one `StreamEnd` with the whole response.

        A stream that gives nothing within the first-token timeout is retried or moves to the
        next model; once a piece has been yielded, a failure reaches the caller. Closing the
        generator closes the provider's stream.
        """
        prepared = self._prepare(request, CallOperation.STREAM, None)
        state = _StreamState()
        try:
            await self._check_budgets(prepared)
            async with contextlib.aclosing(self._pieces(prepared, state)) as pieces:
                async for piece in pieces:
                    yield StreamDelta(text=piece)
            response = cast("LLMResponse", state.response)
            self._spend(request, response)
            state.written = True
            await self._write_chat(prepared, state.trace, response=response)
            yield StreamEnd(response=response)
        except BaseException as error:
            if not state.written:
                await self._write_chat(
                    prepared, state.trace, error=error, first_token_ms=state.first_token_ms
                )
            raise

    async def structured[ModelT: BaseModel](
        self, request: LLMRequest, schema: type[ModelT]
    ) -> Structured[ModelT]:
        """Return the answer as `schema`'s model, after at most one repair call.

        In live mode a routing call that exactly repeats one of the last 10 minutes is answered
        from the route cache: no call is made, so the ledger and the budgets see nothing.

        Raises:
            StructuredOutputError: If the repaired answer does not match the schema either.
        """
        strict = strict_schema(schema)
        digest = self._route_digest(request, strict)
        hit = self._route_cache.get(digest)
        if hit is not None:
            value = schema.model_validate_json(hit.text)
            return Structured(value=value, response=hit, repaired=False, cached=True)
        answer = await self._structured(request, schema, strict)
        self._route_cache.put(digest, answer.response)
        return answer

    async def _structured[ModelT: BaseModel](
        self, request: LLMRequest, schema: type[ModelT], strict: Mapping[str, Any]
    ) -> Structured[ModelT]:
        answer = await self._chat_call(request, CallOperation.STRUCTURED, strict)
        try:
            value = schema.model_validate_json(answer.response.text)
        except ValidationError as invalid:
            repair = repair_request(request, answer.response.text, validation_detail(invalid))
        else:
            return Structured(value=value, response=answer.response, repaired=False)
        parsed: list[ModelT] = []

        def accept(response: LLMResponse) -> None:
            try:
                parsed.append(schema.model_validate_json(response.text))
            except ValidationError as again:
                raise StructuredOutputError(
                    "The answer did not match its schema, even after a repair."
                ) from again

        repaired = await self._chat_call(repair, CallOperation.STRUCTURED, strict, accept)
        return Structured(value=parsed[0], response=repaired.response, repaired=True)

    async def embed(
        self, texts: Sequence[str], *, kind: EmbedKind, call: CallContext
    ) -> EmbedResult:
        """Return one vector per text, in their order, stored under `embedding_model()`."""
        model = self._parts.embed_model
        if not texts:
            return EmbedResult(vectors=[], model=model.stored_id)
        started = self._ticker.monotonic()
        trace = Trace()
        plan = self._vector_plan(call, FaultOperation.EMBED, Tier.EMBED, self._timeouts.embed)
        provider = GuardedEmbedder(self._dispatcher, self._parts.embedder, plan, trace)
        try:
            result = await embed_texts(
                texts,
                kind=kind,
                provider=provider,
                model=model,
                timeout=self._timeouts.embed,
                cache=self._parts.embedding_cache,
                recordings=self._recordings,
            )
        except BaseException as error:
            await self._write_vectors(
                CallOperation.EMBED, call, model, trace, started, items=len(texts), error=error
            )
            raise
        await self._write_vectors(
            CallOperation.EMBED,
            call,
            model,
            trace,
            started,
            items=len(texts),
            neurons=result.neurons,
            replayed_from=result.replayed_from,
        )
        return result

    async def rerank(
        self, query: str, passages: Sequence[str], *, call: CallContext
    ) -> RerankResult:
        """Return how well each passage answers the query, from 0 to 1, in their order.

        Raises:
            ProviderUnavailable: If reranking is turned off (`RERANKER_ENABLED=false`); no call
                is made.
        """
        model = self._parts.rerank_model
        if not self._parts.reranker_enabled:
            raise ProviderUnavailable(self._parts.reranker.name, RERANKER_OFF)
        if not passages:
            return RerankResult(scores=[], model=model.id)
        started = self._ticker.monotonic()
        trace = Trace()
        plan = self._vector_plan(call, FaultOperation.RERANK, Tier.RERANK, self._timeouts.rerank)
        provider = GuardedReranker(self._dispatcher, self._parts.reranker, plan, trace)
        try:
            result = await rerank_pairs(
                query,
                passages,
                provider=provider,
                model=model,
                timeout=self._timeouts.rerank,
                recordings=self._recordings,
            )
        except BaseException as error:
            await self._write_vectors(
                CallOperation.RERANK, call, model, trace, started, items=len(passages), error=error
            )
            raise
        await self._write_vectors(
            CallOperation.RERANK,
            call,
            model,
            trace,
            started,
            items=len(passages),
            neurons=result.neurons,
            replayed_from=result.replayed_from,
        )
        return result

    def embedding_model(self) -> str:
        """Return the id vectors are stored under, with its pooling when it has one."""
        return self._parts.embed_model.stored_id

    def reranker_model(self) -> str | None:
        """Return the reranker's id, or `None` while reranking is turned off."""
        return self._parts.rerank_model.id if self._parts.reranker_enabled else None

    def status(self) -> GatewayStatus:
        """Return what the gateway knows right now, for the AI usage card."""
        embed_provider = self._registry.providers.get(self._parts.embed_model.provider)
        return GatewayStatus(
            mode=self._parts.mode,
            record_source=self._parts.record_source,
            day=self._ticker.utc_day(),
            embedding_model=self.embedding_model(),
            reranker_model=self.reranker_model(),
            models=[self._model_status(model) for model in self._models_in_use()],
            daily_neurons=None if embed_provider is None else embed_provider.daily_neurons,
            interactive_reserve=self._registry.interactive_reserve,
        )

    async def aclose(self) -> None:
        """Close the providers' connections."""
        providers = (self._chat, self._parts.embedder, self._parts.reranker)
        closing = {id(provider): provider for provider in providers}
        for provider in closing.values():
            if isinstance(provider, Closable):
                await provider.aclose()

    # Chat.

    @property
    def _timeouts(self) -> Timeouts:
        return self._registry.timeouts

    def _prepare(
        self,
        request: LLMRequest,
        operation: CallOperation,
        schema: Mapping[str, Any] | None,
    ) -> _Prepared:
        """Render the prompt and work out the call's digest, estimate, models and deadline.

        Raises:
            PromptError: If the prompt reference does not match the prompt files.
            ValueError: If the request, or its tier's pin, names a model the registry does not
                list.
        """
        started = self._ticker.monotonic()
        rendered = self._parts.prompts.render(request.prompt)
        messages = (*rendered.messages, *request.messages)
        canonical = chat_request(
            request, prompt_sha256=rendered.prompt_sha256, messages=messages, response_schema=schema
        )
        deadline = request.deadline
        return _Prepared(
            request=request,
            operation=operation,
            prompt_sha256=rendered.prompt_sha256,
            messages=messages,
            schema=schema,
            canonical=canonical,
            request_sha256=canonical_sha256(canonical),
            estimate=chat_estimate(messages, request.tools, request.max_output_tokens),
            models=self._chat_models(request),
            started=started,
            deadline=started + self._timeouts.chat if deadline is None else deadline,
        )

    def _route_digest(self, request: LLMRequest, schema: Mapping[str, Any]) -> str | None:
        """Return the digest the route cache keeps a routing call under; `None` for others."""
        if not self._route_cache.enabled or request.purpose is not Purpose.ROUTE:
            return None
        rendered = self._parts.prompts.render(request.prompt)
        messages = (*rendered.messages, *request.messages)
        canonical = chat_request(
            request, prompt_sha256=rendered.prompt_sha256, messages=messages, response_schema=schema
        )
        return canonical_sha256(canonical)

    def _chat_models(self, request: LLMRequest) -> tuple[ModelSpec, ...]:
        """Return the models a chat request may go to, in the order they are tried."""
        if request.model is not None:
            return self._pinned_model(request.model)
        tier = cast("Tier", request.tier)
        pins = self._parts.pins
        if pins is not None and tier in pins:
            return self._pinned_model(pins[tier])
        if self._parts.fake_chat:
            return (FAKE_CHAT_MODEL,)
        models = tuple(self._registry.tier_models(tier))
        quota = self._dispatcher.quota
        if request.purpose is not Purpose.SPECIALIST or quota is None:
            return models
        # A specialist's tool rounds go to the model with the most room left: the most tokens
        # this minute, then the most requests today; ties keep the tier's order.
        return tuple(sorted(models, key=lambda model: [-left for left in quota.headroom(model)]))

    def _pinned_model(self, model_id: str) -> tuple[ModelSpec, ...]:
        """Return the one model a pin names, or nothing while it is disabled: no failover."""
        pinned = self._registry.model(model_id)
        if pinned is None or pinned.operation is not Operation.CHAT:
            raise ValueError(f"The registry has no chat model {model_id}.")
        if self._parts.fake_chat:
            return (FAKE_CHAT_MODEL,)
        return (pinned,) if pinned.enabled else ()

    async def _chat_call(
        self,
        request: LLMRequest,
        operation: CallOperation,
        schema: Mapping[str, Any] | None = None,
        accept: Callable[[LLMResponse], None] | None = None,
    ) -> _Answer:
        """Make one chat call and write its ledger row; `accept` may still refuse the answer."""
        prepared = self._prepare(request, operation, schema)
        trace = Trace()
        try:
            await self._check_budgets(prepared)
            answer = await self._answer(prepared, trace)
            if accept is not None:
                accept(answer.response)
        except BaseException as error:
            await self._write_chat(prepared, trace, error=error)
            raise
        self._spend(request, answer.response)
        await self._write_chat(prepared, trace, response=answer.response)
        return answer

    async def _check_budgets(self, prepared: _Prepared) -> None:
        """Refuse a call that would pass its run's, its person's or everyone's budget."""
        request = prepared.request
        if request.run_budget is not None:
            request.run_budget.check(prepared.estimate)
        if self._parts.daily_budgets is not None:
            await self._parts.daily_budgets.check(
                prepared.estimate,
                user_id=request.user_id,
                interactive=request.budget_class is BudgetClass.INTERACTIVE,
                day=self._ticker.utc_day(),
                day_left=self._wall.day_left(),
            )

    def _spend(self, request: LLMRequest, response: LLMResponse) -> None:
        if request.run_budget is not None:
            usage = response.usage
            request.run_budget.spend(usage.input_tokens + usage.output_tokens)

    async def _answer(self, prepared: _Prepared, trace: Trace) -> _Answer:
        """Answer from the recordings when the mode replays, else from a model."""
        recording = self._replayed(prepared)
        if recording is not None:
            trace.cassette, trace.source = CassetteUse.HIT, recording.source
            return _Answer(self._recorded_response(prepared, recording), recording.bad_tool_calls)
        served: Served[ProviderReply] = await self._dispatch(
            prepared, trace, self._send_chat(prepared)
        )
        reply = served.value
        await self._dispatcher.settle(served, tokens=_tokens(reply), headers=reply.headers)
        self._record(prepared, reply, (reply.text,), trace)
        response = self._response(prepared, reply, trace)
        return _Answer(response, reply.bad_tool_calls)

    def _replayed(self, prepared: _Prepared) -> ChatRecording | None:
        """Return the call's recording when the mode replays; a strict miss raises.

        A call that no enabled model could take was unavailable when the run was recorded, so
        nothing was recorded for it: a strict replay answers it the same way instead of as a miss.

        Raises:
            ProviderUnavailable: If the mode is `replay`, the call has no recording and no enabled
                model.
            CassetteMiss: If the mode is `replay` and the call has no recording.
        """
        store = self._parts.cassettes
        if store is None or self._parts.mode not in REPLAYING_MODES:
            return None
        recording = store.get_chat(prepared.canonical)
        if recording is None and self._parts.mode is LlmMode.REPLAY:
            if not prepared.models:
                raise ProviderUnavailable(self._chat.name, NO_MODEL)
            raise store.chat_miss(prepared.canonical)
        return recording

    def _record(
        self, prepared: _Prepared, reply: ProviderReply, pieces: Sequence[str], trace: Trace
    ) -> None:
        """Record the answer when the mode records."""
        store = self._parts.cassettes
        if store is None or self._parts.mode not in RECORDING_MODES:
            return
        recording = ChatRecording(
            text=reply.text,
            deltas=tuple(pieces),
            tool_calls=reply.tool_calls,
            finish_reason=reply.finish_reason,
            usage=reply.usage,
            provider=self._chat.name,
            model=reply.model,
            source=self._parts.record_source,
            bad_tool_calls=reply.bad_tool_calls,
        )
        store.put_chat(prepared.canonical, recording)
        trace.cassette, trace.source = CassetteUse.RECORDED, self._parts.record_source

    async def _dispatch[T](
        self,
        prepared: _Prepared,
        trace: Trace,
        send: Callable[[ModelSpec, float, Fault | None], Any],
    ) -> Served[T]:
        """Send the call to its models, through the dispatcher."""
        if isinstance(self._chat, Refusing):
            raise self._chat.error()
        if not prepared.models:
            raise ProviderUnavailable(self._chat.name, NO_MODEL)
        request = prepared.request
        plan = Plan(
            operation=FaultOperation.CHAT,
            tier=request.tier,
            budget_class=request.budget_class,
            deadline=prepared.deadline,
            timeout=self._timeouts.chat,
        )
        estimate = Estimate(tokens=prepared.estimate)
        served: Served[T] = await self._dispatcher.run(prepared.models, plan, estimate, send, trace)
        return served

    def _provider_call(self, prepared: _Prepared, model: ModelSpec, seconds: float) -> ProviderCall:
        return ProviderCall(
            request=prepared.request,
            model=model,
            messages=prepared.messages,
            response_schema=prepared.schema,
            timeout=seconds,
            first_token_timeout=min(seconds, self._timeouts.first_token),
        )

    def _send_chat(self, prepared: _Prepared) -> Callable[..., Any]:
        """Return how one attempt asks a model for its whole answer."""

        async def send(model: ModelSpec, seconds: float, fault: Fault | None) -> ProviderReply:
            if fault is not None and fault.kind is FaultKind.SLOW_FIRST_TOKEN:
                # A whole answer waits for its first token like any other: it only comes late.
                await self._ticker.sleep(self._timeouts.first_token + HANG_MARGIN_SECONDS)
            reply = await self._chat.chat(self._provider_call(prepared, model, seconds))
            return _spoiled(reply, fault)

        return send

    def _response(self, prepared: _Prepared, reply: ProviderReply, trace: Trace) -> LLMResponse:
        return LLMResponse(
            text=reply.text,
            tool_calls=list(reply.tool_calls),
            finish_reason=reply.finish_reason,
            usage=reply.usage,
            model=reply.model,
            provider=self._chat.name,
            cassette=trace.cassette.value,
            source=trace.source,
            retries=trace.retries,
            failover_from=trace.failover_from,
            latency_ms=self._since(prepared.started),
            request_sha256=prepared.request_sha256,
        )

    def _recorded_response(self, prepared: _Prepared, recording: ChatRecording) -> LLMResponse:
        return LLMResponse(
            text=recording.text,
            tool_calls=list(recording.tool_calls),
            finish_reason=recording.finish_reason,
            usage=recording.usage,
            model=recording.model,
            provider=recording.provider,
            cassette=CassetteUse.HIT.value,
            source=recording.source,
            latency_ms=self._since(prepared.started),
            request_sha256=prepared.request_sha256,
        )

    # Streams.

    async def _pieces(self, prepared: _Prepared, state: _StreamState) -> AsyncGenerator[str]:
        """Yield the answer's pieces, from the recordings or a model.

        The whole response goes in `state` once the last piece is out.
        """
        recording = self._replayed(prepared)
        if recording is not None:
            state.trace.cassette, state.trace.source = CassetteUse.HIT, recording.source
            for piece in recording.deltas or (recording.text,):
                self._got_piece(prepared, state, piece)
                yield piece
            response = self._recorded_response(prepared, recording)
            state.response = response.model_copy(update={"first_token_ms": state.first_token_ms})
            return
        served: Served[_Opened] = await self._dispatch(
            prepared, state.trace, self._send_stream(prepared)
        )
        opened = served.value
        settled = False
        try:
            item: ProviderDelta | ProviderReply | None = opened.first
            while isinstance(item, ProviderDelta):
                self._got_piece(prepared, state, item.text)
                yield item.text
                item = await self._next_item(opened, served.model, prepared)
            if item is None:
                raise ModelOutputError("The answer's stream ended before the answer did.")
            if not state.pieces and item.text:
                self._got_piece(prepared, state, item.text)
                yield item.text
            await self._dispatcher.settle(served, tokens=_tokens(item), headers=item.headers)
            settled = True
        finally:
            await _close(opened.items)
            if not settled:
                # The provider was reached: the reservation keeps its estimate.
                await self._dispatcher.settle(served)
        self._record(prepared, item, state.pieces, state.trace)
        response = self._response(prepared, item, state.trace)
        state.response = response.model_copy(update={"first_token_ms": state.first_token_ms})

    def _got_piece(self, prepared: _Prepared, state: _StreamState, piece: str) -> None:
        if state.first_token_ms is None:
            state.first_token_ms = self._since(prepared.started)
        state.pieces.append(piece)

    def _send_stream(self, prepared: _Prepared) -> Callable[..., Any]:
        """Return how one attempt opens a model's stream and waits for its first item."""

        async def send(model: ModelSpec, seconds: float, fault: Fault | None) -> _Opened:
            call = self._provider_call(prepared, model, seconds)
            if fault is not None and fault.kind in {FaultKind.BAD_JSON, FaultKind.BAD_TOOL_ARGS}:
                # A bad answer streams as one piece, the spoiled whole.
                reply = _spoiled(await self._chat.chat(call), fault)
                if not reply.text:
                    return _Opened(_items_of(), reply)
                return _Opened(_items_of(reply), ProviderDelta(text=reply.text))
            items = self._chat.stream(call)
            slow = fault is not None and fault.kind is FaultKind.SLOW_FIRST_TOKEN
            try:
                first = await self._dispatcher.race(
                    self._first_item(items, slow=slow), call.first_token_timeout
                )
            except BaseException:
                await _close(items)
                raise
            return _Opened(items, first)

        return send

    async def _first_item(
        self, items: AsyncIterator[ProviderDelta | ProviderReply], *, slow: bool
    ) -> ProviderDelta | ProviderReply:
        if slow:
            await self._ticker.sleep(self._timeouts.first_token + HANG_MARGIN_SECONDS)
        first = await anext(items, None)
        if first is None:
            raise ProviderFailure(FailureKind.EMPTY)
        return first

    async def _next_item(
        self, opened: _Opened, model: ModelSpec, prepared: _Prepared
    ) -> ProviderDelta | ProviderReply | None:
        """Return the stream's next item; once a piece is out, a failure ends the call."""
        left = prepared.deadline - self._ticker.monotonic()
        try:
            return await self._dispatcher.race(anext(opened.items, None), left)
        except ProviderFailure as failure:
            if failure.kind is FailureKind.TIMEOUT:
                raise DeadlineExceeded(model.provider) from failure
            raise ProviderUnavailable(model.provider, "the stream broke off") from failure

    # Embedding and reranking.

    def _vector_plan(
        self, call: CallContext, operation: FaultOperation, tier: Tier, timeout: float
    ) -> Plan:
        return Plan(
            operation=operation,
            tier=tier,
            budget_class=call.budget_class,
            deadline=call.deadline,
            timeout=timeout,
        )

    def _vector_cassette(
        self, trace: Trace, replayed_from: frozenset[RecordSource]
    ) -> tuple[CassetteUse, RecordSource | None]:
        """Return what a vector call did with the recordings, by mode, and who answered them."""
        mode = self._parts.mode
        if self._recordings is None:
            return CassetteUse.NONE, None
        if mode is LlmMode.REPLAY or (mode is LlmMode.REPLAY_OR_RECORD and not trace.reached):
            return CassetteUse.HIT, answered_by(replayed_from)
        return CassetteUse.RECORDED, answered_by({*replayed_from, self._parts.record_source})

    # The usage ledger.

    async def _write_chat(
        self,
        prepared: _Prepared,
        trace: Trace,
        *,
        response: LLMResponse | None = None,
        error: BaseException | None = None,
        first_token_ms: int | None = None,
    ) -> None:
        request = prepared.request
        model = trace.model
        call = CallRecord(
            quota_day=self._ticker.utc_day(),
            operation=prepared.operation,
            purpose=request.purpose,
            mode=self._parts.mode,
            budget_class=request.budget_class,
            tier=request.tier,
            provider=self._served_by(response, trace),
            model=response.model if response is not None else (model.id if model else None),
            cassette=trace.cassette,
            source=trace.source,
            prompt_id=request.prompt.id,
            prompt_version=request.prompt.version,
            prompt_sha256=prepared.prompt_sha256,
            tokens_in=0 if response is None else response.usage.input_tokens,
            tokens_out=0 if response is None else response.usage.output_tokens,
            latency_ms=self._since(prepared.started),
            first_token_ms=response.first_token_ms if response is not None else first_token_ms,
            retries=trace.retries,
            failover_from=trace.failover_from,
            status=CallStatus.OK if error is None else CallStatus.ERROR,
            error_class=None if error is None else error_class(error, trace.failure),
            request_sha256=prepared.request_sha256,
            run_id=request.run_id,
            user_id=request.user_id,
            cost_equivalent_usd=self._chat_cost(response, trace),
        )
        trace_call(call)
        measure_call(call)
        await self._parts.sink.record(call)

    def _served_by(self, response: LLMResponse | None, trace: Trace) -> str | None:
        if response is not None:
            return response.provider
        return self._chat.name if trace.model is not None else None

    def _chat_cost(self, response: LLMResponse | None, trace: Trace) -> float | None:
        """Return what the call would cost on the paid plan; `None` unless a provider answered."""
        if response is None or trace.cassette is CassetteUse.HIT:
            return None
        model = self._registry.model(response.model)
        if model is None or model.price_per_million_usd is None:
            return None
        tokens = response.usage.input_tokens + response.usage.output_tokens
        return tokens * model.price_per_million_usd / TOKENS_PER_MILLION

    async def _write_vectors(  # noqa: PLR0913 - keyword-only after the call's identity
        self,
        operation: CallOperation,
        call: CallContext,
        model: ModelSpec,
        trace: Trace,
        started: float,
        *,
        items: int = 0,
        neurons: float = 0.0,
        replayed_from: frozenset[RecordSource] = frozenset(),
        error: BaseException | None = None,
    ) -> None:
        cassette, source = (
            (CassetteUse.NONE, None) if error else self._vector_cassette(trace, replayed_from)
        )
        rate = model.neurons_per_million_tokens
        tokens = 0 if not rate else round(neurons * TOKENS_PER_MILLION / rate)
        price = model.price_per_million_usd
        answered = error is None and cassette is not CassetteUse.HIT and tokens > 0
        record = CallRecord(
            quota_day=self._ticker.utc_day(),
            operation=operation,
            purpose=call.purpose,
            mode=self._parts.mode,
            budget_class=call.budget_class,
            tier=Tier.EMBED if operation is CallOperation.EMBED else Tier.RERANK,
            provider=self._vector_provider(operation),
            model=model.id,
            cassette=cassette,
            source=source,
            tokens_in=tokens,
            items=items,
            neurons=neurons if rate else None,
            latency_ms=self._since(started),
            retries=trace.retries,
            status=CallStatus.OK if error is None else CallStatus.ERROR,
            error_class=None if error is None else error_class(error, trace.failure),
            run_id=call.run_id,
            user_id=call.user_id,
            cost_equivalent_usd=(
                tokens * price / TOKENS_PER_MILLION if answered and price is not None else None
            ),
        )
        trace_call(record)
        measure_call(record)
        await self._parts.sink.record(record)

    def _vector_provider(self, operation: CallOperation) -> str:
        if operation is CallOperation.EMBED:
            return self._parts.embedder.name
        return self._parts.reranker.name

    # Status.

    def _models_in_use(self) -> list[ModelSpec]:
        """Return the models the gateway may call, in the registry's order."""
        if self._parts.fake_chat:
            chat = [FAKE_CHAT_MODEL]
        else:
            chat = [model for tier in CHAT_TIERS for model in self._registry.tier_models(tier)]
        wanted = {model.id for model in (*chat, self._parts.embed_model, self._parts.rerank_model)}
        return [model for model_id, model in self._registry.models.items() if model_id in wanted]

    def _model_status(self, model: ModelSpec) -> ModelStatus:
        quota = self._dispatcher.quota
        breakers = self._dispatcher.breakers
        limits = model.limits if quota is None else quota.limits(model)
        left = (None, None) if quota is None else quota.minute_left(model)
        breaker = (
            BreakerState.CLOSED if breakers is None else breakers.state(model.provider, model.id)
        )
        return ModelStatus(
            model=model.id,
            provider=model.provider,
            tiers=self._registry.tiers_of(model.id),
            limits=limits.as_dict(),
            limits_source=model.limits_source,
            available=self._dispatcher.available(model),
            requests_left=left[0],
            tokens_left=left[1],
            breaker=breaker,
            requests_left_today=None if quota is None else quota.requests_left_today(model),
        )

    def _since(self, started: float) -> int:
        """Return the whole milliseconds since `started`, a ticker reading."""
        return max(0, round((self._ticker.monotonic() - started) * 1000))


def trace_call(call: CallRecord) -> None:
    """Record a model call's `llm.call` span from its ledger row, which it only reads."""
    attempt = call.retries + 1
    attributes: dict[str, str | int] = {
        "verve.purpose": call.purpose.value,
        "verve.cassette": call.cassette.value,
        "verve.tokens.input": call.tokens_in,
        "verve.tokens.output": call.tokens_out,
        "verve.latency_ms": call.latency_ms,
        "verve.attempt": attempt,
    }
    optional = {
        "verve.tier": call.tier,
        "verve.model": call.model,
        "verve.provider": call.provider,
        "verve.source": call.source,
        "verve.run_id": call.run_id,
    }
    attributes |= {key: str(value) for key, value in optional.items() if value is not None}
    error = None if call.error_class is None else call.error_class.value
    record_span("llm.call", duration_ms=call.latency_ms, error_class=error, **attributes)


def measure_call(call: CallRecord) -> None:
    """Count a model call, its tokens and its duration in the metrics from its ledger row.

    Like the span, it only reads the row; with metrics off it does nothing.
    """
    metrics().llm_call(
        model=call.model or UNCHOSEN_MODEL,
        purpose=call.purpose.value,
        outcome=call_outcome(call),
        input_tokens=call.tokens_in,
        output_tokens=call.tokens_out,
        seconds=call.latency_ms / MILLIS_PER_SECOND,
        failover_from=call.failover_from,
    )


def call_outcome(call: CallRecord) -> str:
    """Return a call's outcome as the metrics count it.

    A failure is `rate_limited` (the provider's rate or quota) or `error`; a success is
    `replayed` from a recording, `fake` in fake mode, else `ok`.
    """
    if call.status is CallStatus.ERROR:
        return "rate_limited" if call.error_class in RATE_LIMIT_CLASSES else "error"
    if call.cassette is CassetteUse.HIT:
        return "replayed"
    if call.mode is LlmMode.FAKE:
        return "fake"
    return "ok"


def error_class(error: BaseException, failure: FailureKind | None) -> ErrorClass:
    """Return why a call failed, for its ledger row, from its error and its last failure."""
    if isinstance(error, QuotaExhausted):
        if failure is FailureKind.RATE_LIMITED:
            return ErrorClass.RATE_LIMITED
        return ErrorClass.QUOTA_EXHAUSTED
    if isinstance(error, ProviderUnavailable) and not isinstance(error, DeadlineExceeded):
        # A tier that ran out of models says what its models last did.
        return FAILURE_CLASSES.get(failure, ErrorClass.PROVIDER_UNAVAILABLE)
    for kind, value in ERROR_CLASSES:
        if isinstance(error, kind):
            return value
    return ErrorClass.PROVIDER_UNAVAILABLE


# The class of a call that ran out of models, by the last failure seen.
FAILURE_CLASSES: Final[Mapping[FailureKind | None, ErrorClass]] = {
    FailureKind.SERVER_ERROR: ErrorClass.SERVER_ERROR,
    FailureKind.EMPTY: ErrorClass.SERVER_ERROR,
    FailureKind.TIMEOUT: ErrorClass.TIMEOUT,
    FailureKind.RATE_LIMITED: ErrorClass.RATE_LIMITED,
}
# The class of every other error, by its type.
ERROR_CLASSES: Final[tuple[tuple[type[BaseException], ErrorClass], ...]] = (
    (GeneratorExit, ErrorClass.CANCELLED),
    (asyncio.CancelledError, ErrorClass.CANCELLED),
    (DeadlineExceeded, ErrorClass.DEADLINE),
    (BudgetExceeded, ErrorClass.BUDGET_EXCEEDED),
    (ModelOutputError, ErrorClass.INVALID_OUTPUT),
    (CassetteMiss, ErrorClass.CASSETTE_MISS),
)


def limits_registry(registry: ModelRegistry) -> ModelRegistry:
    """Return the registry of a fake gateway with limits.

    The chat tiers keep their models. The fake vector models take the place of the embed and
    rerank tiers' first models, with those models' limits, neuron rates and longest inputs, and
    the fake provider counts the daily neurons of theirs.
    """
    models = dict(registry.models)
    tiers = dict(registry.tiers)
    providers = dict(registry.providers)
    for tier, fake in ((Tier.EMBED, FAKE_EMBED_MODEL), (Tier.RERANK, FAKE_RERANK_MODEL)):
        real = registry.tier_models(tier)[0]
        models[fake.id] = replace(
            registry.models[fake.id],
            limits=real.limits,
            neurons_per_million_tokens=real.neurons_per_million_tokens,
            max_input_tokens=real.max_input_tokens,
        )
        tiers[tier] = (fake.id,)
        counted = registry.providers[real.provider].daily_neurons
        providers[fake.provider] = replace(providers[fake.provider], daily_neurons=counted)
    return replace(registry, providers=providers, models=models, tiers=tiers)


def gateway_from_settings(  # noqa: PLR0913 - keyword-only, one per injectable part
    settings: LlmSettings,
    *,
    sessions: async_sessionmaker[AsyncSession] | None,
    redis: RedisConnector | None,
    ticker: Ticker | None = None,
    pins: Mapping[Tier, str] | None = None,
    sink: UsageSink | None = None,
) -> Gateway:
    """Return the gateway of a process, as its settings say.

    Args:
        settings: The process's settings: the mode, the keys, the recordings, the faults, the
            budgets and the reranker switch.
        sessions: The sessions the usage ledger and the embedding cache use; `None` without a
            database (the ledger is then kept in memory, and no cache is used).
        redis: Where quotas are shared between processes; `None` keeps them in this process.
        ticker: Real time; the system's when omitted.
        pins: The one model each pinned tier calls; only evaluation processes pass any.
        sink: Where every call's usage goes; when omitted, the usage ledger (in memory without
            a database). Evaluation runs wrap that default to keep their day's request count.

    Returns:
        The gateway; close it with `aclose`.

    Raises:
        RegistryError: If `models.yaml` breaks a rule.
        PromptError: If a prompt file breaks a rule.
        ValueError: If `LLM_FAULTS` does not follow its format.
    """
    clock = ticker or SystemTicker()
    registry = load_registry()
    mode, source = settings.llm_mode, settings.llm_record_source
    if sink is None:
        sink = MemoryUsageSink() if sessions is None else DatabaseUsageSink(sessions)
    live = mode is LlmMode.LIVE or (mode in RECORDING_MODES and source is RecordSource.LIVE)
    offline = settings.app_profile is AppProfile.TEST
    routes = _routes(settings, registry, live=live, offline=offline)
    reach_live = live and not offline
    return Gateway(
        GatewayParts(
            mode=mode,
            registry=registry,
            prompts=PromptRegistry.load(),
            ticker=clock,
            sink=sink,
            record_source=source,
            quota=_scheduler(registry, redis, clock) if reach_live else None,
            breakers=Breakers(registry.breaker, clock) if reach_live else None,
            faults=parse_faults(settings.llm_faults),
            cassettes=_cassettes(settings, clock),
            embedding_cache=(
                DatabaseEmbeddingCache(sessions) if reach_live and sessions is not None else None
            ),
            daily_budgets=DailyBudgets(
                sink,
                user_tokens=settings.ai_daily_budget_user_tokens,
                global_tokens=settings.ai_daily_budget_global_tokens,
            ),
            reranker_enabled=settings.reranker_enabled,
            # Recorded and frozen runs jitter alike every time; others draw from the system.
            rng=random.Random(0) if settings.clock_frozen else random.Random(),  # noqa: S311 - jitter
            chat=routes.chat,
            embedder=routes.embedder,
            reranker=routes.reranker,
            embed_model=routes.embed_model,
            rerank_model=routes.rerank_model,
            fake_chat=routes.fake_chat,
            pins=pins,
        )
    )


class _Routes(NamedTuple):
    """The providers of a mode, and the models they answer as."""

    chat: ChatProvider
    embedder: EmbedProvider
    reranker: RerankProvider
    embed_model: ModelSpec
    rerank_model: ModelSpec
    fake_chat: bool


def _routes(
    settings: LlmSettings, registry: ModelRegistry, *, live: bool, offline: bool
) -> _Routes:
    """Return the providers and models of a mode: the fake ones, the live ones, or refusals."""
    embed_model = registry.tier_models(Tier.EMBED)[0]
    rerank_model = registry.tier_models(Tier.RERANK)[0]
    mode = settings.llm_mode
    if mode is LlmMode.FAKE:
        return _Routes(
            FakeChat(),
            FakeEmbedder(),
            FakeReranker(),
            registry.models[FAKE_EMBED_MODEL.id],
            registry.models[FAKE_RERANK_MODEL.id],
            fake_chat=True,
        )
    if mode is LlmMode.REPLAY:
        return _Routes(
            Refusing(GROQ, REPLAY_ONLY),
            Refusing(embed_model.provider, REPLAY_ONLY),
            Refusing(rerank_model.provider, REPLAY_ONLY),
            embed_model,
            rerank_model,
            fake_chat=False,
        )
    if not live:
        # Recording with the fake provider: chat as in `fake`, vectors under the live models'
        # ids, so replays look them up as they would live ones.
        return _Routes(
            FakeChat(), FakeEmbedder(), FakeReranker(), embed_model, rerank_model, fake_chat=True
        )
    embedder, reranker = _workers_ai(settings, registry, embed_model.provider, offline=offline)
    return _Routes(
        _groq(settings, registry, offline=offline),
        embedder,
        reranker,
        embed_model,
        rerank_model,
        fake_chat=False,
    )


def _groq(settings: LlmSettings, registry: ModelRegistry, *, offline: bool) -> ChatProvider:
    if offline:
        return Refusing(GROQ, OFFLINE)
    base_url = registry.providers[GROQ].base_url
    if settings.groq_api_key is None or base_url is None:
        return Refusing(GROQ, NOT_CONFIGURED)
    return GroqChat(base_url=base_url, api_key=settings.groq_api_key)


def _workers_ai(
    settings: LlmSettings, registry: ModelRegistry, name: str, *, offline: bool
) -> tuple[EmbedProvider, RerankProvider]:
    account, token = settings.cloudflare_account_id, settings.cloudflare_api_token
    template = registry.providers[name].base_url
    if offline or account is None or token is None or template is None:
        reason = OFFLINE if offline else NOT_CONFIGURED
        return Refusing(name, reason), Refusing(name, reason)
    # The URL holds the account id: it is handed to the providers, never logged.
    base_url = template.replace(ACCOUNT_PLACEHOLDER, account.get_secret_value())
    return (
        WorkersAiEmbedder(base_url=base_url, api_token=token),
        WorkersAiReranker(base_url=base_url, api_token=token),
    )


def _scheduler(
    registry: ModelRegistry, redis: RedisConnector | None, ticker: Ticker
) -> QuotaScheduler:
    client = None if redis is None else redis.client
    store: QuotaStore = (
        MemoryQuotaStore() if client is None else FallbackQuotaStore(RedisQuotaStore(client))
    )
    return QuotaScheduler(registry, store, ticker)


def _cassettes(settings: LlmSettings, ticker: Ticker) -> CassetteStore | None:
    if settings.llm_mode not in RECORDING_MODES | REPLAYING_MODES:
        return None
    return FileCassetteStore(
        settings.llm_cassette_dir,
        settings.llm_cassette_suite,
        source=settings.llm_record_source,
        mode=settings.llm_mode,
        ticker=ticker,
    )


def get_gateway(request: Request) -> Gateway:
    """FastAPI dependency returning the app's gateway, which its lifespan builds."""
    return cast("Gateway", request.app.state.gateway)


GatewayDep = Annotated[Gateway, Depends(get_gateway)]


def _tokens(reply: ProviderReply) -> int:
    return reply.usage.input_tokens + reply.usage.output_tokens


def _spoiled(reply: ProviderReply, fault: Fault | None) -> ProviderReply:
    """Return the reply as a bad-answer fault makes it: cut-off JSON, or unusable tool calls."""
    if fault is None:
        return reply
    if fault.kind is FaultKind.BAD_JSON:
        return replace(reply, text=BAD_JSON_TEXT)
    if fault.kind is FaultKind.BAD_TOOL_ARGS:
        names = [call.name for call in reply.tool_calls] or ["tool call 1"]
        return replace(
            reply, tool_calls=(), bad_tool_calls=tuple(f"{name}: {BAD_TOOL_ARGS}" for name in names)
        )
    return reply


async def _items_of(*items: ProviderReply) -> AsyncIterator[ProviderDelta | ProviderReply]:
    """Yield the rest of a stream made of a whole reply."""
    for item in items:
        yield item


async def _close(items: AsyncIterator[ProviderDelta | ProviderReply]) -> None:
    """Close a provider stream, and with it its HTTP response."""
    close = getattr(items, "aclose", None)
    if close is not None:
        await close()
