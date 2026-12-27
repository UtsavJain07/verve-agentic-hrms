"""The row class of the analytics questions log, beside the code that writes it (migration 0035)."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CHAR, ForeignKey, SmallInteger, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.config import RecordSource
from verve.core.models import Base, TextEnum


class AnalyticsQueryChannel(StrEnum):
    """Where a question came from."""

    UI = "ui"
    AGENT = "agent"
    EVAL = "eval"
    # Asked through the `ask_data` tool by an MCP client holding a person's access token.
    MCP = "mcp"


class AnalyticsQueryStatus(StrEnum):
    """How a question ended."""

    ANSWERED = "answered"
    REJECTED = "rejected"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    DEGRADED = "degraded"
    REFUSED = "refused"


class AnalyticsQueryFlag(StrEnum):
    """Something worth knowing about an answer."""

    QUESTION_FLAGGED = "question_flagged"
    LIMIT_CLAMPED = "limit_clamped"
    CHART_FALLBACK = "chart_fallback"
    SENSITIVE = "sensitive"


class AnalyticsQueryRow(Base):
    """One question asked of the analytics views, and how it ended.

    The asker, HR and admins read a row; nobody changes one; only the system deletes one, after
    90 days.

    Attributes:
        id: The question's id, drawn when it is asked.
        created_at: When it was asked, from the Clock.
        user_id: Who asked.
        channel: Where it came from: `ui`, `agent` or `eval`.
        run_id: The Vera run that asked, if one did (no foreign key).
        question: The question, 1-500 characters.
        status: How it ended.
        attempts: How many statements were drafted: 0 for a refused question, else 1 or 2.
        sql: The last statement validated (the one that ran, for an answer).
        first_sql: The first statement, when a second one replaced it.
        rejections: Each rejection or error, with its reason and detail.
        chart: The checked chart, for an answer.
        row_count: How many rows the statement returned.
        elapsed_ms: How long the whole question took.
        flags: What is worth knowing about the answer.
        model: The model that drafted the last statement.
        prompt_id: The SQL prompt's id.
        prompt_version: Its version.
        request_sha256: The digest of the last drafting request, the key of its recording.
        source: Who answered that call when it was recorded or replayed.
    """

    __tablename__ = "analytics_queries"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    created_at: Mapped[datetime]
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    channel: Mapped[AnalyticsQueryChannel] = mapped_column(TextEnum(AnalyticsQueryChannel))
    run_id: Mapped[uuid.UUID | None]
    question: Mapped[str]
    status: Mapped[AnalyticsQueryStatus] = mapped_column(TextEnum(AnalyticsQueryStatus))
    attempts: Mapped[int] = mapped_column(SmallInteger)
    sql: Mapped[str | None]
    first_sql: Mapped[str | None]
    rejections: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    chart: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    row_count: Mapped[int | None]
    elapsed_ms: Mapped[int | None]
    flags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    model: Mapped[str | None]
    prompt_id: Mapped[str | None]
    prompt_version: Mapped[int | None] = mapped_column(SmallInteger)
    request_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    source: Mapped[RecordSource | None] = mapped_column(TextEnum(RecordSource))
