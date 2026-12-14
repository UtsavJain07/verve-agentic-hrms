"""The usage ledger in the database: one row per call, written apart from the caller's work."""

import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit import LogCapture
from testkit.ai import ManualTicker, prompt, prompts_with
from testkit.databases import Database
from verve.ai.llm import (
    BudgetClass,
    CallContext,
    EmbedKind,
    Gateway,
    LLMRequest,
    PromptRef,
    Purpose,
    QuotaExhausted,
    Tier,
)
from verve.ai.llm.faults import Fault, FaultKind
from verve.ai.llm.ledger import CallOperation, CallRecord, DatabaseUsageSink
from verve.core.clock import FrozenClock
from verve.core.config import LlmMode
from verve.core.db import libpq_url, make_engine, make_session_factory
from verve.core.ids import IdFactory

DAY: Final = date(2026, 10, 26)
PROMPTS: Final = prompts_with(prompt("test.ledger", variables=("question",)))


@pytest.fixture
async def sessions(database: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(database.app_url)
    clock = FrozenClock(DAY)
    yield make_session_factory(engine, clock=clock, ids=IdFactory(clock, None, "test"))
    await engine.dispose()


def rows(database: Database, run_id: uuid.UUID) -> list[dict[str, Any]]:
    query = (
        "SELECT operation, purpose, tier, provider, model, mode, prompt_id, budget_class, "
        "tokens_in, tokens_out, items, status, error_class, created_at::date AS created "
        "FROM ai.llm_calls WHERE run_id = %s ORDER BY id"
    )
    with (
        psycopg.connect(libpq_url(database.owner_url)) as conn,
        conn.cursor(row_factory=psycopg.rows.dict_row) as cursor,
    ):
        return cursor.execute(query, (run_id,)).fetchall()


def ask(run_id: uuid.UUID) -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.REWRITE,
        tier=Tier.FAST,
        prompt=PromptRef(id="test.ledger", version=1, variables={"question": "Sick leave?"}),
        budget_class=BudgetClass.INTERACTIVE,
        run_id=run_id,
    )


async def test_each_call_writes_one_row_in_a_system_transaction_of_its_own(
    database: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id = uuid.uuid4()
    gateway = Gateway.fake(prompts=PROMPTS, sink=DatabaseUsageSink(sessions))
    call = CallContext(purpose=Purpose.RETRIEVE, budget_class=BudgetClass.BACKGROUND, run_id=run_id)

    response = await gateway.complete(ask(run_id))
    await gateway.embed(["sick leave", "pay day"], kind=EmbedKind.QUERY, call=call)

    written = rows(database, run_id)
    assert written == [
        {
            "operation": "chat",
            "purpose": "rewrite",
            "tier": "fast",
            "provider": "fake",
            "model": "fake/extractive-v1",
            "mode": "fake",
            "prompt_id": "test.ledger",
            "budget_class": "interactive",
            "tokens_in": response.usage.input_tokens,
            "tokens_out": response.usage.output_tokens,
            "items": None,
            "status": "ok",
            "error_class": None,
            "created": DAY,
        },
        {
            "operation": "embed",
            "purpose": "retrieve",
            "tier": "embed",
            "provider": "fake",
            "model": "fake/hash-384-v1",
            "mode": "fake",
            "prompt_id": None,
            "budget_class": "background",
            "tokens_in": 0,
            "tokens_out": 0,
            "items": 2,
            "status": "ok",
            "error_class": None,
            "created": DAY,
        },
    ]


async def test_a_failed_call_is_written_with_why_and_the_day_s_tokens_read_back(
    database: Database, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id = uuid.uuid4()
    sink = DatabaseUsageSink(sessions)
    fault = Fault(FaultKind.RATE_LIMITED, retry_after=60)
    gateway = Gateway.fake(prompts=PROMPTS, sink=sink, faults=[fault], ticker=ManualTicker())
    before = await sink.chat_tokens(ManualTicker().utc_day(), interactive_only=True)

    with pytest.raises(QuotaExhausted):
        await gateway.complete(ask(run_id))
    answered = await Gateway.fake(prompts=PROMPTS, sink=sink, ticker=ManualTicker()).complete(
        ask(run_id)
    )
    after = await sink.chat_tokens(ManualTicker().utc_day(), interactive_only=True)

    written = rows(database, run_id)
    assert [(row["status"], row["error_class"]) for row in written] == [
        ("error", "rate_limited"),
        ("ok", None),
    ]
    usage = answered.usage
    assert after - before == usage.input_tokens + usage.output_tokens


async def test_a_write_that_fails_is_logged_and_never_fails_the_call(
    sessions: async_sessionmaker[AsyncSession], logs: LogCapture
) -> None:
    sink = DatabaseUsageSink(sessions)
    # A prompt id without its version breaks a CHECK constraint.
    broken = CallRecord(
        quota_day=DAY,
        operation=CallOperation.CHAT,
        purpose=Purpose.ANSWER,
        mode=LlmMode.FAKE,
        budget_class=BudgetClass.INTERACTIVE,
        prompt_id="test.ledger",
    )

    await sink.record(broken)

    (line,) = logs.events("llm_ledger_write_failed")
    assert line["error"] == "IntegrityError"
    assert line["purpose"] == "answer"


async def test_a_ledger_that_cannot_be_read_counts_nothing(
    database: Database, logs: LogCapture
) -> None:
    engine = make_engine(database.app_url.rsplit("/", 1)[0] + "/no_such_database")
    clock = FrozenClock(DAY)
    sessions = make_session_factory(engine, clock=clock, ids=IdFactory(clock, None, "test"))

    tokens = await DatabaseUsageSink(sessions).chat_tokens(DAY)
    await engine.dispose()

    assert tokens == 0
    assert len(logs.events("llm_ledger_read_failed")) == 1
