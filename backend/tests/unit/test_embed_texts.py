"""Embedding texts: the prefix, batches, the cache, float32, neurons, and recordings per text."""

import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest

from verve.ai.llm.cassettes import (
    EmptyCassetteStore,
    FileCassetteStore,
    Recordings,
    canonical_sha256,
    embed_request,
)
from verve.ai.llm.embedding_cache import MemoryEmbeddingCache
from verve.ai.llm.embeddings import (
    MAX_BATCH,
    QUERY_PREFIX,
    embed_neurons,
    embed_texts,
    text_to_send,
)
from verve.ai.llm.errors import CassetteMiss, ModelOutputError
from verve.ai.llm.providers.base import ProviderVectors
from verve.ai.llm.providers.fake_vectors import FakeEmbedder, hash_vector
from verve.ai.llm.registry import FAKE_EMBED_MODEL, ModelSpec, load_registry
from verve.ai.llm.types import EmbedKind
from verve.ai.text.tokens import count_tokens
from verve.core.config import LlmMode, RecordSource


def registry_model(model_id: str) -> ModelSpec:
    model = load_registry().model(model_id)
    assert model is not None
    return model


BGE: Final = registry_model("@cf/baai/bge-small-en-v1.5")
STORED_AS: Final = "@cf/baai/bge-small-en-v1.5:cls"
QUESTION: Final = "How many sick days a year?"
PASSAGES: Final = ("Sick leave is twelve days a year.", "Salaries are paid monthly.")


class SpyEmbedder:
    """The fake embedder, keeping every batch it is sent."""

    name = "spy"

    def __init__(self, answer: Sequence[list[float]] | None = None) -> None:
        self.batches: list[list[str]] = []
        self._answer = answer

    async def embed(
        self,
        model: ModelSpec,
        texts: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - unused by the spy
    ) -> ProviderVectors:
        self.batches.append(list(texts))
        if self._answer is not None:
            return ProviderVectors(vectors=list(self._answer))
        return await FakeEmbedder().embed(model, texts, timeout=timeout)

    @property
    def sent(self) -> list[str]:
        return [text for batch in self.batches for text in batch]


def recordings(
    tmp_path: Path, mode: LlmMode, source: RecordSource = RecordSource.FAKE
) -> Recordings:
    """Recordings as the gateway uses them: its store knows the mode and the source too."""
    store = FileCassetteStore(tmp_path, "rag-dev", source=source, mode=mode)
    found = Recordings.for_mode(store, mode, source)
    assert found is not None
    return found


async def embed(
    texts: Sequence[str],
    provider: SpyEmbedder,
    *,
    kind: EmbedKind = EmbedKind.DOCUMENT,
    model: ModelSpec = BGE,
    cache: MemoryEmbeddingCache | None = None,
    with_recordings: Recordings | None = None,
) -> list[list[float]]:
    result = await embed_texts(
        texts,
        kind=kind,
        provider=provider,
        model=model,
        timeout=1.0,
        cache=cache,
        recordings=with_recordings,
    )
    return result.vectors


# What is sent.


async def test_a_question_is_sent_with_the_instruction_prefix_and_a_passage_without() -> None:
    provider = SpyEmbedder()

    await embed([QUESTION], provider, kind=EmbedKind.QUERY)
    await embed(PASSAGES, provider, kind=EmbedKind.DOCUMENT)

    assert provider.sent == [QUERY_PREFIX + QUESTION, *PASSAGES]
    assert QUERY_PREFIX == "Represent this sentence for searching relevant passages: "
    assert text_to_send("x", EmbedKind.DOCUMENT) == "x"


async def test_texts_go_out_in_batches_of_at_most_32_each_distinct_text_once() -> None:
    provider = SpyEmbedder()
    texts = [f"passage {number}" for number in range(70)]

    vectors = await embed([*texts, texts[0], texts[40]], provider)

    assert [len(batch) for batch in provider.batches] == [MAX_BATCH, MAX_BATCH, 6]
    assert provider.sent == texts
    assert vectors[70] == vectors[0]
    assert vectors[71] == vectors[40]


async def test_nothing_to_embed_makes_no_call() -> None:
    provider = SpyEmbedder()

    result = await embed_texts([], kind=EmbedKind.QUERY, provider=provider, model=BGE, timeout=1)

    assert (result.vectors, result.cached, result.neurons, provider.batches) == ([], 0, 0.0, [])


async def test_a_text_longer_than_the_model_reads_is_a_programming_error() -> None:
    provider = SpyEmbedder()
    fits = " ".join(["leave"] * 512)
    too_long = fits + " leave"
    assert count_tokens(fits) == 512

    await embed([fits], provider)
    with pytest.raises(ValueError, match="counts 513 tokens; the model reads 512"):
        await embed([too_long], provider)
    with pytest.raises(ValueError, match="the model reads 512"):
        await embed([" ".join(["leave"] * 510)], provider, kind=EmbedKind.QUERY)
    assert provider.sent == [fits]


# What comes back.


async def test_vectors_come_back_as_float32_under_the_id_with_the_pooling() -> None:
    answer = [[0.1] * 384]
    result = await embed_texts(
        ["a"], kind=EmbedKind.DOCUMENT, provider=SpyEmbedder(answer), model=BGE, timeout=1
    )

    assert result.model == STORED_AS == BGE.stored_id
    assert result.vectors[0][0] == struct.unpack("<f", struct.pack("<f", 0.1))[0]


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ([[0.5] * 384, [0.5] * 384], "2 vectors for 1 texts"),
        ([[0.5] * 383], "383 values, not 384"),
        ([[float("nan")] + [0.5] * 383], "not a finite number"),
        ([[1e300] + [0.5] * 383], "not a float"),
    ],
)
async def test_a_vector_that_cannot_be_used_is_refused(
    answer: list[list[float]], message: str
) -> None:
    with pytest.raises(ModelOutputError, match=message):
        await embed(["a"], SpyEmbedder(answer))


async def test_neurons_count_the_bge_tokens_the_provider_embeds() -> None:
    texts = ["Sick leave is twelve days a year.", "Pay day"]
    tokens = sum(count_tokens(text) for text in texts)

    result = await embed_texts(
        texts, kind=EmbedKind.DOCUMENT, provider=SpyEmbedder(), model=BGE, timeout=1
    )
    fake = await embed_texts(
        texts, kind=EmbedKind.DOCUMENT, provider=SpyEmbedder(), model=FAKE_EMBED_MODEL, timeout=1
    )

    assert result.neurons == pytest.approx(tokens * 1841 / 1_000_000)
    assert embed_neurons(BGE, texts) == result.neurons
    assert fake.neurons == 0.0


# The cache.


async def test_the_cache_answers_first_and_keeps_what_the_provider_embeds() -> None:
    cache = MemoryEmbeddingCache()
    provider = SpyEmbedder()
    await embed([PASSAGES[0]], provider, cache=cache)

    result = await embed_texts(
        list(PASSAGES),
        kind=EmbedKind.DOCUMENT,
        provider=provider,
        model=BGE,
        timeout=1,
        cache=cache,
    )

    assert provider.sent == [PASSAGES[0], PASSAGES[1]]
    assert result.cached == 1
    assert result.neurons == pytest.approx(count_tokens(PASSAGES[1]) * 1841 / 1_000_000)
    assert len(cache) == 2
    assert await cache.get(STORED_AS, [PASSAGES[1]]) == [result.vectors[1]]


async def test_a_question_is_cached_with_its_prefix() -> None:
    cache = MemoryEmbeddingCache()

    await embed([QUESTION], SpyEmbedder(), kind=EmbedKind.QUERY, cache=cache)

    assert await cache.get(STORED_AS, [QUESTION]) == [None]
    assert (await cache.get(STORED_AS, [QUERY_PREFIX + QUESTION]))[0] is not None


# Recordings.


def test_each_mode_uses_recordings_its_own_way() -> None:
    store = EmptyCassetteStore()
    uses = {
        mode: Recordings.for_mode(store, mode, RecordSource.FAKE)
        for mode in (LlmMode.LIVE, LlmMode.FAKE, LlmMode.RECORD, LlmMode.REPLAY)
    }
    both = Recordings.for_mode(store, LlmMode.REPLAY_OR_RECORD, RecordSource.LIVE)

    assert uses[LlmMode.LIVE] is None
    assert uses[LlmMode.FAKE] is None
    record, replay = uses[LlmMode.RECORD], uses[LlmMode.REPLAY]
    assert record is not None
    assert (record.replay, record.record, record.strict) == (False, True, False)
    assert replay is not None
    assert (replay.replay, replay.record, replay.strict) == (True, False, True)
    assert both is not None
    assert (both.replay, both.record, both.strict, both.source) == (
        True,
        True,
        False,
        RecordSource.LIVE,
    )


async def test_recording_writes_one_entry_per_text_as_sent(tmp_path: Path) -> None:
    recorded = recordings(tmp_path, LlmMode.RECORD)

    vectors = await embed(
        [QUESTION, QUESTION], SpyEmbedder(), kind=EmbedKind.QUERY, with_recordings=recorded
    )

    store = FileCassetteStore(tmp_path, "rag-dev")
    assert store.get_vectors(STORED_AS, EmbedKind.QUERY, [QUERY_PREFIX + QUESTION]) == [vectors[0]]
    spool = next((tmp_path / "rag-dev" / "spool").glob("embed.*.jsonl")).read_text()
    assert spool.count("\n") == 1
    assert (
        canonical_sha256(embed_request(STORED_AS, EmbedKind.QUERY, QUERY_PREFIX + QUESTION))
        in spool
    )
    assert '"source":"fake"' in spool


async def test_recording_also_writes_the_vectors_the_cache_answered(tmp_path: Path) -> None:
    cache = MemoryEmbeddingCache()
    await embed([PASSAGES[0]], SpyEmbedder(), cache=cache)
    provider = SpyEmbedder()

    await embed(
        PASSAGES,
        provider,
        cache=cache,
        with_recordings=recordings(tmp_path, LlmMode.RECORD, RecordSource.LIVE),
    )

    store = FileCassetteStore(tmp_path, "rag-dev")
    assert None not in store.get_vectors(STORED_AS, EmbedKind.DOCUMENT, list(PASSAGES))
    assert provider.sent == [PASSAGES[1]]


async def test_a_replay_answers_from_the_recordings_without_a_call(tmp_path: Path) -> None:
    recorded = await embed(
        PASSAGES, SpyEmbedder(), with_recordings=recordings(tmp_path, LlmMode.RECORD)
    )
    provider = SpyEmbedder()

    replayed = await embed(PASSAGES, provider, with_recordings=recordings(tmp_path, LlmMode.REPLAY))

    assert replayed == recorded
    assert provider.batches == []


async def test_a_replay_says_who_answered_the_recordings_it_used(tmp_path: Path) -> None:
    await embed([PASSAGES[0]], SpyEmbedder(), with_recordings=recordings(tmp_path, LlmMode.RECORD))
    replaying = recordings(tmp_path, LlmMode.REPLAY_OR_RECORD)

    replayed = await embed_texts(
        PASSAGES,
        kind=EmbedKind.DOCUMENT,
        provider=SpyEmbedder(),
        model=BGE,
        timeout=1.0,
        recordings=replaying,
    )
    unrecorded = await embed_texts(
        PASSAGES, kind=EmbedKind.DOCUMENT, provider=SpyEmbedder(), model=BGE, timeout=1.0
    )

    assert replayed.replayed_from == {RecordSource.FAKE}
    assert unrecorded.replayed_from == frozenset()


async def test_a_strict_replay_without_a_recording_fails_loudly(tmp_path: Path) -> None:
    await embed([PASSAGES[0]], SpyEmbedder(), with_recordings=recordings(tmp_path, LlmMode.RECORD))
    provider = SpyEmbedder()

    with pytest.raises(CassetteMiss) as miss:
        await embed(PASSAGES, provider, with_recordings=recordings(tmp_path, LlmMode.REPLAY))

    assert miss.value.operation == "embed"
    assert miss.value.request_sha256 == canonical_sha256(
        embed_request(STORED_AS, EmbedKind.DOCUMENT, PASSAGES[1])
    )
    assert repr(PASSAGES[1]) in miss.value.detail
    assert provider.batches == []


async def test_replay_or_record_replays_hits_and_records_the_rest(tmp_path: Path) -> None:
    await embed([PASSAGES[0]], SpyEmbedder(), with_recordings=recordings(tmp_path, LlmMode.RECORD))
    provider = SpyEmbedder()

    await embed(PASSAGES, provider, with_recordings=recordings(tmp_path, LlmMode.REPLAY_OR_RECORD))
    again = SpyEmbedder()
    await embed(PASSAGES, again, with_recordings=recordings(tmp_path, LlmMode.REPLAY))

    assert provider.sent == [PASSAGES[1]]
    assert again.batches == []


async def test_re_recording_live_embeds_again_what_the_fake_source_recorded(
    tmp_path: Path,
) -> None:
    fake = await embed(
        PASSAGES, SpyEmbedder(), with_recordings=recordings(tmp_path, LlmMode.RECORD)
    )
    live_vector = [0.5] + [0.25] * 383
    provider = SpyEmbedder([live_vector, live_vector])
    live = recordings(tmp_path, LlmMode.REPLAY_OR_RECORD, RecordSource.LIVE)

    vectors = await embed(PASSAGES, provider, with_recordings=live)

    assert provider.sent == list(PASSAGES)
    assert vectors == [live_vector, live_vector] != fake
    again = SpyEmbedder()
    replayed = await embed(
        PASSAGES,
        again,
        with_recordings=recordings(tmp_path, LlmMode.REPLAY_OR_RECORD, RecordSource.LIVE),
    )
    assert again.batches == []
    assert replayed == vectors
    spool = next((tmp_path / "rag-dev" / "spool").glob("embed.*.jsonl")).read_text()
    assert spool.count('"source":"live"') == 2


async def test_recording_from_the_fake_source_never_embeds_over_a_live_vector(
    tmp_path: Path,
) -> None:
    live_vector = [0.5] + [0.25] * 383
    await embed(
        [PASSAGES[0]],
        SpyEmbedder([live_vector]),
        with_recordings=recordings(tmp_path, LlmMode.RECORD, RecordSource.LIVE),
    )
    provider = SpyEmbedder()

    vectors = await embed(
        [PASSAGES[0]], provider, with_recordings=recordings(tmp_path, LlmMode.REPLAY_OR_RECORD)
    )

    assert provider.batches == []
    assert vectors == [live_vector]


async def test_a_strict_replay_answers_from_a_fake_recording_whatever_the_source(
    tmp_path: Path,
) -> None:
    fake = await embed(
        PASSAGES, SpyEmbedder(), with_recordings=recordings(tmp_path, LlmMode.RECORD)
    )
    provider = SpyEmbedder()

    replayed = await embed(
        PASSAGES,
        provider,
        with_recordings=recordings(tmp_path, LlmMode.REPLAY, RecordSource.LIVE),
    )

    assert provider.batches == []
    assert replayed == fake


async def test_the_fake_embedder_standing_in_leaves_out_the_prefix() -> None:
    vectors = await embed([QUESTION], SpyEmbedder(), kind=EmbedKind.QUERY)
    fake = await embed([QUESTION], SpyEmbedder(), kind=EmbedKind.QUERY, model=FAKE_EMBED_MODEL)

    assert vectors == fake == [hash_vector(QUESTION)]
