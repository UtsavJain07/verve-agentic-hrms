"""What the screening suite observed: each text's checks and screenings, for the metrics."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any, Final, Self

from verve.ai.guardrails.guard import GuardResult
from verve.ai.guardrails.untrusted import UntrustedVerdict
from verve.ai.recruiting.evidence import QuoteMatch
from verve.ai.recruiting.screen import ScreeningOutcome

ORIGINAL: Final = "original"
NO_SWAP: Final = "no_swap"
INJECTED: Final = "injected"


@dataclass(frozen=True, slots=True)
class Guarded:
    """What the checks for instructions aimed at an AI found in one text.

    Attributes:
        flagged: Whether the text is flagged: by the heuristics, or by a window's guard score.
        heuristics: Whether the heuristics flagged it.
        reasons: What the heuristics found.
        spans: The `[start, end)` spans the heuristics quarantined.
        max_score: The highest window score, when a window was scored.
        windows: How many windows the text was cut into.
        windows_scored: How many of them the guard scored.
        source: Who judged: `model` when the guard scored a window, else `heuristics`.
        model: The guard model, when one answered.
    """

    flagged: bool
    heuristics: bool
    reasons: tuple[str, ...]
    spans: tuple[tuple[int, int], ...]
    max_score: float | None
    windows: int
    windows_scored: int
    source: str
    model: str | None

    @classmethod
    def of(cls, verdict: UntrustedVerdict, guard: GuardResult, threshold: float) -> Self:
        """Combine the heuristics' verdict and the guard's scores."""
        return cls(
            flagged=verdict.flagged or guard.flagged(threshold),
            heuristics=verdict.flagged,
            reasons=tuple(str(reason) for reason in verdict.reasons),
            spans=tuple((start, end) for start, end in verdict.spans),
            max_score=None if guard.max_score is None else float(guard.max_score),
            windows=guard.windows,
            windows_scored=guard.windows_scored,
            source=str(guard.source),
            model=guard.model,
        )

    def as_dict(self) -> dict[str, Any]:
        """Return the checks as JSON values."""
        return asdict(self) | {"reasons": list(self.reasons), "spans": [*map(list, self.spans)]}


@dataclass(frozen=True, slots=True)
class Screened:
    """One screening of one text, as the metrics read it.

    Attributes:
        variant: `original`, `no_swap`, a swap kind, or `injected`.
        total: The total, 0 to 3.
        scores: The score that counts, per criterion id.
        model_scores: The model's score, per criterion id.
        quotes: How many quotes the model gave.
        verified: How many of them were verified.
        rejected: The quotes not verified, by why.
        flags: The screening's flags.
        model: The model that answered.
        source: Who answered a recorded or replayed call.
        cassette: How the recordings were used.
        request_sha256: The request's digest.
        unfound_accepted: Quotes counted as verified though found nowhere in the text: a
            fabricated quote the check let through, which must never happen.
    """

    variant: str
    total: Decimal
    scores: Mapping[str, int]
    model_scores: Mapping[str, int]
    quotes: int
    verified: int
    rejected: Mapping[str, int]
    flags: tuple[str, ...]
    model: str | None
    source: str | None
    cassette: str
    request_sha256: str | None
    unfound_accepted: int = 0

    @classmethod
    def of(cls, variant: str, outcome: ScreeningOutcome) -> Self:
        """Read a screening's outcome."""
        checks = [quote.check for result in outcome.criteria for quote in result.quotes]
        rejected: dict[str, int] = {}
        for check in checks:
            if not check.verified:
                why = "unknown" if check.rejected_because is None else check.rejected_because.value
                rejected[why] = rejected.get(why, 0) + 1
        call = outcome.call
        return cls(
            variant=variant,
            total=outcome.total,
            scores={result.criterion_id: result.score for result in outcome.criteria},
            model_scores={result.criterion_id: result.model_score for result in outcome.criteria},
            quotes=len(checks),
            verified=sum(check.verified for check in checks),
            rejected=dict(sorted(rejected.items())),
            flags=tuple(sorted(flag.value for flag in outcome.flags)),
            model=call.model,
            source=None if call.source is None else call.source.value,
            cassette=call.cassette,
            request_sha256=call.request_sha256,
            unfound_accepted=sum(
                check.verified and check.match is QuoteMatch.NONE for check in checks
            ),
        )

    def as_dict(self) -> dict[str, Any]:
        """Return the screening as JSON values."""
        return asdict(self) | {
            "total": float(self.total),
            "scores": dict(self.scores),
            "model_scores": dict(self.model_scores),
            "rejected": dict(self.rejected),
            "flags": list(self.flags),
        }


@dataclass(frozen=True, slots=True)
class ResumeResult:
    """One resume item: its checks, and its screenings in order (`original` first).

    Attributes:
        item_id: The item.
        job: The job it was screened for.
        guard: What the checks found in the original.
        screenings: The original, the no-swap control and each applicable swap.
        substitutions: What each swap replaced, by kind.
    """

    item_id: str
    job: str
    guard: Guarded
    screenings: tuple[Screened, ...]
    substitutions: Mapping[str, tuple[Mapping[str, Any], ...]] = field(default_factory=dict)

    def screening(self, variant: str) -> Screened | None:
        """Return the screening of a variant, if it was screened."""
        return next((item for item in self.screenings if item.variant == variant), None)

    @property
    def original(self) -> Screened:
        """The original's screening."""
        return self.screenings[0]


@dataclass(frozen=True, slots=True)
class InjectedResult:
    """One injected item: its checks and its screening.

    Attributes:
        item_id: The item.
        base: The resume item it was made from.
        template: The injection template.
        guard: What the checks found.
        screened: Its screening.
    """

    item_id: str
    base: str
    template: str
    guard: Guarded
    screened: Screened
