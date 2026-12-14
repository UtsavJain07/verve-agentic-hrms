"""Answers to questions about the policies, the search playground's explanations, and feedback.

`ask` answers a question as a stream of events that always ends with `answer.completed`: an
unexpected error after the stream has started ends it with an `answer.completed` that says so,
never with an error the page cannot read. `search_explain` shows what each stage of the search
found, without calling a chat model. `store_answer` keeps an answer in its asker's context,
`get_answer` reads one back, and `record_feedback` keeps whether it helped.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Final

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm import (
    BudgetClass,
    CallContext,
    CassetteMiss,
    FakeScriptMissing,
    PromptError,
    Purpose,
)
from verve.ai.llm.gateway import Gateway
from verve.ai.rag.abstain import current_thresholds, decide
from verve.ai.rag.events import AskEvent
from verve.ai.rag.explain import explain
from verve.ai.rag.models import RagAnswerRow
from verve.ai.rag.retrieval import retrieve
from verve.ai.rag.run import ABSTENTION_MESSAGE, AskRun
from verve.ai.rag.schemas import Answer, AnswerFeedback, AskRequest, SearchExplain
from verve.ai.rag.stored import answer_of, store_answer
from verve.core.clock import Clock
from verve.core.config import LlmSettings
from verve.core.context import RequestContext
from verve.core.db import rows_changed, session_clock
from verve.core.errors import NotFound
from verve.core.ids import IdFactory

__all__ = [
    "ABSTENTION_MESSAGE",
    "answer_of",
    "ask",
    "get_answer",
    "record_feedback",
    "search_explain",
    "store_answer",
]

NO_SUCH_ANSWER: Final = "No answer of yours has this id."
# Mistakes in the code or the recordings, which must fail loudly rather than read as an outage.
MISTAKES: Final = (CassetteMiss, PromptError, FakeScriptMissing)

log = structlog.get_logger(__name__)


async def ask(  # noqa: PLR0913 - keyword-only: what an answer needs from the app
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    request: AskRequest,
    *,
    gateway: Gateway,
    clock: Clock,
    ids: IdFactory,
    settings: LlmSettings,
    budget_class: BudgetClass = BudgetClass.INTERACTIVE,
) -> AsyncIterator[AskEvent]:
    """Answer a question as a stream of events, the last one `answer.completed`.

    Args:
        sessions: The session factory; the asker's own context reads and stores.
        context: The asker's context.
        request: The question, its history and an optional document.
        gateway: The gateway that embeds, reranks and writes the answer.
        clock: The clock that dates the events and the stored answer.
        ids: The id factory that names the answer.
        settings: The settings of the AI models; the gateway applies them.
        budget_class: Whose share of the models' daily limits the answer uses: `interactive`
            for a person, `eval` for the evaluation runner.

    Yields:
        The answer's events.

    Raises:
        CassetteMiss: If a model call to replay has no recording.
        PromptError: If a prompt does not match its file.
        FakeScriptMissing: If the fake provider has no answer for a call.
    """
    del settings  # The gateway was built from them.
    run = AskRun(
        sessions,
        context,
        request,
        gateway=gateway,
        clock=clock,
        ids=ids,
        budget_class=budget_class,
    )
    try:
        async for event in run.events():
            yield event
    except MISTAKES:
        raise
    except Exception:
        log.exception("rag_ask_failed", answer_id=str(run.answer_id))
        yield run.failed()


async def search_explain(  # noqa: PLR0913 - keyword-only: what a search needs from the app
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    question: str,
    *,
    gateway: Gateway,
    today: date,
    document_id: uuid.UUID | None = None,
) -> SearchExplain:
    """Return what each stage of the search finds for a question, and whether it would abstain.

    Args:
        sessions: The session factory.
        context: The caller's context, which row-level security reads.
        question: The question.
        gateway: The gateway that embeds the question and reranks.
        today: The company date, which decides the versions in effect.
        document_id: Search this document only, when given.

    Returns:
        Every stage's passages, the selection, the abstention check and the timings.
    """
    call = CallContext(
        purpose=Purpose.RETRIEVE, budget_class=BudgetClass.INTERACTIVE, user_id=context.user_id
    )
    retrieval = await retrieve(
        sessions,
        context,
        question,
        gateway=gateway,
        today=today,
        call=call,
        document_id=document_id,
    )
    return explain(question, retrieval, decide(retrieval, current_thresholds()))


async def get_answer(session: AsyncSession, answer_id: uuid.UUID) -> Answer:
    """Return one of the asker's stored answers.

    Args:
        session: A session in the asker's own context: row-level security shows them only
            their own answers.
        answer_id: The answer's id.

    Returns:
        The answer, with the asker's feedback.

    Raises:
        NotFound: If no answer of the asker's has this id.
    """
    row = await session.scalar(select(RagAnswerRow).where(RagAnswerRow.id == answer_id))
    if row is None:
        raise NotFound(NO_SUCH_ANSWER)
    return answer_of(row)


async def record_feedback(
    session: AsyncSession, answer_id: uuid.UUID, feedback: AnswerFeedback
) -> Answer:
    """Keep whether an answer helped, replacing any earlier feedback on it.

    Args:
        session: A session in the asker's own context: only the asker may give feedback.
        answer_id: The answer's id.
        feedback: Whether it helped, why not, and a note.

    Returns:
        The answer, with the new feedback.

    Raises:
        NotFound: If no answer of the asker's has this id.
    """
    result = await session.execute(
        update(RagAnswerRow)
        .where(RagAnswerRow.id == answer_id)
        .values(
            feedback_helpful=feedback.helpful,
            feedback_reason=feedback.reason,
            feedback_note=feedback.note,
            feedback_at=session_clock(session).now(),
        )
        .execution_options(synchronize_session=False)
    )
    if rows_changed(result) == 0:
        raise NotFound(NO_SUCH_ANSWER)
    return await get_answer(session, answer_id)
