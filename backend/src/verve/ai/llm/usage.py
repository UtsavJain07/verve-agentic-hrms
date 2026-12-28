"""The AI usage card's read model: today's calls from the ledger, the gateway's state, the history.

`usage_today` counts the day's `ai.llm_calls` rows per model and adds what only the running
process knows: each model's limits as it last saw them, the minute windows left and the
breakers. A call counts against a model's quota when the model answered it (`requests`, the
tokens, the classes, the latencies); a call answered from a recording is counted apart
(`replayed`), and calls of the fake models count on those models' own entries, which have no
limits, so neither touches a real model's numbers.

`usage_history` gives each model's calls per UTC day over the last days, with its daily limits,
for the usage history chart: the same counts as the card's, per `quota_day`, the window ending on
the gateway's UTC day. A model is listed when it has calls in the window, or calls that left it.
"""

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Final

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.llm.ledger import CallStatus, CassetteUse, ErrorClass, LlmCallRow
from verve.ai.llm.types import BreakerState, GatewayStatus, ModelStatus
from verve.core.config import LlmMode, RecordSource

MEDIAN: Final = 0.5
P95: Final = 0.95
WORKERS_AI: Final = "workers_ai"
# The model answered the call itself: not from a recording, and not as a replay's miss.
ANSWERED: Final[ColumnElement[bool]] = and_(
    LlmCallRow.cassette != CassetteUse.HIT, LlmCallRow.mode != LlmMode.REPLAY
)


class MinuteWindow(BaseModel):
    """What a model's current 60-second window still admits, in this process.

    Attributes:
        requests_left: Requests left; `None` when the model has no per-minute request limit.
        tokens_left: Tokens left; `None` when the model has no per-minute token limit.
    """

    requests_left: int | None
    tokens_left: int | None


class ModelUsage(BaseModel):
    """One model's calls today, its limits, and its state in this process.

    Attributes:
        model: The model's id.
        provider: Its provider.
        tiers: The tiers it serves, by name (for a fake model, those it stands in for).
        limits: Its limits in force (`rpm`, `rpd`, `tpm`, `tpd`): the registry's, or lower ones
            the provider's headers reported.
        limits_source: Where and when the registry's limits were read.
        requests: The calls it answered today, which count against its quota.
        tokens_in: The tokens those calls sent.
        tokens_out: The tokens those calls received.
        by_class: Those calls by budget class (`interactive`, `background`, `eval`).
        rate_limited: The calls that ended rate-limited on it.
        failovers: The calls that left it for another model of their tier.
        errors: The calls that failed on it.
        p50_ms: The median latency of the calls it answered; `None` without any.
        p95_ms: The 95th percentile of that latency; `None` without any.
        replayed: The calls answered from its recordings, which count against nothing.
        minute: What its 60-second window still admits; `None` when no quota is kept for it.
        breaker: Its circuit breaker's state.
    """

    model: str
    provider: str
    tiers: list[str]
    limits: dict[str, int]
    limits_source: str | None
    requests: int
    tokens_in: int
    tokens_out: int
    by_class: dict[str, int]
    rate_limited: int
    failovers: int
    errors: int
    p50_ms: int | None
    p95_ms: int | None
    replayed: int
    minute: MinuteWindow | None
    breaker: BreakerState


class NeuronUsage(BaseModel):
    """The Workers AI neurons used today, for the whole account.

    Attributes:
        limit: The neurons a day; `None` when no provider counts them.
        used: The neurons used today by calls the provider answered.
        by_class: Those neurons by budget class (`interactive`, `background`, `eval`).
        interactive_reserve: The share of the limit background and eval calls leave for people.
    """

    limit: int | None
    used: float = Field(ge=0)
    by_class: dict[str, float]
    interactive_reserve: float = Field(ge=0, lt=1)


class AiUsage(BaseModel):
    """The AI usage card: how the gateway reaches models, and its calls today.

    Attributes:
        day: The UTC day counted, the day of the providers' daily limits.
        mode: How the gateway reaches models.
        record_source: Who answers a call that is not recorded yet, while recording.
        models: Each model the gateway lists, in the registry's order, then any other model
            called or left today (such as one of another mode).
        neurons: The Workers AI neurons used today.
        cost_equivalent_usd: What today's calls would cost on the paid plans; `None` when no
            price is known for any of them.
    """

    day: date
    mode: LlmMode
    record_source: RecordSource
    models: list[ModelUsage]
    neurons: NeuronUsage
    cost_equivalent_usd: float | None


class UsagePoint(BaseModel):
    """One model's calls on one UTC day.

    Attributes:
        day: The UTC day, the day of the providers' daily limits.
        requests: The calls it answered, which count against its quota.
        input_tokens: The tokens those calls sent.
        output_tokens: The tokens those calls received.
        rate_limited: The calls that ended rate-limited on it.
        failovers: The calls that left it for another model of their tier.
        errors: The calls that failed on it.
        replayed: The calls answered from its recordings, which count against nothing.
    """

    day: date
    requests: int
    input_tokens: int
    output_tokens: int
    rate_limited: int
    failovers: int
    errors: int
    replayed: int


class ModelHistory(BaseModel):
    """One model's calls per day, with its daily limits.

    Attributes:
        model: The model's id.
        provider: Its provider.
        rpd: Its requests a day in force; `None` without such a limit.
        tpd: Its tokens a day in force; `None` without such a limit.
        points: One point per day with calls, oldest first.
    """

    model: str
    provider: str
    rpd: int | None
    tpd: int | None
    points: list[UsagePoint]


class AiUsageHistory(BaseModel):
    """The AI usage history: each model's calls per UTC day over the last days.

    Attributes:
        days: The days counted, up to today.
        models: The models with calls in those days, in the registry's order, then any other.
    """

    days: int
    models: list[ModelHistory]


async def usage_today(session: AsyncSession, status: GatewayStatus, *, day: date) -> AiUsage:
    """Return the AI usage card for `day`.

    Args:
        session: A session whose context may read the ledger (HR, an admin or the system).
        status: The gateway's state in this process: its models, windows and breakers.
        day: The UTC day to count.

    Returns:
        The card.
    """
    counts = await _model_counts(session, day)
    by_class = await _model_classes(session, day)
    failovers = await _failovers(session, day)
    known = {entry.model for entry in status.models}
    others = sorted((counts.keys() | failovers.keys()) - known)
    entries = [
        *status.models,
        *(_unknown(model, counts.get(model, {}).get("provider")) for model in others),
    ]
    models = [
        _model_usage(entry, counts.get(entry.model, {}), by_class.get(entry.model, {}), failovers)
        for entry in entries
    ]
    neurons = await _neurons(session, day)
    return AiUsage(
        day=day,
        mode=status.mode,
        record_source=status.record_source,
        models=models,
        neurons=NeuronUsage(
            limit=None if status.daily_neurons is None else round(status.daily_neurons),
            used=sum(neurons.values(), 0.0),
            by_class=neurons,
            interactive_reserve=status.interactive_reserve,
        ),
        cost_equivalent_usd=await _cost(session, day),
    )


async def usage_history(
    session: AsyncSession, status: GatewayStatus, *, days: int
) -> AiUsageHistory:
    """Return each model's calls per UTC day over the last `days` days.

    Args:
        session: A session whose context may read the ledger (HR, an admin or the system).
        status: The gateway's state in this process: its models and their limits.
        days: How many UTC days to count, today included.

    Returns:
        The history: the models in the registry's order, then the others by name, each with
        a point per day it has calls on, oldest first.
    """
    first_day = status.day - timedelta(days=days - 1)
    in_window = LlmCallRow.quota_day.between(first_day, status.day)
    counted = await session.execute(
        select(
            LlmCallRow.model,
            LlmCallRow.quota_day,
            func.min(LlmCallRow.provider).label("provider"),
            func.count().filter(ANSWERED).label("requests"),
            func.coalesce(func.sum(LlmCallRow.tokens_in).filter(ANSWERED), 0).label("input_tokens"),
            func.coalesce(func.sum(LlmCallRow.tokens_out).filter(ANSWERED), 0).label(
                "output_tokens"
            ),
            func.count()
            .filter(LlmCallRow.error_class == ErrorClass.RATE_LIMITED)
            .label("rate_limited"),
            func.count().filter(LlmCallRow.status == CallStatus.ERROR).label("errors"),
            func.count().filter(LlmCallRow.cassette == CassetteUse.HIT).label("replayed"),
        )
        .where(in_window, LlmCallRow.model.is_not(None))
        .group_by(LlmCallRow.model, LlmCallRow.quota_day)
    )
    days_of: defaultdict[str, dict[date, dict[str, Any]]] = defaultdict(dict)
    providers: dict[str, str] = {}
    for row in counted.mappings():
        days_of[row["model"]][row["quota_day"]] = dict(row)
        providers.setdefault(row["model"], row["provider"])
    left = await session.execute(
        select(LlmCallRow.failover_from, LlmCallRow.quota_day, func.count())
        .where(in_window, LlmCallRow.failover_from.is_not(None))
        .group_by(LlmCallRow.failover_from, LlmCallRow.quota_day)
    )
    failovers: dict[tuple[str, date], int] = {}
    for model, day, count in left:
        if model is not None:
            failovers[model, day] = count
            days_of[model].setdefault(day, {})
    known = {entry.model: entry for entry in status.models}
    listed = [entry.model for entry in status.models if entry.model in days_of]
    listed += sorted(days_of.keys() - known.keys())
    return AiUsageHistory(
        days=days,
        models=[
            _model_history(
                known.get(model) or _unknown(model, providers.get(model)),
                days_of[model],
                failovers,
            )
            for model in listed
        ],
    )


async def _model_counts(session: AsyncSession, day: date) -> dict[str, dict[str, Any]]:
    answered_ok = and_(ANSWERED, LlmCallRow.status == CallStatus.OK)
    rows = await session.execute(
        select(
            LlmCallRow.model,
            func.min(LlmCallRow.provider).label("provider"),
            func.count().filter(ANSWERED).label("requests"),
            func.coalesce(func.sum(LlmCallRow.tokens_in).filter(ANSWERED), 0).label("tokens_in"),
            func.coalesce(func.sum(LlmCallRow.tokens_out).filter(ANSWERED), 0).label("tokens_out"),
            func.count()
            .filter(LlmCallRow.error_class == ErrorClass.RATE_LIMITED)
            .label("rate_limited"),
            func.count().filter(LlmCallRow.status == CallStatus.ERROR).label("errors"),
            func.percentile_cont(MEDIAN)
            .within_group(LlmCallRow.latency_ms)
            .filter(answered_ok)
            .label("p50_ms"),
            func.percentile_cont(P95)
            .within_group(LlmCallRow.latency_ms)
            .filter(answered_ok)
            .label("p95_ms"),
            func.count().filter(LlmCallRow.cassette == CassetteUse.HIT).label("replayed"),
        )
        .where(LlmCallRow.quota_day == day, LlmCallRow.model.is_not(None))
        .group_by(LlmCallRow.model)
    )
    return {row["model"]: dict(row) for row in rows.mappings()}


async def _model_classes(session: AsyncSession, day: date) -> dict[str, dict[str, int]]:
    rows = await session.execute(
        select(LlmCallRow.model, LlmCallRow.budget_class, func.count())
        .where(LlmCallRow.quota_day == day, LlmCallRow.model.is_not(None), ANSWERED)
        .group_by(LlmCallRow.model, LlmCallRow.budget_class)
    )
    classes: dict[str, dict[str, int]] = {}
    for model, budget_class, count in rows:
        if model is not None:
            classes.setdefault(model, {})[budget_class.value] = count
    return classes


async def _failovers(session: AsyncSession, day: date) -> dict[str, int]:
    rows = await session.execute(
        select(LlmCallRow.failover_from, func.count())
        .where(LlmCallRow.quota_day == day, LlmCallRow.failover_from.is_not(None))
        .group_by(LlmCallRow.failover_from)
    )
    return {model: count for model, count in rows if model is not None}


async def _neurons(session: AsyncSession, day: date) -> dict[str, float]:
    rows = await session.execute(
        select(LlmCallRow.budget_class, func.sum(LlmCallRow.neurons))
        .where(
            LlmCallRow.quota_day == day,
            LlmCallRow.provider == WORKERS_AI,
            LlmCallRow.neurons.is_not(None),
            ANSWERED,
        )
        .group_by(LlmCallRow.budget_class)
    )
    return {budget_class.value: float(used) for budget_class, used in rows if used is not None}


async def _cost(session: AsyncSession, day: date) -> float | None:
    total = await session.scalar(
        select(func.sum(LlmCallRow.cost_equivalent_usd)).where(
            LlmCallRow.quota_day == day, ANSWERED
        )
    )
    return None if total is None else float(total)


def _unknown(model: str, provider: str | None) -> ModelStatus:
    """Return the state of a model the gateway no longer lists, such as one of another mode."""
    return ModelStatus(model=model, provider=provider or "unknown", available=False)


def _model_usage(
    entry: ModelStatus,
    counts: dict[str, Any],
    by_class: dict[str, int],
    failovers: dict[str, int],
) -> ModelUsage:
    minute = None
    if entry.requests_left is not None or entry.tokens_left is not None:
        minute = MinuteWindow(requests_left=entry.requests_left, tokens_left=entry.tokens_left)
    return ModelUsage(
        model=entry.model,
        provider=entry.provider,
        tiers=[tier.value for tier in entry.tiers],
        limits=entry.limits,
        limits_source=entry.limits_source,
        requests=counts.get("requests", 0),
        tokens_in=counts.get("tokens_in", 0),
        tokens_out=counts.get("tokens_out", 0),
        by_class=by_class,
        rate_limited=counts.get("rate_limited", 0),
        failovers=failovers.get(entry.model, 0),
        errors=counts.get("errors", 0),
        p50_ms=_whole_ms(counts.get("p50_ms")),
        p95_ms=_whole_ms(counts.get("p95_ms")),
        replayed=counts.get("replayed", 0),
        minute=minute,
        breaker=entry.breaker,
    )


def _model_history(
    entry: ModelStatus,
    days_of: dict[date, dict[str, Any]],
    failovers: dict[tuple[str, date], int],
) -> ModelHistory:
    return ModelHistory(
        model=entry.model,
        provider=entry.provider,
        rpd=entry.limits.get("rpd"),
        tpd=entry.limits.get("tpd"),
        points=[
            UsagePoint(
                day=day,
                requests=counts.get("requests", 0),
                input_tokens=counts.get("input_tokens", 0),
                output_tokens=counts.get("output_tokens", 0),
                rate_limited=counts.get("rate_limited", 0),
                failovers=failovers.get((entry.model, day), 0),
                errors=counts.get("errors", 0),
                replayed=counts.get("replayed", 0),
            )
            for day, counts in sorted(days_of.items())
        ],
    )


def _whole_ms(value: float | None) -> int | None:
    return None if value is None else round(value)
