"""Calibration: the τ sweep, and the calibration file read and written as it is kept."""

from pathlib import Path

import pytest

from verve.ai.rag.schemas import RetrievalMode, ThresholdSource
from verve_eval.rag.calibrate import (
    CALIBRATION_FILE,
    Calibration,
    CalibrationError,
    Provenance,
    Section,
    Sweep,
    Threshold,
    load_calibration,
    render_calibration,
    sweep,
    tuned,
    write_calibration,
)

RERANKER = "@cf/baai/bge-reranker-base"
EMBEDDER = "@cf/baai/bge-small-en-v1.5:cls"
SPLIT = "bfe4b0140378827f67a37cdb05835d73385f8ca796b11493c42accdb67ccf92d"
RUN = "2026-12-13-rag-dev-fake-4b825dc6"


def test_the_committed_file_round_trips() -> None:
    text = CALIBRATION_FILE.read_text(encoding="utf-8")

    assert render_calibration(load_calibration()) == text


def test_the_committed_file_holds_every_section() -> None:
    calibration = load_calibration()

    assert set(calibration.thresholds) == set(Section)
    assert calibration.threshold(RetrievalMode.HYBRID_RERANKED, RERANKER) is not None
    assert calibration.threshold(RetrievalMode.KEYWORD_RERANKED, RERANKER) is not None
    assert calibration.threshold(RetrievalMode.HYBRID_FUSED, EMBEDDER) is not None
    assert calibration.threshold(RetrievalMode.KEYWORD_ONLY, None) is not None
    assert all(
        threshold.source in set(ThresholdSource)
        for models in calibration.thresholds.values()
        for threshold in models.values()
    )


def test_abstention_compares_the_best_score_with_tau() -> None:
    calibration = Calibration(
        thresholds={Section.RERANK: {RERANKER: Threshold(tau=0.3)}, Section.KEYWORD: {}},
        grounding={},
    )

    assert calibration.abstains(RetrievalMode.HYBRID_RERANKED, RERANKER, 0.29)
    assert not calibration.abstains(RetrievalMode.HYBRID_RERANKED, RERANKER, 0.3)
    assert calibration.abstains(RetrievalMode.HYBRID_RERANKED, RERANKER, None)
    assert calibration.abstains(RetrievalMode.NONE, None, 0.9)
    with pytest.raises(KeyError, match="no threshold for keyword_only"):
        calibration.abstains(RetrievalMode.KEYWORD_ONLY, None, 0.2)


def test_the_sweep_keeps_the_middle_of_the_widest_best_range() -> None:
    # Should-abstain items score low; the best F1 (1.0) holds for any τ between 0.2 and 0.6.
    points = [(0.1, True), (0.2, True), (0.6, False), (0.8, False), (None, True)]

    result = sweep(points)

    assert result.tau == pytest.approx(0.4)
    assert (result.f1, result.low, result.high, result.points) == (1.0, 0.2, 0.6, 5)


def test_ties_between_ranges_go_to_the_lowest() -> None:
    # F1 reaches its best (2/3) between 0.2 and 0.3, and again between 0.5 and 0.6.
    labels = (True, True, False, False, True, True)
    points = list(zip((0.1, 0.2, 0.3, 0.4, 0.5, 0.6), labels, strict=True))

    result = sweep(points)

    assert result.f1 == pytest.approx(2 / 3)
    assert (result.low, result.high) == (0.2, 0.3)
    assert result.tau == pytest.approx(0.25)


def test_the_sweep_needs_two_scores_and_a_positive() -> None:
    assert sweep([(0.5, True), (None, True)]).tau is None
    assert sweep([(0.5, False), (0.7, False)]).tau is None
    assert sweep([]).points == 0


def test_a_tuned_threshold_records_its_provenance(tmp_path: Path) -> None:
    calibration = load_calibration()
    provenance = Provenance(source=ThresholdSource.FAKE, split_sha256=SPLIT, run=RUN)
    result = Sweep(tau=0.123456789, f1=0.9, low=0.1, high=0.15, points=60)

    changed = tuned(calibration, Section.RERANK, RERANKER, result, provenance)
    path = tmp_path / "calibration.yaml"
    write_calibration(changed, path)

    assert changed.thresholds[Section.RERANK][RERANKER] == Threshold(
        tau=0.123457, source=ThresholdSource.FAKE, split_sha256=SPLIT, run=RUN
    )
    assert load_calibration(path) == changed
    assert f'"{SPLIT}"' in path.read_text(encoding="utf-8")
    assert changed.grounding == calibration.grounding


def test_an_untuned_sweep_changes_nothing() -> None:
    calibration = load_calibration()
    provenance = Provenance(source=ThresholdSource.FAKE, split_sha256=SPLIT, run=RUN)
    result = Sweep(tau=None, f1=None, low=None, high=None, points=1)

    assert tuned(calibration, Section.FUSED, EMBEDDER, result, provenance) is calibration


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("- a list\n", "is not a mapping"),
        ("rerank: {m: {tau: 0.1}}\n", "A threshold is"),
        (
            "rerank: {m: {tau: high, source: fake, split_sha256: null, run: null}}\n",
            "tau is a number",
        ),
        (
            "rerank: {m: {tau: 0.1, source: guessed, split_sha256: null, run: null}}\n",
            "source is one of",
        ),
        (
            "rerank: {m: {tau: 0.1, source: fake, split_sha256: 12, run: null}}\n",
            "texts or null",
        ),
    ],
)
def test_a_file_that_breaks_the_format_is_refused(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "calibration.yaml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(CalibrationError, match=message):
        load_calibration(path)
