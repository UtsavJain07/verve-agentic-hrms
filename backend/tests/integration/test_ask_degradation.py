"""Degraded answers on the seeded policy library: a model that refuses changes how, never whether.

Embeddings failing leave the keywords to find passages, a reranker failing leaves the fused
ranking and lexical grounding, and a chat model that refuses leaves the passages with a message.
Each is flagged in the stream and in the stored answer, and the stream always ends with
`answer.completed`. The gateway acts the failures out (`Gateway.fake(faults=...)`) on real time:
a provider out of reach is retried after waits of about a second in all, and a 429 whose
retry-after is too long to wait for refuses at once.
"""

import random
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import date
from typing import Final

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, fetch_all
from testkit.rag import at_limit, collect, down
from testkit.rls import persona_principals, user_context
from testkit.talent import one_connection
from verve.ai.llm import (
    BudgetExceeded,
    BudgetScope,
    GatewayError,
    ProviderUnavailable,
    QuotaExhausted,
)
from verve.ai.llm.faults import Fault, FaultOperation
from verve.ai.llm.gateway import Gateway
from verve.ai.rag import service
from verve.ai.rag.events import (
    AnswerCompletedEvent,
    AnswerDeltaEvent,
    AskEvent,
    CitationEvent,
    RetrievalEvent,
)
from verve.ai.rag.run import unavailable_message
from verve.ai.rag.schemas import AskRequest, Degradation, RetrievalMode
from verve.core.clock import FrozenClock
from verve.core.config import Settings
from verve.core.ids import IdFactory
from verve.modules.identity.schemas import Persona

CARRY_FORWARD: Final = "How many days of earned leave can I carry forward to the next year?"
STORED: Final = (
    "SELECT retrieval_mode, degraded, abstained, answer, jsonb_array_length(sources) "
    "FROM ai.rag_answers WHERE id = %s"
)


@pytest.fixture
async def sessions(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with one_connection(company.app_url) as factory:
        yield factory


async def answer(
    company: Database,
    sessions: async_sessionmaker[AsyncSession],
    gateway: Gateway,
    anchor: date,
) -> tuple[RetrievalEvent, list[AskEvent], AnswerCompletedEvent]:
    clock = FrozenClock(anchor)
    events = await collect(
        service.ask(
            sessions,
            user_context(persona_principals(company.owner_url)[Persona.PRIYA]),
            AskRequest(question=CARRY_FORWARD),
            gateway=gateway,
            clock=clock,
            ids=IdFactory(clock, random.Random(3), "test"),
            settings=Settings(_env_file=None),
        )
    )
    first, last = events[0], events[-1]
    assert isinstance(first, RetrievalEvent)
    assert isinstance(last, AnswerCompletedEvent)
    return first, events, last


@pytest.mark.parametrize(
    ("faults", "mode", "flags"),
    [
        (
            [down(FaultOperation.EMBED)],
            RetrievalMode.KEYWORD_RERANKED,
            [Degradation.EMBEDDINGS_UNAVAILABLE],
        ),
        (
            [at_limit(FaultOperation.RERANK)],
            RetrievalMode.HYBRID_FUSED,
            [Degradation.RERANKER_UNAVAILABLE],
        ),
        (
            [down(FaultOperation.EMBED), at_limit(FaultOperation.RERANK)],
            RetrievalMode.KEYWORD_ONLY,
            [Degradation.EMBEDDINGS_UNAVAILABLE, Degradation.RERANKER_UNAVAILABLE],
        ),
    ],
    ids=["embeddings", "reranker", "both"],
)
async def test_a_failing_search_model_changes_the_mode_and_is_flagged(
    company: Database,
    sessions: async_sessionmaker[AsyncSession],
    anchor: date,
    faults: Sequence[Fault],
    mode: RetrievalMode,
    flags: list[Degradation],
) -> None:
    gateway = Gateway.fake(faults=faults)

    retrieval, events, end = await answer(company, sessions, gateway, anchor)

    assert (retrieval.mode, retrieval.degraded) == (mode, flags)
    assert end.retrieval_mode is mode
    # Without the reranker the sentence gate checks support by shared words instead.
    reranker_refuses = Degradation.RERANKER_UNAVAILABLE in flags
    expected = [*flags, Degradation.GROUNDING_LEXICAL] if reranker_refuses else flags
    if end.abstained:
        expected = flags
    assert end.degraded == expected
    ((stored_mode, stored_flags, abstained, _, _),) = fetch_all(
        company.owner_url, STORED, (end.answer_id,)
    )
    assert (stored_mode, stored_flags, abstained) == (mode.value, expected, end.abstained)
    if not end.abstained:
        assert any(isinstance(event, AnswerDeltaEvent) for event in events)


async def test_without_embeddings_the_keywords_still_answer(
    company: Database, sessions: async_sessionmaker[AsyncSession], anchor: date
) -> None:
    gateway = Gateway.fake(faults=[down(FaultOperation.EMBED)])

    _, events, end = await answer(company, sessions, gateway, anchor)

    assert not end.abstained, events
    cited = {event.doc_key for event in events if isinstance(event, CitationEvent)}
    assert "leave-policy" in cited


# Each gateway refuses the answer's call; `refusal` is an error like the one it raises, whose
# message the answer must carry.
@pytest.mark.parametrize(
    ("refused", "refusal", "flag"),
    [
        (
            lambda: Gateway.fake(faults=[at_limit(FaultOperation.CHAT, retry_after=90)]),
            QuotaExhausted(90),
            Degradation.QUOTA_EXHAUSTED,
        ),
        (
            lambda: Gateway.fake(user_daily_tokens=1),
            BudgetExceeded(BudgetScope.USER, 0),
            Degradation.BUDGET_EXCEEDED,
        ),
        (
            lambda: Gateway.fake(faults=[down(FaultOperation.CHAT)]),
            ProviderUnavailable("fake", "it could not be reached"),
            Degradation.LLM_UNAVAILABLE,
        ),
    ],
    ids=["quota", "user budget", "out of reach"],
)
async def test_a_chat_model_that_refuses_leaves_the_passages_and_a_message(
    company: Database,
    sessions: async_sessionmaker[AsyncSession],
    anchor: date,
    refused: Callable[[], Gateway],
    refusal: GatewayError,
    flag: Degradation,
) -> None:
    _, events, end = await answer(company, sessions, refused(), anchor)

    citations = [event for event in events if isinstance(event, CitationEvent)]
    assert citations
    assert not any(isinstance(event, AnswerDeltaEvent) for event in events)
    assert (end.abstained, end.message, end.degraded) == (
        False,
        unavailable_message(refusal),
        [flag],
    )
    ((_, stored_flags, abstained, text, sources),) = fetch_all(
        company.owner_url, STORED, (end.answer_id,)
    )
    assert (stored_flags, abstained, text, sources) == ([flag], False, "", len(citations))
