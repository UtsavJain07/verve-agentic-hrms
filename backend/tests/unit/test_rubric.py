"""Drafting a rubric: the model proposes criteria, code numbers them and makes the weights 100."""

import json
from typing import Final

import pytest

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.llm import Gateway
from verve.ai.llm.errors import StructuredOutputError
from verve.ai.llm.types import Purpose
from verve.ai.recruiting.rubric import (
    JobForRubric,
    draft_rubric,
    first_duplicate,
    job_variable,
    normalise_weights,
)

DESCRIPTION: Final = (
    "Build backend services in Python and PostgreSQL. Python and Kubernetes daily; Python again. "
    "PostgreSQL tuning. Docker."
)
JOB: Final = JobForRubric(
    title="Senior Backend Engineer",
    department="Engineering",
    grade_from="L3",
    grade_to="L4",
    description_md=DESCRIPTION,
)


def answer(*criteria: tuple[str, int, bool]) -> str:
    """Return a rubric answer of criteria given as (name, weight, must-have)."""
    return json.dumps(
        {
            "criteria": [
                {
                    "name": name,
                    "description": f"Evidence of {name} in recent work.",
                    "weight": weight,
                    "must_have": must_have,
                }
                for name, weight, must_have in criteria
            ]
        }
    )


WEIGHTS: Final = (
    ([25, 25, 25, 25], [25, 25, 25, 25]),
    ([3, 3, 3, 1], [30, 30, 30, 10]),
    # Each third is 33 with the same remainder: the spare point goes to the first.
    ([1, 1, 1], [34, 33, 33]),
    # 41.67, 25, 25 and 8.33: the spare point goes to the largest remainder.
    ([50, 30, 30, 10], [42, 25, 25, 8]),
    # A weight that scales to 0 takes a point from the largest.
    ([1, 1000], [1, 99]),
    ([1] * 100, [1] * 100),
)


@pytest.mark.parametrize(("weights", "expected"), WEIGHTS)
def test_weights_scale_to_100_by_the_largest_remainder(
    weights: list[int], expected: list[int]
) -> None:
    scaled = normalise_weights(weights)

    assert scaled == expected
    assert sum(scaled) == 100


@pytest.mark.parametrize("weights", [[], [0, 5], [5, -1], [1] * 101])
def test_weights_outside_the_rules_are_refused(weights: list[int]) -> None:
    with pytest.raises(ValueError, match="1 to 100 weights"):
        normalise_weights(weights)


def test_a_duplicate_name_ignores_case_and_spacing() -> None:
    assert first_duplicate(["Python", " python ", "Go"]) == " python "
    assert first_duplicate(["Go Lang", "Rust", "go  lang"]) == "go  lang"
    assert first_duplicate(["Python", "Go"]) is None


def test_the_job_is_told_with_its_description_as_data() -> None:
    variable = job_variable(JOB)

    assert variable.splitlines()[:4] == [
        "Title: Senior Backend Engineer",
        "Department: Engineering",
        "Grades: L3 to L4",
        "Description:",
    ]
    assert variable.endswith(mark_untrusted(DESCRIPTION, DataKind.JOB_DESCRIPTION))


@pytest.mark.parametrize(
    ("grade_from", "grade_to", "band"),
    [("L3", "L3", "L3"), ("L3", None, "L3"), (None, "L4", "L4"), (None, None, "not set")],
)
def test_a_band_of_one_grade_or_none_is_told_plainly(
    grade_from: str | None, grade_to: str | None, band: str
) -> None:
    job = JobForRubric("Analyst", "Finance", grade_from, grade_to, "Close the books.")

    assert f"Grades: {band}" in job_variable(job).splitlines()


async def test_the_fake_drafts_from_the_phrases_the_job_names_most() -> None:
    outcome = await draft_rubric(Gateway.fake(), JOB)

    assert [(c.id, c.name, c.weight, c.must_have) for c in outcome.criteria] == [
        ("c1", "Python", 20, True),
        ("c2", "PostgreSQL", 20, False),
        ("c3", "Backend", 20, False),
        ("c4", "Kubernetes", 20, False),
        ("c5", "Communication", 20, False),
    ]
    assert outcome.call.prompt_id == "recruiting.rubric"


async def test_a_job_naming_no_phrase_gets_the_fallback_criteria() -> None:
    job = JobForRubric("Office lead", "Operations", None, None, "Keep the office running.")

    outcome = await draft_rubric(Gateway.fake(), job)

    assert [c.name for c in outcome.criteria] == [
        "Writing",
        "Planning",
        "Spreadsheets",
        "Communication",
    ]


async def test_code_numbers_the_criteria_and_scales_their_weights() -> None:
    scripted = answer(
        ("Python", 50, True), ("SQL", 30, False), ("APIs", 30, False), ("Docs", 10, False)
    )
    gateway = Gateway.fake(scripts={Purpose.SCREEN: [scripted]})

    outcome = await draft_rubric(gateway, JOB)

    assert [(c.id, c.weight) for c in outcome.criteria] == [
        ("c1", 42),
        ("c2", 25),
        ("c3", 25),
        ("c4", 8),
    ]


async def test_two_criteria_of_one_name_fail_after_a_repair() -> None:
    twice = answer(
        ("Python", 25, True), ("python", 25, False), ("SQL", 25, False), ("Go", 25, False)
    )
    gateway = Gateway.fake(scripts={Purpose.SCREEN: [twice, twice]})

    with pytest.raises(StructuredOutputError):
        await draft_rubric(gateway, JOB)


async def test_a_repair_that_drops_the_duplicate_is_used() -> None:
    twice = answer(
        ("Python", 25, True), ("python", 25, False), ("SQL", 25, False), ("Go", 25, False)
    )
    fixed = answer(
        ("Python", 25, True), ("Kafka", 25, False), ("SQL", 25, False), ("Go", 25, False)
    )
    gateway = Gateway.fake(scripts={Purpose.SCREEN: [twice, fixed]})

    outcome = await draft_rubric(gateway, JOB)

    assert [c.name for c in outcome.criteria] == ["Python", "Kafka", "SQL", "Go"]
