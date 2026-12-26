"""Drafting a job's screening rubric from its description, on the strong tier.

`draft_rubric` sends the job, its description marked as data, to the `recruiting.rubric` prompt
and reads the answer as `RubricDraft`: four to eight weighted criteria. Code then gives the
criteria their ids (`c1`, `c2`, ...), makes the weights add up to 100 by the largest remainder,
and refuses duplicate names. A rubric screens nothing until another HR person approves it.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.llm import Gateway
from verve.ai.llm.types import BudgetClass, LLMRequest, PromptRef, Purpose, Tier
from verve.ai.recruiting.parse import CallInfo, call_info

RUBRIC_PROMPT: Final = "recruiting.rubric"
RUBRIC_PROMPT_VERSION: Final = 1
RUBRIC_MAX_OUTPUT_TOKENS: Final = 600
MIN_CRITERIA: Final = 4
MAX_CRITERIA: Final = 8
TOTAL_WEIGHT: Final = 100
# A criterion's id: `c1` to `c8`, kept across edits.
CRITERION_ID_PATTERN: Final = r"^c[1-8]$"

CriterionName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)
]
CriterionDescription = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=10, max_length=300)
]
Weight = Annotated[int, Field(ge=1, le=TOTAL_WEIGHT)]


class RubricCriterionDraft(BaseModel):
    """One criterion as the model proposes it.

    Attributes:
        name: A short name, 2 to 60 characters.
        description: What counts as evidence, 10 to 300 characters.
        weight: Its weight, 1 to 100; code makes the weights add up to 100.
        must_have: Whether a score below 2 flags the applicant.
    """

    model_config = ConfigDict(extra="forbid")

    name: CriterionName
    description: CriterionDescription
    weight: Weight
    must_have: bool


class RubricDraft(BaseModel):
    """The model's answer: four to eight criteria.

    Attributes:
        criteria: The criteria, most important first.
    """

    model_config = ConfigDict(extra="forbid")

    criteria: list[RubricCriterionDraft] = Field(min_length=MIN_CRITERIA, max_length=MAX_CRITERIA)

    @model_validator(mode="after")
    def _names_differ(self) -> Self:
        # A failure here is a schema failure to the gateway, so the model gets one repair.
        duplicate = first_duplicate(criterion.name for criterion in self.criteria)
        if duplicate is not None:
            raise ValueError(f"Two criteria are named {duplicate!r}; each name must differ.")
        return self


class RubricCriterion(BaseModel):
    """One criterion of a rubric, as stored and screened against.

    Attributes:
        id: `c1` to `c8`, kept across edits.
        name: A short name, unique in the rubric ignoring case.
        description: What counts as evidence.
        weight: Its weight; a rubric's weights add up to 100.
        must_have: Whether a score below 2 flags the applicant.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Annotated[str, StringConstraints(pattern=CRITERION_ID_PATTERN)]
    name: CriterionName
    description: CriterionDescription
    weight: Weight
    must_have: bool


@dataclass(frozen=True, slots=True)
class JobForRubric:
    """What the rubric prompt is told about a job.

    Attributes:
        title: The job's title.
        department: Its department's name.
        grade_from: The lowest grade of its band, if it has one.
        grade_to: The highest grade of its band, if it has one.
        description_md: The job description, in Markdown.
    """

    title: str
    department: str
    grade_from: str | None
    grade_to: str | None
    description_md: str


@dataclass(frozen=True, slots=True)
class RubricOutcome:
    """A drafted rubric, ready to be saved as a draft revision.

    Attributes:
        criteria: The criteria with their ids, weights adding up to 100.
        call: The model call that drafted it.
    """

    criteria: tuple[RubricCriterion, ...]
    call: CallInfo


def normalise_weights(weights: Sequence[int]) -> list[int]:
    """Scale whole-number weights to add up to 100, by the largest remainder.

    Args:
        weights: The weights, each at least 1.

    Returns:
        The scaled weights, in the same order, each at least 1, adding up to 100.

    Raises:
        ValueError: If there are no weights, more than 100 of them, or one below 1.
    """
    if not weights or len(weights) > TOTAL_WEIGHT or min(weights) < 1:
        raise ValueError("Each of 1 to 100 weights must be at least 1.")
    total = sum(weights)
    shares = [divmod(weight * TOTAL_WEIGHT, total) for weight in weights]
    scaled = [whole for whole, _ in shares]
    # The points the whole parts leave go to the largest remainders, the first of equals first.
    by_remainder = sorted(range(len(weights)), key=lambda index: (-shares[index][1], index))
    for index in by_remainder[: TOTAL_WEIGHT - sum(scaled)]:
        scaled[index] += 1
    # A tiny weight may have scaled to 0: it takes a point from the largest.
    for index, weight in enumerate(scaled):
        if weight == 0:
            largest = max(range(len(scaled)), key=lambda other: (scaled[other], -other))
            scaled[largest] -= 1
            scaled[index] = 1
    return scaled


def first_duplicate(names: Iterable[str]) -> str | None:
    """Return the first name that repeats one before it, ignoring case and spacing."""
    seen: set[str] = set()
    for name in names:
        key = " ".join(name.split()).casefold()
        if key in seen:
            return name
        seen.add(key)
    return None


def job_variable(job: JobForRubric) -> str:
    """Return the rubric prompt's `job`: the job's facts, then its description as data."""
    band = (
        f"{job.grade_from} to {job.grade_to}"
        if job.grade_from and job.grade_to and job.grade_from != job.grade_to
        else job.grade_from or job.grade_to or "not set"
    )
    return "\n".join(
        [
            f"Title: {job.title}",
            f"Department: {job.department}",
            f"Grades: {band}",
            "Description:",
            mark_untrusted(job.description_md, DataKind.JOB_DESCRIPTION),
        ]
    )


async def draft_rubric(gateway: Gateway, job: JobForRubric) -> RubricOutcome:
    """Draft a rubric from a job's description.

    Args:
        gateway: The model gateway.
        job: The job.

    Returns:
        The criteria and the call.

    Raises:
        StructuredOutputError: If the answer does not fit `RubricDraft`, even after a repair;
            two criteria with the same name do not fit it.
    """
    request = LLMRequest(
        purpose=Purpose.SCREEN,
        tier=Tier.STRONG,
        prompt=PromptRef(
            id=RUBRIC_PROMPT, version=RUBRIC_PROMPT_VERSION, variables={"job": job_variable(job)}
        ),
        temperature=0,
        max_output_tokens=RUBRIC_MAX_OUTPUT_TOKENS,
        budget_class=BudgetClass.INTERACTIVE,
    )
    answer = await gateway.structured(request, RubricDraft)
    drafts = answer.value.criteria
    weights = normalise_weights([draft.weight for draft in drafts])
    criteria = tuple(
        RubricCriterion(
            id=f"c{position}",
            name=draft.name,
            description=draft.description,
            weight=weight,
            must_have=draft.must_have,
        )
        for position, (draft, weight) in enumerate(zip(drafts, weights, strict=True), start=1)
    )
    return RubricOutcome(
        criteria=criteria, call=call_info(answer.response, RUBRIC_PROMPT, RUBRIC_PROMPT_VERSION)
    )
