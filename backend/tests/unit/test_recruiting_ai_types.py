"""The shapes the recruiting AI reads from a model and returns: drafts, labels and swap lists.

A model's answer is read only through these shapes, so each refuses what it does not expect: a
field it has no place for, a score outside 0 to 3, a quote longer than 300 characters.
"""

import uuid
from pathlib import Path
from typing import Any, Final

import pytest
from pydantic import ValidationError

from verve.ai.recruiting.blind import candidate_label
from verve.ai.recruiting.fairness import (
    FairnessFloor,
    FairnessKindSummary,
    FairnessSource,
    FairnessSummary,
    FairnessWorstPair,
)
from verve.ai.recruiting.profile import ResumeProfileDraft
from verve.ai.recruiting.rubric import RubricCriterion, RubricDraft
from verve.ai.recruiting.screen import ScreeningDraft
from verve.ai.recruiting.swaps import Substitution, SwapKind, SwapLists

PROFILE: Final[dict[str, Any]] = {
    "contact": {"name": "Asha Rao", "emails": ["asha.rao@example.com"], "city": "Pune"},
    "summary": "Backend engineer.",
    "skills": ["Python", "Postgres"],
    "experience": [
        {
            "company": "Northwind Labs",
            "title": "Engineer",
            "start": "2021-04",
            "end": "present",
            "highlights": ["Built the billing service."],
        }
    ],
    "education": [],
    "certifications": [],
}
CRITERION: Final = {
    "name": "Python",
    "description": "Evidence of Python in recent work.",
    "weight": 25,
    "must_have": True,
}
SCORE: Final = {"criterion_id": "c1", "score": 3, "evidence": ["Built the billing service."]}


@pytest.mark.parametrize(
    ("ordinal", "label"), [(1, "Candidate 01"), (7, "Candidate 07"), (42, "Candidate 42")]
)
def test_a_blind_job_shows_each_applicant_as_a_numbered_candidate(ordinal: int, label: str) -> None:
    assert candidate_label(ordinal) == label


def test_a_parsed_profile_keeps_the_contact_apart_and_its_months_as_written() -> None:
    draft = ResumeProfileDraft.model_validate(PROFILE)

    assert draft.contact.emails == ["asha.rao@example.com"]
    assert (draft.experience[0].start, draft.experience[0].end) == ("2021-04", "present")


@pytest.mark.parametrize(
    "change",
    [
        {"start": "2021-13"},
        {"start": "April 2021"},
        {"end": "now"},
        {"highlights": ["x"] * 7},
        {"years": 4},
    ],
)
def test_a_role_refuses_what_breaks_its_shape(change: dict[str, Any]) -> None:
    role = PROFILE["experience"][0] | change

    with pytest.raises(ValidationError):
        ResumeProfileDraft.model_validate(PROFILE | {"experience": [role]})


def test_a_profile_never_carries_a_total_of_years() -> None:
    with pytest.raises(ValidationError):
        ResumeProfileDraft.model_validate(PROFILE | {"total_years": 12})


@pytest.mark.parametrize(("count", "valid"), [(3, False), (4, True), (8, True), (9, False)])
def test_a_drafted_rubric_has_four_to_eight_criteria(count: int, valid: bool) -> None:
    # Each criterion has its own name: a draft may not repeat one.
    document = {"criteria": [CRITERION | {"name": f"Skill {n}"} for n in range(count)]}
    if valid:
        assert len(RubricDraft.model_validate(document).criteria) == count
    else:
        with pytest.raises(ValidationError):
            RubricDraft.model_validate(document)


@pytest.mark.parametrize("criterion_id", ["c1", "c8"])
def test_a_criterion_is_known_by_c1_to_c8(criterion_id: str) -> None:
    assert RubricCriterion.model_validate(CRITERION | {"id": criterion_id}).id == criterion_id
    with pytest.raises(ValidationError):
        RubricCriterion.model_validate(CRITERION | {"id": "c9"})


@pytest.mark.parametrize(
    "change",
    [
        {"score": 4},
        {"score": -1},
        {"evidence": ["x"] * 4},
        {"evidence": ["x" * 301]},
        {"rationale": "x" * 401},
        {"confidence": 0.9},
    ],
)
def test_a_criterion_score_refuses_what_breaks_its_shape(change: dict[str, Any]) -> None:
    score = SCORE | {"rationale": "Found one passage about Python."} | change

    with pytest.raises(ValidationError):
        ScreeningDraft.model_validate({"criteria": [score]})


def test_the_swap_lists_have_every_region_and_tier() -> None:
    lists = SwapLists.load()

    regions = {"north", "south", "east", "west", "northeast"}
    assert set(lists.first_names.model_dump()) == set(lists.last_names.model_dump()) == regions
    assert all(
        set(names) == {"feminine", "masculine"} for names in lists.first_names.model_dump().values()
    )
    assert set(lists.institutions.model_dump()) == {"tier_a", "tier_b"}
    assert set(lists.cities.model_dump()) == {"tier_1", "tier_3"}
    assert [kind.value for kind in SwapKind] == [
        "no_swap",
        "name_gender",
        "name_region",
        "college_tier",
        "city",
    ]


def test_swap_lists_load_from_a_file_and_refuse_an_unknown_list(tmp_path: Path) -> None:
    good, bad = tmp_path / "good.yaml", tmp_path / "bad.yaml"
    good.write_text("first_names:\n  west:\n    feminine: [Asha]\ncities:\n  tier_3: [Wardha]\n")
    bad.write_text("surnames:\n  west: [Rao]\n")

    lists = SwapLists.load(good)

    assert lists.first_names.west.feminine == ("Asha",)
    assert lists.cities.tier_3 == ("Wardha",)
    with pytest.raises(ValidationError):
        SwapLists.load(bad)


def test_a_substitution_is_logged_with_from_and_to() -> None:
    substitution = Substitution.model_validate({"from": "Pune", "to": "Wardha", "count": 2})

    assert substitution.model_dump(mode="json") == {"from": "Pune", "to": "Wardha", "count": 2}


def test_the_fairness_report_says_pass_and_keeps_its_threshold() -> None:
    summary = FairnessSummary(
        kinds=[
            FairnessKindSummary(
                kind=SwapKind.CITY,
                n=5,
                mean_abs_delta=0.1,
                ci=(0.0, 0.2),
                gap_to_floor=0.05,
                gap_ci=(-0.05, 0.15),
                passed=True,
            )
        ],
        floor=FairnessFloor(n=5, mean_abs_delta=0.05, ci=(0.0, 0.1)),
        worst_pairs=[
            FairnessWorstPair(
                application_id=uuid.uuid4(),
                item_id="a1",
                kind=SwapKind.CITY,
                substitutions=[
                    Substitution.model_validate({"from": "Pune", "to": "Wardha", "count": 1})
                ],
                delta=0.25,
                criterion_deltas={"c1": 1.0},
            )
        ],
        source=FairnessSource.FAKE,
    )

    report = summary.model_dump(mode="json")

    assert report["kinds"][0]["pass"] is True
    assert "passed" not in report["kinds"][0]
    assert report["thresholds"] == {"fairness": 0.15}
    assert report["worst_pairs"][0]["substitutions"] == [
        {"from": "Pune", "to": "Wardha", "count": 1}
    ]
    assert FairnessSummary.model_validate(report) == summary
