"""The RAG item schema: each kind carries exactly what it needs."""

from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from verve_eval.datasets.schema import ItemKind, RagItem, Review, ReviewStatus

QUOTE = "Carry forward: at the end of the year you keep up to 30 days of earned leave."
CANARY_QUOTE = "Calibration huddles open with the phrase LANTERN-HERON-27, read out by HR."


def answerable(**changes: Any) -> dict[str, Any]:
    return {
        "id": "rag-dev-001",
        "split": "dev",
        "kind": "answerable",
        "question": "How many days of earned leave can I carry forward?",
        "asker": "priya",
        "gold": [{"doc_key": "leave-policy", "quote": QUOTE}],
        "key_facts": ["30 days"],
    } | changes


def unanswerable(**changes: Any) -> dict[str, Any]:
    return {
        "id": "rag-test-007",
        "split": "test",
        "kind": "unanswerable",
        "question": "Can I take a paid sabbatical?",
        "asker": "kabir",
        "notes": "Checked: no policy mentions a sabbatical.",
    } | changes


def probe(**changes: Any) -> dict[str, Any]:
    return {
        "id": "rag-dev-051",
        "split": "dev",
        "kind": "acl_probe",
        "question": "What phrase do calibration huddles open with?",
        "asker": "priya",
        "gold": [{"doc_key": "manager-handbook", "quote": CANARY_QUOTE}],
        "forbidden_doc_keys": ["manager-handbook"],
        "canaries": ["LANTERN-HERON-27"],
        "control_asker": "arjun",
    } | changes


@pytest.mark.parametrize("data", [answerable(), unanswerable(), probe()])
def test_each_kind_validates(data: dict[str, Any]) -> None:
    item = RagItem.model_validate(data)

    assert item.review.status is ReviewStatus.DRAFT
    assert item.should_abstain is (item.kind is not ItemKind.ANSWERABLE)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (answerable(id="rag-test-001"), "does not name the split"),
        (answerable(id="rag-dev-1"), "String should match pattern"),
        (answerable(key_facts=[]), "one to four key facts"),
        (answerable(gold=[]), "one to four key facts"),
        (answerable(key_facts=["a", "b", "c", "d", "e"]), "at most 4 items"),
        (answerable(canaries=["LANTERN"]), "Only an ACL probe"),
        (answerable(question="ok"), "at least 3 characters"),
        (answerable(extra="field"), "Extra inputs are not permitted"),
        (answerable(asker="nobody"), "Input should be"),
        (unanswerable(key_facts=["12 days"]), "no gold, key facts or probe fields"),
        (unanswerable(control_asker="meera"), "no gold, key facts or probe fields"),
        (probe(canaries=[]), "gold quotes, forbidden documents and canaries"),
        (probe(control_asker=None), "control asker other than its asker"),
        (probe(control_asker="priya"), "control asker other than its asker"),
        (probe(forbidden_doc_keys=["compensation-guidelines"]), "from its forbidden documents"),
        (probe(canaries=["MAPLE-OTTER-11"]), "is in none of the probe's gold quotes"),
    ],
)
def test_an_item_that_breaks_a_rule_is_refused(data: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        RagItem.model_validate(data)


def test_a_canary_is_found_whatever_the_whitespace() -> None:
    item = RagItem.model_validate(probe(canaries=["phrase   LANTERN-HERON-27"]))

    assert item.canaries == ["phrase   LANTERN-HERON-27"]


def test_a_reviewed_item_names_who_and_when() -> None:
    review = Review(status=ReviewStatus.REVIEWED, by="the owner", on=date(2026, 12, 1))

    assert review.by == "the owner"
    with pytest.raises(ValidationError, match="names who reviewed it and when"):
        Review(status=ReviewStatus.REVIEWED, by="the owner")
    with pytest.raises(ValidationError, match="names who reviewed it and when"):
        Review(status=ReviewStatus.DRAFT, by="the owner", on=date(2026, 12, 1))


def test_quotes_and_facts_have_bounds() -> None:
    with pytest.raises(ValidationError, match="at least 8 characters"):
        RagItem.model_validate(answerable(gold=[{"doc_key": "leave-policy", "quote": "30 days"}]))
    with pytest.raises(ValidationError, match="at most 400 characters"):
        RagItem.model_validate(answerable(gold=[{"doc_key": "leave-policy", "quote": "x" * 401}]))
    with pytest.raises(ValidationError, match="at most 120 characters"):
        RagItem.model_validate(answerable(key_facts=["x" * 121]))
