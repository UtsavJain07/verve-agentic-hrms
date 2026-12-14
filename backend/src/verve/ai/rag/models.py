"""The stored answers to questions about the policies (migration 0022)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CHAR, Double, ForeignKey, SmallInteger, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.ai.rag.schemas import (
    AbstainReason,
    FeedbackReason,
    RetrievalMode,
    ThresholdSource,
)
from verve.core.models import Base, TextEnum


class RagAnswerRow(Base):
    """One question asked, what was found for it, what was shown, and the asker's feedback.

    Only the asker and the system read a row; the asker may change only the four feedback
    columns, and nobody deletes one.

    Attributes:
        id: The answer's id, drawn when the question is asked.
        created_at: When it was asked, from the Clock.
        user_id: Who asked.
        run_id: The agent run that asked, if one did.
        question: The question as asked.
        rewritten_question: The question as searched for, when the conversation rewrote it.
        history_used: Whether the conversation's earlier turns were read.
        document_id: The document the question was about, if any (no foreign key: a discarded
            draft may go).
        retrieval_mode: How the passages were found.
        retrieved: Up to 30 passages found, with what each stage made of them.
        sources: Up to 5 numbered sources.
        answer: The sentences shown, together; empty when none was.
        citations: Per shown sentence, its text and the sources it cites with their quotes.
        grounding: Per sentence of the model's answer, how it was checked and whether it was
            shown.
        withheld: How many sentences were withheld.
        abstained: Whether the question got the abstention.
        abstain_reason: Why, when it did.
        top_score: The best score of the retrieval mode.
        threshold: The score needed to answer.
        threshold_source: Where that threshold comes from.
        degraded: What did not work as usual.
        model: The model that wrote the answer, if one did.
        prompt_id: The answer prompt's id, when the model was called.
        prompt_version: Its version.
        prompt_sha256: The SHA-256 of its file, in hex.
        tokens_in: Tokens sent to chat models for this answer.
        tokens_out: Tokens they answered.
        latency_ms: How long the whole answer took.
        first_sentence_ms: How long the first shown sentence took, if one was shown.
        feedback_helpful: Whether the answer helped, once the asker said.
        feedback_reason: Why it did not.
        feedback_note: The asker's note.
        feedback_at: When the feedback was given.
    """

    __tablename__ = "rag_answers"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    created_at: Mapped[datetime]
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    run_id: Mapped[uuid.UUID | None]
    question: Mapped[str]
    rewritten_question: Mapped[str | None]
    history_used: Mapped[bool] = mapped_column(server_default=text("false"))
    document_id: Mapped[uuid.UUID | None]
    retrieval_mode: Mapped[RetrievalMode] = mapped_column(TextEnum(RetrievalMode))
    retrieved: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    answer: Mapped[str]
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    grounding: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    withheld: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    abstained: Mapped[bool]
    abstain_reason: Mapped[AbstainReason | None] = mapped_column(TextEnum(AbstainReason))
    top_score: Mapped[float | None] = mapped_column(Double)
    threshold: Mapped[float | None] = mapped_column(Double)
    threshold_source: Mapped[ThresholdSource | None] = mapped_column(TextEnum(ThresholdSource))
    degraded: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    model: Mapped[str | None]
    prompt_id: Mapped[str | None]
    prompt_version: Mapped[int | None] = mapped_column(SmallInteger)
    prompt_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    tokens_in: Mapped[int] = mapped_column(server_default=text("0"))
    tokens_out: Mapped[int] = mapped_column(server_default=text("0"))
    latency_ms: Mapped[int]
    first_sentence_ms: Mapped[int | None]
    feedback_helpful: Mapped[bool | None]
    feedback_reason: Mapped[FeedbackReason | None] = mapped_column(TextEnum(FeedbackReason))
    feedback_note: Mapped[str | None]
    feedback_at: Mapped[datetime | None]
