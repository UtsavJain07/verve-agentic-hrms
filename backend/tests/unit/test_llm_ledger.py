"""The usage ledger in memory, the call log, and the budgets that read the ledger."""

import uuid
from datetime import date
from typing import Any, Final

import pytest

from testkit import LogCapture
from verve.ai.llm.budgets import DailyBudgets, RunBudget
from verve.ai.llm.errors import BudgetExceeded, BudgetScope
from verve.ai.llm.ledger import CallOperation, CallRecord, MemoryUsageSink, log_call
from verve.ai.llm.types import BudgetClass, Purpose
from verve.core.config import LlmMode

DAY: Final = date(2026, 10, 26)
PERSON: Final = uuid.UUID("01900000-0000-7000-8000-000000000001")
OTHER: Final = uuid.UUID("01900000-0000-7000-8000-000000000002")


def record(**values: Any) -> CallRecord:
    fields: dict[str, Any] = {
        "quota_day": DAY,
        "operation": CallOperation.CHAT,
        "purpose": Purpose.ANSWER,
        "mode": LlmMode.FAKE,
        "budget_class": BudgetClass.INTERACTIVE,
        "tokens_in": 100,
        "tokens_out": 20,
        **values,
    }
    return CallRecord(**fields)


async def filled_sink() -> MemoryUsageSink:
    sink = MemoryUsageSink()
    for call in (
        record(user_id=PERSON),
        record(user_id=PERSON, operation=CallOperation.STREAM, tokens_in=10, tokens_out=5),
        record(user_id=PERSON, budget_class=BudgetClass.EVAL),
        record(user_id=OTHER),
        record(operation=CallOperation.EMBED, tokens_in=900, tokens_out=0),
        record(user_id=PERSON, quota_day=date(2026, 10, 25)),
    ):
        await sink.record(call)
    return sink


async def test_chat_tokens_count_one_person_s_or_everyone_s_interactive_chat_of_the_day() -> None:
    sink = await filled_sink()

    assert await sink.chat_tokens(DAY, user_id=PERSON) == 120 + 15 + 120
    assert await sink.chat_tokens(DAY, interactive_only=True) == 120 + 15 + 120
    assert await sink.chat_tokens(DAY) == 3 * 120 + 15
    assert await sink.chat_tokens(date(2026, 10, 27)) == 0


async def test_a_memory_sink_keeps_its_latest_calls_only() -> None:
    sink = MemoryUsageSink(size=2)

    for tokens in (1, 2, 3):
        await sink.record(record(tokens_in=tokens))

    assert [call.tokens_in for call in sink.calls] == [2, 3]


def test_the_call_log_names_the_call_never_its_text(logs: LogCapture) -> None:
    log_call(record(model="qwen/qwen3.8-27b", first_token_ms=420, user_id=PERSON))

    (line,) = logs.events("llm_call")
    assert line["model"] == "qwen/qwen3.8-27b"
    assert (line["tokens_in"], line["tokens_out"], line["first_piece_ms"]) == (100, 20, 420)
    assert "user_id" not in line
    assert "prompt" not in line


def test_a_run_budget_needs_at_least_one_call_and_one_token() -> None:
    with pytest.raises(ValueError, match="at least one"):
        RunBudget(max_calls=0)
    with pytest.raises(ValueError, match="at least one"):
        RunBudget(max_tokens=0)
    assert repr(RunBudget()) == "RunBudget(calls=0/2, tokens=0/6000)"


async def test_daily_budgets_refuse_a_call_that_would_pass_them() -> None:
    sink = await filled_sink()
    budgets = DailyBudgets(sink, user_tokens=300, global_tokens=400)

    await budgets.check(45, user_id=PERSON, interactive=True, day=DAY, day_left=60)
    with pytest.raises(BudgetExceeded) as personal:
        await budgets.check(46, user_id=PERSON, interactive=False, day=DAY, day_left=60)
    await budgets.check(145, user_id=None, interactive=True, day=DAY, day_left=60)
    with pytest.raises(BudgetExceeded) as everyone:
        await budgets.check(146, user_id=None, interactive=True, day=DAY, day_left=60)
    # The global budget counts interactive calls only.
    await budgets.check(146, user_id=None, interactive=False, day=DAY, day_left=60)

    assert (personal.value.scope, personal.value.retry_after) == (BudgetScope.USER, 60)
    assert everyone.value.scope is BudgetScope.GLOBAL


async def test_without_limits_daily_budgets_refuse_nothing() -> None:
    budgets = DailyBudgets(await filled_sink(), user_tokens=None, global_tokens=None)

    await budgets.check(10**9, user_id=PERSON, interactive=True, day=DAY, day_left=1)
