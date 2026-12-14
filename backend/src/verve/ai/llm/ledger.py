"""The usage ledger: one insert-only `ai.llm_calls` row per model call (migration 0019).

Every call the gateway makes is recorded, replayed and fake ones included, with what it was for,
which model served it, the tokens, the latency and the outcome; the usage card and the daily
budgets read the rows back. No prompt or answer text is stored, only digests and counts.

Sinks: `DatabaseUsageSink` writes each row in a short system transaction of its own, after the
call and never inside the caller's transaction; a write that fails logs `llm_ledger_write_failed`
and never fails the call. `MemoryUsageSink` keeps the latest rows in memory, for tests, the seed
and tools without a database. Every call is also logged (`llm_call`) with its model, purpose,
tokens, latency and outcome, never its text.
"""

import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final, Protocol

import structlog
from sqlalchemy import CHAR, ForeignKey, Numeric, SmallInteger, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from verve.ai.llm.types import BudgetClass, Purpose, Tier
from verve.core.config import LlmMode, RecordSource
from verve.core.context import system_context
from verve.core.db import session_clock, session_ids, transaction
from verve.core.models import Base, TextEnum

SHA256_HEX_LENGTH: Final = 64
LEDGER_REASON: Final = "llm_usage"
# The rows a memory sink keeps: enough for a test or a seed run, bounded for a long process.
MEMORY_SINK_ROWS: Final = 10_000
NEURON_PLACES: Final = Decimal("0.001")
COST_PLACES: Final = Decimal("0.000001")

log = structlog.get_logger(__name__)


class CallOperation(StrEnum):
    """What kind of call a row records."""

    CHAT = "chat"
    STREAM = "stream"
    STRUCTURED = "structured"
    EMBED = "embed"
    RERANK = "rerank"


class CassetteUse(StrEnum):
    """What a call did with the recordings."""

    NONE = "none"  # not replayed and not recorded
    HIT = "hit"  # answered from a recording
    RECORDED = "recorded"  # answered by the record source, then recorded


class CallStatus(StrEnum):
    """How a call ended."""

    OK = "ok"
    ERROR = "error"


class ErrorClass(StrEnum):
    """Why a call failed."""

    QUOTA_EXHAUSTED = "quota_exhausted"
    BUDGET_EXCEEDED = "budget_exceeded"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    INVALID_OUTPUT = "invalid_output"
    CASSETTE_MISS = "cassette_miss"
    CANCELLED = "cancelled"
    DEADLINE = "deadline"


class LlmCallRow(Base):
    """One model call, as the gateway made it.

    Attributes:
        id: UUIDv7.
        created_at: When the call ended, from the `Clock`.
        quota_day: The ticker's UTC day: the day of the provider's daily limits.
        operation: What kind of call it was.
        purpose: What it was for.
        tier: The tier asked for; `None` for a call pinned to a model.
        provider: The provider that served it; `None` when none did.
        model: The model that served it; `None` when none did.
        mode: The gateway's mode.
        cassette: What the call did with the recordings.
        source: Who answered the recording, on a hit or a record.
        prompt_id: The prompt's id, for chat calls.
        prompt_version: The prompt's version, for chat calls.
        prompt_sha256: The SHA-256 of the prompt's file, for chat calls.
        budget_class: Whose share of the daily limits the call used.
        tokens_in: The tokens sent, repairs included.
        tokens_out: The tokens received, repairs included.
        items: The texts embedded or the passages reranked.
        neurons: The Workers AI neurons the call used.
        latency_ms: How long the call took, retries and waits included.
        first_token_ms: How long a stream waited for its first piece.
        retries: The attempts after the first, on every model tried.
        failover_from: The first model tried, when another one served the call.
        status: How the call ended.
        error_class: Why it failed, when it did.
        request_sha256: The request's digest, as the recordings key it.
        run_id: The answer or run the call was part of.
        user_id: Who the call was made for.
        cost_equivalent_usd: What the call would cost on the paid plans, when prices are known.
    """

    __tablename__ = "llm_calls"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    created_at: Mapped[datetime]
    quota_day: Mapped[date]
    operation: Mapped[CallOperation] = mapped_column(TextEnum(CallOperation))
    purpose: Mapped[Purpose] = mapped_column(TextEnum(Purpose))
    tier: Mapped[Tier | None] = mapped_column(TextEnum(Tier))
    provider: Mapped[str | None]
    model: Mapped[str | None]
    mode: Mapped[LlmMode] = mapped_column(TextEnum(LlmMode))
    cassette: Mapped[CassetteUse] = mapped_column(TextEnum(CassetteUse))
    source: Mapped[RecordSource | None] = mapped_column(TextEnum(RecordSource))
    prompt_id: Mapped[str | None]
    prompt_version: Mapped[int | None] = mapped_column(SmallInteger)
    prompt_sha256: Mapped[str | None] = mapped_column(CHAR(SHA256_HEX_LENGTH))
    budget_class: Mapped[BudgetClass] = mapped_column(TextEnum(BudgetClass))
    tokens_in: Mapped[int]
    tokens_out: Mapped[int]
    items: Mapped[int | None] = mapped_column(SmallInteger)
    neurons: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    latency_ms: Mapped[int]
    first_token_ms: Mapped[int | None]
    retries: Mapped[int] = mapped_column(SmallInteger)
    failover_from: Mapped[str | None]
    status: Mapped[CallStatus] = mapped_column(TextEnum(CallStatus))
    error_class: Mapped[ErrorClass | None] = mapped_column(TextEnum(ErrorClass))
    request_sha256: Mapped[str | None] = mapped_column(CHAR(SHA256_HEX_LENGTH))
    run_id: Mapped[uuid.UUID | None]
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    cost_equivalent_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))


CHAT_OPERATIONS: Final = (CallOperation.CHAT, CallOperation.STREAM, CallOperation.STRUCTURED)


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One call, as the gateway hands it to a sink; the sink adds the id and the time.

    Attributes: see `LlmCallRow`.
    """

    quota_day: date
    operation: CallOperation
    purpose: Purpose
    mode: LlmMode
    budget_class: BudgetClass
    tier: Tier | None = None
    provider: str | None = None
    model: str | None = None
    cassette: CassetteUse = CassetteUse.NONE
    source: RecordSource | None = None
    prompt_id: str | None = None
    prompt_version: int | None = None
    prompt_sha256: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    items: int | None = None
    neurons: float | None = None
    latency_ms: int = 0
    first_token_ms: int | None = None
    retries: int = 0
    failover_from: str | None = None
    status: CallStatus = CallStatus.OK
    error_class: ErrorClass | None = None
    request_sha256: str | None = None
    run_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    cost_equivalent_usd: float | None = None


class UsageSink(Protocol):
    """Where the gateway's calls are recorded, and read back for the daily budgets."""

    async def record(self, call: CallRecord) -> None:
        """Record one call; never raises."""

    async def chat_tokens(
        self,
        day: date,
        *,
        user_id: uuid.UUID | None = None,
        interactive_only: bool = False,
    ) -> int:
        """Return the tokens, in and out, of the day's chat calls: one user's, or interactive."""


class MemoryUsageSink:
    """Keeps the latest calls in memory.

    Args:
        size: How many calls it keeps; older ones are dropped.
    """

    def __init__(self, size: int = MEMORY_SINK_ROWS) -> None:
        self.calls: deque[CallRecord] = deque(maxlen=size)

    async def record(self, call: CallRecord) -> None:
        """Keep the call."""
        log_call(call)
        self.calls.append(call)

    async def chat_tokens(
        self,
        day: date,
        *,
        user_id: uuid.UUID | None = None,
        interactive_only: bool = False,
    ) -> int:
        """Return the tokens of the day's chat calls: one user's, or interactive ones."""
        return sum(
            call.tokens_in + call.tokens_out
            for call in _matching(self.calls, day, user_id, interactive_only=interactive_only)
        )


class DatabaseUsageSink:
    """Writes each call to `ai.llm_calls`, in a system transaction of its own.

    Args:
        sessions: The session factory.
    """

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def record(self, call: CallRecord) -> None:
        """Write the call; a failed write is logged and the call goes on."""
        log_call(call)
        try:
            async with transaction(self._sessions, system_context(LEDGER_REASON)) as session:
                session.add(_row(session, call))
        except Exception as exc:  # noqa: BLE001 - the ledger must never fail the call it records
            log.warning(
                "llm_ledger_write_failed",
                model=call.model,
                purpose=call.purpose.value,
                error=type(exc).__name__,
            )

    async def chat_tokens(
        self,
        day: date,
        *,
        user_id: uuid.UUID | None = None,
        interactive_only: bool = False,
    ) -> int:
        """Return the tokens of the day's chat calls: one user's, or interactive ones.

        A ledger that cannot be read counts nothing, so a database problem never stops answers
        (the failure is logged as `llm_ledger_read_failed`).
        """
        query = select(
            func.coalesce(func.sum(LlmCallRow.tokens_in + LlmCallRow.tokens_out), 0)
        ).where(LlmCallRow.quota_day == day, LlmCallRow.operation.in_(CHAT_OPERATIONS))
        if user_id is not None:
            query = query.where(LlmCallRow.user_id == user_id)
        if interactive_only:
            query = query.where(LlmCallRow.budget_class == BudgetClass.INTERACTIVE)
        try:
            async with transaction(self._sessions, system_context(LEDGER_REASON)) as session:
                total = await session.scalar(query)
        except Exception as exc:  # noqa: BLE001 - a budget read must never fail the call
            log.warning("llm_ledger_read_failed", error=type(exc).__name__)
            return 0
        return int(total or 0)


def log_call(call: CallRecord) -> None:
    """Log a call's model, purpose, tokens, latency and outcome; never its text."""
    log.info(
        "llm_call",
        operation=call.operation.value,
        purpose=call.purpose.value,
        tier=None if call.tier is None else call.tier.value,
        model=call.model,
        mode=call.mode.value,
        cassette=call.cassette.value,
        budget_class=call.budget_class.value,
        tokens_in=call.tokens_in,
        tokens_out=call.tokens_out,
        latency_ms=call.latency_ms,
        # Not `first_token_ms`: log keys holding the word token are redacted as secrets.
        first_piece_ms=call.first_token_ms,
        retries=call.retries,
        failover_from=call.failover_from,
        status=call.status.value,
        error_class=None if call.error_class is None else call.error_class.value,
    )


def _matching(
    calls: Iterable[CallRecord],
    day: date,
    user_id: uuid.UUID | None,
    *,
    interactive_only: bool,
) -> Iterable[CallRecord]:
    for call in calls:
        if call.quota_day != day or call.operation not in CHAT_OPERATIONS:
            continue
        if user_id is not None and call.user_id != user_id:
            continue
        if interactive_only and call.budget_class is not BudgetClass.INTERACTIVE:
            continue
        yield call


def _row(session: AsyncSession, call: CallRecord) -> LlmCallRow:
    values = asdict(call)
    values["neurons"] = _decimal(call.neurons, NEURON_PLACES)
    values["cost_equivalent_usd"] = _decimal(call.cost_equivalent_usd, COST_PLACES)
    return LlmCallRow(
        id=session_ids(session).new(), created_at=session_clock(session).now(), **values
    )


def _decimal(value: float | None, places: Decimal) -> Decimal | None:
    return None if value is None else Decimal(repr(value)).quantize(places)
