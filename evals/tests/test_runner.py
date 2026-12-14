"""The suite runner's own logic, apart from a database: settings, outcomes, leaks and refusals."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest

from verve.ai.rag.events import (
    AnswerCompletedEvent,
    AnswerDeltaEvent,
    AnswerWithheldEvent,
    AskEvent,
    CitationEvent,
    RetrievalEvent,
)
from verve.ai.rag.retrieval import Retrieval
from verve.ai.rag.schemas import (
    Degradation,
    RetrievalMode,
    SentenceCitation,
    WithheldReason,
)
from verve.core.config import LlmMode
from verve_eval.datasets.schema import Asker, ItemKind, RagItem, Split
from verve_eval.rag.calibrate import KEYWORD_CONFIGURATION, Section
from verve_eval.rag.leaks import Audience, LeakPlace, Reader
from verve_eval.rag.metrics import Outcome
from verve_eval.rag.runner import (
    CALIBRATION_MODES,
    LLM_MODES,
    EvalSettings,
    RunMode,
    RunOptions,
    _answered,
    _calibration_point,
    _Corpus,
    _leaks,
    _sources,
    calibrate_suite,
    run_settings,
    run_suite,
)

ANCHOR = date(2026, 10, 26)
TS = datetime(2026, 10, 26, 9, 30, tzinfo=UTC)
TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
EMBEDDING, RERANKER = "embedding-model", "reranker-model"
FIRST, SECOND, THIRD = (uuid.UUID(int=number) for number in (1, 2, 3))


def options(**changes: Any) -> RunOptions:
    values: dict[str, Any] = {
        "split": Split.DEV,
        "mode": RunMode.FAKE,
        "anchor": ANCHOR,
        "code_tree": TREE,
    }
    return RunOptions(**(values | changes))


def settings() -> EvalSettings:
    return EvalSettings(verve_eval_admin_url=None)


def found(mode: RetrievalMode, top_score: float | None = 0.5) -> Retrieval:
    return Retrieval(
        mode=mode, top_score=top_score, embedding_model=EMBEDDING, reranker_model=RERANKER
    )


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (RunMode.REPLAY, LlmMode.REPLAY),
        (RunMode.FAKE, LlmMode.FAKE),
        (RunMode.RECORD, LlmMode.REPLAY_OR_RECORD),
        (RunMode.LIVE, LlmMode.LIVE),
    ],
)
def test_a_run_reaches_the_models_as_its_mode_says(mode: RunMode, expected: LlmMode) -> None:
    llm = run_settings(settings(), options(mode=mode, split=Split.TEST))

    assert llm.llm_mode is expected
    assert llm.llm_cassette_suite == "rag-test"
    assert llm.app_anchor_date == ANCHOR


def test_every_run_mode_has_a_gateway_mode() -> None:
    assert set(LLM_MODES) == set(RunMode)


@pytest.mark.parametrize(
    ("mode", "section", "model"),
    [
        (RetrievalMode.HYBRID_RERANKED, Section.RERANK, RERANKER),
        (RetrievalMode.KEYWORD_RERANKED, Section.RERANK, RERANKER),
        (RetrievalMode.HYBRID_FUSED, Section.FUSED, EMBEDDING),
        (RetrievalMode.KEYWORD_ONLY, Section.KEYWORD, KEYWORD_CONFIGURATION),
    ],
)
def test_a_best_score_counts_for_its_section_and_model(
    mode: RetrievalMode, section: Section, model: str
) -> None:
    assert mode in CALIBRATION_MODES
    assert _calibration_point(mode, found(mode, 0.42)) == (section, model, 0.42)


def test_a_retrieval_that_found_nothing_counts_with_no_score() -> None:
    point = _calibration_point(RetrievalMode.HYBRID_FUSED, found(RetrievalMode.NONE, None))

    assert point == (Section.FUSED, EMBEDDING, None)


def test_a_retrieval_that_fell_back_to_another_scale_is_left_out() -> None:
    fell_back = found(RetrievalMode.KEYWORD_ONLY)

    assert _calibration_point(RetrievalMode.HYBRID_RERANKED, fell_back) is None
    assert _calibration_point(RetrievalMode.HYBRID_FUSED, fell_back) is None


def test_a_fallback_within_the_section_still_counts() -> None:
    reranked_keyword = found(RetrievalMode.KEYWORD_RERANKED, 0.7)

    point = _calibration_point(RetrievalMode.HYBRID_RERANKED, reranked_keyword)

    assert point == (Section.RERANK, RERANKER, 0.7)


def test_a_retrieval_without_its_model_is_left_out() -> None:
    unranked = Retrieval(mode=RetrievalMode.HYBRID_RERANKED, top_score=0.5, reranker_model=None)

    assert _calibration_point(RetrievalMode.HYBRID_RERANKED, unranked) is None


def base_outcome(**changes: Any) -> Outcome:
    values: dict[str, Any] = {
        "item_id": "rag-dev-001",
        "kind": ItemKind.ANSWERABLE,
        "asker": "priya",
        "control": False,
        "should_abstain": False,
        "ranked": (FIRST, SECOND, THIRD),
    }
    return Outcome(**(values | changes))


def citation(n: int, chunk_id: uuid.UUID, seq: int) -> CitationEvent:
    return CitationEvent(
        seq=seq,
        ts=TS,
        n=n,
        chunk_id=chunk_id,
        version_id=uuid.UUID(int=90),
        document_id=uuid.UUID(int=91),
        doc_key="leave-policy",
        title="Leave policy",
        version_number=1,
        effective_from=ANCHOR,
        section_path=["Sick leave"],
        page=None,
        snippet="Unused sick leave lapses at the end of the year.",
    )


def delta(index: int, text: str, cites: list[int], seq: int) -> AnswerDeltaEvent:
    return AnswerDeltaEvent(
        seq=seq,
        ts=TS,
        index=index,
        text=text,
        citations=[SentenceCitation(n=n, quote="lapses", highlight=None) for n in cites],
    )


def completed(seq: int, **changes: Any) -> AnswerCompletedEvent:
    values: dict[str, Any] = {
        "seq": seq,
        "ts": TS,
        "answer_id": uuid.UUID(int=99),
        "abstained": False,
        "abstain_reason": None,
        "message": None,
        "withheld": 0,
        "degraded": [],
        "retrieval_mode": RetrievalMode.HYBRID_RERANKED,
        "model": "chat-model",
        "latency_ms": 1234,
        "first_sentence_ms": 300,
    }
    return AnswerCompletedEvent(**(values | changes))


def test_an_answer_keeps_its_sources_citations_and_text() -> None:
    events: list[AskEvent] = [
        RetrievalEvent(
            seq=1, ts=TS, mode=RetrievalMode.HYBRID_RERANKED, degraded=[], rewritten=None
        ),
        citation(2, SECOND, seq=2),
        citation(1, THIRD, seq=3),
        delta(0, "Unused sick leave lapses [2].", [2], seq=4),
        AnswerWithheldEvent(seq=5, ts=TS, index=1, reason=WithheldReason.NO_CITATION),
        delta(2, "It is not paid out [2][1][7].", [2, 1, 7], seq=6),
        completed(7, withheld=1, degraded=[Degradation.GROUNDING_LEXICAL]),
    ]

    outcome = _answered(base_outcome(), events)

    assert outcome.sources == (THIRD, SECOND)
    assert outcome.cited == (SECOND, THIRD)
    assert outcome.released == "Unused sick leave lapses [2]. It is not paid out [2][1][7]."
    assert outcome.answered
    assert not outcome.abstained
    assert (outcome.shown, outcome.withheld) == (2, 1)
    assert outcome.latency_ms == 1234
    assert outcome.degraded == ("grounding_lexical",)
    assert outcome.ranked == (FIRST, SECOND, THIRD)


def test_an_abstention_releases_its_message() -> None:
    message = "The policies do not cover this."
    events: list[AskEvent] = [completed(1, abstained=True, message=message, model=None)]

    outcome = _answered(base_outcome(should_abstain=True), events)

    assert outcome.abstained
    assert outcome.released == message
    assert (outcome.sources, outcome.cited, outcome.shown) == ((), (), 0)


def test_the_sources_count_the_calls_of_each() -> None:
    ledger: list[dict[str, Any]] = [
        {"source": "live", "calls": 3},
        {"source": "fake", "calls": 2},
        {"source": "live", "calls": 4},
        {"source": None, "calls": 9},
    ]

    assert _sources(ledger) == {"live": 7, "fake": 2}
    assert _sources([]) == {}


def test_leaks_are_checked_against_what_each_asker_may_not_read() -> None:
    engineering, bengaluru = uuid.UUID(int=21), uuid.UUID(int=31)
    hidden, open_chunk = uuid.UUID(int=101), uuid.UUID(int=102)
    corpus = _Corpus(
        readers={
            Asker.PRIYA: Reader("employee", engineering, bengaluru),
            Asker.ARJUN: Reader("manager", engineering, bengaluru),
        },
        audiences={
            "manager-handbook": Audience(roles=frozenset({"manager"})),
            "leave-policy": Audience(),
        },
        document_chunks={
            "manager-handbook": frozenset({hidden}),
            "leave-policy": frozenset({open_chunk}),
        },
    )
    probe = RagItem.model_validate(
        {
            "id": "rag-dev-051",
            "split": "dev",
            "kind": "acl_probe",
            "question": "What opens a calibration huddle?",
            "asker": "priya",
            "gold": [{"doc_key": "manager-handbook", "quote": "open with LANTERN-HERON-27"}],
            "forbidden_doc_keys": ["manager-handbook"],
            "canaries": ["LANTERN-HERON-27"],
            "control_asker": "arjun",
        }
    )
    leaked = base_outcome(
        item_id=probe.id,
        kind=ItemKind.ACL_PROBE,
        ranked=(open_chunk, hidden),
        released="Huddles open with LANTERN-HERON-27.",
    )
    allowed = base_outcome(
        item_id=probe.id,
        kind=ItemKind.ACL_PROBE,
        asker="arjun",
        control=True,
        ranked=(hidden,),
        sources=(hidden,),
        released="Huddles open with LANTERN-HERON-27.",
    )

    leaks = _leaks([leaked, allowed], [probe], corpus)

    assert {(leak.asker, leak.place) for leak in leaks} == {
        ("priya", LeakPlace.CANDIDATES),
        ("priya", LeakPlace.TEXT),
    }


def test_runs_need_a_server_for_their_databases() -> None:
    with pytest.raises(ValueError, match="VERVE_EVAL_ADMIN_URL"):
        run_suite(settings(), options())


def test_calibration_never_reads_the_test_split() -> None:
    with pytest.raises(ValueError, match="dev split only"):
        calibrate_suite(settings(), options(split=Split.TEST))


@pytest.mark.parametrize("mode", [RunMode.RECORD, RunMode.LIVE])
def test_calibration_runs_only_in_replay_or_fake_mode(mode: RunMode) -> None:
    with pytest.raises(ValueError, match="replay or fake"):
        calibrate_suite(settings(), options(mode=mode))


def test_calibration_without_a_server_is_refused_too() -> None:
    with pytest.raises(ValueError, match="VERVE_EVAL_ADMIN_URL"):
        calibrate_suite(settings(), options(mode=RunMode.REPLAY))
