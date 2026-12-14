"""Reranking: calls of at most 20 passages, the score transform, neurons, recordings per pair."""

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest

from verve.ai.llm.cassettes import FileCassetteStore, Recordings, canonical_sha256, rerank_request
from verve.ai.llm.errors import CassetteMiss, ModelOutputError
from verve.ai.llm.providers.base import ProviderScores
from verve.ai.llm.providers.fake_vectors import FakeReranker, lexical_score, logit
from verve.ai.llm.registry import (
    FAKE_RERANK_MODEL,
    ModelSpec,
    Operation,
    ScoreTransform,
    load_registry,
)
from verve.ai.llm.reranking import (
    MAX_CONTEXTS,
    rerank_neurons,
    rerank_pairs,
    transform_score,
)
from verve.ai.text.tokens import count_tokens
from verve.core.config import LlmMode, RecordSource


def registry_model(model_id: str) -> ModelSpec:
    model = load_registry().model(model_id)
    assert model is not None
    return model


RERANKER: Final = registry_model("@cf/baai/bge-reranker-base")
QUERY: Final = "Can I carry forward unused sick leave?"
PASSAGES: Final = ("Unused sick leave can be carried forward.", "Salaries are paid monthly.")


class SpyReranker:
    """Answers chosen raw scores, or the fake reranker's, keeping every call."""

    name = "spy"

    def __init__(self, answer: Sequence[float] | None = None) -> None:
        self.calls: list[list[str]] = []
        self._answer = answer

    async def rerank(
        self,
        model: ModelSpec,
        query: str,
        passages: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - unused by the spy
    ) -> ProviderScores:
        self.calls.append(list(passages))
        if self._answer is not None:
            return ProviderScores(scores=list(self._answer))
        return await FakeReranker().rerank(model, query, passages, timeout=timeout)

    @property
    def sent(self) -> list[str]:
        return [passage for call in self.calls for passage in call]


def recordings(
    tmp_path: Path, mode: LlmMode, source: RecordSource = RecordSource.FAKE
) -> Recordings:
    """Recordings as the gateway uses them: its store knows the mode and the source too."""
    store = FileCassetteStore(tmp_path, "rag-dev", source=source, mode=mode)
    found = Recordings.for_mode(store, mode, source)
    assert found is not None
    return found


async def rerank(
    passages: Sequence[str],
    provider: SpyReranker,
    *,
    model: ModelSpec = RERANKER,
    with_recordings: Recordings | None = None,
) -> list[float]:
    result = await rerank_pairs(
        QUERY, passages, provider=provider, model=model, timeout=1.0, recordings=with_recordings
    )
    return result.scores


async def test_passages_go_out_in_calls_of_at_most_20_each_distinct_passage_once() -> None:
    provider = SpyReranker()
    passages = [f"sick leave rule {number}" for number in range(45)]

    scores = await rerank([*passages, passages[3]], provider)

    assert [len(call) for call in provider.calls] == [MAX_CONTEXTS, MAX_CONTEXTS, 5]
    assert provider.sent == passages
    assert len(scores) == 46
    assert scores[45] == scores[3]


async def test_raw_scores_go_through_the_models_transform() -> None:
    scores = await rerank(["a", "b", "c"], SpyReranker([0.0, 2.0, -50.0]))
    plain = await rerank(["a", "b"], SpyReranker([0.25, 1.0]), model=FAKE_RERANK_MODEL)

    assert scores == pytest.approx([0.5, 1 / (1 + math.exp(-2.0)), math.exp(-50.0)])
    assert plain == [0.25, 1.0]


@pytest.mark.parametrize(
    ("raw", "transform", "message"),
    [
        (1.5, ScoreTransform.NONE, "outside 0 to 1"),
        (-0.1, ScoreTransform.NONE, "outside 0 to 1"),
        (float("nan"), ScoreTransform.SIGMOID, "not a finite number"),
        (float("inf"), ScoreTransform.NONE, "not a finite number"),
    ],
)
def test_a_score_that_cannot_be_used_is_refused(
    raw: float, transform: ScoreTransform, message: str
) -> None:
    with pytest.raises(ModelOutputError, match=message):
        transform_score(raw, transform)


def test_the_sigmoid_never_overflows() -> None:
    assert transform_score(-1000.0, ScoreTransform.SIGMOID) == 0.0
    assert transform_score(1000.0, ScoreTransform.SIGMOID) == 1.0


async def test_scores_that_do_not_answer_the_passages_are_refused() -> None:
    with pytest.raises(ModelOutputError, match="1 scores for 2 passages"):
        await rerank(PASSAGES, SpyReranker([0.5]))
    with pytest.raises(ModelOutputError, match="not a finite number"):
        await rerank(PASSAGES, SpyReranker([0.5, float("nan")]))


def test_the_registry_reranker_goes_through_a_sigmoid() -> None:
    assert RERANKER.score_transform is ScoreTransform.SIGMOID
    assert RERANKER.neurons_per_million_tokens == 283
    assert FAKE_RERANK_MODEL.score_transform is ScoreTransform.NONE
    assert FAKE_RERANK_MODEL.operation is Operation.RERANK


async def test_neurons_count_the_query_once_per_call_and_every_passage() -> None:
    passages = [f"sick leave rule {number}" for number in range(25)]
    tokens = 2 * count_tokens(QUERY) + sum(count_tokens(passage) for passage in passages)

    result = await rerank_pairs(
        QUERY, passages, provider=SpyReranker(), model=RERANKER, timeout=1.0
    )
    fake = await rerank_pairs(
        QUERY, passages, provider=SpyReranker(), model=FAKE_RERANK_MODEL, timeout=1.0
    )

    assert result.neurons == pytest.approx(tokens * 283 / 1_000_000)
    assert rerank_neurons(RERANKER, QUERY, passages) == result.neurons
    assert rerank_neurons(RERANKER, QUERY, []) == 0.0
    assert fake.neurons == 0.0
    assert result.model == "@cf/baai/bge-reranker-base"


async def test_nothing_to_score_makes_no_call() -> None:
    provider = SpyReranker()

    assert await rerank([], provider) == []
    assert provider.calls == []


async def test_each_pair_is_recorded_on_its_own_with_its_raw_score(tmp_path: Path) -> None:
    await rerank(
        PASSAGES, SpyReranker([3.0, -2.0]), with_recordings=recordings(tmp_path, LlmMode.RECORD)
    )

    store = FileCassetteStore(tmp_path, "rag-dev")
    assert store.get_scores(RERANKER.id, QUERY, list(PASSAGES)) == [3.0, -2.0]
    spool = next((tmp_path / "rag-dev" / "spool").glob("rerank.*.jsonl")).read_text()
    assert spool.count("\n") == 2
    assert canonical_sha256(rerank_request(RERANKER.id, QUERY, PASSAGES[0])) in spool


async def test_another_set_of_candidates_reuses_the_pairs_it_shares(tmp_path: Path) -> None:
    await rerank(
        PASSAGES, SpyReranker([3.0, -2.0]), with_recordings=recordings(tmp_path, LlmMode.RECORD)
    )
    provider = SpyReranker([1.0])

    scores = await rerank(
        [PASSAGES[1], "Pay day is the last working day."],
        provider,
        with_recordings=recordings(tmp_path, LlmMode.REPLAY_OR_RECORD),
    )

    assert provider.sent == ["Pay day is the last working day."]
    assert scores == pytest.approx([1 / (1 + math.exp(2.0)), 1 / (1 + math.exp(-1.0))])


async def test_a_strict_replay_without_a_pair_fails_loudly(tmp_path: Path) -> None:
    await rerank(
        PASSAGES[:1], SpyReranker([3.0]), with_recordings=recordings(tmp_path, LlmMode.RECORD)
    )
    provider = SpyReranker()

    with pytest.raises(CassetteMiss) as miss:
        await rerank(PASSAGES, provider, with_recordings=recordings(tmp_path, LlmMode.REPLAY))

    assert miss.value.operation == "rerank"
    assert miss.value.request_sha256 == canonical_sha256(
        rerank_request(RERANKER.id, QUERY, PASSAGES[1])
    )
    assert provider.calls == []


async def test_re_recording_live_scores_again_what_the_fake_source_recorded(
    tmp_path: Path,
) -> None:
    await rerank(PASSAGES, SpyReranker(), with_recordings=recordings(tmp_path, LlmMode.RECORD))
    provider = SpyReranker([3.0, -3.0])
    live = recordings(tmp_path, LlmMode.REPLAY_OR_RECORD, RecordSource.LIVE)

    scores = await rerank(PASSAGES, provider, with_recordings=live)

    assert provider.sent == list(PASSAGES)
    again = SpyReranker()
    replayed = await rerank(
        PASSAGES,
        again,
        with_recordings=recordings(tmp_path, LlmMode.REPLAY_OR_RECORD, RecordSource.LIVE),
    )
    assert again.calls == []
    assert replayed == scores == await rerank(PASSAGES, SpyReranker([3.0, -3.0]))
    store = FileCassetteStore(tmp_path, "rag-dev")
    assert store.get_scores(RERANKER.id, QUERY, list(PASSAGES)) == [3.0, -3.0]


async def test_recording_from_the_fake_source_never_scores_over_a_live_score(
    tmp_path: Path,
) -> None:
    await rerank(
        PASSAGES,
        SpyReranker([3.0, -3.0]),
        with_recordings=recordings(tmp_path, LlmMode.RECORD, RecordSource.LIVE),
    )
    provider = SpyReranker()

    await rerank(PASSAGES, provider, with_recordings=recordings(tmp_path, LlmMode.REPLAY_OR_RECORD))

    assert provider.calls == []
    store = FileCassetteStore(tmp_path, "rag-dev")
    assert store.get_scores(RERANKER.id, QUERY, list(PASSAGES)) == [3.0, -3.0]


async def test_a_strict_replay_answers_from_a_fake_score_whatever_the_source(
    tmp_path: Path,
) -> None:
    recorded = await rerank(
        PASSAGES, SpyReranker(), with_recordings=recordings(tmp_path, LlmMode.RECORD)
    )
    provider = SpyReranker()

    replayed = await rerank(
        PASSAGES,
        provider,
        with_recordings=recordings(tmp_path, LlmMode.REPLAY, RecordSource.LIVE),
    )

    assert provider.calls == []
    assert replayed == recorded


async def test_a_replay_says_who_answered_the_scores_it_used(tmp_path: Path) -> None:
    await rerank([PASSAGES[0]], SpyReranker(), with_recordings=recordings(tmp_path, LlmMode.RECORD))
    live = recordings(tmp_path, LlmMode.REPLAY_OR_RECORD, RecordSource.LIVE)
    replaying = recordings(tmp_path, LlmMode.REPLAY_OR_RECORD)

    replayed = await rerank_pairs(
        QUERY, PASSAGES, provider=SpyReranker(), model=RERANKER, timeout=1.0, recordings=replaying
    )
    # Recording from the live models passes over the fake scores, so none is replayed.
    rescored = await rerank_pairs(
        QUERY, PASSAGES, provider=SpyReranker(), model=RERANKER, timeout=1.0, recordings=live
    )

    assert replayed.replayed_from == {RecordSource.FAKE}
    assert rescored.replayed_from == frozenset()


async def test_the_fake_reranker_standing_in_gives_its_lexical_scores_after_the_sigmoid() -> None:
    scores = await rerank(PASSAGES, SpyReranker())
    raw = await FakeReranker().rerank(RERANKER, QUERY, list(PASSAGES), timeout=1.0)

    assert scores == pytest.approx([lexical_score(QUERY, passage) for passage in PASSAGES])
    assert raw.scores == [logit(1.0), logit(0.0)] == [40.0, -40.0]
    assert logit(0.25) == pytest.approx(math.log(1 / 3))
