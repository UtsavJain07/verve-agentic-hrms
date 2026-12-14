"""Abstention: whether the best passage found scores high enough to answer from.

Each retrieval mode scores passages on its own scale (a rerank score, a fused rank score, a
keyword rank), so each mode and model has its own threshold τ, read from `calibration.yaml`.
A question whose best score is under τ, or that found nothing, gets the abstention without any
call to a chat model. The sentence gate's support thresholds (`grounding`) live in the same file.
"""

import functools
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any, Final, Self

import structlog
import yaml

from verve.ai.rag.retrieval import TEXT_SEARCH_CONFIG, Retrieval
from verve.ai.rag.schemas import AbstainReason, RetrievalMode, ThresholdSource

CALIBRATION_FILE: Final = "calibration.yaml"
# The grounding entry for the sentence gate's own word count, when no reranker scores support.
LEXICAL: Final = "lexical"

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Threshold:
    """A mode's threshold for one model.

    Attributes:
        tau: The lowest top score that is answered.
        source: Where the value comes from.
    """

    tau: float
    source: ThresholdSource


@dataclass(frozen=True, slots=True)
class Abstention:
    """Whether a question gets the abstention, and the numbers that decided it.

    Attributes:
        abstain: Whether it does.
        reason: Why, when it does.
        top_score: The mode's best score, if anything was found.
        threshold: The threshold it was compared with, if one applied.
        source: Where that threshold comes from.
    """

    abstain: bool
    reason: AbstainReason | None
    top_score: float | None
    threshold: float | None
    source: ThresholdSource | None


@dataclass(frozen=True, slots=True)
class Thresholds:
    """The abstention thresholds per mode and model, and the support thresholds of the gate.

    Attributes:
        rerank: For the reranked modes, by reranker.
        fused: For `hybrid_fused`, by embedding model.
        keyword: For `keyword_only`, by text search configuration.
        grounding: The sentence gate's support threshold, by reranker, and `lexical` for its
            own word count.
    """

    rerank: dict[str, Threshold]
    fused: dict[str, Threshold]
    keyword: dict[str, Threshold]
    grounding: dict[str, float]

    @classmethod
    def load(cls, path: Path | None = None) -> Self:
        """Read the thresholds from `calibration.yaml` next to this module, or from `path`.

        Raises:
            TypeError: If the file is not a mapping of modes.
        """
        source: Traversable | Path = (
            path if path is not None else files("verve.ai.rag").joinpath(CALIBRATION_FILE)
        )
        content: Any = yaml.safe_load(source.read_text(encoding="utf-8"))
        if not isinstance(content, dict):
            raise TypeError(f"{CALIBRATION_FILE} must be a mapping of modes")
        return cls(
            rerank=_entries(content, "rerank"),
            fused=_entries(content, "fused"),
            keyword=_entries(content, "keyword"),
            grounding={str(model): float(tau) for model, tau in content["grounding"].items()},
        )

    def for_mode(
        self, mode: RetrievalMode, *, embedding_model: str | None, reranker_model: str | None
    ) -> Threshold | None:
        """Return the threshold of a mode for the models that ran; `None` when none is known."""
        if mode in (RetrievalMode.HYBRID_RERANKED, RetrievalMode.KEYWORD_RERANKED):
            return None if reranker_model is None else self.rerank.get(reranker_model)
        if mode is RetrievalMode.HYBRID_FUSED:
            return None if embedding_model is None else self.fused.get(embedding_model)
        if mode is RetrievalMode.KEYWORD_ONLY:
            return self.keyword.get(TEXT_SEARCH_CONFIG)
        return None

    def support(self, reranker_model: str | None) -> float:
        """Return the sentence gate's support threshold for a reranker, or for the word count."""
        if reranker_model is not None and reranker_model in self.grounding:
            return self.grounding[reranker_model]
        return self.grounding[LEXICAL]


@functools.cache
def current_thresholds() -> Thresholds:
    """Return the thresholds of `calibration.yaml`, read once per process."""
    return Thresholds.load()


def decide(retrieval: Retrieval, thresholds: Thresholds) -> Abstention:
    """Decide whether a question gets the abstention, from what retrieval found.

    Nothing found is `no_results`; a top score under the mode's threshold is `low_score`. A mode
    with no threshold for its model is `low_score` too: an answer is only ever given against a
    known threshold.
    """
    if retrieval.mode is RetrievalMode.NONE or retrieval.top_score is None:
        return Abstention(True, AbstainReason.NO_RESULTS, None, None, None)
    threshold = thresholds.for_mode(
        retrieval.mode,
        embedding_model=retrieval.embedding_model,
        reranker_model=retrieval.reranker_model,
    )
    if threshold is None:
        log.warning(
            "rag_threshold_missing",
            mode=retrieval.mode.value,
            embedding_model=retrieval.embedding_model,
            reranker_model=retrieval.reranker_model,
        )
        return Abstention(True, AbstainReason.LOW_SCORE, retrieval.top_score, None, None)
    if retrieval.top_score < threshold.tau:
        return Abstention(
            True, AbstainReason.LOW_SCORE, retrieval.top_score, threshold.tau, threshold.source
        )
    return Abstention(False, None, retrieval.top_score, threshold.tau, threshold.source)


def _entries(content: dict[str, Any], mode: str) -> dict[str, Threshold]:
    """Read one mode's thresholds, by model."""
    return {
        str(model): Threshold(float(entry["tau"]), ThresholdSource(entry["source"]))
        for model, entry in content[mode].items()
    }
