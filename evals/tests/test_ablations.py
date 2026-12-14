"""The header ablation's own retrieval: its keyword query, its fusion and its cosine."""

import math
import uuid

import pytest

from verve.ai.rag.retrieval import DEFAULT_CONFIG
from verve_eval.rag.ablations import (
    ABLATIONS,
    QUERY_WORDS_MAX,
    WITHOUT_HEADER,
    cosine,
    fuse,
    keyword_terms,
)

FIRST, SECOND, THIRD = (uuid.UUID(int=number) for number in (1, 2, 3))


def test_the_keyword_query_joins_the_question_words() -> None:
    terms = keyword_terms("Can I carry forward unused sick leave?")

    assert terms == "can | i | carry | forward | unused | sick | leave"


def test_the_keyword_query_drops_repeats_and_folds_case() -> None:
    assert keyword_terms("Leave, LEAVE and leave policy") == "leave | and | policy"


def test_the_keyword_query_keeps_at_most_sixteen_words() -> None:
    question = " ".join(f"word{number}" for number in range(30))

    terms = keyword_terms(question)

    assert terms is not None
    assert terms.split(" | ") == [f"word{number}" for number in range(QUERY_WORDS_MAX)]


@pytest.mark.parametrize("question", ["", "?!", "  - "])
def test_a_question_without_words_has_no_keyword_query(question: str) -> None:
    assert keyword_terms(question) is None


def test_fusion_ranks_by_reciprocal_rank() -> None:
    fused = fuse([[THIRD, FIRST, SECOND], [FIRST, SECOND]], k=60)

    assert fused == [FIRST, SECOND, THIRD]


def test_fusion_ties_go_to_the_better_single_rank_then_the_id() -> None:
    # FIRST and SECOND each rank 1 in one list and 2 in the other: the id decides.
    assert fuse([[SECOND, FIRST], [FIRST, SECOND]], k=60) == [FIRST, SECOND]
    # With k 0, all three score 1: FIRST ranks 2 twice, so it comes after the two ranked 1.
    assert fuse([[THIRD, FIRST], [SECOND, FIRST]], k=0) == [SECOND, THIRD, FIRST]


def test_fusion_of_nothing_is_empty() -> None:
    assert fuse([], k=60) == []
    assert fuse([[], []], k=60) == []


def test_cosine_of_vectors() -> None:
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine([1.0, 2.0], [2.0, 4.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)
    assert cosine([1.0, 1.0], [1.0, 0.0]) == pytest.approx(1 / math.sqrt(2))


def test_cosine_with_a_zero_vector_is_zero() -> None:
    assert cosine([0.0, 0.0], [1.0, 2.0]) == 0.0


def test_cosine_needs_vectors_of_one_length() -> None:
    with pytest.raises(ValueError, match="longer"):
        cosine([1.0], [1.0, 2.0])


def test_the_rows_switch_stages_off() -> None:
    assert ABLATIONS["rrf_rerank"] == DEFAULT_CONFIG
    assert not ABLATIONS["fts_only"].use_vector
    assert not ABLATIONS["fts_only"].use_rerank
    assert not ABLATIONS["vector_only"].use_keyword
    assert not ABLATIONS["vector_only"].use_rerank
    assert not ABLATIONS["rrf"].use_rerank
    assert WITHOUT_HEADER not in ABLATIONS
