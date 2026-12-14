"""How a call reaches a model: quotas, faults, timeouts, retries, failover and breakers.

`Dispatcher.run` takes a call's candidate models in order (a tier's, or one pinned model) and
tries each until one answers:

1. a model disabled for the process (it answered 404), or whose provider is parked (it refused
   the credentials), is skipped;
2. an open breaker skips its endpoint as if it were saturated;
3. the quota scheduler reserves the call's estimate, sleeping on the ticker while the wait fits
   the call's slack; a longer wait moves to the next model;
4. an injected fault, if one hits, is acted out in place of the provider (or, for a bad answer,
   after it);
5. the attempt is raced against the time it has left, on the ticker;
6. a failed attempt is retried, moved on from, or given up on as `retry.RetryPolicy` decides.

When no model answers, the call fails with `QuotaExhausted` if any model only had to wait (its
`retry_after` the smallest wait), else with `ProviderUnavailable` (`DeadlineExceeded` once the
deadline has passed). An answer's reservation stays open until the caller settles it with the
usage the provider reported, so a stream settles when it ends.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, NoReturn

import structlog

from verve.ai.llm.breaker import Breaker, Breakers
from verve.ai.llm.embeddings import embed_neurons
from verve.ai.llm.errors import (
    DeadlineExceeded,
    GatewayError,
    ModelOutputError,
    ProviderUnavailable,
    QuotaExhausted,
)
from verve.ai.llm.faults import Fault, FaultInjector, FaultKind, FaultOperation
from verve.ai.llm.ledger import CassetteUse
from verve.ai.llm.providers.base import (
    EmbedProvider,
    FailureKind,
    ProviderCall,
    ProviderDelta,
    ProviderFailure,
    ProviderReply,
    ProviderScores,
    ProviderVectors,
    RateLimitHeaders,
    RerankProvider,
)
from verve.ai.llm.quota import (
    EXPECTED_LATENCY_SECONDS,
    Estimate,
    QuotaScheduler,
    QuotaWait,
    Reservation,
)
from verve.ai.llm.registry import ModelSpec
from verve.ai.llm.reranking import rerank_neurons
from verve.ai.llm.retry import PROVIDER_PARK_SECONDS, TRANSIENT, Action, Decision, RetryPolicy
from verve.ai.llm.types import BudgetClass, Tier
from verve.core.clock import Ticker
from verve.core.config import RecordSource

# An injected timeout hangs this much longer than the attempt may take, so the race ends it.
HANG_MARGIN_SECONDS: Final = 1.0
# Why a tier had nothing left, by the last failure of its last model.
UNAVAILABLE_REASONS: Final = {
    FailureKind.SERVER_ERROR: "it kept failing",
    FailureKind.TIMEOUT: "it did not answer in time",
    FailureKind.CONNECTION: "it could not be reached",
    FailureKind.EMPTY: "it kept answering nothing usable",
    FailureKind.NOT_FOUND: "no model of the call is available",
    FailureKind.REFUSED: "the credentials were refused",
}
BREAKER_OPEN: Final = "its circuit breaker is open"
NOTHING_LEFT: Final = "no model of the call is available"

log = structlog.get_logger(__name__)

# One attempt at a model: its spec, the seconds the attempt may take, and the fault it acts out
# (only the bad-answer kinds and a slow first token reach it; the dispatcher acts out the rest).
type Send[T] = Callable[[ModelSpec, float, Fault | None], Awaitable[T]]


class Refusing:
    """A provider that refuses every call, at once and without a connection.

    It stands in for a provider that must not or cannot be called: in the test profile, when
    the provider is not configured, or in a strict replay.

    Args:
        name: The provider it stands in for, such as `groq`.
        reason: Why it refuses, in a few words.
    """

    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.reason = reason

    def error(self) -> ProviderUnavailable:
        """Return the error every call gets."""
        return ProviderUnavailable(self.name, self.reason)

    async def chat(self, call: ProviderCall) -> ProviderReply:
        """Refuse."""
        del call
        raise self.error()

    def stream(self, call: ProviderCall) -> AsyncIterator[ProviderDelta | ProviderReply]:
        """Refuse, on the stream's first item."""
        del call
        return _RefusedItems(self.error())

    async def embed(
        self,
        model: ModelSpec,
        texts: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - the protocol's, unused here
    ) -> ProviderVectors:
        """Refuse."""
        del model, texts, timeout
        raise self.error()

    async def rerank(
        self,
        model: ModelSpec,
        query: str,
        passages: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - the protocol's, unused here
    ) -> ProviderScores:
        """Refuse."""
        del model, query, passages, timeout
        raise self.error()


class _RefusedItems:
    """A stream whose first item is a refusal."""

    def __init__(self, error: ProviderUnavailable) -> None:
        self._error = error

    def __aiter__(self) -> "_RefusedItems":
        return self

    async def __anext__(self) -> ProviderDelta | ProviderReply:
        raise self._error


@dataclass(frozen=True, slots=True)
class Plan:
    """What a call allows its attempts.

    Attributes:
        operation: What the call does, as faults name it.
        tier: The tier asked for; `None` for a pinned model.
        budget_class: Whose share of the daily limits it uses.
        deadline: When it must be answered, in ticker seconds; `None` gives each provider call
            the operation's timeout from when it starts.
        timeout: The seconds one provider call may take.
    """

    operation: FaultOperation
    tier: Tier | None
    budget_class: BudgetClass
    deadline: float | None
    timeout: float


@dataclass(slots=True)
class Trace:
    """What happened on the way to an answer, for the call's ledger row.

    Attributes:
        tried: The models tried, in order, each once.
        model: The last model tried.
        retries: The attempts after the first, on every model.
        failure: The last attempt's failure, if one failed.
        reached: Whether a provider was asked at all.
        cassette: What the call did with the recordings.
        source: Who answered the recording, on a hit or a record.
    """

    tried: list[str] = field(default_factory=list)
    model: ModelSpec | None = None
    retries: int = 0
    failure: FailureKind | None = None
    reached: bool = False
    cassette: CassetteUse = CassetteUse.NONE
    source: RecordSource | None = None

    @property
    def failover_from(self) -> str | None:
        """The first model tried, when another one ended the call."""
        if self.model is None or not self.tried or self.tried[0] == self.model.id:
            return None
        return self.tried[0]

    def trying(self, model: ModelSpec) -> None:
        """Note that the call turns to a model, whose failures are then the ones that count."""
        if self.model is not model:
            self.failure = None
        self.model = model
        if model.id not in self.tried:
            self.tried.append(model.id)


@dataclass(slots=True)
class Served[T]:
    """A model's answer, with the reservation it holds until the caller settles it.

    Attributes:
        value: What the provider answered.
        model: The model that answered.
        reservation: Its reservation; `None` without quotas.
    """

    value: T
    model: ModelSpec
    reservation: Reservation | None


class _MovedOn(Exception):
    """A model gave up on the call; the next one is tried.

    Args:
        wait: The seconds until the model would admit the call, when it only had to wait.
        error: The error the call ends with if no model is left.
    """

    def __init__(self, *, wait: float | None, error: GatewayError) -> None:
        self.wait = wait
        self.error = error
        super().__init__(str(error))


class Dispatcher:
    """Runs a call's attempts across its candidate models.

    Args:
        ticker: Real time: waits, timeouts and cool-downs run on it.
        quota: The quota scheduler; `None` when no quota applies.
        breakers: The endpoints' breakers; `None` when no breaker applies.
        faults: The faults to act out.
        policy: What follows a failed attempt.
        first_token_timeout: The seconds a stream may wait for its first piece; a slow first
            token is acted out as a wait longer than this.
    """

    def __init__(  # noqa: PLR0913 - keyword-only: one argument per part
        self,
        *,
        ticker: Ticker,
        quota: QuotaScheduler | None,
        breakers: Breakers | None,
        faults: FaultInjector,
        policy: RetryPolicy,
        first_token_timeout: float,
    ) -> None:
        self._ticker = ticker
        self.first_token_timeout = first_token_timeout
        self._quota = quota
        self._breakers = breakers
        self._faults = faults
        self._policy = policy
        self._disabled: set[str] = set()
        self._parked: dict[str, float] = {}

    @property
    def ticker(self) -> Ticker:
        """Real time, which every wait and timeout runs on."""
        return self._ticker

    @property
    def quota(self) -> QuotaScheduler | None:
        """The quota scheduler, if quotas apply."""
        return self._quota

    @property
    def breakers(self) -> Breakers | None:
        """The breakers, if they apply."""
        return self._breakers

    def available(self, model: ModelSpec) -> bool:
        """Return whether calls may go to a model: not disabled, its provider not parked."""
        return model.id not in self._disabled and not self._is_parked(model.provider)

    async def run[T](
        self,
        models: Sequence[ModelSpec],
        plan: Plan,
        estimate: Estimate,
        send: Send[T],
        trace: Trace,
    ) -> Served[T]:
        """Return the first answer of the candidate models, trying each in order.

        Raises:
            QuotaExhausted: If no model answered and at least one only had to wait.
            DeadlineExceeded: If the deadline passed before an answer came.
            ProviderUnavailable: If no model could answer.
            ModelOutputError: If the provider refused the request as invalid.
        """
        waits: list[float] = []
        error: GatewayError | None = None
        for model in models:
            if not self.available(model):
                error = error or ProviderUnavailable(model.provider, NOTHING_LEFT)
                continue
            try:
                return await self._on_model(model, plan, estimate, send, trace)
            except _MovedOn as moved:
                error = moved.error
                if moved.wait is not None:
                    waits.append(moved.wait)
        if waits:
            raise QuotaExhausted(min(waits))
        raise error or ProviderUnavailable("gateway", NOTHING_LEFT)

    async def settle(
        self,
        served: Served[Any],
        *,
        tokens: int | None = None,
        neurons: float | None = None,
        headers: RateLimitHeaders | None = None,
    ) -> None:
        """Settle an answer's reservation with the reported usage, and read its headers."""
        if served.reservation is not None:
            await served.reservation.settle(tokens=tokens, neurons=neurons)
        if self._quota is not None:
            await self._quota.observe(served.model, headers)

    async def race[T](self, work: Awaitable[T], seconds: float) -> T:
        """Return what `work` gives, unless `seconds` of ticker time pass first.

        Raises:
            ProviderFailure: A timeout, if the time ran out; `work` is then cancelled.
        """
        task = asyncio.ensure_future(work)
        timer = asyncio.ensure_future(self._ticker.sleep(max(seconds, 0.0)))
        try:
            await asyncio.wait((task, timer), return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        if task.cancelled():
            raise ProviderFailure(FailureKind.TIMEOUT)
        return task.result()

    async def _on_model[T](
        self,
        model: ModelSpec,
        plan: Plan,
        estimate: Estimate,
        send: Send[T],
        trace: Trace,
    ) -> Served[T]:
        """Return the model's answer, retrying it as the policy says; else move on."""
        started = self._ticker.monotonic()
        deadline = plan.deadline if plan.deadline is not None else started + plan.timeout
        self._check_deadline(model, deadline)
        trace.trying(model)
        retries = 0
        while True:
            self._check_deadline(model, deadline)
            breaker = self._breaker(model)
            try:
                reservation = await self._reserve(model, plan, estimate, deadline)
            except BaseException:
                # A call that never reached the endpoint leaves its probe to the next one.
                if breaker is not None:
                    breaker.released()
                raise
            try:
                value = await self._attempt(model, plan, deadline, send, trace)
            except ProviderFailure as failure:
                trace.failure = failure.kind
                await self._after_failure(model, reservation, breaker, failure)
                decision = self._policy.decide(
                    failure, retries=retries, slack=self._slack(deadline)
                )
                if decision.action is not Action.RETRY:
                    self._give_up(model, decision, failure)
                retries += 1
                trace.retries += 1
                await self._ticker.sleep(decision.wait)
                continue
            except BaseException:
                await _release(reservation)
                if breaker is not None:
                    breaker.released()
                raise
            if breaker is not None:
                breaker.succeeded()
            return Served(value, model, reservation)

    def _check_deadline(self, model: ModelSpec, deadline: float) -> None:
        if self._ticker.monotonic() >= deadline:
            raise DeadlineExceeded(model.provider)

    def _breaker(self, model: ModelSpec) -> Breaker | None:
        """Return the endpoint's breaker, taking its probe; move on when it is open."""
        if self._breakers is None:
            return None
        breaker = self._breakers.of(model.provider, model.id)
        if not breaker.allow():
            raise _MovedOn(wait=None, error=ProviderUnavailable(model.provider, BREAKER_OPEN))
        return breaker

    async def _reserve(
        self, model: ModelSpec, plan: Plan, estimate: Estimate, deadline: float
    ) -> Reservation | None:
        if self._quota is None:
            return None
        try:
            return await self._quota.reserve(
                model, estimate, budget_class=plan.budget_class, deadline=deadline
            )
        except QuotaWait as wait:
            raise _MovedOn(wait=wait.wait, error=QuotaExhausted(wait.wait)) from None

    async def _attempt[T](
        self, model: ModelSpec, plan: Plan, deadline: float, send: Send[T], trace: Trace
    ) -> T:
        """Make one attempt, acting out the fault that hits it, within the time it has left."""
        fault = None
        if self._faults:
            fault = self._faults.next_fault(
                plan.operation,
                tier=None if plan.tier is None else plan.tier.value,
                model=model.id,
                provider=model.provider,
            )
        seconds = min(plan.timeout, deadline - self._ticker.monotonic())
        if fault is not None and fault.kind in ACTED_OUT:
            return await self.race(self._act_out(fault, seconds), seconds)
        trace.reached = True
        return await self.race(send(model, seconds, fault), seconds)

    async def _act_out(self, fault: Fault, seconds: float) -> NoReturn:
        """Fail as the fault says, as a provider would."""
        if fault.kind is FaultKind.TIMEOUT:
            await self._ticker.sleep(seconds + HANG_MARGIN_SECONDS)
        raise _failure_of(fault)

    async def _after_failure(
        self,
        model: ModelSpec,
        reservation: Reservation | None,
        breaker: Breaker | None,
        failure: ProviderFailure,
    ) -> None:
        """Count the failure for the breaker, and give back what the provider did not count."""
        if breaker is not None:
            if failure.kind in TRANSIENT:
                breaker.failed()
            else:
                breaker.released()
        # A call the provider turned away gives its reservation back; one it may have worked on
        # (an error, a timeout, an empty answer) keeps its estimate, as the provider counts it.
        if failure.kind in UNCOUNTED:
            await _release(reservation)
        elif reservation is not None:
            await reservation.settle()
        if self._quota is not None:
            await self._quota.observe(model, failure.headers)

    def _give_up(self, model: ModelSpec, decision: Decision, failure: ProviderFailure) -> NoReturn:
        """Leave the model as the decision says: move on, or end the call."""
        action = decision.action
        if action is Action.INVALID_REQUEST:
            status = "" if failure.status is None else f" (HTTP {failure.status})"
            raise ModelOutputError(f"The provider refused the request as invalid{status}.")
        if action is Action.COOL_DOWN:
            if self._quota is not None:
                self._quota.cool_down(model, decision.wait)
            raise _MovedOn(wait=decision.wait, error=QuotaExhausted(decision.wait))
        if action is Action.DISABLE_MODEL:
            self._disabled.add(model.id)
            log.warning("llm_model_disabled", model=model.id, provider=model.provider)
        elif action is Action.PARK_PROVIDER:
            self._parked[model.provider] = self._ticker.monotonic() + PROVIDER_PARK_SECONDS
            log.warning("llm_provider_parked", provider=model.provider, seconds=decision.wait)
        reason = UNAVAILABLE_REASONS.get(failure.kind, NOTHING_LEFT)
        raise _MovedOn(wait=None, error=ProviderUnavailable(model.provider, reason))

    def _is_parked(self, provider: str) -> bool:
        until = self._parked.get(provider)
        return until is not None and self._ticker.monotonic() < until

    def _slack(self, deadline: float) -> float:
        return deadline - self._ticker.monotonic() - EXPECTED_LATENCY_SECONDS


# The faults the dispatcher acts out in place of a provider call; the others reach `send`.
ACTED_OUT: Final = frozenset(
    {
        FaultKind.RATE_LIMITED,
        FaultKind.SERVER_ERROR,
        FaultKind.TIMEOUT,
        FaultKind.EMPTY,
        FaultKind.UNAVAILABLE,
    }
)
# Failures of calls the provider turned away or never saw, which used none of its limits.
UNCOUNTED: Final = frozenset(
    {
        FailureKind.RATE_LIMITED,
        FailureKind.CONNECTION,
        FailureKind.REFUSED,
        FailureKind.NOT_FOUND,
        FailureKind.INVALID_REQUEST,
    }
)
HTTP_TOO_MANY_REQUESTS: Final = 429
HTTP_SERVER_ERROR: Final = 500
HTTP_OK: Final = 200


def _failure_of(fault: Fault) -> ProviderFailure:
    """Return the failure a fault acts out."""
    if fault.kind is FaultKind.RATE_LIMITED:
        return ProviderFailure(
            FailureKind.RATE_LIMITED, status=HTTP_TOO_MANY_REQUESTS, retry_after=fault.retry_after
        )
    if fault.kind is FaultKind.SERVER_ERROR:
        return ProviderFailure(FailureKind.SERVER_ERROR, status=HTTP_SERVER_ERROR)
    if fault.kind is FaultKind.EMPTY:
        return ProviderFailure(FailureKind.EMPTY, status=HTTP_OK)
    if fault.kind is FaultKind.UNAVAILABLE:
        return ProviderFailure(FailureKind.CONNECTION)
    return ProviderFailure(FailureKind.TIMEOUT)


async def _release(reservation: Reservation | None) -> None:
    if reservation is not None:
        await reservation.release()


class GuardedEmbedder:
    """An embedding provider behind the dispatcher: each batch is one dispatched call.

    `embed_texts` batches the texts and reads the recordings and the cache; each batch it sends
    reaches the provider through quotas, faults, retries and the breaker.

    Args:
        dispatcher: The dispatcher.
        provider: The provider it guards.
        plan: What the gateway call allows its attempts.
        trace: The gateway call's trace, which every batch adds to.
    """

    def __init__(
        self, dispatcher: Dispatcher, provider: EmbedProvider, plan: Plan, trace: Trace
    ) -> None:
        self.name = provider.name
        self._dispatcher = dispatcher
        self._provider = provider
        self._plan = plan
        self._trace = trace

    async def embed(
        self,
        model: ModelSpec,
        texts: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - the dispatcher sets each attempt's own
    ) -> ProviderVectors:
        """Return one vector per text, from one dispatched call."""
        del timeout
        if isinstance(self._provider, Refusing):
            raise self._provider.error()
        provider = self._provider

        async def send(spec: ModelSpec, seconds: float, fault: Fault | None) -> ProviderVectors:
            await _vector_fault(self._dispatcher, fault)
            return await provider.embed(spec, texts, timeout=seconds)

        estimate = Estimate(neurons=embed_neurons(model, texts))
        served = await self._dispatcher.run([model], self._plan, estimate, send, self._trace)
        await self._dispatcher.settle(served, headers=served.value.headers)
        return served.value


class GuardedReranker:
    """A rerank provider behind the dispatcher: each call of `rerank_pairs` is dispatched.

    Args:
        dispatcher: The dispatcher.
        provider: The provider it guards.
        plan: What the gateway call allows its attempts.
        trace: The gateway call's trace, which every call adds to.
    """

    def __init__(
        self, dispatcher: Dispatcher, provider: RerankProvider, plan: Plan, trace: Trace
    ) -> None:
        self.name = provider.name
        self._dispatcher = dispatcher
        self._provider = provider
        self._plan = plan
        self._trace = trace

    async def rerank(
        self,
        model: ModelSpec,
        query: str,
        passages: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - the dispatcher sets each attempt's own
    ) -> ProviderScores:
        """Return one raw score per passage, from one dispatched call."""
        del timeout
        if isinstance(self._provider, Refusing):
            raise self._provider.error()
        provider = self._provider

        async def send(spec: ModelSpec, seconds: float, fault: Fault | None) -> ProviderScores:
            await _vector_fault(self._dispatcher, fault)
            return await provider.rerank(spec, query, passages, timeout=seconds)

        estimate = Estimate(neurons=rerank_neurons(model, query, passages))
        served = await self._dispatcher.run([model], self._plan, estimate, send, self._trace)
        await self._dispatcher.settle(served, headers=served.value.headers)
        return served.value


async def _vector_fault(dispatcher: Dispatcher, fault: Fault | None) -> None:
    """Act out, for a vector call, a fault the dispatcher leaves to the call."""
    if fault is None:
        return
    if fault.kind is FaultKind.SLOW_FIRST_TOKEN:
        await dispatcher.ticker.sleep(dispatcher.first_token_timeout + HANG_MARGIN_SECONDS)
        return
    # A bad answer, for vectors or scores, is one the provider sent nothing usable in.
    raise ProviderFailure(FailureKind.EMPTY, status=HTTP_OK)
