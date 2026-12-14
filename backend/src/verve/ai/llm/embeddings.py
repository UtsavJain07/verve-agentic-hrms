"""Embedding texts: the operation behind `Gateway.embed`.

A question is sent with bge's instruction prefix (`QUERY_PREFIX`); a passage is sent as it is.
Vectors are stored under the model's `stored_id`, its id with its pooling
(`@cf/baai/bge-small-en-v1.5:cls`), since vectors of another pooling cannot be compared with them.

Each text is answered by the first of these that has its vector:

1. the recordings, when the gateway's mode replays (a strict replay stops at a text without one);
2. the embedding cache, when the gateway passes one (only for vectors a live provider makes);
3. the provider, in calls of at most 32 texts, each distinct text sent once.

The provider's vectors go into the cache, and every vector not read from the recordings is
recorded when the mode records: one recording per text, so batching and cache hits never change
what is looked up. Neurons are counted for the texts the provider embeds: their bge tokens times
the model's rate.
"""

import math
import struct
from collections.abc import Iterable, Sequence
from typing import Final

from verve.ai.llm.cassettes import Recordings, embed_miss
from verve.ai.llm.embedding_cache import EmbeddingCache, float32
from verve.ai.llm.errors import ModelOutputError
from verve.ai.llm.providers.base import EmbedProvider
from verve.ai.llm.registry import ModelSpec
from verve.ai.llm.types import EmbedKind, EmbedResult
from verve.ai.text.tokens import MAX_INPUT_TOKENS, count_tokens
from verve.core.config import RecordSource

# bge's instruction for a question that searches passages; a passage gets none.
QUERY_PREFIX: Final = "Represent this sentence for searching relevant passages: "
# The most texts one call to the provider carries.
MAX_BATCH: Final = 32
TOKENS_PER_MILLION: Final = 1_000_000


def text_to_send(text: str, kind: EmbedKind) -> str:
    """Return a text as the model is sent it: a question with the instruction prefix."""
    return QUERY_PREFIX + text if kind is EmbedKind.QUERY else text


def embed_neurons(model: ModelSpec, texts: Sequence[str]) -> float:
    """Return the neurons embedding these texts (as sent) costs: none for a model without a rate."""
    rate = model.neurons_per_million_tokens
    if rate is None:
        return 0.0
    return sum(count_tokens(text) for text in texts) * rate / TOKENS_PER_MILLION


async def embed_texts(  # noqa: PLR0913 - keyword-only: the fixed four, then what the mode adds
    texts: Sequence[str],
    *,
    kind: EmbedKind,
    provider: EmbedProvider,
    model: ModelSpec,
    timeout: float,  # noqa: ASYNC109 - the provider's HTTP client applies it
    cache: EmbeddingCache | None = None,
    recordings: Recordings | None = None,
) -> EmbedResult:
    """Return one vector per text, in their order.

    Args:
        texts: The texts.
        kind: Whether they are passages or questions; a question gets the instruction prefix.
        provider: The embedding provider.
        model: The embedding model.
        timeout: Seconds each call to the provider may take.
        cache: The embedding cache; `None` to embed without one.
        recordings: How the gateway's mode uses recordings; `None` for none.

    Returns:
        The vectors as float32 values, under the id they are stored under, with how many came
        from the cache and the neurons the provider's calls cost.

    Raises:
        ValueError: If a text, as sent, counts more tokens than the model reads.
        CassetteMiss: If a strict replay has no recording of a text.
        ModelOutputError: If the provider did not answer one usable vector per text.
    """
    sent = [text_to_send(text, kind) for text in texts]
    _check_lengths(model, sent)
    stored_as = model.stored_id
    vectors: list[list[float] | None] = [None] * len(sent)
    replayed_from: frozenset[RecordSource] = frozenset()
    if recordings is not None and recordings.replay:
        lines = recordings.store.find_vectors(stored_as, kind, sent)
        vectors = [None if line is None else list(line.vector) for line in lines]
        replayed_from = frozenset(line.source for line in lines if line is not None)
        if recordings.strict and None in vectors:
            raise embed_miss(stored_as, kind, sent[vectors.index(None)])
    found: dict[str, list[float]] = {}
    missing = _distinct(text for text, vector in zip(sent, vectors, strict=True) if vector is None)
    if cache is not None and missing:
        hits = await cache.get(stored_as, missing)
        found |= {
            text: vector for text, vector in zip(missing, hits, strict=True) if vector is not None
        }
    cached = len(found)
    to_embed = [text for text in missing if text not in found]
    embedded = await _embed_in_batches(to_embed, provider=provider, model=model, timeout=timeout)
    if cache is not None and embedded:
        await cache.put(stored_as, list(embedded), list(embedded.values()))
    found |= embedded
    if recordings is not None and recordings.record and found:
        recordings.store.put_vectors(
            stored_as, kind, list(found), list(found.values()), source=recordings.source
        )
    result = [
        vector if vector is not None else found[text]
        for text, vector in zip(sent, vectors, strict=True)
    ]
    return EmbedResult(
        vectors=result,
        model=stored_as,
        cached=cached,
        neurons=embed_neurons(model, to_embed),
        replayed_from=replayed_from,
    )


async def _embed_in_batches(
    texts: Sequence[str],
    *,
    provider: EmbedProvider,
    model: ModelSpec,
    timeout: float,  # noqa: ASYNC109 - the provider's HTTP client applies it
) -> dict[str, list[float]]:
    """Return the provider's vector of each text, asked in calls of at most `MAX_BATCH` texts."""
    embedded: dict[str, list[float]] = {}
    for start in range(0, len(texts), MAX_BATCH):
        batch = texts[start : start + MAX_BATCH]
        answer = await provider.embed(model, batch, timeout=timeout)
        if len(answer.vectors) != len(batch):
            raise ModelOutputError(
                f"The embedding model answered {len(answer.vectors)} vectors for "
                f"{len(batch)} texts."
            )
        for text, vector in zip(batch, answer.vectors, strict=True):
            embedded[text] = _checked_vector(model, vector)
    return embedded


def _checked_vector(model: ModelSpec, vector: Sequence[float]) -> list[float]:
    """Return a provider's vector as float32 values, refusing one of the wrong length."""
    if model.dimensions is not None and len(vector) != model.dimensions:
        raise ModelOutputError(
            f"The embedding model answered a vector of {len(vector)} values, not "
            f"{model.dimensions}."
        )
    try:
        values = list(float32(vector))
    except (OverflowError, TypeError, struct.error) as error:
        raise ModelOutputError(
            "The embedding model answered a value that is not a float."
        ) from error
    if not all(math.isfinite(value) for value in values):
        raise ModelOutputError("The embedding model answered a value that is not a finite number.")
    return values


def _check_lengths(model: ModelSpec, texts: Sequence[str]) -> None:
    """Refuse a text the model would cut: chunks and questions are kept well under its limit."""
    limit = model.max_input_tokens or MAX_INPUT_TOKENS
    for text in texts:
        tokens = count_tokens(text)
        if tokens > limit:
            raise ValueError(f"A text to embed counts {tokens} tokens; the model reads {limit}.")


def _distinct(texts: Iterable[str]) -> list[str]:
    """Return texts without repeats, in their first order."""
    return list(dict.fromkeys(texts))
