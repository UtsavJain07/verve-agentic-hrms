"""Stored answers: writing one in its asker's context, and reading one back as the API shows it."""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.rag.gate import Checked, record_withheld
from verve.ai.rag.models import RagAnswerRow
from verve.ai.rag.schemas import Answer, AnswerFeedback, AnswerSentence, AnswerSource, Degradation
from verve.core.context import RequestContext
from verve.core.db import transaction


async def store_answer(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    row: RagAnswerRow,
    *,
    checked: Sequence[Checked] = (),
) -> None:
    """Store an answer in its asker's own context, in a transaction of its own.

    Row-level security admits only the asker's own rows, so an answer can never be stored under
    someone else's name. Each withheld sentence of `checked` records a guardrail event in the same
    transaction, so the answer and its events commit together or not at all.
    """
    async with transaction(sessions, context) as session:
        session.add(row)
        await record_withheld(session, checked, context, answer_id=row.id, at=row.created_at)


def answer_of(row: RagAnswerRow) -> Answer:
    """Return a stored answer as the API shows it to its asker."""
    feedback = (
        None
        if row.feedback_helpful is None
        else AnswerFeedback(
            helpful=row.feedback_helpful, reason=row.feedback_reason, note=row.feedback_note
        )
    )
    return Answer(
        id=row.id,
        asked_at=row.created_at,
        question=row.question,
        rewritten_question=row.rewritten_question,
        document_id=row.document_id,
        retrieval_mode=row.retrieval_mode,
        text=row.answer,
        sentences=_valid(AnswerSentence, row.citations),
        sources=_valid(AnswerSource, row.sources),
        withheld=row.withheld,
        abstained=row.abstained,
        abstain_reason=row.abstain_reason,
        degraded=[Degradation(value) for value in row.degraded],
        model=row.model,
        feedback=feedback,
        feedback_at=row.feedback_at,
    )


def _valid[ModelT: BaseModel](model: type[ModelT], items: list[dict[str, Any]]) -> list[ModelT]:
    """Return the stored items read as `model`; one the API cannot show is left out."""
    valid: list[ModelT] = []
    for item in items:
        try:
            valid.append(model.model_validate(item))
        except ValidationError:
            continue
    return valid
