"""How far the judge agrees with the owner's labels, measure by measure.

- **Correctness**: Cohen's kappa with linear weights over incorrect < partial < correct, so a
  near miss (partial for correct) costs half of a far one; quadratic weights would read higher.
- **Grounded**: plain Cohen's kappa over yes and no.
- **Unsupported sentences**: F1 of the sentence numbers the judge listed against the owner's,
  pooled over the items (reported, never quoted).

Each kappa carries its bootstrap interval (`stats.kappa_estimate`). Only items that are labelled
and judged count; an item the judge skipped or failed on has no verdict. The quote rule
(`stats.quotable`) is applied per measure: correctness figures may be quoted only when
`correctness` passes, faithfulness only when `grounded` does, both on the test split's labels.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from verve_eval.judge.prompt import prompt_sha256 as current_prompt_sha256
from verve_eval.judge.schema import CORRECTNESS_LEVELS, JudgeItem, JudgeVerdict, Label
from verve_eval.stats import Confusion, Estimate, kappa_estimate

GROUNDED_LEVELS: tuple[str, str] = ("no", "yes")
JUDGE_MODEL = "qwen/qwen3.8-27b"


@dataclass(frozen=True, slots=True)
class SentenceCounts:
    """Sentence numbers the judge and the owner listed as unsupported, compared.

    Attributes:
        both: Listed by both.
        judge_only: Listed by the judge alone.
        label_only: Listed by the owner alone.
    """

    both: int = 0
    judge_only: int = 0
    label_only: int = 0

    @classmethod
    def of(cls, judged: Sequence[int], labelled: Sequence[int]) -> "SentenceCounts":
        """Compare one item's two lists."""
        judge, label = set(judged), set(labelled)
        return cls(len(judge & label), len(judge - label), len(label - judge))

    def __add__(self, other: "SentenceCounts") -> "SentenceCounts":
        return SentenceCounts(
            self.both + other.both,
            self.judge_only + other.judge_only,
            self.label_only + other.label_only,
        )

    @property
    def f1(self) -> float | None:
        """F1 of the judge's list against the owner's; `None` when neither listed any."""
        listed = 2 * self.both + self.judge_only + self.label_only
        return 2 * self.both / listed if listed else None


@dataclass(frozen=True, slots=True)
class Agreement:
    """The judge's agreement with the owner on one split.

    Attributes:
        correctness: Linear-weighted kappa of correctness, with its interval.
        grounded: Plain kappa of grounded, with its interval.
        confusion_correctness: Counts by the owner's level (rows) and the judge's (columns), both
            in the order incorrect, partial, correct.
        confusion_grounded: The judge's grounded against the owner's (grounded is the positive).
        sentence_f1: F1 of the unsupported sentences; reported, never quoted.
        n: The items both labelled and judged.
        model: The judge model.
        prompt_sha256: The digest of the judge's prompt.
    """

    correctness: Estimate
    grounded: Estimate
    confusion_correctness: list[list[int]]
    confusion_grounded: Confusion
    sentence_f1: float | None
    n: int
    model: str
    prompt_sha256: str


@dataclass(frozen=True, slots=True)
class Pair:
    """One item's label and verdict, reduced to what agreement compares."""

    label_correctness: str
    judge_correctness: str
    label_grounded: bool
    judge_grounded: bool
    sentences: SentenceCounts


def pair_of(label: Label, verdict: JudgeVerdict) -> Pair:
    """Return what agreement compares of one item's label and verdict."""
    return Pair(
        label_correctness=label.correctness,
        judge_correctness=verdict.correctness,
        label_grounded=label.grounded,
        judge_grounded=verdict.grounded,
        sentences=SentenceCounts.of(verdict.unsupported, label.unsupported),
    )


def agreement_of(pairs: Sequence[Pair], *, model: str, prompt_sha256: str) -> Agreement:
    """Return the agreement over pairs (see the module)."""
    correctness = kappa_estimate(
        [(pair.label_correctness, pair.judge_correctness) for pair in pairs],
        CORRECTNESS_LEVELS,
        weights="linear",
    )
    grounded = kappa_estimate(
        [(_yes_no(pair.label_grounded), _yes_no(pair.judge_grounded)) for pair in pairs],
        GROUNDED_LEVELS,
    )
    position = {level: index for index, level in enumerate(CORRECTNESS_LEVELS)}
    matrix = [[0] * len(CORRECTNESS_LEVELS) for _ in CORRECTNESS_LEVELS]
    for pair in pairs:
        matrix[position[pair.label_correctness]][position[pair.judge_correctness]] += 1
    sentences = sum((pair.sentences for pair in pairs), SentenceCounts())
    return Agreement(
        correctness=correctness,
        grounded=grounded,
        confusion_correctness=matrix,
        confusion_grounded=Confusion.of(
            [(pair.judge_grounded, pair.label_grounded) for pair in pairs]
        ),
        sentence_f1=sentences.f1,
        n=len(pairs),
        model=model,
        prompt_sha256=prompt_sha256,
    )


def agreement(
    items: Sequence[JudgeItem],
    verdicts: Mapping[str, JudgeVerdict],
    *,
    model: str = JUDGE_MODEL,
    prompt_sha256: str | None = None,
) -> Agreement:
    """Return the judge's agreement with the labels of the items it judged.

    Args:
        items: The items, labelled or not.
        verdicts: The judge's verdicts by item id; an item without one is left out.
        model: The judge model.
        prompt_sha256: The prompt's digest; the current prompt file's when unset.
    """
    pairs = [
        pair_of(item.label, verdicts[item.id])
        for item in items
        if item.label is not None and item.id in verdicts
    ]
    return agreement_of(pairs, model=model, prompt_sha256=prompt_sha256 or current_prompt_sha256())


def _yes_no(value: bool) -> str:
    return GROUNDED_LEVELS[int(value)]
