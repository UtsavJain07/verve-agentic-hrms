"""Retrieval's pure parts: the keyword query, fusion, reranking, the section cap and the modes."""

import uuid
from typing import Final

import pytest

from testkit.ai import ManualTicker, fake_gateway
from testkit.rag import at_limit, down, failing, passage
from verve.ai.llm import BudgetClass, CallContext, CassetteMiss, Gateway, Purpose
from verve.ai.llm.faults import Fault, FaultOperation
from verve.ai.rag import retrieval
from verve.ai.rag.fusion import Fused, by_rerank_score, fuse, select
from verve.ai.rag.keyword import keyword_query
from verve.ai.rag.retrieval import (
    DEFAULT_CONFIG,
    RetrievalConfig,
    passed_over,
    top_score,
    vector_literal,
)
from verve.ai.rag.schemas import Degradation, RetrievalMode

CALL: Final = CallContext(purpose=Purpose.RETRIEVE, budget_class=BudgetClass.INTERACTIVE)
IDS: Final = [uuid.UUID(int=n) for n in range(10)]


def test_the_keyword_query_joins_the_questions_words_with_or() -> None:
    assert keyword_query("Can I carry forward unused sick leave?") == (
        "can | i | carry | forward | unused | sick | leave"
    )
    assert keyword_query("Leave, leave and LEAVE!") == "leave | and"
    assert keyword_query("?!") is None
    assert keyword_query("") is None


def test_the_keyword_query_never_passes_an_operator_through() -> None:
    query = keyword_query("sick & !leave | (carry:*) <-> forward's_days")

    assert query == "sick | leave | carry | forward | s | days"


def test_a_long_question_keeps_its_sixteen_longest_words_in_its_own_order() -> None:
    words = [f"w{'x' * n}" for n in range(20)]

    query = keyword_query(" ".join(words))

    assert query is not None
    assert query.split(" | ") == words[4:]


def test_rrf_sums_the_reciprocal_ranks_with_k_60() -> None:
    a, b, c = IDS[1], IDS[2], IDS[3]

    fused = fuse([[a, b], [b, c]], 60)

    assert [item.chunk_id for item in fused] == [b, a, c]
    assert fused[0].score == pytest.approx(1 / 62 + 1 / 61)
    assert fused[1] == Fused(a, 1 / 61, 1)
    assert fused[2].score == pytest.approx(1 / 62)


def test_rrf_ties_go_to_the_better_single_rank_then_the_chunk_id() -> None:
    # `late` is 64th in both rankings: 2 / 124 is exactly 1 / 62, the score of 2nd in one.
    fillers = [uuid.UUID(int=1000 + n) for n in range(123)]
    early, late = uuid.UUID(int=999_999), uuid.UUID(int=1)
    tied_first, tied_second = IDS[5], IDS[4]

    first = [tied_first, early, *fillers[:61], late]
    second = [tied_second, *fillers[61:], late]
    fused = fuse([first, second], 60)
    order = [item.chunk_id for item in fused]
    scores = {item.chunk_id: item.score for item in fused}

    assert scores[early] == scores[late] == 1 / 62
    assert order.index(early) < order.index(late)
    # Each of these is first in one ranking: the lower chunk id goes first.
    assert order[:2] == [tied_second, tied_first]


def test_equal_rank_sets_score_equally_whatever_the_order_of_the_rankings() -> None:
    a, b = IDS[1], IDS[2]

    one = fuse([[a, b], [b, a]], 60)
    other = fuse([[b, a], [a, b]], 60)

    assert one == other
    assert one[0].score == one[1].score
    assert [item.chunk_id for item in one] == [a, b]


def test_the_reranker_reorders_and_equal_scores_keep_the_fused_order() -> None:
    assert by_rerank_score([0.2, 0.9, 0.2, 0.5]) == [1, 3, 0, 2]


def test_the_selection_keeps_at_most_two_passages_of_one_section() -> None:
    items = [("a", 1), ("a", 2), ("a", 3), ("b", 4), ("a", 5), ("c", 6), ("d", 7), ("e", 8)]

    kept = select(items, lambda item: item[0], limit=5, per_section=2)

    assert kept == [("a", 1), ("a", 2), ("b", 4), ("c", 6), ("d", 7)]


def test_the_section_is_the_version_and_the_section_path() -> None:
    same = [passage(f"p{n}", "Text.", section_path=("Leave", "Carry forward")) for n in range(3)]
    other_version = passage(
        "v1", "Text.", version_number=1, section_path=("Leave", "Carry forward")
    )
    other_path = passage("p9", "Text.", section_path=("Leave", "Encashment"))

    kept = select([*same, other_version, other_path], lambda c: c.section, limit=5, per_section=2)

    assert kept == [same[0], same[1], other_version, other_path]
    assert passed_over([*same, other_version, other_path], kept, 5) == [same[2].chunk_id]


def test_passages_after_the_last_source_were_never_walked() -> None:
    candidates = [passage(f"p{n}", "Text.", section_path=(str(n),)) for n in range(7)]

    assert passed_over(candidates, candidates[:5], 5) == []
    assert passed_over(candidates, [], 5) == []


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (RetrievalMode.HYBRID_RERANKED, 0.9),
        (RetrievalMode.KEYWORD_RERANKED, 0.9),
        (RetrievalMode.HYBRID_FUSED, 0.03),
        (RetrievalMode.KEYWORD_ONLY, 0.4),
        (RetrievalMode.NONE, None),
    ],
)
def test_the_top_score_is_the_modes_own_best(mode: RetrievalMode, expected: float | None) -> None:
    candidates = [
        passage("a", "A.", rerank_score=0.2, rrf_score=0.03, keyword_score=0.1),
        passage("b", "B.", rerank_score=0.9, rrf_score=0.02, keyword_score=0.4),
    ]

    assert top_score(mode, candidates) == expected


@pytest.mark.parametrize(
    ("found", "had_vector", "reranked", "mode"),
    [
        (True, True, True, RetrievalMode.HYBRID_RERANKED),
        (True, True, False, RetrievalMode.HYBRID_FUSED),
        (True, False, True, RetrievalMode.KEYWORD_RERANKED),
        (True, False, False, RetrievalMode.KEYWORD_ONLY),
        (False, True, True, RetrievalMode.NONE),
    ],
)
def test_the_mode_names_what_ran(
    found: bool, had_vector: bool, reranked: bool, mode: RetrievalMode
) -> None:
    assert retrieval._mode(found=found, had_vector=had_vector, reranked=reranked) is mode


def test_fusion_keeps_one_candidate_per_passage_with_both_stages_numbers() -> None:
    both = passage("both", "Carry forward.")
    vectors = [
        passage("v", "Vector only.", vector_rank=1, vector_distance=0.1),
        passage("both", "Carry forward.", vector_rank=2, vector_distance=0.2),
    ]
    keywords = [passage("both", "Carry forward.", keyword_rank=1, keyword_score=0.5)]

    fused = retrieval._fused(vectors, keywords, DEFAULT_CONFIG)

    assert [c.chunk_id for c in fused] == [both.chunk_id, vectors[0].chunk_id]
    assert (fused[0].vector_rank, fused[0].keyword_rank, fused[0].keyword_score) == (2, 1, 0.5)
    assert fused[0].rrf_score == pytest.approx(1 / 62 + 1 / 61)


async def test_the_reranker_scores_the_top_twenty_and_reorders_them() -> None:
    fused = [
        passage(f"p{n}", "Sick leave can be carried forward." if n == 3 else "Holidays.")
        for n in range(25)
    ]

    ranked, model, degraded = await retrieval._reranked(
        "carry forward sick leave", fused, fake_gateway(), CALL, DEFAULT_CONFIG
    )

    assert (model, degraded) == ("fake/lexical-v1", None)
    assert len(ranked) == DEFAULT_CONFIG.rerank_k
    assert ranked[0].chunk_id == fused[3].chunk_id
    assert ranked[0].rerank_score == pytest.approx(1.0)
    # The others score alike and keep the fused order.
    assert [c.chunk_id for c in ranked[1:]] == [c.chunk_id for c in fused[:20] if c != fused[3]]


@pytest.mark.parametrize(
    "fault",
    [at_limit(FaultOperation.RERANK), down(FaultOperation.RERANK)],
    ids=["at its limit", "out of reach"],
)
async def test_a_refusing_reranker_keeps_the_fused_order(fault: Fault) -> None:
    # The ticker passes the retries' waits in virtual time.
    gateway = Gateway.fake(faults=[fault], ticker=ManualTicker())

    ranked, model, degraded = await retrieval._reranked(
        "sick leave", [passage("a", "Sick leave.")], gateway, CALL, DEFAULT_CONFIG
    )

    assert (ranked, model, degraded) == ([], None, Degradation.RERANKER_UNAVAILABLE)


async def test_a_missing_recording_is_never_mistaken_for_an_outage() -> None:
    gateway = failing(fake_gateway(), "rerank", CassetteMiss("rerank", "0" * 64, "not recorded"))

    with pytest.raises(CassetteMiss):
        await retrieval._reranked("sick leave", [passage("a", "x")], gateway, CALL, DEFAULT_CONFIG)


async def test_reranking_switched_off_for_an_ablation_is_no_degradation() -> None:
    config = RetrievalConfig(use_rerank=False)

    result = await retrieval._reranked(
        "sick leave", [passage("a", "Sick leave.")], fake_gateway(), CALL, config
    )

    assert result == ([], None, None)


def test_a_vector_is_passed_in_pgvectors_text_form() -> None:
    assert vector_literal([0.25, -0.5, 1]) == "[0.25,-0.5,1.0]"


def test_the_default_configuration_is_the_contracts() -> None:
    assert RetrievalConfig() == DEFAULT_CONFIG
    assert (DEFAULT_CONFIG.vector_k, DEFAULT_CONFIG.keyword_k, DEFAULT_CONFIG.rrf_k) == (30, 30, 60)
    assert (DEFAULT_CONFIG.rerank_k, DEFAULT_CONFIG.final_k, DEFAULT_CONFIG.per_section) == (
        20,
        5,
        2,
    )
    assert (DEFAULT_CONFIG.ef_search, DEFAULT_CONFIG.iterative_scan) == (100, True)
