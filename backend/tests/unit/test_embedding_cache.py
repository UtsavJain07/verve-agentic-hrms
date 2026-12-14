"""The embedding cache kept in memory: by model and exact text, float32, written once."""

import hashlib
import struct
from typing import Final

import pytest

from verve.ai.llm.embedding_cache import (
    DIMENSIONS,
    EmbeddingCache,
    MemoryEmbeddingCache,
    float32,
    text_digest,
)

MODEL: Final = "@cf/baai/bge-small-en-v1.5:cls"


def vector(first: float) -> list[float]:
    return [first] + [0.0] * (DIMENSIONS - 1)


async def test_a_cached_vector_is_found_by_its_model_and_exact_text() -> None:
    cache: EmbeddingCache = MemoryEmbeddingCache()

    await cache.put(MODEL, ["Sick leave?"], [vector(0.5)])

    assert await cache.get(MODEL, ["Sick leave?", "sick leave?", "Pay day?"]) == [
        vector(0.5),
        None,
        None,
    ]
    assert await cache.get("@cf/baai/bge-small-en-v1.5:mean", ["Sick leave?"]) == [None]
    assert await cache.get(MODEL, []) == []


async def test_vectors_are_kept_as_float32() -> None:
    cache = MemoryEmbeddingCache()

    await cache.put(MODEL, ["a"], [vector(0.1)])

    (found,) = await cache.get(MODEL, ["a"])
    assert found is not None
    assert found[0] == struct.unpack("<f", struct.pack("<f", 0.1))[0]
    assert found[0] != 0.1


async def test_a_cached_vector_is_never_replaced() -> None:
    cache = MemoryEmbeddingCache()

    await cache.put(MODEL, ["a", "b"], [vector(1.0), vector(2.0)])
    await cache.put(MODEL, ["a"], [vector(3.0)])

    assert await cache.get(MODEL, ["a", "b"]) == [vector(1.0), vector(2.0)]
    assert len(cache) == 2


async def test_vectors_that_do_not_match_their_texts_are_refused() -> None:
    cache = MemoryEmbeddingCache()

    with pytest.raises(ValueError, match="vectors were given"):
        await cache.put(MODEL, ["a", "b"], [vector(1.0)])
    with pytest.raises(ValueError, match="384 values"):
        await cache.put(MODEL, ["a"], [[1.0, 0.0]])
    assert len(cache) == 0


def test_a_text_is_cached_under_the_sha256_of_its_utf8_bytes() -> None:
    assert text_digest("é") == hashlib.sha256("é".encode()).digest()
    assert len(text_digest("")) == 32


def test_float32_rounds_each_value() -> None:
    assert float32([0.5, 1 / 3]) == (0.5, struct.unpack("<f", struct.pack("<f", 1 / 3))[0])
