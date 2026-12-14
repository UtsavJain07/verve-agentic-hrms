"""Abstention thresholds: reading `calibration.yaml`, choosing τ, and writing the file again.

A question is abstained on when retrieval finds nothing, or when the best score of its retrieval
mode is under that mode's τ for the model that scored it:

- `rerank` (`hybrid_reranked`, `keyword_reranked`): the best rerank score, per reranker;
- `fused` (`hybrid_fused`): the best RRF score, per embedding model;
- `keyword` (`keyword_only`): the best keyword score, for the `english` configuration.

`verve-eval calibrate` runs every item of the dev split (never test) retrieval-only in the four
modes (rerank on and off, embeddings on and off). For each section and model, τ is swept over the
midpoints of the sorted distinct best scores; the τ values that reach the best abstention F1 form
ranges, and the midpoint of the widest range is kept (on a tie, the lowest). Both reranked modes
feed the one `rerank` τ of their reranker. The file records τ, the split's SHA-256, the run and the
source: `fake` when the scores came from the fake provider or its recordings, `calibrated` when
they came from the live models. A section with fewer than two distinct scores, or without an item
that should abstain, keeps its τ.
"""

import itertools
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import yaml

import verve.ai.rag
from verve.ai.rag.schemas import RetrievalMode, ThresholdSource
from verve_eval.stats import f1_of

CALIBRATION_FILE: Final = Path(verve.ai.rag.__file__).resolve().parent / "calibration.yaml"
KEYWORD_CONFIGURATION: Final = "english"
HEADER: Final = (
    "# Abstention thresholds (τ), one per retrieval mode and model, tuned on the RAG dev split "
    'only (never\n# on test) by `verve-eval calibrate` to maximise abstention F1. "provisional" '
    "values stand until then.\n"
)
SECTION_COMMENTS: Final = {
    "rerank": "# hybrid_reranked, keyword_reranked: the best rerank score in [0, 1]",
    "fused": "# hybrid_fused: the best RRF score (1/61 + 1/62 = ranked 1st and 2nd)",
    "keyword": "# keyword_only: the best ts_rank_cd(..., 32)",
    "grounding": "# the sentence gate's support threshold; not calibrated in v0.6",
}
COMMENT_COLUMN: Final = 27


class CalibrationError(ValueError):
    """The calibration file does not follow its format."""


class Section(StrEnum):
    """Which score a threshold applies to."""

    RERANK = "rerank"
    FUSED = "fused"
    KEYWORD = "keyword"


SECTION_OF_MODE: Final = {
    RetrievalMode.HYBRID_RERANKED: Section.RERANK,
    RetrievalMode.KEYWORD_RERANKED: Section.RERANK,
    RetrievalMode.HYBRID_FUSED: Section.FUSED,
    RetrievalMode.KEYWORD_ONLY: Section.KEYWORD,
}


@dataclass(frozen=True, slots=True)
class Threshold:
    """One τ and where it came from.

    Attributes:
        tau: The threshold.
        source: `provisional`, `fake` or `calibrated`.
        split_sha256: The SHA-256 of the split it was tuned on.
        run: The run that tuned it.
    """

    tau: float
    source: ThresholdSource = ThresholdSource.PROVISIONAL
    split_sha256: str | None = None
    run: str | None = None


@dataclass(frozen=True, slots=True)
class Calibration:
    """The whole file: thresholds per section and model, and the grounding thresholds.

    Attributes:
        thresholds: τ per section, then per model (or configuration).
        grounding: The sentence gate's support thresholds, kept as they are.
    """

    thresholds: Mapping[Section, Mapping[str, Threshold]]
    grounding: Mapping[str, float]

    def threshold(self, mode: RetrievalMode, model: str | None) -> Threshold | None:
        """Return the τ of a retrieval mode and the model that scored, if the file has one."""
        section = SECTION_OF_MODE.get(mode)
        if section is None:
            return None
        key = KEYWORD_CONFIGURATION if section is Section.KEYWORD else model
        return None if key is None else self.thresholds.get(section, {}).get(key)

    def abstains(self, mode: RetrievalMode, model: str | None, top_score: float | None) -> bool:
        """Whether a question is abstained on: nothing found, or a best score under τ.

        Raises:
            KeyError: If the file has no τ for the mode and model.
        """
        if mode is RetrievalMode.NONE or top_score is None:
            return True
        threshold = self.threshold(mode, model)
        if threshold is None:
            raise KeyError(f"calibration.yaml has no threshold for {mode.value} and {model}.")
        return top_score < threshold.tau

    def with_threshold(self, section: Section, model: str, threshold: Threshold) -> "Calibration":
        """Return the calibration with one threshold set."""
        thresholds = {name: dict(models) for name, models in self.thresholds.items()}
        thresholds.setdefault(section, {})[model] = threshold
        return replace(self, thresholds=thresholds)


@dataclass(frozen=True, slots=True)
class Sweep:
    """What tuning one threshold found.

    Attributes:
        tau: The τ kept; `None` when it could not be tuned.
        f1: The abstention F1 it reaches.
        low: The lower end of the range of τ reaching that F1.
        high: The upper end.
        points: How many items it was tuned on.
    """

    tau: float | None
    f1: float | None
    low: float | None
    high: float | None
    points: int


def load_calibration(path: Path = CALIBRATION_FILE) -> Calibration:
    """Read the calibration file.

    Raises:
        CalibrationError: If it does not follow the format.
    """
    document = _mapping(yaml.safe_load(path.read_text(encoding="utf-8")), path.name)
    thresholds: dict[Section, dict[str, Threshold]] = {}
    for section in Section:
        entries = _mapping(document.get(section.value) or {}, section.value)
        thresholds[section] = {str(model): _threshold(value) for model, value in entries.items()}
    grounding = _mapping(document.get("grounding") or {}, "grounding")
    return Calibration(
        thresholds=thresholds,
        grounding={str(model): float(value) for model, value in grounding.items()},
    )


def render_calibration(calibration: Calibration) -> str:
    """Return the file's text: its comments, then one flow mapping per threshold."""
    lines = [HEADER.rstrip("\n")]
    for section in Section:
        lines.append(_section_line(section.value))
        for model, threshold in calibration.thresholds.get(section, {}).items():
            lines.append(f"  {_key(model)}: {_flow(threshold)}")
    lines.append(_section_line("grounding"))
    lines.extend(
        f"  {_key(model)}: {_number(value)}" for model, value in calibration.grounding.items()
    )
    return "\n".join(lines) + "\n"


def write_calibration(calibration: Calibration, path: Path = CALIBRATION_FILE) -> None:
    """Write the calibration file."""
    path.write_text(render_calibration(calibration), encoding="utf-8")


def sweep(points: Sequence[tuple[float | None, bool]]) -> Sweep:
    """Choose τ from `(best score, should abstain)` pairs, one per item (see the module).

    An item without candidates (no score) is always abstained on, whatever τ.
    """
    scores = sorted({score for score, _ in points if score is not None})
    if len(scores) < 2 or not any(should for _, should in points):  # noqa: PLR2004 - two ends
        return Sweep(tau=None, f1=None, low=None, high=None, points=len(points))
    f1s = []
    for lower, upper in itertools.pairwise(scores):
        tau = (lower + upper) / 2
        pairs = [(score is None or score < tau, should) for score, should in points]
        f1s.append(f1_of(pairs) or 0.0)
    best = max(f1s)
    ranges: list[tuple[float, float]] = []
    start: int | None = None
    for index, value in enumerate([*f1s, -1.0]):
        if math.isclose(value, best) and start is None:
            start = index
        elif not math.isclose(value, best) and start is not None:
            ranges.append((scores[start], scores[index]))
            start = None
    low, high = max(ranges, key=lambda span: (span[1] - span[0], -span[0]))
    return Sweep(tau=(low + high) / 2, f1=best, low=low, high=high, points=len(points))


@dataclass(frozen=True, slots=True)
class Provenance:
    """Where tuned thresholds come from.

    Attributes:
        source: `fake` for the fake provider's scores, `calibrated` for the live models'.
        split_sha256: The SHA-256 of the split tuned on.
        run: The run that tuned them.
    """

    source: ThresholdSource
    split_sha256: str
    run: str


def tuned(
    calibration: Calibration, section: Section, model: str, result: Sweep, provenance: Provenance
) -> Calibration:
    """Return the calibration with one threshold tuned, or unchanged when it could not be."""
    if result.tau is None:
        return calibration
    threshold = Threshold(
        tau=float(f"{result.tau:.6g}"),
        source=provenance.source,
        split_sha256=provenance.split_sha256,
        run=provenance.run,
    )
    return calibration.with_threshold(section, model, threshold)


def _mapping(value: object, what: str) -> dict[Any, Any]:
    if not isinstance(value, dict):
        raise CalibrationError(f"calibration.yaml: {what} is not a mapping.")
    return value


def _threshold(value: object) -> Threshold:
    entry = _mapping(value, "a threshold")
    if set(entry) != {"tau", "source", "split_sha256", "run"}:
        raise CalibrationError("A threshold is {tau, source, split_sha256, run}.")
    tau = entry["tau"]
    if isinstance(tau, bool) or not isinstance(tau, int | float) or not math.isfinite(tau):
        raise CalibrationError("A threshold's tau is a number.")
    try:
        source = ThresholdSource(entry["source"])
    except ValueError as error:
        raise CalibrationError(
            f"A threshold's source is one of {list(ThresholdSource)}."
        ) from error
    return Threshold(
        tau=float(tau),
        source=source,
        split_sha256=_optional_text(entry["split_sha256"]),
        run=_optional_text(entry["run"]),
    )


def _optional_text(value: object) -> str | None:
    if value is None or isinstance(value, str):
        return value
    raise CalibrationError("A threshold's split_sha256 and run are texts or null.")


def _section_line(name: str) -> str:
    return f"{name}:".ljust(COMMENT_COLUMN) + SECTION_COMMENTS[name]


def _key(model: str) -> str:
    return model if model.isidentifier() else f'"{model}"'


def _flow(threshold: Threshold) -> str:
    values: dict[str, Any] = {
        "tau": _number(threshold.tau),
        "source": threshold.source.value,
        "split_sha256": _text_or_null(threshold.split_sha256),
        "run": _text_or_null(threshold.run),
    }
    return "{" + ", ".join(f"{name}: {value}" for name, value in values.items()) + "}"


def _text_or_null(value: str | None) -> str:
    # Quoted, so that no digest or run id is ever read back as a number or a date.
    return "null" if value is None else json.dumps(value)


def _number(value: float) -> str:
    """Return a threshold as the file writes it: the shortest form of six significant digits."""
    return repr(float(f"{value:.6g}"))
