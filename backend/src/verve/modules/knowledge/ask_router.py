"""Routes of policy answers: asking a question, the search playground and the stored answers.

`POST /knowledge/ask` answers as a server-sent event stream (`AskEvent`): `retrieval`, a
`citation` per source, an `answer.delta` per shown sentence, an `answer.withheld` per withheld
one, and always `answer.completed` last, with a `: ping` comment every 15 seconds while it is
quiet. Its rate limit answers 429 before the stream starts; once it has started, a failure ends
it with an `answer.completed` that says so, never with an error status. An answer holds a place
of the AI bulkhead while it streams, and its reads and writes use the AI requests' own pool.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Annotated, Final

import structlog
from fastapi import APIRouter, Depends, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from verve.ai.llm.gateway import GatewayDep
from verve.ai.rag import service
from verve.ai.rag.events import AnswerCompletedEvent, AskEvent, RetrievalEvent, server_sent
from verve.ai.rag.run import FAILED_MESSAGE
from verve.ai.rag.schemas import (
    Answer,
    AnswerFeedback,
    AskRequest,
    Degradation,
    Question,
    RetrievalMode,
    SearchExplain,
)
from verve.core.bulkhead import AiKind, ai_slot
from verve.core.clock import Clock, ClockDep
from verve.core.config import SettingsDep
from verve.core.context import ContextDep, CurrentPrincipal
from verve.core.db import AiSessionsDep, SessionDep, SessionFactoryDep
from verve.core.ids import IdFactory
from verve.core.permissions import Permission, require
from verve.core.ratelimit import Limit, RateLimiterDep
from verve.core.security import Principal

ASK_LIMIT: Final = 20
SEARCH_LIMIT: Final = 60
LIMIT_WINDOW: Final = timedelta(minutes=10)

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/knowledge", tags=["knowledge"])


async def _ask_allowed(principal: CurrentPrincipal, limiter: RateLimiterDep) -> None:
    """Count the question against the asker's limit; 429 before the stream when it is passed."""
    await limiter.check(
        Limit("knowledge:ask:user", str(principal.user_id), ASK_LIMIT, LIMIT_WINDOW)
    )


async def _searcher(
    principal: Annotated[Principal, require(Permission.KNOWLEDGE_MANAGE)], limiter: RateLimiterDep
) -> Principal:
    """Admit knowledge managers within their search limit."""
    await limiter.check(
        Limit("knowledge:search:user", str(principal.user_id), SEARCH_LIMIT, LIMIT_WINDOW)
    )
    return principal


Searcher = Annotated[Principal, Depends(_searcher)]


@router.post(
    "/ask",
    name="ask_policies",
    response_class=EventSourceResponse,
    responses={
        200: {
            "model": AskEvent,
            "description": "The answer's events, in order; the last is always `answer.completed`.",
        }
    },
    dependencies=[Depends(_ask_allowed), ai_slot(AiKind.POLICY_ANSWER)],
)
async def ask_policies(
    body: AskRequest,
    request: Request,
    context: ContextDep,
    sessions: AiSessionsDep,
    gateway: GatewayDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> AsyncIterator[ServerSentEvent]:
    """Ask a question about the policies you can read, and stream the cited answer.

    At most 20 questions in 10 minutes (429 with `Retry-After` before the stream starts).
    """
    ids: IdFactory = request.app.state.ids
    events = service.ask(
        sessions, context, body, gateway=gateway, clock=clock, ids=ids, settings=settings
    )
    async for event in _never_failing(events, clock=clock, ids=ids):
        yield server_sent(event)


@router.get("/search", name="search_policies")
async def search_policies(
    _searcher: Searcher,
    context: ContextDep,
    sessions: SessionFactoryDep,
    gateway: GatewayDep,
    clock: ClockDep,
    q: Annotated[Question, Query(description="The question, 3 to 500 characters.")],
    document_id: Annotated[
        uuid.UUID | None, Query(description="Search this document only.")
    ] = None,
) -> SearchExplain:
    """Show what each stage of the search finds for a question, without writing an answer.

    At most 60 searches in 10 minutes (429 with `Retry-After`).
    """
    return await service.search_explain(
        sessions, context, q, gateway=gateway, today=clock.today(), document_id=document_id
    )


@router.get("/answers/{answer_id}", name="get_answer")
async def get_answer(
    answer_id: uuid.UUID, _principal: CurrentPrincipal, session: SessionDep
) -> Answer:
    """Return one of your answers, with its sources and your feedback; 404 for anyone else's."""
    return await service.get_answer(session, answer_id)


@router.post("/answers/{answer_id}/feedback", name="give_answer_feedback")
async def give_answer_feedback(
    answer_id: uuid.UUID, body: AnswerFeedback, _principal: CurrentPrincipal, session: SessionDep
) -> Answer:
    """Say whether one of your answers helped, replacing any earlier feedback; 404 for others'."""
    return await service.record_feedback(session, answer_id, body)


async def _never_failing(
    events: AsyncIterator[AskEvent], *, clock: Clock, ids: IdFactory
) -> AsyncIterator[AskEvent]:
    """Pass the events on; a failure ends the stream with an `answer.completed` that says so.

    The response has already started with a 200, so an error status can no longer reach the
    page: the stream must end with an event the page understands.
    """
    seq, mode = 0, RetrievalMode.NONE
    try:
        async for event in events:
            seq = event.seq
            if isinstance(event, RetrievalEvent):
                mode = event.mode
            yield event
            if isinstance(event, AnswerCompletedEvent):
                return
    except Exception:
        log.exception("ask_stream_failed")
    else:
        log.error("ask_stream_ended_early")
    yield AnswerCompletedEvent(
        seq=seq + 1,
        ts=clock.now(),
        answer_id=ids.new(),
        abstained=False,
        abstain_reason=None,
        message=FAILED_MESSAGE,
        withheld=0,
        degraded=[Degradation.LLM_UNAVAILABLE],
        retrieval_mode=mode,
        model=None,
        latency_ms=0,
        first_sentence_ms=None,
    )
