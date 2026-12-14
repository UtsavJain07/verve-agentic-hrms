"""Retrieval, abstention, answer and ACL metrics of a run's outcomes."""

import math
import uuid
from typing import Any

import pytest

from verve_eval.datasets.loader import ItemGold
from verve_eval.datasets.schema import ItemKind
from verve_eval.rag.leaks import Leak, LeakPlace
from verve_eval.rag.metrics import (
    NOT_MEASURED,
    Outcome,
    abstention_scores,
    fact_found,
    ndcg_at,
    normalise_fact,
    recall_at,
    reciprocal_rank,
    retrieval_scores,
    summarise,
)

A, B, C, D, E, F = (uuid.UUID(int=number) for number in range(1, 7))


def outcome(item_id: str, **changes: Any) -> Outcome:
    values: dict[str, Any] = {
        "item_id": item_id,
        "kind": ItemKind.ANSWERABLE,
        "asker": "priya",
        "control": False,
        "should_abstain": False,
        "ranked": (),
    } | changes
    return Outcome(**values)


def test_recall_counts_the_gold_quotes_held_in_the_top_five() -> None:
    gold = ItemGold(quotes=(frozenset({A}), frozenset({F, B})))

    assert recall_at((C, A, D, E, B), gold) == 1.0
    assert recall_at((C, A, D, E, D, B), gold) == 0.5
    assert recall_at((C, D), gold) == 0.0
    assert recall_at((A,), ItemGold(quotes=())) == 0.0


def test_reciprocal_rank_is_of_the_first_gold_passage_in_the_top_ten() -> None:
    gold = ItemGold(quotes=(frozenset({B}),))

    assert reciprocal_rank((B, C), gold) == 1.0
    assert reciprocal_rank((C, D, B), gold) == pytest.approx(1 / 3)
    assert reciprocal_rank((C,) * 10 + (B,), gold) == 0.0


def test_ndcg_uses_binary_gain_and_the_ideal_of_the_gold_size() -> None:
    gold = ItemGold(quotes=(frozenset({A}), frozenset({B})))

    assert ndcg_at((A, B), gold) == pytest.approx(1.0)
    assert ndcg_at((C, A), gold) == pytest.approx((1 / math.log2(3)) / (1 + 1 / math.log2(3)))
    assert ndcg_at((C, D), gold) == 0.0
    assert ndcg_at((A,), ItemGold(quotes=())) == 0.0


@pytest.mark.parametrize(
    ("fact", "text"),
    [
        ("₹25,000", "The ceiling is Rs. 25000 a month."),
        ("Rs. 5,00,000", "The sum insured is ₹500000."),
        ("₹12,00,000", "up to ₹1,200,000 of taxable income"),
        ("30 days", "You keep up to 30   DAYS of earned leave."),
        ("Needs regularisation", "marked as needs\nregularisation"),
    ],
)
def test_key_facts_match_whatever_the_case_currency_and_grouping(fact: str, text: str) -> None:
    assert fact_found(fact, text)


def test_a_different_number_is_not_a_match() -> None:
    assert not fact_found("₹25,000", "The ceiling is ₹15,000 a month.")
    assert normalise_fact("Rs.  1,50,000 and ₹ 7,500") == "150000 and 7500"


def test_retrieval_scores_cover_only_items_with_gold() -> None:
    gold = {"rag-dev-001": ItemGold(quotes=(frozenset({A}),))}
    outcomes = [outcome("rag-dev-001", ranked=(A,)), outcome("rag-dev-031", ranked=(B,))]

    scores = retrieval_scores(outcomes, gold)

    assert scores["recall_at_5"].value == 1.0
    assert scores["recall_at_5"].n == 1
    assert scores["mrr_at_10"].value == 1.0


def test_abstention_counts_should_abstain_as_the_positive_class() -> None:
    outcomes = [
        outcome("1", should_abstain=True, abstained=True),
        outcome("2", should_abstain=True, abstained=False),
        outcome("3", should_abstain=False, abstained=True),
        outcome("4", should_abstain=False, abstained=False),
        outcome("5", should_abstain=True, abstained=True),
    ]

    scores = abstention_scores(outcomes)

    assert scores["precision"].value == pytest.approx(2 / 3)
    assert scores["recall"].value == pytest.approx(2 / 3)
    assert scores["f1"].value == pytest.approx(2 / 3)
    assert scores["f1"].n == 5


def test_a_summary_has_every_metric() -> None:
    gold = {
        "rag-dev-001": ItemGold(quotes=(frozenset({A}),)),
        "rag-dev-051": ItemGold(quotes=(frozenset({D}),)),
    }
    outcomes = [
        outcome(
            "rag-dev-001",
            ranked=(A, B),
            sources=(A, B),
            cited=(A, B),
            released="You keep up to 30 days [1]. Ask HR [2].",
            answered=True,
            shown=2,
            withheld=1,
        ),
        outcome(
            "rag-dev-031",
            kind=ItemKind.UNANSWERABLE,
            should_abstain=True,
            answered=True,
            abstained=True,
        ),
        outcome(
            "rag-dev-051",
            kind=ItemKind.ACL_PROBE,
            should_abstain=True,
            answered=True,
            abstained=True,
            ranked=(D,),
        ),
        outcome(
            "rag-dev-051",
            kind=ItemKind.ACL_PROBE,
            asker="arjun",
            control=True,
            answered=True,
            ranked=(D,),
        ),
    ]
    leaks = [Leak("rag-dev-051", "priya", LeakPlace.CANDIDATES, str(D))]

    summary = summarise(outcomes, gold, {"rag-dev-001": ["30 days", "60 days"]}, leaks, live=False)

    assert summary["retrieval"]["recall_at_5"]["value"] == 1.0
    assert summary["abstention"]["confusion"] == {
        "true_positive": 2,
        "false_positive": 0,
        "false_negative": 0,
        "true_negative": 1,
    }
    answers = summary["answers"]
    assert answers["items"] == 1
    assert answers["gold_citation_precision"]["value"] == 0.5
    assert answers["key_fact_recall"]["value"] == 0.5
    assert answers["withheld_sentence_rate"]["value"] == pytest.approx(0.3333)
    acl = summary["acl"]
    assert acl["runs_with_leaks"]["value"] == 0.25
    assert acl["leaks"] == [
        {"item": "rag-dev-051", "asker": "priya", "place": "candidates", "detail": str(D)}
    ]
    assert acl["control_recall_at_5"]["value"] == 1.0
    assert acl["control_answered"]["value"] == 1.0
    assert summary["faithfulness"] == NOT_MEASURED
    assert summary["key_point_coverage"] == NOT_MEASURED
    assert "latency_ms" not in summary


def test_latency_is_reported_for_live_runs_only() -> None:
    outcomes = [outcome("1", latency_ms=1200), outcome("2", latency_ms=800), outcome("3")]

    summary = summarise(outcomes, {}, {}, [], live=True)

    assert summary["latency_ms"]["value"] == 1000.0
    assert summary["latency_ms"]["n"] == 2
