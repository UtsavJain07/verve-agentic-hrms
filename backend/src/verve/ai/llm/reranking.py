"""Scoring passages against a query: the operation behind `Gateway.rerank`.

The provider scores at most 20 passages a call; more are split over several calls, each distinct
passage scored once. A raw score, as the model gives it, goes through the model's transform into
[0, 1]: `sigmoid` for a reranker that answers logits, `none` for one whose scores lie there
already. Each pair of the query and a passage is recorded on its own, raw score and all, so another
set of candidates reuses the pairs it shares. Neurons are counted per call to the provider: the bge
tokens of the query and of each passage it carries, times the model's rate.
"""

import math
from collections.abc import Iterable, Sequence
from typing import Final

from verve.ai.llm.cassettes import Recordings, rerank_miss
from verve.ai.llm.errors import ModelOutputError
from verve.ai.llm.providers.base import RerankProvider
from verve.ai.llm.registry import ModelSpec, ScoreTransform
from verve.ai.llm.types import RerankResult
from verve.ai.text.tokens import count_tokens
from verve.core.config import RecordSource

# The most passages one call to the provider carries.
MAX_CONTEXTS: Final = 20
TOKENS_PER_MILLION: Final = 1_000_000


def rerank_neurons(model: ModelSpec, query: str, passages: Sequence[str]) -> float:
    """Return the neurons scoring these passages costs, in calls of at most 20 passages.

    Each call counts the query's tokens once and every passage's; a model without a rate is free.
    """
    rate = model.neurons_per_million_tokens
    if rate is None or not passages:
        return 0.0
    calls = math.ceil(len(passages) / MAX_CONTEXTS)
    tokens = calls * count_tokens(query) + sum(count_tokens(passage) for passage in passages)
    return tokens * rate / TOKENS_PER_MILLION


def transform_score(raw: float, transform: ScoreTransform) -> float:
    """Return a raw score in [0, 1] through a transform.

    Raises:
        ModelOutputError: If the score is not a finite number, or a score that needs no transform
            lies outside [0, 1].
    """
    if not math.isfinite(raw):
        raise ModelOutputError("The reranker answered a score that is not a finite number.")
    if transform is ScoreTransform.SIGMOID:
        return _sigmoid(raw)
    if not 0.0 <= raw <= 1.0:
        raise ModelOutputError(f"The reranker answered the score {raw!r}, outside 0 to 1.")
    return raw


async def rerank_pairs(  # noqa: PLR0913 - keyword-only: the fixed four, then what the mode adds
    query: str,
    passages: Sequence[str],
    *,
    provider: RerankProvider,
    model: ModelSpec,
    timeout: float,  # noqa: ASYNC109 - the provider's HTTP client applies it
    recordings: Recordings | None = None,
) -> RerankResult:
    """Return one score per passage, in their order.

    Args:
        query: The query.
        passages: The passages to score against it.
        provider: The rerank provider.
        model: The reranker.
        timeout: Seconds each call to the provider may take.
        recordings: How the gateway's mode uses recordings; `None` for none.

    Returns:
        The scores, from 0 to 1, under the reranker's id, with the neurons the provider's calls
        cost.

    Raises:
        CassetteMiss: If a strict replay has no recording of a pair.
        ModelOutputError: If the provider did not answer one usable score per passage.
    """
    transform = model.score_transform
    raw: list[float | None] = [None] * len(passages)
    replayed_from: frozenset[RecordSource] = frozenset()
    if recordings is not None and recordings.replay:
        lines = recordings.store.find_scores(model.id, query, passages)
        raw = [None if line is None else line.score_raw for line in lines]
        replayed_from = frozenset(line.source for line in lines if line is not None)
        if recordings.strict and None in raw:
            raise rerank_miss(model.id, query, passages[raw.index(None)])
    missing = _distinct(
        passage for passage, score in zip(passages, raw, strict=True) if score is None
    )
    scored = await _score_in_calls(query, missing, provider=provider, model=model, timeout=timeout)
    if recordings is not None and recordings.record and scored:
        recordings.store.put_scores(
            model.id, query, list(scored), list(scored.values()), source=recordings.source
        )
    scores = [
        transform_score(score if score is not None else scored[passage], transform)
        for passage, score in zip(passages, raw, strict=True)
    ]
    return RerankResult(
        scores=scores,
        model=model.id,
        neurons=rerank_neurons(model, query, missing),
        replayed_from=replayed_from,
    )


async def _score_in_calls(
    query: str,
    passages: Sequence[str],
    *,
    provider: RerankProvider,
    model: ModelSpec,
    timeout: float,  # noqa: ASYNC109 - the provider's HTTP client applies it
) -> dict[str, float]:
    """Return the provider's raw score of each passage, asked in calls of at most 20 passages."""
    scored: dict[str, float] = {}
    for start in range(0, len(passages), MAX_CONTEXTS):
        batch = passages[start : start + MAX_CONTEXTS]
        answer = await provider.rerank(model, query, batch, timeout=timeout)
        if len(answer.scores) != len(batch):
            raise ModelOutputError(
                f"The reranker answered {len(answer.scores)} scores for {len(batch)} passages."
            )
        for passage, score in zip(batch, answer.scores, strict=True):
            if isinstance(score, bool) or not isinstance(score, int | float):
                raise ModelOutputError("The reranker answered a score that is not a number.")
            if not math.isfinite(score):
                raise ModelOutputError("The reranker answered a score that is not a finite number.")
            scored[passage] = float(score)
    return scored


def _sigmoid(value: float) -> float:
    """Return the logistic function of a value, without overflow at either end."""
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exponential = math.exp(value)
    return exponential / (1.0 + exponential)


def _distinct(texts: Iterable[str]) -> list[str]:
    """Return texts without repeats, in their first order."""
    return list(dict.fromkeys(texts))
