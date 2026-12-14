"""The chat model's part of an answer: rewriting a follow-up question, and writing the answer.

`knowledge.rewrite` turns a follow-up ("and for interns?") into a question that reads on its own,
from the turn before it; it runs only when the question leans on the conversation: four content
words or fewer, or a word that points back ("it", "that", "what about" ...).

`knowledge.answer` writes the answer from the numbered sources, each rendered as
`<source id="n" title="..." version="vN" section="...">...</source>`. A source's text is the
document's, which nobody vetted for instructions: attributes are escaped and any `<source` tag
inside a passage is neutralised, so a passage can never open or close a source of its own.
"""

import hashlib
import html
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from importlib.resources import files
from typing import Final

from verve.ai.llm import BudgetClass, LLMRequest, PromptRef, Purpose, Tier
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import StreamDelta, StreamEnd
from verve.ai.rag.retrieval import Candidate
from verve.ai.rag.schemas import QUESTION_MAX, QUESTION_MIN, AskTurn
from verve.ai.rag.words import content_words, words

ANSWER_PROMPT: Final = "knowledge.answer"
ANSWER_PROMPT_VERSION: Final = 1
ANSWER_MAX_TOKENS: Final = 400
REWRITE_PROMPT: Final = "knowledge.rewrite"
REWRITE_PROMPT_VERSION: Final = 1
REWRITE_MAX_TOKENS: Final = 60
# A question this short probably leans on the turn before it.
SHORT_QUESTION_WORDS: Final = 4
REFERRING_WORDS: Final = frozenset(
    {"it", "its", "that", "this", "those", "these", "they", "them", "there", "also"}
)
REFERRING_PHRASES: Final = ("what about", "how about", "and if")
SOURCE_TAG: Final = re.compile(r"<(/?source)", re.IGNORECASE)
QUOTES: Final = "\"'`\u201c\u201d\u2018\u2019"


def needs_rewrite(question: str, history: Sequence[AskTurn]) -> bool:
    """Return whether a question leans on the conversation and should be rewritten first."""
    if not history:
        return False
    if len(content_words(question)) <= SHORT_QUESTION_WORDS:
        return True
    if REFERRING_WORDS.intersection(words(question)):
        return True
    phrased = " ".join(words(question))
    return any(f" {phrase} " in f" {phrased} " for phrase in REFERRING_PHRASES)


def rewrite_request(  # noqa: PLR0913 - keyword-only: one argument per field of the call
    question: str,
    previous: AskTurn,
    *,
    budget_class: BudgetClass,
    run_id: uuid.UUID,
    user_id: uuid.UUID | None,
    run_budget: RunBudget,
    deadline: float | None,
) -> LLMRequest:
    """Return the call that rewrites a follow-up from the turn before it."""
    return LLMRequest(
        purpose=Purpose.REWRITE,
        tier=Tier.FAST,
        prompt=PromptRef(
            id=REWRITE_PROMPT,
            version=REWRITE_PROMPT_VERSION,
            variables={
                "question": question,
                "previous_question": previous.question,
                "previous_answer": previous.answer,
            },
        ),
        temperature=0.0,
        max_output_tokens=REWRITE_MAX_TOKENS,
        deadline=deadline,
        budget_class=budget_class,
        run_id=run_id,
        user_id=user_id,
        run_budget=run_budget,
    )


def rewritten(question: str, answer: str) -> str | None:
    """Return the model's rewrite as a question, or `None` when it changes nothing usable.

    Only the first line counts, without quotes around it; a rewrite that is the question again,
    or too short or too long to be a question, is no rewrite.
    """
    lines = [line.strip().strip(QUOTES).strip() for line in answer.splitlines()]
    first = next((line for line in lines if line), "")
    if not QUESTION_MIN <= len(first) <= QUESTION_MAX:
        return None
    if " ".join(words(first)) == " ".join(words(question)):
        return None
    return first


def answer_request(  # noqa: PLR0913 - keyword-only: one argument per field of the call
    question: str,
    sources: Sequence[Candidate],
    *,
    budget_class: BudgetClass,
    run_id: uuid.UUID,
    user_id: uuid.UUID | None,
    run_budget: RunBudget,
    deadline: float | None,
) -> LLMRequest:
    """Return the call that writes the answer from the numbered sources."""
    return LLMRequest(
        purpose=Purpose.ANSWER,
        tier=Tier.STRONG,
        prompt=PromptRef(
            id=ANSWER_PROMPT,
            version=ANSWER_PROMPT_VERSION,
            variables={"question": question, "sources": render_sources(sources)},
        ),
        temperature=0.0,
        max_output_tokens=ANSWER_MAX_TOKENS,
        deadline=deadline,
        budget_class=budget_class,
        run_id=run_id,
        user_id=user_id,
        run_budget=run_budget,
    )


async def answer_pieces(gateway: Gateway, request: LLMRequest) -> AsyncIterator[str | StreamEnd]:
    """Yield the answer's pieces as they come, then the `StreamEnd` with the whole response."""
    async for item in gateway.stream(request):
        yield item.text if isinstance(item, StreamDelta) else item


def render_sources(sources: Sequence[Candidate]) -> str:
    """Return the numbered sources as the answer prompt shows them, source 1 first."""
    return "\n\n".join(render_source(n, source) for n, source in enumerate(sources, start=1))


def render_source(n: int, source: Candidate) -> str:
    """Return one source as a `<source>` block with escaped attributes and a defused body."""
    attributes = {
        "id": str(n),
        "title": source.title,
        "version": f"v{source.version_number}",
        "section": " > ".join(source.section_path),
    }
    rendered = " ".join(
        f'{name}="{html.escape(value, quote=True)}"' for name, value in attributes.items()
    )
    body = SOURCE_TAG.sub(r"&lt;\1", source.content.strip())
    return f"<source {rendered}>\n{body}\n</source>"


def prompt_sha256(prompt_id: str) -> str:
    """Return the SHA-256 of a prompt file's bytes, as the stored answer records it."""
    data = files("verve.ai").joinpath("prompts", f"{prompt_id}.md").read_bytes()
    return hashlib.sha256(data).hexdigest()
