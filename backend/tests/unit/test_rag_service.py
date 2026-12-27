"""An answer's stream, from retrieval to `answer.completed`, with retrieval and storage stubbed.

Retrieval and the stored answer need the database; here `retrieve` returns a given result and
`store_answer` keeps the rows in a list, so the flow itself is tested: abstention without a model
call, citations before text, the sentence gate, degraded answers, the rewrite rule, failures that
never break the stream, and streams that replay identically.
"""

import random
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any, Final

import pytest

from testkit.ai import ManualTicker
from testkit.rag import (
    at_limit,
    collect,
    comparable,
    down,
    event_types,
    failing,
    passage,
    pin_thresholds,
)
from verve.ai.llm import (
    BudgetClass,
    CassetteMiss,
    LLMRequest,
    ModelOutputError,
    Purpose,
    QuotaExhausted,
)
from verve.ai.llm.faults import Fault, FaultOperation
from verve.ai.llm.gateway import Gateway
from verve.ai.rag import run, service
from verve.ai.rag.events import (
    ASK_EVENTS,
    AnswerCompletedEvent,
    AnswerDeltaEvent,
    AnswerWithheldEvent,
    AskEvent,
    CitationEvent,
    RetrievalEvent,
    server_sent,
)
from verve.ai.rag.gate import Checked
from verve.ai.rag.generate import prompt_sha256
from verve.ai.rag.models import RagAnswerRow
from verve.ai.rag.retrieval import Candidate, Retrieval
from verve.ai.rag.schemas import (
    AbstainReason,
    AskRequest,
    AskTurn,
    Degradation,
    RetrievalMode,
    ThresholdSource,
    WithheldReason,
)
from verve.core.clock import FrozenClock
from verve.core.config import Settings
from verve.core.context import Channel, RequestContext
from verve.core.ids import IdFactory
from verve.core.security import Principal, Role

ANCHOR: Final = date(2026, 10, 26)
ASKER: Final = RequestContext(
    principal=Principal(uuid.UUID(int=7), uuid.UUID(int=8), Role.EMPLOYEE), channel=Channel.UI
)
NO_SESSIONS: Final[Any] = None
QUESTION: Final = "Can I carry forward unused earned leave?"
EARNED: Final = passage(
    "earned",
    "An employee may carry forward up to 10 days of unused earned leave into the next year. "
    "Earned leave beyond 10 days lapses on 31 March.",
    section_path=("Earned leave",),
    char_start=100,
)
SICK: Final = passage(
    "sick", "Sick leave cannot be carried forward.", section_path=("Sick leave",), char_start=400
)
FIRST: Final = (
    "An employee may carry forward up to 10 days of unused earned leave into the next year [1]."
)
SECOND: Final = "Sick leave cannot be carried forward [2]."


def found(*sources: Candidate, top: float = 1.0, **fields: Any) -> Retrieval:
    """What retrieval found: reranked passages, all of them sources, the best scoring `top`."""
    defaults: dict[str, Any] = {
        "mode": RetrievalMode.HYBRID_RERANKED,
        "candidates": list(sources),
        "sources": list(sources),
        "top_score": top,
        "embedding_model": "fake/hash-384-v1",
        "reranker_model": "fake/lexical-v1",
    }
    return Retrieval(**(defaults | fields))


@pytest.fixture(autouse=True)
def pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every answer here decides against the pinned thresholds, not the tuned ones."""
    pin_thresholds(monkeypatch)


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> list[RagAnswerRow]:
    """The answers stored, instead of the database."""
    rows: list[RagAnswerRow] = []

    async def keep(
        sessions: object,
        context: RequestContext,
        row: RagAnswerRow,
        *,
        checked: Sequence[Checked] = (),
    ) -> None:
        del sessions
        assert context is ASKER or context.user_id is None
        # The withheld sentences handed over for guardrail events are the row's withheld ones.
        assert sum(not sentence.released for sentence in checked) == row.withheld
        rows.append(row)

    monkeypatch.setattr(run, "store_answer", keep)
    return rows


@pytest.fixture
def searched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The questions retrieval was asked; it finds the earned and sick leave passages."""
    return finds(monkeypatch, found(EARNED, SICK))


def finds(monkeypatch: pytest.MonkeyPatch, retrieval: Retrieval) -> list[str]:
    """Make retrieval find `retrieval`; return the questions it is asked."""
    questions: list[str] = []

    async def retrieve(sessions: object, context: object, question: str, **_: object) -> Retrieval:
        del sessions, context
        questions.append(question)
        return retrieval

    monkeypatch.setattr(run, "retrieve", retrieve)
    return questions


def gateway(**scripts: str | Callable[[LLMRequest], str]) -> Gateway:
    """A fake gateway on a still ticker, with answers scripted by purpose.

    The ticker never jumps by itself: the gateway races each call against a sleep on it, and a
    jumping ticker would end those sleeps while the answer is still being checked.
    """
    return Gateway.fake(
        ticker=ManualTicker(autojump=False),
        scripts={Purpose(name): script for name, script in scripts.items()},
    )


async def ask(
    gateway_: Gateway | None = None,
    *,
    question: str = QUESTION,
    history: list[AskTurn] | None = None,
    context: RequestContext = ASKER,
    seed: int = 1,
    budget_class: BudgetClass = BudgetClass.INTERACTIVE,
) -> list[AskEvent]:
    clock = FrozenClock(ANCHOR)
    events: AsyncIterator[AskEvent] = service.ask(
        NO_SESSIONS,
        context,
        AskRequest(question=question, history=history or []),
        gateway=gateway_ or gateway(),
        clock=clock,
        ids=IdFactory(clock, random.Random(seed), "test"),
        settings=Settings(_env_file=None),
        budget_class=budget_class,
    )
    return await collect(events)


def completed(events: list[AskEvent]) -> AnswerCompletedEvent:
    last = events[-1]
    assert isinstance(last, AnswerCompletedEvent)
    return last


def refusing(*faults: Fault, waits: bool = False, **budgets: int) -> Gateway:
    """A fake gateway acting out `faults`, or over the daily `budgets` it is given.

    With `waits` the ticker jumps through the retries' waits by itself, which is safe only when
    no answer streams meanwhile: here, when the answer's own call is the one that fails.
    """
    return Gateway.fake(faults=faults, ticker=ManualTicker(autojump=waits), **budgets)


def no_chat_model() -> Gateway:
    """A gateway whose chat model must not be called: a call would fail the test loudly."""
    refused = failing(gateway(), "stream", CassetteMiss("chat", "0" * 64, "no call expected"))
    return failing(refused, "complete", CassetteMiss("chat", "0" * 64, "no call expected"))


@pytest.mark.usefixtures("stored")
async def test_an_answer_streams_its_sources_then_its_checked_sentences(
    searched: list[str],
) -> None:
    events = await ask()

    assert event_types(events) == [
        "retrieval",
        "citation",
        "citation",
        "answer.delta",
        "answer.delta",
        "answer.completed",
    ]
    assert [event.seq for event in events] == [1, 2, 3, 4, 5, 6]
    assert searched == [QUESTION]
    retrieval, first_source, _, first, second, end = events
    assert isinstance(retrieval, RetrievalEvent)
    assert (retrieval.mode, retrieval.degraded, retrieval.rewritten) == (
        RetrievalMode.HYBRID_RERANKED,
        [],
        None,
    )
    assert isinstance(first_source, CitationEvent)
    assert (first_source.n, first_source.chunk_id, first_source.doc_key) == (
        1,
        EARNED.chunk_id,
        "leave-policy",
    )
    assert isinstance(first, AnswerDeltaEvent)
    assert isinstance(second, AnswerDeltaEvent)
    assert [(first.index, first.text), (second.index, second.text)] == [(0, FIRST), (1, SECOND)]
    assert first.citations[0].highlight is not None
    assert isinstance(end, AnswerCompletedEvent)
    assert (end.abstained, end.abstain_reason, end.message, end.withheld) == (False, None, None, 0)
    assert (end.degraded, end.model, end.retrieval_mode) == (
        [],
        "fake/extractive-v1",
        RetrievalMode.HYBRID_RERANKED,
    )
    assert (end.latency_ms, end.first_sentence_ms) == (0, 0)


@pytest.mark.usefixtures("searched")
async def test_the_answer_is_stored_before_the_stream_ends(stored: list[RagAnswerRow]) -> None:
    events = await ask()

    (row,) = stored
    end = completed(events)
    assert (row.id, row.user_id, row.question) == (end.answer_id, ASKER.user_id, QUESTION)
    assert row.created_at == datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
    assert (row.answer, row.withheld, row.abstained) == (f"{FIRST} {SECOND}", 0, False)
    assert [s["n"] for s in row.sources] == [1, 2]
    assert [s["text"] for s in row.citations] == [FIRST, SECOND]
    assert [g["released"] for g in row.grounding] == [True, True]
    assert [r["selected"] for r in row.retrieved] == [True, True]
    assert (row.top_score, row.threshold, row.threshold_source) == (
        1.0,
        0.34,
        ThresholdSource.PROVISIONAL,
    )
    assert (row.prompt_id, row.prompt_version) == ("knowledge.answer", 1)
    assert row.prompt_sha256 == prompt_sha256("knowledge.answer")
    assert row.tokens_in > 0
    assert row.tokens_out > 0
    assert (row.model, row.degraded, row.history_used, row.rewritten_question) == (
        "fake/extractive-v1",
        [],
        False,
        None,
    )


async def test_nothing_found_is_the_abstention_without_a_model_call(
    monkeypatch: pytest.MonkeyPatch, stored: list[RagAnswerRow]
) -> None:
    finds(monkeypatch, Retrieval(mode=RetrievalMode.NONE))

    events = await ask(no_chat_model())

    assert event_types(events) == ["retrieval", "answer.completed"]
    end = completed(events)
    assert (end.abstained, end.abstain_reason, end.message) == (
        True,
        AbstainReason.NO_RESULTS,
        service.ABSTENTION_MESSAGE,
    )
    (row,) = stored
    assert (row.sources, row.citations, row.grounding, row.prompt_id) == ([], [], [], None)


async def test_a_low_score_is_the_abstention_without_a_model_call(
    monkeypatch: pytest.MonkeyPatch, stored: list[RagAnswerRow]
) -> None:
    finds(monkeypatch, found(EARNED, top=0.2))

    events = await ask(no_chat_model())

    assert event_types(events) == ["retrieval", "answer.completed"]
    end = completed(events)
    assert (end.abstained, end.abstain_reason, end.model) == (True, AbstainReason.LOW_SCORE, None)
    (row,) = stored
    assert (row.top_score, row.threshold, row.threshold_source, row.sources) == (
        0.2,
        0.34,
        ThresholdSource.PROVISIONAL,
        [],
    )


@pytest.mark.usefixtures("stored")
async def test_every_abstention_says_the_same_thing(monkeypatch: pytest.MonkeyPatch) -> None:
    finds(monkeypatch, found(EARNED, top=0.2))
    low = completed(await ask())
    finds(monkeypatch, Retrieval(mode=RetrievalMode.NONE))
    none = completed(await ask())
    finds(monkeypatch, found(EARNED, SICK))
    not_covered = completed(await ask(gateway(answer="NOT_COVERED")))

    assert {low.message, none.message, not_covered.message} == {service.ABSTENTION_MESSAGE}
    assert "leave" not in service.ABSTENTION_MESSAGE.lower()


@pytest.mark.usefixtures("searched")
async def test_not_covered_is_the_abstention_after_the_sources(stored: list[RagAnswerRow]) -> None:
    events = await ask(gateway(answer="NOT_COVERED"))

    assert event_types(events) == ["retrieval", "citation", "citation", "answer.completed"]
    end = completed(events)
    assert (end.abstained, end.abstain_reason, end.withheld) == (
        True,
        AbstainReason.NOT_COVERED,
        0,
    )
    assert stored[0].answer == ""


@pytest.mark.usefixtures("searched")
async def test_an_answer_whose_every_sentence_is_withheld_is_not_covered(
    stored: list[RagAnswerRow],
) -> None:
    answer = "Interns get a laptop allowance [1]. Earned leave lapses after 45 days [1]."

    events = await ask(gateway(answer=answer))

    assert event_types(events)[3:] == ["answer.withheld", "answer.withheld", "answer.completed"]
    withheld = [event for event in events if isinstance(event, AnswerWithheldEvent)]
    assert [(e.index, e.reason) for e in withheld] == [
        (0, WithheldReason.LOW_SUPPORT),
        (1, WithheldReason.NUMBER_NOT_FOUND),
    ]
    end = completed(events)
    assert (end.abstained, end.abstain_reason, end.withheld) == (True, AbstainReason.NOT_COVERED, 2)
    assert [g["reason"] for g in stored[0].grounding] == ["low_support", "number_not_found"]


@pytest.mark.usefixtures("searched")
async def test_a_withheld_sentence_leaves_the_others_shown(stored: list[RagAnswerRow]) -> None:
    answer = f"{FIRST} Interns get a laptop allowance [1]. {SECOND}"

    events = await ask(gateway(answer=answer))

    assert event_types(events)[3:] == [
        "answer.delta",
        "answer.withheld",
        "answer.delta",
        "answer.completed",
    ]
    end = completed(events)
    assert (end.abstained, end.withheld) == (False, 1)
    assert stored[0].answer == f"{FIRST} {SECOND}"


@pytest.mark.parametrize(
    ("refused", "degradation", "reason"),
    [
        (
            lambda: refusing(at_limit(FaultOperation.CHAT, retry_after=90)),
            Degradation.QUOTA_EXHAUSTED,
            "the AI models are at their free limit, try again in 2 minutes",
        ),
        (
            # Waits of 10 seconds or less are waited for twice before the call gives up.
            lambda: refusing(at_limit(FaultOperation.CHAT, retry_after=5), waits=True),
            Degradation.QUOTA_EXHAUSTED,
            "try again in 1 minute",
        ),
        (
            lambda: refusing(user_daily_tokens=1),
            Degradation.BUDGET_EXCEEDED,
            "your AI allowance for today is used up",
        ),
        (
            lambda: refusing(global_daily_tokens=1),
            Degradation.BUDGET_EXCEEDED,
            "today's AI allowance for everyone is used up",
        ),
        (
            lambda: refusing(down(FaultOperation.CHAT), waits=True),
            Degradation.LLM_UNAVAILABLE,
            "the AI service can't be reached",
        ),
        (
            # No fault answers with a broken stream, so the stream itself raises.
            lambda: failing(gateway(), "stream", ModelOutputError("empty")),
            Degradation.LLM_UNAVAILABLE,
            "the AI service can't be reached",
        ),
    ],
    ids=["quota", "short quota", "user budget", "global budget", "out of reach", "bad output"],
)
@pytest.mark.usefixtures("searched")
async def test_a_refusing_chat_model_leaves_the_sources_as_the_answer(
    stored: list[RagAnswerRow],
    refused: Callable[[], Gateway],
    degradation: Degradation,
    reason: str,
) -> None:
    events = await ask(refused())

    assert event_types(events) == ["retrieval", "citation", "citation", "answer.completed"]
    end = completed(events)
    assert (end.abstained, end.degraded) == (False, [degradation])
    assert end.message is not None
    assert end.message.startswith("Vera can't write an answer right now (")
    assert reason in end.message
    assert end.message.endswith("These passages look most relevant:")
    assert [s["n"] for s in stored[0].sources] == [1, 2]


@pytest.mark.usefixtures("searched")
async def test_a_model_cut_off_mid_answer_keeps_what_was_shown(stored: list[RagAnswerRow]) -> None:
    # The fake streams word by word: the first sentence, then two words of the second.
    pieces = len(FIRST.split()) + 2

    events = await ask(failing(gateway(), "stream", QuotaExhausted(30), after=pieces))

    assert event_types(events)[3:] == ["answer.delta", "answer.completed"]
    end = completed(events)
    assert (end.message, end.degraded) == (run.CUT_SHORT_MESSAGE, [Degradation.QUOTA_EXHAUSTED])
    assert stored[0].answer == FIRST


async def test_degradations_of_retrieval_and_grounding_are_reported(
    monkeypatch: pytest.MonkeyPatch, stored: list[RagAnswerRow]
) -> None:
    keyword_only = found(
        EARNED,
        SICK,
        mode=RetrievalMode.KEYWORD_ONLY,
        top=0.5,
        degraded=[Degradation.EMBEDDINGS_UNAVAILABLE, Degradation.RERANKER_UNAVAILABLE],
        reranker_model=None,
    )
    finds(monkeypatch, keyword_only)

    events = await ask(refusing(at_limit(FaultOperation.RERANK)))

    retrieval = events[0]
    assert isinstance(retrieval, RetrievalEvent)
    assert retrieval.degraded == [
        Degradation.EMBEDDINGS_UNAVAILABLE,
        Degradation.RERANKER_UNAVAILABLE,
    ]
    end = completed(events)
    assert end.degraded == [
        Degradation.EMBEDDINGS_UNAVAILABLE,
        Degradation.RERANKER_UNAVAILABLE,
        Degradation.GROUNDING_LEXICAL,
    ]
    assert not end.abstained
    assert [g["method"] for g in stored[0].grounding] == ["lexical", "lexical"]


async def test_a_follow_up_is_rewritten_and_searched_as_rewritten(
    searched: list[str], stored: list[RagAnswerRow]
) -> None:
    earlier = [AskTurn(question="How many days of sick leave do I get?", answer="12 days [1].")]
    rewrite = "Can interns carry forward unused earned leave?"

    events = await ask(gateway(rewrite=rewrite), question="And for interns?", history=earlier)

    assert searched == [rewrite]
    retrieval = events[0]
    assert isinstance(retrieval, RetrievalEvent)
    assert retrieval.rewritten == rewrite
    (row,) = stored
    assert (row.question, row.rewritten_question, row.history_used) == (
        "And for interns?",
        rewrite,
        True,
    )


async def test_a_rewrite_that_changes_nothing_is_not_stored_as_one(
    searched: list[str], stored: list[RagAnswerRow]
) -> None:
    earlier = [AskTurn(question="How many days of sick leave do I get?", answer="12 days [1].")]

    await ask(question="And for interns?", history=earlier)

    assert searched == ["And for interns?"]
    assert (stored[0].rewritten_question, stored[0].history_used) == (None, True)


async def test_a_refused_rewrite_searches_the_question_as_asked_without_a_flag(
    searched: list[str], stored: list[RagAnswerRow]
) -> None:
    earlier = [AskTurn(question="How many days of sick leave do I get?", answer="12 days [1].")]
    # Only the fast tier, which rewrites, is at its limit; the answer still comes.
    rewriter_at_limit = refusing(at_limit(FaultOperation.CHAT, target="fast"))

    events = await ask(rewriter_at_limit, question="And for interns?", history=earlier)

    assert searched == ["And for interns?"]
    assert completed(events).degraded == []
    assert stored[0].history_used is False


@pytest.mark.usefixtures("searched", "stored")
async def test_the_answer_call_carries_the_asks_class_budget_run_and_deadline() -> None:
    calls: list[LLMRequest] = []

    def answer(request: LLMRequest) -> str:
        calls.append(request)
        return "NOT_COVERED"

    events = await ask(gateway(answer=answer), budget_class=BudgetClass.EVAL)

    (call,) = calls
    assert (call.budget_class, call.run_id, call.user_id) == (
        BudgetClass.EVAL,
        completed(events).answer_id,
        ASKER.user_id,
    )
    assert call.deadline == 30.0
    assert call.run_budget is not None
    assert (call.run_budget.max_calls, call.run_budget.max_tokens) == (2, 6000)


@pytest.mark.usefixtures("searched")
async def test_an_unexpected_error_ends_the_stream_with_a_completed_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_: object, **__: object) -> None:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(run, "store_answer", broken)

    events = await ask()

    assert event_types(events)[-1] == "answer.completed"
    end = completed(events)
    assert (end.degraded, end.message, end.abstained) == (
        [Degradation.LLM_UNAVAILABLE],
        run.FAILED_MESSAGE,
        False,
    )
    assert end.seq == len(events)


@pytest.mark.usefixtures("searched", "stored")
async def test_a_missing_recording_is_never_turned_into_a_degraded_answer() -> None:
    replaying = failing(gateway(), "stream", CassetteMiss("chat", "0" * 64, "not recorded"))

    with pytest.raises(CassetteMiss):
        await ask(replaying)


@pytest.mark.usefixtures("searched", "stored")
async def test_the_same_question_replays_the_same_stream() -> None:
    first = await ask(seed=3)
    again = await ask(seed=3)
    other_seed = await ask(seed=4)

    assert again == first
    assert comparable(other_seed) == comparable(first)
    assert [ASK_EVENTS.validate_json(event.model_dump_json()) for event in first] == first


@pytest.mark.usefixtures("searched")
async def test_without_an_asker_nothing_is_stored(stored: list[RagAnswerRow]) -> None:
    events = await ask(context=RequestContext(principal=None, channel=Channel.UI))

    assert completed(events).abstained is False
    assert stored == []


def test_an_event_goes_on_the_wire_with_its_type_and_number() -> None:
    event = AnswerWithheldEvent(
        seq=4,
        ts=datetime(2026, 10, 26, 4, 30, tzinfo=UTC),
        index=1,
        reason=WithheldReason.LOW_SUPPORT,
    )

    wire = server_sent(event)

    assert (wire.event, wire.id) == ("answer.withheld", "4")
    assert wire.raw_data == (
        '{"type":"answer.withheld","seq":4,"ts":"2026-10-26T04:30:00.000Z","index":1,'
        '"reason":"low_support"}'
    )


async def test_the_playground_explains_every_stage_and_the_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    same_section = [
        passage(f"s{n}", f"Sick leave rule {n}.", section_path=("Sick leave",)) for n in range(3)
    ]
    candidates = [
        replace(c, rerank_score=0.9 - n / 10, rrf_score=1 / (61 + n))
        for n, c in enumerate([*same_section, EARNED])
    ]
    candidates[0] = replace(candidates[0], vector_rank=1, vector_distance=0.25)
    candidates[3] = replace(candidates[3], keyword_rank=1, keyword_score=0.4)
    retrieval = Retrieval(
        mode=RetrievalMode.HYBRID_RERANKED,
        candidates=candidates,
        sources=[candidates[0], candidates[1], candidates[3]],
        top_score=0.9,
        embedding_model="fake/hash-384-v1",
        reranker_model="fake/lexical-v1",
        timings_ms={"total": 12},
        capped=[candidates[2].chunk_id],
    )

    async def retrieve(*_: object, **__: object) -> Retrieval:
        return retrieval

    monkeypatch.setattr(service, "retrieve", retrieve)

    explained = await service.search_explain(
        NO_SESSIONS, ASKER, "sick leave", gateway=gateway(), today=ANCHOR
    )

    assert explained.mode is RetrievalMode.HYBRID_RERANKED
    assert [(h.rank, h.score) for h in explained.vector] == [(1, 0.75)]
    assert [(h.rank, h.score) for h in explained.keyword] == [(1, 0.4)]
    assert [h.chunk_id for h in explained.reranked] == [c.chunk_id for c in candidates]
    assert [h.capped for h in explained.reranked] == [False, False, True, False]
    assert [h.chunk_id for h in explained.selected] == [
        candidates[0].chunk_id,
        candidates[1].chunk_id,
        candidates[3].chunk_id,
    ]
    assert explained.abstention.model_dump() == {
        "abstain": False,
        "reason": None,
        "top_score": 0.9,
        "threshold": 0.34,
        "source": ThresholdSource.PROVISIONAL,
    }
    assert (explained.reranker_model, explained.timings_ms) == ("fake/lexical-v1", {"total": 12})
