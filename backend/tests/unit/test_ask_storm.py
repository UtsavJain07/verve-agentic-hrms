"""A storm of questions while the strong tier's primary model answers 429: nobody sees an error.

Fifty questions of about 1,500 tokens each arrive over five minutes of virtual time while an
injected 429 (retry-after 30 s) holds the strong tier's primary for two minutes. Each answer has
its 30 s deadline. Whatever the gateway does (fail over, wait, refuse), every stream ends with
`answer.completed`, a degraded answer carries the message that says why, and no exception
escapes. The gateway's own side of the storm, the fallback's minute windows, is the gateway's
tests' to check. Retrieval and storage are stubbed: the storm is about the models.
"""

import asyncio
import random
import uuid
from datetime import date
from typing import Any, Final

import pytest

from testkit import LogCapture
from testkit.ai import ManualTicker
from testkit.rag import passage
from verve.ai.llm import Gateway, Tier
from verve.ai.llm.faults import Fault, FaultKind, FaultOperation
from verve.ai.llm.registry import load_registry
from verve.ai.rag import run, service
from verve.ai.rag.events import AnswerCompletedEvent, AskEvent
from verve.ai.rag.generate import render_sources
from verve.ai.rag.models import RagAnswerRow
from verve.ai.rag.retrieval import Retrieval
from verve.ai.rag.run import FAILED_MESSAGE
from verve.ai.rag.schemas import AskRequest, Degradation, RetrievalMode
from verve.ai.text.tokens import count_tokens
from verve.core.clock import FrozenClock
from verve.core.config import Settings
from verve.core.context import Channel, RequestContext
from verve.core.ids import IdFactory
from verve.core.security import Principal, Role

ANCHOR: Final = date(2026, 10, 26)
QUESTIONS: Final = 50
SPREAD_SECONDS: Final = 300.0
PRIMARY: Final = "openai/gpt-oss-120b"
STORM: Final = Fault(
    kind=FaultKind.RATE_LIMITED,
    operation=FaultOperation.CHAT,
    target=PRIMARY,
    window=120.0,
    retry_after=30.0,
)
# Refusals that leave a retrieval-only answer; each must come with its message.
REFUSED: Final = {
    Degradation.LLM_UNAVAILABLE,
    Degradation.QUOTA_EXHAUSTED,
    Degradation.BUDGET_EXCEEDED,
}
NO_SESSIONS: Final[Any] = None


def leave_rules(topic: str, days: int) -> str:
    """About 220 tokens on one kind of leave, so five of them make a full prompt."""
    return " ".join(
        f"Rule {n} of {topic} leave: an employee may carry forward up to {days} days of unused "
        f"{topic} leave into the next year, and the rest lapses on 31 March."
        for n in range(1, 7)
    )


SOURCES: Final = [
    passage(topic, leave_rules(topic, days), section_path=(f"{topic.title()} leave",))
    for topic, days in (
        ("earned", 10),
        ("sick", 0),
        ("casual", 2),
        ("parental", 0),
        ("study", 5),
    )
]
QUESTION: Final = "How many days of earned leave can I carry forward?"


@pytest.fixture(autouse=True)
def library(monkeypatch: pytest.MonkeyPatch) -> list[RagAnswerRow]:
    """Retrieval finds the five passages; stored answers are kept in a list."""
    stored: list[RagAnswerRow] = []

    async def retrieve(*args: object, **kwargs: object) -> Retrieval:
        del args, kwargs
        return Retrieval(
            mode=RetrievalMode.HYBRID_RERANKED,
            candidates=list(SOURCES),
            sources=list(SOURCES),
            top_score=0.9,
            embedding_model="fake/hash-384-v1",
            reranker_model="fake/lexical-v1",
        )

    async def keep(sessions: object, context: object, row: RagAnswerRow, **_: object) -> None:
        del sessions, context
        stored.append(row)

    monkeypatch.setattr(run, "retrieve", retrieve)
    monkeypatch.setattr(run, "store_answer", keep)
    return stored


async def one_question(gateway: Gateway, ticker: ManualTicker, n: int) -> list[AskEvent]:
    """Wait for the question's turn in the five minutes, then ask it and read its stream."""
    await ticker.sleep(n * SPREAD_SECONDS / QUESTIONS)
    clock = FrozenClock(ANCHOR)
    asker = RequestContext(
        principal=Principal(uuid.UUID(int=n + 1), uuid.UUID(int=n + 101), Role.EMPLOYEE),
        channel=Channel.UI,
    )
    return [
        event
        async for event in service.ask(
            NO_SESSIONS,
            asker,
            AskRequest(question=QUESTION),
            gateway=gateway,
            clock=clock,
            ids=IdFactory(clock, random.Random(n), "test"),
            settings=Settings(_env_file=None),
        )
    ]


def test_each_question_is_about_fifteen_hundred_tokens_with_the_instructions() -> None:
    sources = count_tokens(render_sources(SOURCES))

    # The instructions add about 290 tokens and the question about 12.
    assert 1_050 <= sources <= 1_250


async def test_a_storm_of_questions_under_a_429_window_ends_every_stream_with_an_answer(
    library: list[RagAnswerRow], logs: LogCapture
) -> None:
    ticker = ManualTicker()
    gateway = Gateway.fake(faults=[STORM], ticker=ticker, limits=True)

    streams = await asyncio.gather(*(one_question(gateway, ticker, n) for n in range(QUESTIONS)))

    strong = [model.id for model in load_registry().tier_models(Tier.STRONG)]
    assert strong[0] == PRIMARY
    ends: list[AnswerCompletedEvent] = []
    for n, events in enumerate(streams):
        end = events[-1]
        assert isinstance(end, AnswerCompletedEvent), n
        assert sum(isinstance(event, AnswerCompletedEvent) for event in events) == 1, n
        assert end.message != FAILED_MESSAGE, n
        if REFUSED & set(end.degraded):
            # A retrieval-only answer: the passages, and why no answer was written.
            assert (end.model, bool(end.message)) == (None, True), n
        else:
            assert end.model in strong, n
        ends.append(end)
    assert len(ends) == len(library) == QUESTIONS
    assert logs.events("rag_ask_failed") == []
    # The window was felt: some answers came from the fallback, some had to do without a model.
    assert any(end.model in strong[1:] for end in ends)
    assert any(Degradation.QUOTA_EXHAUSTED in end.degraded for end in ends)
