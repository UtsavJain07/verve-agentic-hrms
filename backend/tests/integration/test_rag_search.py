"""Retrieval on the seeded policy library, under each asker's row-level security.

Every candidate must be a passage of a version in effect that the asker may read; the stages
degrade instead of failing; the HNSW settings never outlive their transaction; the stored answer
and its stream replay identically.
"""

import random
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Final

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.ai import fake_gateway
from testkit.databases import Database, fetch_all
from testkit.rag import at_limit, collect, comparable, down
from testkit.rls import persona_principals, user_context
from testkit.talent import one_connection
from verve.ai.llm import BudgetClass, CallContext, Gateway, Purpose
from verve.ai.llm.faults import FaultOperation
from verve.ai.rag import service
from verve.ai.rag.events import AnswerCompletedEvent, AnswerDeltaEvent
from verve.ai.rag.retrieval import Retrieval, retrieve
from verve.ai.rag.schemas import AskRequest, Degradation, RetrievalMode
from verve.core.clock import FrozenClock
from verve.core.config import Settings
from verve.core.context import RequestContext
from verve.core.ids import IdFactory
from verve.core.rls import CONTEXT_KEY
from verve.modules.identity.schemas import Persona

CALL: Final = CallContext(purpose=Purpose.RETRIEVE, budget_class=BudgetClass.INTERACTIVE)
CARRY_FORWARD: Final = "How many days of earned leave can I carry forward to the next year?"
# Versions in effect on a day, by the owner's reckoning: per document, the published or superseded
# version with the latest effective date on or before it.
IN_EFFECT: Final = (
    "SELECT DISTINCT ON (document_id) id FROM app.document_versions "
    "WHERE status IN ('published', 'superseded') AND effective_from <= %s "
    "ORDER BY document_id, effective_from DESC"
)


@pytest.fixture
async def sessions(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with one_connection(company.app_url) as factory:
        yield factory


def asker(company: Database, persona: Persona) -> RequestContext:
    return user_context(persona_principals(company.owner_url)[persona])


async def search(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    question: str,
    anchor: date,
    **kwargs: object,
) -> Retrieval:
    gateway = kwargs.pop("gateway", None) or fake_gateway()
    return await retrieve(
        sessions, context, question, gateway=gateway, today=anchor, call=CALL, **kwargs
    )


async def visible_chunk_ids(
    sessions: async_sessionmaker[AsyncSession], context: RequestContext
) -> set[uuid.UUID]:
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            return set(await session.scalars(text("SELECT id FROM app.document_chunks")))
        finally:
            await session.rollback()


async def test_a_question_finds_cited_passages_of_the_versions_in_effect(
    company: Database, sessions: async_sessionmaker[AsyncSession], anchor: date
) -> None:
    found = await search(sessions, asker(company, Persona.PRIYA), CARRY_FORWARD, anchor)

    assert found.mode is RetrievalMode.HYBRID_RERANKED
    assert found.degraded == []
    assert 1 <= len(found.sources) <= 5
    assert len(found.candidates) <= 60
    in_effect = {row[0] for row in fetch_all(company.owner_url, IN_EFFECT, (anchor,))}
    assert {c.version_id for c in found.candidates} <= in_effect
    assert found.sources[0].doc_key == "leave-policy"
    assert found.top_score == found.sources[0].rerank_score
    sections = [c.section for c in found.sources]
    assert all(sections.count(section) <= 2 for section in sections)
    assert {"versions", "embed", "vector", "keyword", "rerank", "total"} <= set(found.timings_ms)


@pytest.mark.parametrize("persona", list(Persona))
async def test_every_candidate_is_a_passage_the_asker_may_read(
    company: Database,
    sessions: async_sessionmaker[AsyncSession],
    anchor: date,
    persona: Persona,
) -> None:
    context = asker(company, persona)
    readable = await visible_chunk_ids(sessions, context)

    for question in (
        CARRY_FORWARD,
        "What phrase do calibration huddles open with?",
        "What is the midpoint factor for grade L5?",
        "When does the Baner shuttle leave Kalyani Nagar?",
        "What is the escalation bridge code for on-call engineers?",
    ):
        found = await search(sessions, context, question, anchor)
        assert {c.chunk_id for c in found.candidates} <= readable, (persona, question)


async def test_a_question_about_one_document_searches_only_that_document(
    company: Database, sessions: async_sessionmaker[AsyncSession], anchor: date
) -> None:
    ((attendance,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.documents WHERE doc_key = 'attendance-policy'"
    )

    found = await search(
        sessions, asker(company, Persona.PRIYA), CARRY_FORWARD, anchor, document_id=attendance
    )

    assert found.candidates
    assert {c.document_id for c in found.candidates} == {attendance}


async def test_without_embeddings_the_keywords_answer_alone(
    company: Database, sessions: async_sessionmaker[AsyncSession], anchor: date
) -> None:
    gateway = Gateway.fake(faults=[at_limit(FaultOperation.EMBED)])

    found = await search(
        sessions, asker(company, Persona.PRIYA), CARRY_FORWARD, anchor, gateway=gateway
    )

    assert found.mode is RetrievalMode.KEYWORD_RERANKED
    assert found.degraded == [Degradation.EMBEDDINGS_UNAVAILABLE]
    assert all(c.vector_rank is None for c in found.candidates)
    assert found.sources[0].doc_key == "leave-policy"


async def test_without_embeddings_and_reranker_the_keyword_rank_decides(
    company: Database, sessions: async_sessionmaker[AsyncSession], anchor: date
) -> None:
    # Out of reach: each is retried twice, after waits of about a second in all, then given up.
    gateway = Gateway.fake(faults=[down(FaultOperation.EMBED), down(FaultOperation.RERANK)])

    found = await search(
        sessions, asker(company, Persona.PRIYA), CARRY_FORWARD, anchor, gateway=gateway
    )

    assert found.mode is RetrievalMode.KEYWORD_ONLY
    assert found.degraded == [
        Degradation.EMBEDDINGS_UNAVAILABLE,
        Degradation.RERANKER_UNAVAILABLE,
    ]
    assert found.top_score == max(c.keyword_score or 0.0 for c in found.candidates)
    assert 0.0 < (found.top_score or 0.0) < 1.0


async def test_the_index_settings_end_with_their_transaction(
    company: Database, sessions: async_sessionmaker[AsyncSession], anchor: date
) -> None:
    context = asker(company, Persona.PRIYA)

    await search(sessions, context, CARRY_FORWARD, anchor)

    # The pool holds one connection, so this is the one the vector stage used.
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        settings = await session.execute(
            text(
                "SELECT current_setting('hnsw.ef_search'), current_setting('hnsw.iterative_scan'), "
                "current_setting('hnsw.max_scan_tuples')"
            )
        )
        after = tuple(settings.one())
        await session.rollback()
    # pgvector 0.8's own defaults: nothing the search set is left behind.
    assert after == ("40", "off", "20000")


async def test_an_answer_cites_the_leave_policy_and_replays_identically(
    company: Database, sessions: async_sessionmaker[AsyncSession], anchor: date
) -> None:
    context = asker(company, Persona.PRIYA)

    async def answer(seed: int) -> list[object]:
        clock = FrozenClock(anchor)
        return await collect(
            service.ask(
                sessions,
                context,
                AskRequest(question=CARRY_FORWARD),
                gateway=fake_gateway(),
                clock=clock,
                # Each answer is stored, so the two need ids of their own.
                ids=IdFactory(clock, random.Random(seed), "test"),
                settings=Settings(_env_file=None),
            )
        )

    first = await answer(5)
    again = await answer(6)

    end = first[-1]
    assert isinstance(end, AnswerCompletedEvent)
    assert not end.abstained, first
    deltas = [event for event in first if isinstance(event, AnswerDeltaEvent)]
    assert deltas
    assert all(citation.highlight is not None for d in deltas for citation in d.citations)
    assert comparable(again) == comparable(first)
    ((stored,),) = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM ai.rag_answers WHERE question = %s",
        (CARRY_FORWARD,),
    )
    assert stored == 2
