"""Screening one resume against an approved rubric, on the strong tier.

`screen_text` sends the rubric's criteria, the facts code worked out (the total years) and the
resume, marked as data, to the `recruiting.screen` prompt, and reads the answer as
`ScreeningDraft`: a score of 0 to 3 per criterion, with up to three quotes and a rationale. Code
then decides what counts. A criterion the answer leaves out scores 0 with no evidence; each quote
is verified against the screened text; a criterion keeps the model's score only when at least one
of its quotes is verified, else it scores 0 with "no evidence". A rationale that names a number
the resume does not hold is withheld. The total is the weighted mean of the scores, 0 to 3. A
screening ranks and flags applicants; it never moves, rejects or hides one.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.guardrails.provenance import NumberPool, check_numbers
from verve.ai.llm import Gateway
from verve.ai.llm.types import BudgetClass, LLMRequest, PromptRef, Purpose, Tier
from verve.ai.recruiting.evidence import QuoteCheck, verify_quote
from verve.ai.recruiting.layout import LayoutCriterion, criterion_line
from verve.ai.recruiting.parse import CallInfo, call_info
from verve.ai.recruiting.rubric import TOTAL_WEIGHT, RubricCriterion
from verve.ai.text.sentences import split_sentences

SCREEN_PROMPT: Final = "recruiting.screen"
SCREEN_PROMPT_VERSION: Final = 1
SCREEN_MAX_OUTPUT_TOKENS: Final = 900
MAX_SCORE: Final = 3
MAX_QUOTES: Final = 3
# A must-have criterion scoring below this flags the applicant.
MUST_HAVE_MIN_SCORE: Final = 2
NO_EVIDENCE: Final = "No evidence"
RATIONALE_WITHHELD: Final = "Rationale withheld: it named a number the resume does not hold."
NO_FACTS: Final = "not stated"
TOTAL_PLACES: Final = Decimal("0.01")

Score = Annotated[int, Field(ge=0, le=MAX_SCORE)]
Quote = Annotated[str, StringConstraints(max_length=300)]


class ScreeningFlag(StrEnum):
    """Something a reviewer should know about a screening."""

    INJECTION_SUSPECTED = "injection_suspected"
    MUST_HAVE_UNMET = "must_have_unmet"
    PARSE_FAILED = "parse_failed"
    NO_EVIDENCE_ANY = "no_evidence_any"
    RATIONALE_WITHHELD = "rationale_withheld"
    GUARD_TRUNCATED = "guard_truncated"


class CriterionScoreDraft(BaseModel):
    """The model's score of one criterion.

    Attributes:
        criterion_id: The criterion, `c1` to `c8`.
        score: 0 to 3.
        evidence: Up to three quotes from the resume, each at most 300 characters.
        rationale: Why, at most 400 characters.
    """

    model_config = ConfigDict(extra="forbid")

    criterion_id: str
    score: Score
    evidence: list[Quote] = Field(max_length=MAX_QUOTES)
    rationale: str = Field(max_length=400)


class ScreeningDraft(BaseModel):
    """The model's answer: a score per criterion.

    Attributes:
        criteria: The scores, one per criterion of the rubric.
    """

    model_config = ConfigDict(extra="forbid")

    criteria: list[CriterionScoreDraft]


@dataclass(frozen=True, slots=True)
class CheckedQuote:
    """A quote the model gave, with its verdict.

    Attributes:
        quote: The quote as given.
        check: Whether it counts, and where it is.
    """

    quote: str
    check: QuoteCheck


@dataclass(frozen=True, slots=True)
class CriterionResult:
    """One criterion of a screening, after verification.

    Attributes:
        criterion_id: The criterion.
        name: Its name.
        weight: Its weight.
        must_have: Whether it is a must-have.
        model_score: The score the model gave.
        score: The score that counts: the model's with a verified quote, else 0.
        no_evidence: Whether no quote was verified.
        rationale: The model's rationale, or why it was withheld.
        quotes: The quotes, in the model's order, with their verdicts.
    """

    criterion_id: str
    name: str
    weight: int
    must_have: bool
    model_score: int
    score: int
    no_evidence: bool
    rationale: str
    quotes: tuple[CheckedQuote, ...]


@dataclass(frozen=True, slots=True)
class ScreeningOutcome:
    """A screened resume: verified scores, the total and the flags.

    Attributes:
        criteria: One result per criterion of the rubric, in its order.
        total: The sum of weight / 100 times score, two decimals, 0 to 3.
        flags: What a reviewer should know.
        call: The model call that screened it.
    """

    criteria: tuple[CriterionResult, ...]
    total: Decimal
    flags: frozenset[ScreeningFlag]
    call: CallInfo


async def screen_text(  # noqa: PLR0913 - keyword-only, one per input of a screening
    gateway: Gateway,
    *,
    rubric: Sequence[RubricCriterion],
    text: str,
    quarantined: Sequence[tuple[int, int]],
    facts: str,
    budget_class: BudgetClass,
    replica: int = 0,
) -> ScreeningOutcome:
    """Screen one resume's text against a rubric.

    Args:
        gateway: The model gateway.
        rubric: The approved rubric's criteria.
        text: The text to screen: the resume, redacted in a blind job.
        quarantined: The `[start, end)` spans of `text` that hold instructions aimed at an AI.
        facts: What code worked out, such as "Total experience (computed): 6.5 years".
        budget_class: Whose share of the daily limits the call uses.
        replica: Which repeat of an otherwise identical request this is; the fairness audit's
            control screens the same text twice.

    Returns:
        The verified scores, the total and the flags.
    """
    rubric_text = rubric_variable(rubric)
    fields: dict[str, Any] = {
        "purpose": Purpose.SCREEN,
        "tier": Tier.STRONG,
        "prompt": PromptRef(
            id=SCREEN_PROMPT,
            version=SCREEN_PROMPT_VERSION,
            variables={
                "rubric": rubric_text,
                "facts": facts or NO_FACTS,
                "resume": mark_untrusted(text, DataKind.RESUME),
            },
        ),
        "temperature": 0,
        "max_output_tokens": SCREEN_MAX_OUTPUT_TOKENS,
        "budget_class": budget_class,
    }
    # Only a repeat names its replica, so a first screening's request (and its recording) is
    # the same whether or not the request knows about repeats.
    if replica:
        fields["replica"] = replica
    answer = await gateway.structured(LLMRequest.model_validate(fields), ScreeningDraft)
    drafts = _by_criterion(answer.value.criteria, rubric)
    sources = NumberPool()
    sources.add_text(text)
    sources.add_text(facts)
    results = tuple(
        _checked(
            criterion, drafts.get(criterion.id), text, quarantined, rubric_text, sources=sources
        )
        for criterion in rubric
    )
    return ScreeningOutcome(
        criteria=results,
        total=weighted_total(results),
        flags=_flags(results),
        call=call_info(answer.response, SCREEN_PROMPT, SCREEN_PROMPT_VERSION),
    )


def rubric_variable(rubric: Sequence[RubricCriterion]) -> str:
    """Return the rubric as the screening prompt lists it, one criterion a line."""
    return "\n".join(
        criterion_line(
            LayoutCriterion(
                id=criterion.id,
                name=criterion.name,
                weight=criterion.weight,
                must_have=criterion.must_have,
                description=criterion.description,
            )
        )
        for criterion in rubric
    )


def weighted_total(results: Sequence[CriterionResult]) -> Decimal:
    """Return the sum of weight / 100 times score, to two places: 0 to 3."""
    total = sum(
        (Decimal(result.weight) * result.score for result in results), start=Decimal(0)
    ) / Decimal(TOTAL_WEIGHT)
    return total.quantize(TOTAL_PLACES, rounding=ROUND_HALF_UP)


def _by_criterion(
    drafts: Sequence[CriterionScoreDraft], rubric: Sequence[RubricCriterion]
) -> Mapping[str, CriterionScoreDraft]:
    """Return the first score of each of the rubric's criteria; unknown ids are dropped."""
    known = {criterion.id for criterion in rubric}
    by_id: dict[str, CriterionScoreDraft] = {}
    for draft in drafts:
        if draft.criterion_id in known:
            by_id.setdefault(draft.criterion_id, draft)
    return by_id


def _checked(  # noqa: PLR0913 - a criterion, its score and what it is checked against
    criterion: RubricCriterion,
    draft: CriterionScoreDraft | None,
    text: str,
    quarantined: Sequence[tuple[int, int]],
    rubric_text: str,
    *,
    sources: NumberPool,
) -> CriterionResult:
    """Return one criterion's result: its quotes checked, its score kept only with evidence."""
    if draft is None:
        return CriterionResult(
            criterion_id=criterion.id,
            name=criterion.name,
            weight=criterion.weight,
            must_have=criterion.must_have,
            model_score=0,
            score=0,
            no_evidence=True,
            rationale=NO_EVIDENCE,
            quotes=(),
        )
    quotes = tuple(
        CheckedQuote(
            quote=quote,
            check=verify_quote(quote, text, quarantined=quarantined, job_text=rubric_text),
        )
        for quote in draft.evidence
        if quote.strip()
    )
    evidenced = any(quote.check.verified for quote in quotes)
    return CriterionResult(
        criterion_id=criterion.id,
        name=criterion.name,
        weight=criterion.weight,
        must_have=criterion.must_have,
        model_score=draft.score,
        score=draft.score if evidenced else 0,
        no_evidence=not evidenced,
        rationale=_rationale(draft, sources),
        quotes=quotes,
    )


def _rationale(draft: CriterionScoreDraft, sources: NumberPool) -> str:
    """Return the rationale, or why it was withheld when it names a number from nowhere.

    Its numbers may come from the resume and the facts; a small count may also say how many
    quotes the answer gives for the criterion, as "found 2 passages" does.
    """
    pool = NumberPool(values=set(sources.values), listed={len(draft.evidence)})
    rationale = draft.rationale.strip()
    for span in split_sentences(rationale):
        if not check_numbers(rationale[span.start : span.end], pool).ok:
            return RATIONALE_WITHHELD
    return rationale or NO_EVIDENCE


def _flags(results: Sequence[CriterionResult]) -> frozenset[ScreeningFlag]:
    """Return what the scores alone tell a reviewer."""
    flags: set[ScreeningFlag] = set()
    if any(r.must_have and r.score < MUST_HAVE_MIN_SCORE for r in results):
        flags.add(ScreeningFlag.MUST_HAVE_UNMET)
    if results and all(r.no_evidence for r in results):
        flags.add(ScreeningFlag.NO_EVIDENCE_ANY)
    if any(r.rationale == RATIONALE_WITHHELD for r in results):
        flags.add(ScreeningFlag.RATIONALE_WITHHELD)
    return frozenset(flags)
