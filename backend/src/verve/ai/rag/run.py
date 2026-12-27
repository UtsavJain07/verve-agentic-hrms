"""One answer to one question, as the events of its stream.

In order: the question is rewritten when it leans on the conversation; retrieval finds the
passages (`retrieval`); abstention decides from the best score, without a model call; otherwise
the sources are sent (`citation`), the answer is written and every sentence passes the gate
(`answer.delta` or `answer.withheld`); the answer is stored in the asker's context; and
`answer.completed` ends the stream.

When the chat model refuses (out of quota, over a budget, unreachable), the sources already sent
stand as the answer, with a message that says why; sentences already shown stay, and the message
says the rest could not be written. A model that answers `NOT_COVERED`, or whose every sentence
was withheld, gives the abstention.
"""

import math
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Final

import structlog
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm import (
    BudgetClass,
    BudgetExceeded,
    BudgetScope,
    CallContext,
    GatewayError,
    Purpose,
    QuotaExhausted,
)
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import LLMResponse, StreamEnd, Usage
from verve.ai.rag.abstain import Abstention, current_thresholds, decide
from verve.ai.rag.events import (
    AnswerCompletedEvent,
    AnswerDeltaEvent,
    AnswerWithheldEvent,
    AskEvent,
    CitationEvent,
    RetrievalEvent,
)
from verve.ai.rag.gate import Checked, SentenceGate
from verve.ai.rag.generate import (
    ANSWER_PROMPT,
    ANSWER_PROMPT_VERSION,
    answer_pieces,
    answer_request,
    needs_rewrite,
    prompt_sha256,
    rewrite_request,
    rewritten,
)
from verve.ai.rag.models import RagAnswerRow
from verve.ai.rag.retrieval import REFUSALS, Candidate, Retrieval, retrieve
from verve.ai.rag.schemas import (
    SNIPPET_MAX,
    AbstainReason,
    AnswerSentence,
    AnswerSource,
    AskRequest,
    Degradation,
    RetrievalMode,
)
from verve.ai.rag.stored import store_answer
from verve.ai.rag.words import clip
from verve.core.clock import Clock
from verve.core.context import RequestContext
from verve.core.ids import IdFactory

# The same words whatever exists, so an abstention never hints at a document the asker cannot read.
ABSTENTION_MESSAGE: Final = (
    "I can't find that in the documents you can access. If you think a policy should cover it, "
    "ask your HR partner."
)
CUT_SHORT_MESSAGE: Final = "The rest of the answer could not be written."
FAILED_MESSAGE: Final = "Vera can't write an answer right now. Try again in a minute."
ANSWER_MAX: Final = 4000
RETRIEVED_MAX: Final = 30
ASK_DEADLINE_SECONDS: Final = 30.0
SECONDS_PER_MINUTE: Final = 60

log = structlog.get_logger(__name__)


class AskRun:
    """The state of one answer while its events are made.

    Args:
        sessions: The session factory; reads and the stored answer use the asker's context.
        context: The asker's context.
        request: The question.
        gateway: The gateway that embeds, reranks and writes.
        clock: The clock that dates the events and the stored answer.
        ids: The id factory that names the answer.
        budget_class: Whose share of the models' daily limits the answer uses.
    """

    def __init__(  # noqa: PLR0913 - keyword-only: what an answer needs from the app
        self,
        sessions: async_sessionmaker[AsyncSession],
        context: RequestContext,
        request: AskRequest,
        *,
        gateway: Gateway,
        clock: Clock,
        ids: IdFactory,
        budget_class: BudgetClass,
    ) -> None:
        self._sessions = sessions
        self._context = context
        self._request = request
        self._gateway = gateway
        self._clock = clock
        self._budget_class = budget_class
        # The gateway's ticker, so the deadline and the latencies run in virtual time in tests.
        self._ticker = gateway.ticker
        self._started = self._ticker.monotonic()
        self._deadline = self._started + ASK_DEADLINE_SECONDS
        self._asked_at: datetime = clock.now()
        self.answer_id: uuid.UUID = ids.new()
        self._budget = RunBudget()
        self._seq = 0
        self._degraded: list[Degradation] = []
        self._usage: list[Usage] = []
        self._rewritten: str | None = None
        self._history_used = False
        self._first_sentence_ms: int | None = None
        self._retrieval = Retrieval(mode=RetrievalMode.NONE)
        self._abstention: Abstention | None = None
        self._gate: SentenceGate | None = None
        self._response: LLMResponse | None = None
        self._refused: GatewayError | None = None

    async def events(self) -> AsyncIterator[AskEvent]:
        """Yield the answer's events; the last is always `answer.completed`."""
        question = await self._question()
        self._retrieval = await retrieve(
            self._sessions,
            self._context,
            question,
            gateway=self._gateway,
            today=self._clock.today(),
            call=self._call(Purpose.RETRIEVE),
            document_id=self._request.document_id,
        )
        self._degrade(*self._retrieval.degraded)
        yield self._event(
            RetrievalEvent,
            mode=self._retrieval.mode,
            degraded=list(self._retrieval.degraded),
            rewritten=self._rewritten,
        )
        self._abstention = decide(self._retrieval, current_thresholds())
        if self._abstention.abstain:
            yield await self._completed(self._abstention.reason, ABSTENTION_MESSAGE)
            return
        for n, source in enumerate(self._retrieval.sources, start=1):
            yield self._event(CitationEvent, **_citation(n, source))
        async for event in self._generate(question):
            yield event
        yield await self._finish()

    def failed(self) -> AnswerCompletedEvent:
        """Return the `answer.completed` that ends a stream broken by an unexpected error."""
        return self._event(
            AnswerCompletedEvent,
            answer_id=self.answer_id,
            abstained=False,
            abstain_reason=None,
            message=FAILED_MESSAGE,
            withheld=0,
            degraded=[*self._degraded, *_missing(Degradation.LLM_UNAVAILABLE, self._degraded)],
            retrieval_mode=self._retrieval.mode,
            model=None,
            latency_ms=self._ms(),
            first_sentence_ms=self._first_sentence_ms,
        )

    async def _question(self) -> str:
        """Return the question to search for: rewritten when it leans on the conversation.

        A rewrite the model refuses leaves the question as asked; nothing is flagged, since the
        answer may well be right without it.
        """
        request = self._request
        if not needs_rewrite(request.question, request.history):
            return request.question
        call = rewrite_request(
            request.question,
            request.history[-1],
            budget_class=self._budget_class,
            run_id=self.answer_id,
            user_id=self._context.user_id,
            run_budget=self._budget,
            deadline=self._deadline,
        )
        try:
            response = await self._gateway.complete(call)
        except REFUSALS as refused:
            log.warning("rag_rewrite_unavailable", error=type(refused).__name__)
            return request.question
        self._usage.append(response.usage)
        self._history_used = True
        self._rewritten = rewritten(request.question, response.text)
        return self._rewritten or request.question

    async def _generate(self, question: str) -> AsyncIterator[AskEvent]:
        """Write the answer and yield each sentence as the gate decides it."""
        sources = self._retrieval.sources
        thresholds = current_thresholds()
        self._gate = gate = SentenceGate(
            sources,
            gateway=self._gateway,
            call=self._call(Purpose.GROUND),
            support_threshold=dict(thresholds.grounding),
            lexical_threshold=thresholds.support(None),
        )
        request = answer_request(
            question,
            sources,
            budget_class=self._budget_class,
            run_id=self.answer_id,
            user_id=self._context.user_id,
            run_budget=self._budget,
            deadline=self._deadline,
        )
        try:
            async for piece in answer_pieces(self._gateway, request):
                if isinstance(piece, StreamEnd):
                    self._response = piece.response
                    self._usage.append(piece.response.usage)
                    continue
                for checked in await gate.feed(piece):
                    yield self._sentence(checked)
        except REFUSALS as refused:
            # A sentence the model was cut off in is never shown.
            log.warning("rag_answer_unavailable", error=type(refused).__name__)
            self._refused = refused
            self._degrade(degradation_of(refused))
            return
        for checked in await gate.finish():
            yield self._sentence(checked)

    async def _finish(self) -> AnswerCompletedEvent:
        """Store and end a written answer: whole, cut short, retrieval-only, or not covered."""
        gate = self._gate
        released = gate.released if gate is not None else []
        if gate is not None and gate.lexical:
            self._degrade(Degradation.GROUNDING_LEXICAL)
        if self._refused is not None:
            message = CUT_SHORT_MESSAGE if released else unavailable_message(self._refused)
            return await self._completed(None, message)
        if not released:
            return await self._completed(AbstainReason.NOT_COVERED, ABSTENTION_MESSAGE)
        return await self._completed(None, None)

    async def _completed(
        self, abstain_reason: AbstainReason | None, message: str | None
    ) -> AnswerCompletedEvent:
        """Store the answer, then return the event that ends its stream."""
        row = self._row(abstain_reason)
        if self._context.user_id is None:
            log.warning("rag_answer_not_stored", reason="no asker")
        else:
            checked = self._gate.checked if self._gate is not None else []
            await store_answer(self._sessions, self._context, row, checked=checked)
        return self._event(
            AnswerCompletedEvent,
            answer_id=self.answer_id,
            abstained=abstain_reason is not None,
            abstain_reason=abstain_reason,
            message=message,
            withheld=row.withheld,
            degraded=list(self._degraded),
            retrieval_mode=self._retrieval.mode,
            model=row.model,
            latency_ms=row.latency_ms,
            first_sentence_ms=self._first_sentence_ms,
        )

    def _row(self, abstain_reason: AbstainReason | None) -> RagAnswerRow:
        """Return the stored answer: what was found, shown and withheld, and why."""
        gate = self._gate
        checked = gate.checked if gate is not None else []
        released = [sentence for sentence in checked if sentence.released]
        abstention = self._abstention
        user_id = self._context.user_id
        return RagAnswerRow(
            id=self.answer_id,
            created_at=self._asked_at,
            user_id=user_id,
            question=self._request.question,
            rewritten_question=self._rewritten,
            history_used=self._history_used,
            document_id=self._request.document_id,
            retrieval_mode=self._retrieval.mode,
            retrieved=_retrieved(self._retrieval),
            sources=[] if gate is None else _sources(self._retrieval),
            answer=" ".join(sentence.text for sentence in released)[:ANSWER_MAX],
            citations=[_shown(sentence) for sentence in released],
            grounding=[sentence.grounding() for sentence in checked],
            withheld=len(checked) - len(released),
            abstained=abstain_reason is not None,
            abstain_reason=abstain_reason,
            top_score=None if abstention is None else abstention.top_score,
            threshold=None if abstention is None else abstention.threshold,
            threshold_source=None if abstention is None else abstention.source,
            degraded=[degradation.value for degradation in self._degraded],
            model=None if self._response is None else self._response.model,
            prompt_id=None if gate is None else ANSWER_PROMPT,
            prompt_version=None if gate is None else ANSWER_PROMPT_VERSION,
            prompt_sha256=None if gate is None else prompt_sha256(ANSWER_PROMPT),
            tokens_in=sum(usage.input_tokens for usage in self._usage),
            tokens_out=sum(usage.output_tokens for usage in self._usage),
            latency_ms=self._ms(),
            first_sentence_ms=self._first_sentence_ms,
        )

    def _sentence(self, checked: Checked) -> AskEvent:
        """Return the event of a checked sentence: shown with its citations, or withheld."""
        if checked.reason is not None:
            return self._event(AnswerWithheldEvent, index=checked.index, reason=checked.reason)
        if self._first_sentence_ms is None:
            self._first_sentence_ms = self._ms()
        return self._event(
            AnswerDeltaEvent, index=checked.index, text=checked.text, citations=checked.citations
        )

    def _event[EventT: BaseModel](self, kind: type[EventT], **fields: Any) -> EventT:
        """Return the next event of the stream, numbered and dated."""
        self._seq += 1
        return kind(seq=self._seq, ts=self._clock.now(), **fields)

    def _call(self, purpose: Purpose) -> CallContext:
        return CallContext(
            purpose=purpose,
            budget_class=self._budget_class,
            user_id=self._context.user_id,
            run_id=self.answer_id,
            deadline=self._deadline,
        )

    def _degrade(self, *degradations: Degradation) -> None:
        """Note what did not work as usual, each once, in the order it happened."""
        for degradation in degradations:
            if degradation not in self._degraded:
                self._degraded.append(degradation)

    def _ms(self) -> int:
        """Return the whole milliseconds since the question was asked."""
        return max(0, round((self._ticker.monotonic() - self._started) * 1000))


def _missing(degradation: Degradation, degraded: list[Degradation]) -> list[Degradation]:
    """Return `[degradation]` unless it is noted already."""
    return [] if degradation in degraded else [degradation]


def degradation_of(refused: GatewayError) -> Degradation:
    """Return what a chat model's refusal degrades the answer by."""
    if isinstance(refused, QuotaExhausted):
        return Degradation.QUOTA_EXHAUSTED
    if isinstance(refused, BudgetExceeded):
        return Degradation.BUDGET_EXCEEDED
    return Degradation.LLM_UNAVAILABLE


def unavailable_message(refused: GatewayError) -> str:
    """Return the message of a retrieval-only answer: why no answer could be written."""
    return (
        f"Vera can't write an answer right now ({_reason(refused)}). "
        "These passages look most relevant:"
    )


def _reason(refused: GatewayError) -> str:
    """Say in words why the chat model refused."""
    if isinstance(refused, QuotaExhausted):
        minutes = max(1, math.ceil(refused.retry_after / SECONDS_PER_MINUTE))
        unit = "minute" if minutes == 1 else "minutes"
        return f"the AI models are at their free limit, try again in {minutes} {unit}"
    if isinstance(refused, BudgetExceeded):
        if refused.scope is BudgetScope.USER:
            return "your AI allowance for today is used up"
        if refused.scope is BudgetScope.GLOBAL:
            return "today's AI allowance for everyone is used up"
        return "this question needed more of the AI models than one question may use"
    return "the AI service can't be reached"


def _citation(n: int, source: Candidate) -> dict[str, Any]:
    """Return the fields of a source's `citation` event."""
    return {
        "n": n,
        "chunk_id": source.chunk_id,
        "version_id": source.version_id,
        "document_id": source.document_id,
        "doc_key": source.doc_key,
        "title": source.title,
        "version_number": source.version_number,
        "effective_from": source.effective_from,
        "section_path": list(source.section_path),
        "page": source.page,
        "snippet": clip(source.content, SNIPPET_MAX),
    }


def _sources(retrieval: Retrieval) -> list[dict[str, Any]]:
    """Return the numbered sources as the stored answer keeps them."""
    return [
        AnswerSource(
            **_citation(n, source), char_start=source.char_start, char_end=source.char_end
        ).model_dump(mode="json")
        for n, source in enumerate(retrieval.sources, start=1)
    ]


def _retrieved(retrieval: Retrieval) -> list[dict[str, Any]]:
    """Return what each stage made of the best candidates, as the stored answer keeps them."""
    selected = {source.chunk_id for source in retrieval.sources}
    return [
        {
            "chunk_id": str(c.chunk_id),
            "version_id": str(c.version_id),
            "document_id": str(c.document_id),
            "vector_rank": c.vector_rank,
            "vector_distance": c.vector_distance,
            "keyword_rank": c.keyword_rank,
            "keyword_score": c.keyword_score,
            "rrf_score": c.rrf_score,
            "rerank_score": c.rerank_score,
            "selected": c.chunk_id in selected,
        }
        for c in retrieval.candidates[:RETRIEVED_MAX]
    ]


def _shown(sentence: Checked) -> dict[str, Any]:
    """Return a released sentence with its citations, as the stored answer keeps it."""
    shown = AnswerSentence(index=sentence.index, text=sentence.text, citations=sentence.citations)
    return shown.model_dump(mode="json")
