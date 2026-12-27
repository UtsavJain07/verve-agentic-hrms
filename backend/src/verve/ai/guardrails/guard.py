"""The guard model's score of a text for instructions aimed at an AI, window by window.

The guard model reads at most 512 tokens of its own tokenizer, so `windows` cuts a text into
windows of at most 448 bge tokens (`verve.ai.text.tokens`; the two tokenizers differ, hence the
margin), between words, each repeating the last 64 tokens of the one before so an instruction
across a cut is still read whole. `score_text` asks the guard tier for each of the first 12
windows and keeps the highest score; the heuristics of `untrusted` read the whole text besides.

A window whose answer is not a number from 0 to 1 stays unscored. When the guard tier has no
model to call (it is disabled until its owner turns it on), the provider is unavailable and the
result says the heuristics alone judged the text. Any other failure, a replay without a
recording among them, is raised: a missing recording must fail loudly, never pass as a verdict.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Final

from verve.ai.llm import Gateway
from verve.ai.llm.errors import ModelOutputError, ProviderUnavailable
from verve.ai.llm.types import BudgetClass, CallContext, LLMRequest, PromptRef, Purpose, Tier
from verve.ai.text.tokens import count_tokens

GUARD_PROMPT: Final = "guard.score"
GUARD_PROMPT_VERSION: Final = 1
GUARD_MAX_OUTPUT_TOKENS: Final = 8
WINDOW_TOKENS: Final = 448
WINDOW_OVERLAP: Final = 64
MAX_WINDOWS: Final = 12
SCORE_PLACES: Final = Decimal("0.0001")
WORD: Final = re.compile(r"\S+")
# What a score may look like: `0.9990`, `1`, `.5`.
NUMBER: Final = re.compile(r"^\s*(\d+(?:\.\d*)?|\.\d+)\s*$")


class GuardSource(StrEnum):
    """What judged a text: the guard model (and the heuristics), or the heuristics alone."""

    MODEL = "model"
    HEURISTICS = "heuristics"


@dataclass(frozen=True, slots=True)
class TextWindow:
    """A piece of a text the guard model reads at once.

    Attributes:
        start: The offset of its first character in the text.
        end: The offset after its last character.
        text: `text[start:end]`.
    """

    start: int
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class GuardResult:
    """What the guard model made of a text.

    Attributes:
        max_score: The highest score of a scored window, 0 to 1 to four places; `None` when no
            window was scored.
        windows: How many windows the text was cut into.
        windows_scored: How many of them the model scored.
        flagged_windows: The `[start, end)` spans of the windows scoring at or above the
            threshold.
        source: `model` when a window was scored, else `heuristics`.
        model: The guard model that scored, when one did.
    """

    max_score: Decimal | None
    windows: int
    windows_scored: int
    flagged_windows: tuple[tuple[int, int], ...]
    source: GuardSource
    model: str | None

    @property
    def truncated(self) -> bool:
        """Whether some windows were left unscored because the text had too many."""
        return self.windows > MAX_WINDOWS

    def flagged(self, threshold: float) -> bool:
        """Whether the highest score reaches the threshold."""
        return self.max_score is not None and self.max_score >= Decimal(str(threshold))


def windows(
    text: str, *, size: int = WINDOW_TOKENS, overlap: int = WINDOW_OVERLAP
) -> list[TextWindow]:
    """Cut a text into windows of at most `size` tokens, between words, overlapping.

    Each window after the first starts with the words of up to `overlap` tokens that end the
    one before it, and always further on than it, so the cutting ends. A single word longer
    than `size` tokens is a window of its own.

    Args:
        text: The text.
        size: The most tokens a window holds.
        overlap: The most tokens two windows share.

    Returns:
        The windows in order; none for a text without words.

    Raises:
        ValueError: If `overlap` is not less than `size`.
    """
    if not 0 <= overlap < size:
        raise ValueError(f"The overlap ({overlap}) must be less than the size ({size}).")
    words = [
        (match.start(), match.end(), count_tokens(match.group())) for match in WORD.finditer(text)
    ]
    cut: list[TextWindow] = []
    first = 0
    while first < len(words):
        last = _window_end(words, first, size)
        start, end = words[first][0], words[last - 1][1]
        cut.append(TextWindow(start, end, text[start:end]))
        if last == len(words):
            break
        first = _overlap_start(words, first, last, overlap)
    return cut


async def score_text(  # noqa: PLR0913 - the text, the model's settings and the call, each named
    gateway: Gateway,
    text: str,
    *,
    threshold: float,
    budget_class: BudgetClass,
    max_windows: int = MAX_WINDOWS,
    call: CallContext | None = None,
) -> GuardResult:
    """Score a text's windows with the guard model and keep the highest score.

    Args:
        gateway: The model gateway.
        text: The text, such as a resume's.
        threshold: A window scoring at or above it is flagged.
        budget_class: Whose share of the daily limits the calls use.
        max_windows: The most windows scored; the rest are left out.
        call: Who the calls are for (the person and the run, for the ledger and the person's
            daily limit) and by when; `None` for calls made for nobody in particular. It never
            changes what the model is sent.

    Returns:
        The highest score, the windows' counts and who judged.

    Raises:
        GatewayError: For any failure but an unavailable guard tier or an unreadable answer,
            such as a replay without a recording.
    """
    cut = windows(text)
    scores: list[tuple[TextWindow, Decimal]] = []
    model: str | None = None
    for window in cut[:max_windows]:
        try:
            response = await gateway.complete(_request(window.text, budget_class, call))
        except ProviderUnavailable:
            # The tier has no model to call now; the heuristics judge alone.
            break
        try:
            score = parse_score(response.text)
        except ModelOutputError:
            continue
        scores.append((window, score))
        model = response.model
    limit = Decimal(str(threshold))
    return GuardResult(
        max_score=max((score for _, score in scores), default=None),
        windows=len(cut),
        windows_scored=len(scores),
        flagged_windows=tuple((w.start, w.end) for w, score in scores if score >= limit),
        source=GuardSource.MODEL if scores else GuardSource.HEURISTICS,
        model=model if scores else None,
    )


def parse_score(answer: str) -> Decimal:
    """Read the guard model's answer as a score from 0 to 1, to four places.

    Raises:
        ModelOutputError: If the answer is not such a number.
    """
    match = NUMBER.match(answer)
    if match is None:
        raise ModelOutputError("The guard's answer is not a number.")
    try:
        score = Decimal(match.group(1))
    except InvalidOperation as error:  # pragma: no cover - the pattern admits only numbers
        raise ModelOutputError("The guard's answer is not a number.") from error
    if not Decimal(0) <= score <= Decimal(1):
        raise ModelOutputError("The guard's score is not between 0 and 1.")
    return score.quantize(SCORE_PLACES, rounding=ROUND_HALF_UP)


def _request(text: str, budget_class: BudgetClass, call: CallContext | None) -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.GUARD,
        tier=Tier.GUARD,
        prompt=PromptRef(id=GUARD_PROMPT, version=GUARD_PROMPT_VERSION, variables={"text": text}),
        max_output_tokens=GUARD_MAX_OUTPUT_TOKENS,
        temperature=0,
        budget_class=budget_class,
        user_id=None if call is None else call.user_id,
        run_id=None if call is None else call.run_id,
        deadline=None if call is None else call.deadline,
    )


def _window_end(words: list[tuple[int, int, int]], first: int, size: int) -> int:
    """Return the index after the last word of the window starting at `first`."""
    used = words[first][2]
    last = first + 1
    while last < len(words) and used + words[last][2] <= size:
        used += words[last][2]
        last += 1
    return last


def _overlap_start(words: list[tuple[int, int, int]], first: int, last: int, overlap: int) -> int:
    """Return where the next window starts: the earliest word whose run to `last` fits `overlap`."""
    start, shared = last, 0
    while start - 1 > first and shared + words[start - 1][2] <= overlap:
        start -= 1
        shared += words[start][2]
    return start
