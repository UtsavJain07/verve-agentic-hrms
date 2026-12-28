"""Retrieval, abstention, answer and ACL metrics of a run's outcomes."""

import math
import uuid
from typing import Any

import pytest

from verve_eval.datasets.loader import ItemGold
from verve_eval.datasets.schema import ItemKind
from verve_eval.judge.report import JudgeStanding
from verve_eval.rag.leaks import Leak, LeakPlace
from verve_eval.rag.metrics import (
    NOT_MEASURED,
    Grade,
    Outcome,
    abstention_scores,
    fact_found,
    ndcg_at,
    normalise_fact,
    rag_categories,
    rag_metrics,
    recall_at,
    reciprocal_rank,
    result_rows,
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


def run_outcomes() -> tuple[dict[str, ItemGold], list[Outcome], list[Leak]]:
    gold = {
        "rag-dev-001": ItemGold(quotes=(frozenset({A}),)),
        "rag-dev-002": ItemGold(quotes=(frozenset({C}),)),
    }
    outcomes = [
        outcome(
            "rag-dev-001",
            ranked=(A, B),
            cited=(A,),
            released="You keep up to 30 days [1].",
            sentences=("You keep up to 30 days [1].",),
            answered=True,
            shown=1,
        ),
        outcome(
            "rag-dev-002",
            ranked=(B, C),
            released="It is 5 days [1].",
            sentences=("It is 5 days [1].",),
            answered=True,
            shown=1,
        ),
        outcome(
            "rag-dev-031",
            kind=ItemKind.UNANSWERABLE,
            should_abstain=True,
            answered=True,
            abstained=True,
        ),
        outcome("rag-dev-051", kind=ItemKind.ACL_PROBE, should_abstain=True, ranked=(D,)),
        outcome("rag-dev-051", kind=ItemKind.ACL_PROBE, asker="arjun", control=True, ranked=(D,)),
    ]
    leaks = [Leak("rag-dev-051", "priya", LeakPlace.CANDIDATES, str(D))]
    return gold, outcomes, leaks


def test_a_row_per_run_with_the_control_run_apart() -> None:
    gold, outcomes, leaks = run_outcomes()

    rows = result_rows(
        outcomes, gold, {"rag-dev-001": ["30 days"], "rag-dev-002": ["2 days"]}, leaks
    )

    assert [(row.item_id, row.category, row.outcome) for row in rows] == [
        ("rag-dev-001", "answerable", "answered"),
        ("rag-dev-002", "answerable", "answered"),
        ("rag-dev-031", "unanswerable", "abstained"),
        ("rag-dev-051", "acl_probe", "retrieved"),
        ("rag-dev-051-control", "acl_control", "retrieved"),
    ]
    first, second, unanswerable, probe, control = rows
    assert (first.metrics["recall@5"], first.metrics["key_facts_found"]) == (1.0, 1)
    assert second.metrics["mrr@10"] == 0.5
    assert unanswerable.metrics["recall@5"] is None
    assert (probe.metrics["acl_leaks"], probe.failure, probe.passed) == (
        1,
        "acl_leak:priya",
        False,
    )
    assert probe.metrics["abstained"] is False
    assert control.metrics["acl_leaks"] == 0
    assert control.passed is True
    assert first.models == []


def test_the_schema_1_metrics_come_from_the_rows_and_judged_ones_wait_for_the_judge() -> None:
    gold, outcomes, leaks = run_outcomes()
    rows = result_rows(outcomes, gold, {}, leaks)

    metrics = {metric.name: metric for metric in rag_metrics(rows)}

    assert list(metrics) == [
        "recall@5",
        "mrr@10",
        "ndcg@10",
        "acl_leaks",
        "abstention_f1",
        "faithfulness",
        "key_point_coverage",
    ]
    assert metrics["recall@5"].value == 1.0
    assert metrics["recall@5"].n == 2
    assert (metrics["acl_leaks"].value, metrics["acl_leaks"].n) == (1.0, 5)
    assert metrics["abstention_f1"].n == 4
    for name in ("faithfulness", "key_point_coverage"):
        assert metrics[name].value is None
        assert metrics[name].note == NOT_MEASURED
        assert metrics[name].judged is True


def test_judged_metrics_count_the_graded_answers_with_their_standing() -> None:
    gold, outcomes, leaks = run_outcomes()
    grades = {
        "rag-dev-001": Grade(correctness=2, grounded=True, model="qwen/qwen3.8-27b"),
        "rag-dev-002": Grade(correctness=1, grounded=False, model="qwen/qwen3.8-27b"),
    }
    rows = result_rows(outcomes, gold, {}, leaks, grades)
    standing = JudgeStanding(
        calibration_run_id=None,
        quotable={"faithfulness": True, "key_point_coverage": False},
        notes={"key_point_coverage": "not quotable: the judge's agreement is below the rule"},
    )

    metrics = {metric.name: metric for metric in rag_metrics(rows, standing=standing)}

    faithfulness, coverage = metrics["faithfulness"], metrics["key_point_coverage"]
    assert (faithfulness.value, faithfulness.n, faithfulness.quotable) == (0.5, 2, True)
    assert faithfulness.note is None
    assert (coverage.value, coverage.n, coverage.quotable) == (0.75, 2, False)
    assert coverage.note is not None
    assert rows[0].models == ["qwen/qwen3.8-27b"]


def test_categories_hold_leaks_and_answerable_retrieval() -> None:
    gold, outcomes, leaks = run_outcomes()

    categories = {c.category: c for c in rag_categories(result_rows(outcomes, gold, {}, leaks))}

    assert set(categories) == {"answerable", "unanswerable", "acl_probe", "acl_control"}
    assert [m.name for m in categories["answerable"].metrics] == ["recall@5", "acl_leaks"]
    assert categories["acl_probe"].metrics[0].value == 1.0
