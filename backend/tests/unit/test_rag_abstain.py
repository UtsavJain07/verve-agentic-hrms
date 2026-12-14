"""Abstention: the thresholds of `calibration.yaml` and the decision they make."""

from pathlib import Path
from typing import Final

import pytest

from testkit.rag import PINNED_THRESHOLDS, passage
from verve.ai.rag.abstain import Abstention, Thresholds, current_thresholds, decide
from verve.ai.rag.retrieval import Retrieval
from verve.ai.rag.schemas import AbstainReason, RetrievalMode, ThresholdSource

FAKE_EMBEDDER: Final = "fake/hash-384-v1"
FAKE_RERANKER: Final = "fake/lexical-v1"
REAL_EMBEDDER: Final = "@cf/baai/bge-small-en-v1.5:cls"
REAL_RERANKER: Final = "@cf/baai/bge-reranker-base"


def found(
    mode: RetrievalMode, top: float | None, *, reranker: str | None = FAKE_RERANKER
) -> Retrieval:
    return Retrieval(
        mode=mode,
        candidates=[passage("a", "Sick leave.")],
        top_score=top,
        embedding_model=FAKE_EMBEDDER,
        reranker_model=reranker,
    )


def test_the_shipped_thresholds_are_read_per_mode_and_model() -> None:
    thresholds = Thresholds.load()

    entries = [
        *thresholds.rerank.values(),
        *thresholds.fused.values(),
        *thresholds.keyword.values(),
    ]
    assert {FAKE_RERANKER, REAL_RERANKER} <= thresholds.rerank.keys()
    assert {FAKE_EMBEDDER, REAL_EMBEDDER} <= thresholds.fused.keys()
    assert "english" in thresholds.keyword
    assert all(0.0 < entry.tau <= 1.0 for entry in entries)
    assert all(isinstance(entry.source, ThresholdSource) for entry in entries)
    assert thresholds.support(FAKE_RERANKER) == 0.5
    assert thresholds.support(None) == thresholds.grounding["lexical"] == 0.5
    assert thresholds.support("an/unknown-reranker") == 0.5
    assert current_thresholds() == thresholds


@pytest.mark.parametrize(
    ("mode", "top", "threshold"),
    [
        (RetrievalMode.HYBRID_RERANKED, 0.34, 0.34),
        (RetrievalMode.KEYWORD_RERANKED, 0.9, 0.34),
        (RetrievalMode.HYBRID_FUSED, 1 / 61 + 1 / 62, 0.0325),
        (RetrievalMode.KEYWORD_ONLY, 0.1, 0.10),
    ],
)
def test_a_top_score_at_the_threshold_is_answered(
    mode: RetrievalMode, top: float, threshold: float
) -> None:
    decided = decide(found(mode, top), PINNED_THRESHOLDS)

    assert decided == Abstention(False, None, top, threshold, ThresholdSource.PROVISIONAL)


@pytest.mark.parametrize(
    ("mode", "top"),
    [
        (RetrievalMode.HYBRID_RERANKED, 0.33),
        (RetrievalMode.KEYWORD_RERANKED, 0.0),
        (RetrievalMode.HYBRID_FUSED, 1 / 61),
        (RetrievalMode.KEYWORD_ONLY, 0.0999),
    ],
)
def test_a_top_score_under_the_threshold_abstains_for_a_low_score(
    mode: RetrievalMode, top: float
) -> None:
    decided = decide(found(mode, top), PINNED_THRESHOLDS)

    assert (decided.abstain, decided.reason, decided.top_score) == (
        True,
        AbstainReason.LOW_SCORE,
        top,
    )
    assert decided.source is ThresholdSource.PROVISIONAL


def test_nothing_found_abstains_without_a_threshold() -> None:
    decided = decide(Retrieval(mode=RetrievalMode.NONE), PINNED_THRESHOLDS)

    assert decided == Abstention(True, AbstainReason.NO_RESULTS, None, None, None)


def test_a_model_without_a_threshold_never_gets_an_answer() -> None:
    retrieval = found(RetrievalMode.HYBRID_RERANKED, 0.99, reranker="an/uncalibrated-reranker")

    decided = decide(retrieval, PINNED_THRESHOLDS)

    assert decided == Abstention(True, AbstainReason.LOW_SCORE, 0.99, None, None)


def test_calibrated_values_and_their_source_are_read_from_the_file(tmp_path: Path) -> None:
    calibrated = tmp_path / "calibration.yaml"
    calibrated.write_text(
        "rerank:\n"
        '  "fake/lexical-v1": {tau: 0.41, source: fake, split_sha256: "ab", run: "r1"}\n'
        "fused: {}\n"
        "keyword:\n"
        "  english: {tau: 0.2, source: calibrated, split_sha256: null, run: null}\n"
        "grounding:\n"
        "  lexical: 0.6\n",
        encoding="utf-8",
    )

    thresholds = Thresholds.load(calibrated)

    assert decide(found(RetrievalMode.HYBRID_RERANKED, 0.4), thresholds) == Abstention(
        True, AbstainReason.LOW_SCORE, 0.4, 0.41, ThresholdSource.FAKE
    )
    assert decide(found(RetrievalMode.KEYWORD_ONLY, 0.2), thresholds).source is (
        ThresholdSource.CALIBRATED
    )
    assert thresholds.support(FAKE_RERANKER) == 0.6


def test_a_file_that_is_not_a_mapping_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "calibration.yaml"
    broken.write_text("- 0.34\n", encoding="utf-8")

    with pytest.raises(TypeError, match="mapping of modes"):
        Thresholds.load(broken)
