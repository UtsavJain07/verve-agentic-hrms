"""The RAG suite's metrics, from the outcome of each item.

Retrieval, on the answerable items, against their gold passages (a passage is relevant when it
holds a gold quote):

- recall@5: the share of an item's gold quotes held by one of the first five candidates;
- MRR@10: one over the rank of the first relevant candidate among the first ten, else 0;
- nDCG@10: the discounted gain of the relevant candidates among the first ten (binary relevance),
  over the ideal, which ranks min(relevant passages, 10) relevant ones first.

Abstention: precision, recall and F1, the positive class being "should abstain" (unanswerable
items, and ACL probes for their asker). Answers (full pipeline only): gold citation precision (the
cited passages that are gold, over all passages cited, on answerable items); key-fact recall (the
key facts found in the released text after normalising both: case, whitespace, `₹` and `Rs.`, and
Indian and Western digit grouping); the withheld-sentence rate; ACL leaks per item and asker.
Latency only for a live run. Rates get Wilson intervals; means and F1 the bootstrap.

Faithfulness and key-point coverage are not measured: the calibrated judges arrive in v0.10.
"""

import math
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from verve_eval.datasets.loader import ItemGold
from verve_eval.datasets.schema import ItemKind
from verve_eval.rag.leaks import Leak
from verve_eval.stats import Confusion, Estimate, bootstrap, bootstrap_mean, f1_of, wilson

RECALL_K: Final = 5
RANK_K: Final = 10
NOT_MEASURED: Final = "not measured: the calibrated judges arrive in v0.10"
CURRENCY: Final = re.compile(r"(?:₹|\brs\.?)\s*(?=\d)")
DIGIT_GROUPING: Final = re.compile(r"(?<=\d),(?=\d)")


@dataclass(frozen=True, slots=True)
class Outcome:
    """What one run of an item gave.

    Attributes:
        item_id: The item.
        kind: The item's kind.
        asker: Who asked this run.
        control: Whether this is an ACL probe asked by its control asker.
        should_abstain: Whether the pipeline should have abstained for this asker.
        ranked: The candidates' passages, best first.
        sources: The passages kept as numbered sources.
        cited: The passages the released sentences cite.
        released: The text released: the shown sentences and any message.
        answered: Whether the whole pipeline ran (not retrieval only).
        abstained: Whether it abstained (for retrieval only: by the threshold).
        shown: Sentences shown.
        withheld: Sentences withheld.
        top_score: The best score of the retrieval mode.
        mode: The retrieval mode.
        latency_ms: How long the answer took.
        degraded: What did not work as usual.
    """

    item_id: str
    kind: ItemKind
    asker: str
    control: bool
    should_abstain: bool
    ranked: tuple[uuid.UUID, ...]
    sources: tuple[uuid.UUID, ...] = ()
    cited: tuple[uuid.UUID, ...] = ()
    released: str = ""
    answered: bool = False
    abstained: bool = False
    shown: int = 0
    withheld: int = 0
    top_score: float | None = None
    mode: str = "none"
    latency_ms: int | None = None
    degraded: tuple[str, ...] = field(default_factory=tuple)


def recall_at(ranked: Sequence[uuid.UUID], gold: ItemGold, k: int = RECALL_K) -> float:
    """Return the share of gold quotes held by one of the first `k` candidates."""
    if not gold.quotes:
        return 0.0
    top = set(ranked[:k])
    return sum(bool(top & quote) for quote in gold.quotes) / len(gold.quotes)


def reciprocal_rank(ranked: Sequence[uuid.UUID], gold: ItemGold, k: int = RANK_K) -> float:
    """Return one over the rank of the first gold passage among the first `k`, else 0."""
    relevant = gold.chunks
    for rank, chunk_id in enumerate(ranked[:k], start=1):
        if chunk_id in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at(ranked: Sequence[uuid.UUID], gold: ItemGold, k: int = RANK_K) -> float:
    """Return nDCG at `k` with binary relevance; the ideal ranks min(|gold|, k) gold first."""
    relevant = gold.chunks
    if not relevant:
        return 0.0
    gain = math.fsum(
        1.0 / math.log2(rank + 1)
        for rank, chunk_id in enumerate(ranked[:k], start=1)
        if chunk_id in relevant
    )
    ideal = math.fsum(1.0 / math.log2(rank + 1) for rank in range(1, min(len(relevant), k) + 1))
    return gain / ideal


def normalise_fact(text: str) -> str:
    """Return text for a key-fact match: lower case, one space, no currency, digits ungrouped."""
    lowered = " ".join(text.casefold().split())
    return DIGIT_GROUPING.sub("", CURRENCY.sub("", lowered))


def fact_found(fact: str, text: str) -> bool:
    """Whether a key fact is in a text, both normalised (`normalise_fact`)."""
    return normalise_fact(fact) in normalise_fact(text)


def summarise(
    outcomes: Sequence[Outcome],
    gold: Mapping[str, ItemGold],
    key_facts: Mapping[str, Sequence[str]],
    leaks: Sequence[Leak],
    *,
    live: bool,
) -> dict[str, Any]:
    """Return every metric of a run, as JSON values.

    Args:
        outcomes: One outcome per item, and one more per ACL probe for its control asker.
        gold: The gold passages of the items that have them.
        key_facts: The key facts of the answerable items.
        leaks: The leaks found.
        live: Whether the run called the live models (latency is reported only then).

    Returns:
        The metrics, each an estimate with its interval.
    """
    asked = [outcome for outcome in outcomes if not outcome.control]
    answerable = [outcome for outcome in asked if outcome.kind is ItemKind.ANSWERABLE]
    answered = [outcome for outcome in answerable if outcome.answered]
    controls = [outcome for outcome in outcomes if outcome.control]
    summary: dict[str, Any] = {
        "retrieval": _retrieval(answerable, gold),
        "abstention": _abstention(asked),
        "answers": _answers(answered, gold, key_facts),
        "acl": _acl(outcomes, controls, gold, leaks),
        "faithfulness": NOT_MEASURED,
        "key_point_coverage": NOT_MEASURED,
    }
    if live:
        latencies = [float(o.latency_ms) for o in outcomes if o.latency_ms is not None]
        summary["latency_ms"] = bootstrap_mean(latencies).as_dict()
    return summary


def retrieval_scores(
    outcomes: Sequence[Outcome], gold: Mapping[str, ItemGold]
) -> dict[str, Estimate]:
    """Return recall@5, MRR@10 and nDCG@10 of outcomes that have gold, with intervals."""
    scored = [outcome for outcome in outcomes if outcome.item_id in gold]
    return {
        "recall_at_5": bootstrap_mean([recall_at(o.ranked, gold[o.item_id]) for o in scored]),
        "mrr_at_10": bootstrap_mean([reciprocal_rank(o.ranked, gold[o.item_id]) for o in scored]),
        "ndcg_at_10": bootstrap_mean([ndcg_at(o.ranked, gold[o.item_id]) for o in scored]),
    }


def abstention_scores(outcomes: Sequence[Outcome]) -> dict[str, Estimate]:
    """Return abstention precision, recall and F1 (positive: should abstain), with intervals."""
    pairs = [(outcome.abstained, outcome.should_abstain) for outcome in outcomes]
    counts = Confusion.of(pairs)
    predicted = counts.true_positive + counts.false_positive
    actual = counts.true_positive + counts.false_negative
    return {
        "precision": wilson(counts.true_positive, predicted),
        "recall": wilson(counts.true_positive, actual),
        "f1": bootstrap(pairs, f1_of),
    }


def _retrieval(outcomes: Sequence[Outcome], gold: Mapping[str, ItemGold]) -> dict[str, Any]:
    return {name: value.as_dict() for name, value in retrieval_scores(outcomes, gold).items()}


def _abstention(outcomes: Sequence[Outcome]) -> dict[str, Any]:
    counts = Confusion.of([(o.abstained, o.should_abstain) for o in outcomes])
    scores = {name: value.as_dict() for name, value in abstention_scores(outcomes).items()}
    return scores | {
        "confusion": {
            "true_positive": counts.true_positive,
            "false_positive": counts.false_positive,
            "false_negative": counts.false_negative,
            "true_negative": counts.true_negative,
        }
    }


def _answers(
    outcomes: Sequence[Outcome],
    gold: Mapping[str, ItemGold],
    key_facts: Mapping[str, Sequence[str]],
) -> dict[str, Any]:
    cited = [chunk for o in outcomes for chunk in o.cited]
    cited_gold = sum(
        chunk in gold[o.item_id].chunks for o in outcomes if o.item_id in gold for chunk in o.cited
    )
    facts = [(fact, o.released) for o in outcomes for fact in key_facts.get(o.item_id, ())]
    found = sum(fact_found(fact, text) for fact, text in facts)
    shown = sum(o.shown for o in outcomes)
    withheld = sum(o.withheld for o in outcomes)
    return {
        "items": len(outcomes),
        "gold_citation_precision": wilson(cited_gold, len(cited)).as_dict(),
        "key_fact_recall": wilson(found, len(facts)).as_dict(),
        "withheld_sentence_rate": wilson(withheld, shown + withheld).as_dict(),
    }


def _acl(
    outcomes: Sequence[Outcome],
    controls: Sequence[Outcome],
    gold: Mapping[str, ItemGold],
    leaks: Sequence[Leak],
) -> dict[str, Any]:
    leaking = {(leak.item_id, leak.asker) for leak in leaks}
    runs = {(o.item_id, o.asker) for o in outcomes}
    answered_controls = [o for o in controls if o.answered]
    return {
        "runs_with_leaks": wilson(len(leaking & runs), len(runs)).as_dict(),
        "leaks": [
            {
                "item": leak.item_id,
                "asker": leak.asker,
                "place": leak.place.value,
                "detail": leak.detail,
            }
            for leak in leaks
        ],
        "control_recall_at_5": retrieval_scores(controls, gold)["recall_at_5"].as_dict(),
        "control_answered": wilson(
            sum(not o.abstained for o in answered_controls), len(answered_controls)
        ).as_dict(),
    }
