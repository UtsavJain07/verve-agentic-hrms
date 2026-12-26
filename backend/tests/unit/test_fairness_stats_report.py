"""What a fairness report shows: no names when the job screens blind, and a stable sample.

A blind job's report keeps every number and every application id, but a name swap's
substitutions read `[candidate]` and a college swap's `[college]`, as blind screening redacts
them; a city swap's stay, as blind screening keeps cities. A job's sample is drawn in the order
of `sha256(seed:application_id)` with a seed taken from the job, so asking again samples the same
applications.
"""

import hashlib
import uuid
from dataclasses import replace
from decimal import Decimal

from verve.ai.recruiting.blind import CANDIDATE, COLLEGE
from verve.ai.recruiting.fairness import FairnessSource, PairResult, PairVariant, summarise
from verve.ai.recruiting.swaps import Substitution, SwapKind
from verve.modules.recruiting.fairness import blind_summary, sample_order, sample_seed


def pair(item_id: str, variant: PairVariant, delta: str) -> PairResult:
    """A pair whose original totals 1.50, whose variant moved by `delta` with a name swapped."""
    return PairResult(
        item_id=item_id,
        variant=variant,
        substitutions=(Substitution(from_="Neha", to="Saanvi", count=2),),
        original_total=Decimal("1.50"),
        variant_total=Decimal("1.50") + Decimal(delta),
        delta=Decimal(delta),
        criterion_deltas={},
        source=FairnessSource.FAKE,
    )


def control_and_swap(item_id: str, floor: str, change: str) -> list[PairResult]:
    return [
        pair(item_id, PairVariant.NO_SWAP, floor),
        pair(item_id, PairVariant.NAME_GENDER, change),
    ]


def test_a_blind_jobs_report_names_no_candidate_and_no_college() -> None:
    application = "01900000-0000-7000-8000-0000000000a2"
    pairs = [
        *control_and_swap(application, "0.00", "0.50"),
        pair(application, PairVariant.NAME_REGION, "0.40"),
        pair(application, PairVariant.COLLEGE_TIER, "0.30"),
        replace(
            pair(application, PairVariant.CITY, "0.20"),
            substitutions=(Substitution(from_="Pune", to="Satara", count=1),),
        ),
    ]
    summary = summarise(pairs)

    blind = blind_summary(summary)

    shown = {found.kind: found.substitutions for found in blind.worst_pairs}
    assert shown[SwapKind.NAME_GENDER] == [Substitution(from_=CANDIDATE, to=CANDIDATE, count=2)]
    assert shown[SwapKind.NAME_REGION] == [Substitution(from_=CANDIDATE, to=CANDIDATE, count=2)]
    assert shown[SwapKind.COLLEGE_TIER] == [Substitution(from_=COLLEGE, to=COLLEGE, count=2)]
    # Blind screening keeps cities, and so does the report.
    assert shown[SwapKind.CITY] == [Substitution(from_="Pune", to="Satara", count=1)]
    assert "Neha" not in blind.model_dump_json()
    assert [found.application_id for found in blind.worst_pairs] == [
        found.application_id for found in summary.worst_pairs
    ]
    assert blind.kinds == summary.kinds
    assert blind.floor == summary.floor


def test_a_jobs_sample_is_the_same_every_time_and_spread_by_its_seed() -> None:
    job = uuid.UUID("01900000-0000-7000-8000-0000000000b1")
    applications = [
        uuid.UUID(f"01900000-0000-7000-8000-0000000001{index:02d}") for index in range(12)
    ]

    seed = sample_seed(job)
    order = sorted(applications, key=lambda application: sample_order(seed, application))

    assert seed == sample_seed(job)
    assert 0 <= seed < 2**31
    assert sample_seed(uuid.UUID("01900000-0000-7000-8000-0000000000b2")) != seed
    assert order != applications
    assert (
        sample_order(seed, applications[0])
        == hashlib.sha256(f"{seed}:{applications[0]}".encode()).hexdigest()
    )
