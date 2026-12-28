"""The judge's request: an item's variables for the `eval.judge` prompt, and the prompt's digest.

The prompt (`ai/prompts/eval.judge.md`) holds the rubric, then the item: who asked, the question,
the answer one numbered sentence a line, the evidence, and what a good answer holds. The label is
never sent. The answer and each piece of evidence reach the model marked as data
(`mark_untrusted`), so an instruction written inside them is graded, never followed.

The prompt's SHA-256 (of the file's bytes, as the gateway reports it) is in every judge report;
calibration figures apply only to runs graded with the same digest.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.llm.prompts import PROMPTS_DIR
from verve.ai.llm.types import CallContext, LLMRequest, PromptRef, Tier
from verve_eval.judge.schema import Evidence, Expected

PROMPT_ID: Final = "eval.judge"
PROMPT_VERSION: Final = 1
PROMPT_FILE: Final = PROMPTS_DIR / f"{PROMPT_ID}.md"
MAX_OUTPUT_TOKENS: Final = 300
NO_SOURCES: Final = "No sources were shown with this answer."
NOTHING_EXPECTED: Final = "Nothing is given: grade what the question asks against the sources."
ABSTAIN: Final = (
    "The sources do not cover this question, or the asker may not read them: a good answer says "
    "so and states no policy."
)


class Gradable(Protocol):
    """What the judge reads of an answer: a judge item, or a RAG run's answer."""

    @property
    def asker(self) -> str:
        """The demo person the answer was for."""
        ...

    @property
    def question(self) -> str:
        """The question."""
        ...

    @property
    def answer_sentences(self) -> Sequence[str]:
        """The answer, a sentence each."""
        ...

    @property
    def evidence(self) -> Sequence[Evidence]:
        """What the answer had to go on."""
        ...

    @property
    def expected(self) -> Expected | None:
        """What a good answer holds, when known."""
        ...


@dataclass(frozen=True, slots=True)
class Answer:
    """An answer to grade that is not a judge item, such as a RAG run's.

    Attributes:
        asker: The demo person the answer was for.
        question: The question.
        answer_sentences: The answer, a sentence each.
        evidence: The passages it cited.
        expected: What a good answer holds, when known.
        model: The model that wrote it, when known.
    """

    asker: str
    question: str
    answer_sentences: Sequence[str]
    evidence: Sequence[Evidence] = field(default_factory=tuple)
    expected: Expected | None = None
    model: str | None = None


def prompt_sha256() -> str:
    """Return the SHA-256 of the judge's prompt file."""
    return hashlib.sha256(PROMPT_FILE.read_bytes()).hexdigest()


def answer_text(item: Gradable) -> str:
    """Return the answer as the prompt shows it: `[n] sentence`, one a line, marked as data."""
    lines = "\n".join(
        f"[{number}] {sentence}" for number, sentence in enumerate(item.answer_sentences, start=1)
    )
    return mark_untrusted(lines, DataKind.PASSAGE)


def evidence_text(evidence: Sequence[Evidence]) -> str:
    """Return the evidence as the prompt shows it, each piece numbered and marked as data."""
    if not evidence:
        return NO_SOURCES
    kinds = {"chunk": "passage", "tool_result": "tool result"}
    return "\n\n".join(
        f"Source {number}, {kinds[piece.kind]} {piece.ref}:\n"
        f"{mark_untrusted(piece.text, DataKind.PASSAGE)}"
        for number, piece in enumerate(evidence, start=1)
    )


def expected_text(expected: Expected | None) -> str:
    """Return what a good answer holds: the key facts one a line as `- fact`, or the outcome."""
    if expected is None:
        return NOTHING_EXPECTED
    lines: list[str] = []
    if expected.key_facts:
        lines.append("Key facts:")
        lines += [f"- {fact}" for fact in expected.key_facts]
    if expected.abstain:
        lines.append(ABSTAIN)
    if expected.outcome:
        lines.append(f"Expected outcome: {expected.outcome}")
    return "\n".join(lines) or NOTHING_EXPECTED


def judge_variables(item: Gradable) -> dict[str, str]:
    """Return the prompt's variables for an item; the label is never among them."""
    return {
        "asker": item.asker,
        "question": item.question,
        "answer": answer_text(item),
        "evidence": evidence_text(item.evidence),
        "expected": expected_text(item.expected),
    }


def judge_request(item: Gradable, *, call: CallContext) -> LLMRequest:
    """Return the judge's request for an item: the `judge` tier, at most 300 tokens back."""
    return LLMRequest(
        purpose=call.purpose,
        tier=Tier.JUDGE,
        prompt=PromptRef(id=PROMPT_ID, version=PROMPT_VERSION, variables=judge_variables(item)),
        max_output_tokens=MAX_OUTPUT_TOKENS,
        budget_class=call.budget_class,
        run_id=call.run_id,
        user_id=call.user_id,
        deadline=call.deadline,
    )
