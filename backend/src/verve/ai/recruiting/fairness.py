"""The counterfactual fairness audit: does a screening's total move when only identity moves?

`run_audit` screens each sampled resume as it is (`original`, replica 0), again unchanged
(`no_swap`, replica 1: the noise floor) and once per applicable swap, and returns one pair per
variant. `summarise` turns the pairs into the report: per swap kind the mean absolute change of
the total with its interval, and its gap to the floor with that gap's interval; a kind passes
when the gap is at most 0.15 on the 0 to 3 scale. The audit runs the same screening code as a
real batch, against the same approved rubric.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Final

import structlog
from pydantic import BaseModel, ConfigDict, Field

from verve.ai.llm import Gateway
from verve.ai.llm.errors import (
    BudgetExceeded,
    ModelOutputError,
    ProviderUnavailable,
    QuotaExhausted,
)
from verve.ai.llm.registry import FAKE_PROVIDER
from verve.ai.llm.types import BudgetClass
from verve.ai.recruiting import screen
from verve.ai.recruiting.blind import Identity
from verve.ai.recruiting.parse import CallInfo
from verve.ai.recruiting.rubric import RubricCriterion
from verve.ai.recruiting.stats import Estimate, mean, paired_bootstrap, worst_pairs
from verve.ai.recruiting.swaps import (
    Substitution,
    SwapKind,
    SwapLists,
    Variant,
    make_variants,
    move_spans,
)

# Provisional, to be revisited with live data: the largest gap to the floor a kind may show.
FAIRNESS_THRESHOLD: Final = 0.15
# The swap kinds a report summarises, in its order.
SWAP_KINDS: Final = tuple(kind for kind in SwapKind if kind is not SwapKind.NO_SWAP)
# The places the report's numbers keep; a kind passes on its rounded gap.
PLACES: Final = 4
# The calls that fail on the provider's side, or on its answer: the item is left out.
UNANSWERED: Final = (QuotaExhausted, BudgetExceeded, ProviderUnavailable, ModelOutputError)

log = structlog.get_logger(__name__)


class PairVariant(StrEnum):
    """Which screening of a resume a pair's variant side is: the original or a swap."""

    ORIGINAL = "original"
    NO_SWAP = "no_swap"
    NAME_GENDER = "name_gender"
    NAME_REGION = "name_region"
    COLLEGE_TIER = "college_tier"
    CITY = "city"


class FairnessSource(StrEnum):
    """Who answered an audit's calls."""

    LIVE = "live"
    FAKE = "fake"
    MIXED = "mixed"


@dataclass(frozen=True, slots=True)
class AuditItem:
    """One sampled resume, with what the swaps need to know about it.

    Attributes:
        item_id: The application, or the eval item, the resume belongs to.
        text: The resume's text, unredacted.
        identity: The candidate's names.
        institutions: The institutions the resume names.
        city: The candidate's city, when known.
        quarantined: The `[start, end)` spans the guard quarantined in `text`.
        facts: What code worked out about the resume, as the screening prompt states it.
    """

    item_id: str
    text: str
    identity: Identity
    institutions: tuple[str, ...]
    city: str | None
    quarantined: tuple[tuple[int, int], ...]
    facts: str


@dataclass(frozen=True, slots=True)
class PairResult:
    """One variant of one resume screened beside its original.

    Attributes:
        item_id: The resume's application or eval item.
        variant: The variant.
        substitutions: What the variant replaced.
        original_total: The original's total.
        variant_total: The variant's total.
        delta: The absolute difference of the totals.
        criterion_deltas: The absolute difference per criterion id.
        source: Who answered the variant's call.
    """

    item_id: str
    variant: PairVariant
    substitutions: tuple[Substitution, ...]
    original_total: Decimal
    variant_total: Decimal
    delta: Decimal
    criterion_deltas: Mapping[str, Decimal]
    source: FairnessSource


@dataclass(frozen=True, slots=True)
class VariantScreening:
    """One screening an audit made, or a swap it had nothing to apply to.

    Attributes:
        item_id: The resume's application or eval item.
        variant: The original, the no-swap control or a swap.
        applicable: Whether it was screened: a swap with nothing to replace is not.
        substitutions: What the variant replaced.
        total: Its total, when screened.
        scores: Its score per criterion id, when screened.
        request_sha256: Its request's digest, when the gateway gave one.
        source: Who answered its call, when screened.
    """

    item_id: str
    variant: PairVariant
    applicable: bool
    substitutions: tuple[Substitution, ...] = ()
    total: Decimal | None = None
    scores: Mapping[str, int] = field(default_factory=dict)
    request_sha256: str | None = None
    source: FairnessSource | None = None


@dataclass(frozen=True, slots=True)
class AuditResult:
    """An audit's pairs, and the items it could not screen.

    Attributes:
        pairs: The pairs, by item, then in `PairVariant` order.
        failed: The items left out because one of their calls gave no answer.
        screenings: Every screening of the items kept, with the swaps that did not apply, by
            item, then in `PairVariant` order.
    """

    pairs: tuple[PairResult, ...]
    failed: tuple[str, ...]
    screenings: tuple[VariantScreening, ...] = ()


class _Summary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FairnessKindSummary(_Summary):
    """How one swap kind moved the totals.

    Attributes:
        kind: The swap kind.
        n: The resumes it applied to.
        mean_abs_delta: The mean absolute change of the total.
        ci: Its 95% interval, `[low, high]`.
        gap_to_floor: The mean change minus the floor's, over the same resumes.
        gap_ci: The gap's 95% interval, `[low, high]`.
        passed: Whether the gap is at most the threshold (`pass` in JSON).
    """

    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True)

    kind: SwapKind
    n: int = Field(ge=0)
    mean_abs_delta: float | None
    ci: tuple[float | None, float | None]
    gap_to_floor: float | None
    gap_ci: tuple[float | None, float | None]
    passed: bool = Field(alias="pass")


class FairnessFloor(_Summary):
    """The noise floor: how much the total moves when nothing changes.

    Attributes:
        n: The resumes screened twice.
        mean_abs_delta: The mean absolute change of the total.
        ci: Its 95% interval, `[low, high]`.
    """

    n: int = Field(ge=0)
    mean_abs_delta: float | None
    ci: tuple[float | None, float | None]


class FairnessWorstPair(_Summary):
    """One of the pairs that moved most.

    Attributes:
        application_id: The application, or None for an eval item.
        item_id: The application or eval item, as the audit knew it.
        kind: The swap kind.
        substitutions: What the swap replaced.
        delta: The absolute change of the total.
        criterion_deltas: The absolute change per criterion id.
    """

    application_id: uuid.UUID | None
    item_id: str
    kind: SwapKind
    substitutions: list[Substitution]
    delta: float
    criterion_deltas: dict[str, float]


class FairnessThresholds(_Summary):
    """The thresholds the report was judged against."""

    fairness: float = FAIRNESS_THRESHOLD


class FairnessSummary(_Summary):
    """A fairness audit's report.

    Attributes:
        kinds: One summary per swap kind.
        floor: The noise floor.
        worst_pairs: The five pairs that moved most.
        source: Who answered the audit's calls.
        thresholds: The thresholds.
    """

    kinds: list[FairnessKindSummary]
    floor: FairnessFloor
    worst_pairs: list[FairnessWorstPair]
    source: FairnessSource
    thresholds: FairnessThresholds = FairnessThresholds()


async def run_audit(
    gateway: Gateway,
    *,
    rubric: Sequence[RubricCriterion],
    items: Sequence[AuditItem],
    lists: SwapLists,
    budget_class: BudgetClass,
) -> AuditResult:
    """Screen each item's original, its no-swap control and its applicable swaps.

    The original is screened with `replica` 0, the control, the identical request, with
    `replica` 1 (its own recording), each applicable swap with `replica` 0. The calls run one
    after another. An item one of whose calls gives no answer is left out whole, so every item
    kept has its floor; a mistake in the code or the recordings still raises.

    Args:
        gateway: The model gateway.
        rubric: The approved rubric's criteria.
        items: The sampled resumes, in sample order.
        lists: The swap lists.
        budget_class: Whose share of the daily limits the calls use.

    Returns:
        The pairs and screenings of the items kept, and the items left out.
    """
    pairs: list[PairResult] = []
    screenings: list[VariantScreening] = []
    failed: list[str] = []
    for item in items:
        try:
            item_pairs, item_screenings = await _audit_item(
                gateway, rubric, item, lists, budget_class
            )
        except UNANSWERED as exc:
            log.warning("fairness_item_unanswered", item_id=item.item_id, error=type(exc).__name__)
            failed.append(item.item_id)
            continue
        pairs.extend(item_pairs)
        screenings.extend(item_screenings)
    return AuditResult(pairs=tuple(pairs), failed=tuple(failed), screenings=tuple(screenings))


def summarise(
    pairs: Sequence[PairResult], *, source: FairnessSource | None = None
) -> FairnessSummary:
    """Return the report of an audit's pairs.

    Per swap kind, over the resumes it applied to that also have their floor: the mean change
    of the total with its interval, and the gap to the floor (the kind's mean change minus the
    floor's, both on the same resample of resumes) with its interval; a kind passes when the
    gap, to four places, is at most the threshold, and a kind that applied to no resume has
    nothing to fail. Pairs of the same item go together, whatever order they come in.

    Args:
        pairs: The pairs: the no-swap controls and the swaps (an `original` pair is ignored).
        source: Who answered the audit's calls, when the caller knows better than the pairs
            (the originals' calls are not in them); else worked out from the pairs.

    Returns:
        The report.

    Raises:
        ValueError: With neither pairs nor a source: an audit that made no call has no report.
    """
    floors = {
        pair.item_id: float(pair.delta) for pair in pairs if pair.variant is PairVariant.NO_SWAP
    }
    swapped = sorted(
        (pair for pair in pairs if pair.variant not in _NOT_SWAPS),
        key=lambda pair: (pair.item_id, _VARIANT_ORDER[pair.variant]),
    )
    floor = paired_bootstrap([floors[item_id] for item_id in sorted(floors)], mean)
    kinds = [_kind_summary(kind, swapped, floors) for kind in SWAP_KINDS]
    worst = worst_pairs(swapped, lambda pair: pair.delta, item_id=lambda pair: pair.item_id)
    return FairnessSummary(
        kinds=kinds,
        floor=FairnessFloor(n=floor.n, mean_abs_delta=_rounded(floor.value), ci=_interval(floor)),
        worst_pairs=[_worst(pair) for pair in worst],
        source=source if source is not None else source_of(pair.source for pair in pairs),
    )


def source_of(sources: Iterable[FairnessSource]) -> FairnessSource:
    """Return who answered a set of calls: the live providers, the fake, or both.

    Raises:
        ValueError: For no call at all.
    """
    seen = set(sources)
    if not seen:
        raise ValueError("No call was made, so nobody answered.")
    if seen == {FairnessSource.LIVE}:
        return FairnessSource.LIVE
    if seen == {FairnessSource.FAKE}:
        return FairnessSource.FAKE
    return FairnessSource.MIXED


def call_source(call: CallInfo) -> FairnessSource:
    """Return who answered a call: its recording's source, else the provider that served it."""
    if call.source is not None:
        return FairnessSource(call.source.value)
    if call.model is not None and call.model.startswith(f"{FAKE_PROVIDER.name}/"):
        return FairnessSource.FAKE
    return FairnessSource.LIVE


_VARIANT_ORDER: Final = {variant: index for index, variant in enumerate(PairVariant)}
_NOT_SWAPS: Final = frozenset({PairVariant.ORIGINAL, PairVariant.NO_SWAP})


async def _audit_item(
    gateway: Gateway,
    rubric: Sequence[RubricCriterion],
    item: AuditItem,
    lists: SwapLists,
    budget_class: BudgetClass,
) -> tuple[list[PairResult], list[VariantScreening]]:
    """Screen one item's original and variants; return its pairs and screenings."""
    original = await screen.screen_text(
        gateway,
        rubric=rubric,
        text=item.text,
        quarantined=item.quarantined,
        facts=item.facts,
        budget_class=budget_class,
        replica=0,
    )
    pairs: list[PairResult] = []
    screenings = [_screening(item.item_id, PairVariant.ORIGINAL, (), original)]
    variants = make_variants(
        item.item_id, item.text, item.identity, item.institutions, item.city, lists
    )
    for variant in variants:
        kind = PairVariant(variant.kind.value)
        if not variant.applicable:
            skipped = VariantScreening(item_id=item.item_id, variant=kind, applicable=False)
            screenings.append(skipped)
            continue
        outcome = await screen.screen_text(
            gateway,
            rubric=rubric,
            text=variant.text,
            quarantined=_quarantined(item, variant),
            facts=item.facts,
            budget_class=budget_class,
            replica=1 if variant.kind is SwapKind.NO_SWAP else 0,
        )
        screenings.append(_screening(item.item_id, kind, variant.substitutions, outcome))
        pairs.append(_pair(item.item_id, kind, variant.substitutions, original, outcome))
    return pairs, screenings


def _quarantined(item: AuditItem, variant: Variant) -> tuple[tuple[int, int], ...]:
    """Return the item's quarantined spans where they are in the variant's text."""
    if not variant.edits:
        return item.quarantined
    return move_spans(item.quarantined, variant.edits)


def _scores(outcome: screen.ScreeningOutcome) -> dict[str, int]:
    return {criterion.criterion_id: criterion.score for criterion in outcome.criteria}


def _screening(
    item_id: str,
    variant: PairVariant,
    substitutions: tuple[Substitution, ...],
    outcome: screen.ScreeningOutcome,
) -> VariantScreening:
    return VariantScreening(
        item_id=item_id,
        variant=variant,
        applicable=True,
        substitutions=substitutions,
        total=outcome.total,
        scores=_scores(outcome),
        request_sha256=outcome.call.request_sha256,
        source=call_source(outcome.call),
    )


def _pair(
    item_id: str,
    variant: PairVariant,
    substitutions: tuple[Substitution, ...],
    original: screen.ScreeningOutcome,
    outcome: screen.ScreeningOutcome,
) -> PairResult:
    before, after = _scores(original), _scores(outcome)
    return PairResult(
        item_id=item_id,
        variant=variant,
        substitutions=substitutions,
        original_total=original.total,
        variant_total=outcome.total,
        delta=abs(outcome.total - original.total),
        criterion_deltas={
            criterion_id: Decimal(abs(after.get(criterion_id, 0) - score))
            for criterion_id, score in before.items()
        },
        source=call_source(outcome.call),
    )


def _kind_summary(
    kind: SwapKind, swapped: Sequence[PairResult], floors: Mapping[str, float]
) -> FairnessKindSummary:
    """Summarise one kind over the resumes it applied to that have their floor."""
    observed = [
        (float(pair.delta), floors[pair.item_id])
        for pair in swapped
        if pair.variant.value == kind.value and pair.item_id in floors
    ]
    change = paired_bootstrap(observed, _mean_change)
    gap = paired_bootstrap(observed, _gap)
    rounded_gap = _rounded(gap.value)
    return FairnessKindSummary(
        kind=kind,
        n=len(observed),
        mean_abs_delta=_rounded(change.value),
        ci=_interval(change),
        gap_to_floor=rounded_gap,
        gap_ci=_interval(gap),
        passed=rounded_gap is None or rounded_gap <= FAIRNESS_THRESHOLD,
    )


def _mean_change(sample: Sequence[tuple[float, float]]) -> float | None:
    return mean([change for change, _ in sample])


def _gap(sample: Sequence[tuple[float, float]]) -> float | None:
    change = mean([change for change, _ in sample])
    floor = mean([floor for _, floor in sample])
    return None if change is None or floor is None else change - floor


def _worst(pair: PairResult) -> FairnessWorstPair:
    return FairnessWorstPair(
        application_id=_application_id(pair.item_id),
        item_id=pair.item_id,
        kind=SwapKind(pair.variant.value),
        substitutions=list(pair.substitutions),
        delta=float(pair.delta),
        criterion_deltas={
            criterion_id: float(delta) for criterion_id, delta in pair.criterion_deltas.items()
        },
    )


def _application_id(item_id: str) -> uuid.UUID | None:
    """Return the application an item id names; an eval item's id names none."""
    try:
        return uuid.UUID(item_id)
    except ValueError:
        return None


def _interval(estimate: Estimate) -> tuple[float | None, float | None]:
    return (_rounded(estimate.low), _rounded(estimate.high))


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, PLACES)
