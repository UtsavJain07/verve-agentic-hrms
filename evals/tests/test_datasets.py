"""The committed RAG splits hold together with the policy library, the registry and each other.

Each gold quote must be found on one line of its document's current source, outside a table or
heading, as the parsed passages keep it; each canary only in its restricted document; each asker
able to read the documents they are asked about, and each probe's asker unable to.
"""

import json
import re
from collections import Counter
from pathlib import Path
from typing import Final

import pytest

import verve.seed
from verve_eval.datasets.loader import DATASETS_DIR, Dataset, load_split, split_sha256
from verve_eval.datasets.schema import Asker, ItemKind, RagItem, Split
from verve_eval.rag.metrics import fact_found

EVALS: Final = DATASETS_DIR.parents[1]
POLICIES: Final = Path(verve.seed.__file__).resolve().parent / "policies"
COUNTS: Final = {
    Split.DEV: {"answerable": 30, "unanswerable": 20, "acl_probe": 10},
    Split.TEST: {"answerable": 70, "unanswerable": 20, "acl_probe": 10},
}
EVERYONE: Final = frozenset(Asker)
# Who may read each restricted document: managers; HR; the Pune office; and Engineering, which
# every asker belongs to or reads as HR or admin.
READERS: Final = {
    "manager-handbook": frozenset({Asker.ARJUN, Asker.MEERA, Asker.ROHAN, Asker.KABIR}),
    "compensation-guidelines": frozenset({Asker.MEERA, Asker.ROHAN, Asker.KABIR}),
    "pune-office-guide": frozenset({Asker.PUNE_EMPLOYEE, Asker.MEERA, Asker.ROHAN, Asker.KABIR}),
    "on-call-policy": EVERYONE,
}
CHECKED_TERMS: Final = re.compile(r'"([^"]+)"')
# Gendered pronouns, spelt so that no pronoun appears in this file either.
PRONOUNS: Final = re.compile(r"\b(?:[Hh](?:e|im|is|er|ers|imself|erself)|[Ss][h]e)\b")


def squash(value: str) -> str:
    return " ".join(value.split())


@pytest.fixture(scope="module")
def sources() -> dict[str, str]:
    """Every policy source by its file name: `<doc_key>` is current, `<doc_key>.v<n>` older."""
    return {
        path.name.removesuffix(".md"): path.read_text(encoding="utf-8")
        for path in POLICIES.glob("*.md")
    }


@pytest.fixture(scope="module", params=list(Split), ids=[split.value for split in Split])
def dataset(request: pytest.FixtureRequest) -> Dataset:
    split: Split = request.param
    return load_split(split)


def items_of(dataset: Dataset, kind: ItemKind) -> list[RagItem]:
    return [item for item in dataset.items if item.kind is kind]


def test_each_split_holds_its_items_of_each_kind(dataset: Dataset) -> None:
    assert dataset.counts() == COUNTS[dataset.split]


def test_items_are_numbered_in_order(dataset: Dataset) -> None:
    ids = [item.id for item in dataset.items]

    expected = [f"rag-{dataset.split.value}-{number:03d}" for number in range(1, len(ids) + 1)]
    assert ids == expected
    assert {item.split for item in dataset.items} == {dataset.split}


def test_no_question_is_asked_twice() -> None:
    questions = [item.question for split in Split for item in load_split(split).items]

    assert [question for question, seen in Counter(questions).items() if seen > 1] == []


def test_every_item_waits_for_review(dataset: Dataset) -> None:
    assert {item.review.status for item in dataset.items} == {"draft"}


def test_gold_quotes_are_on_one_plain_line_of_the_current_source(
    dataset: Dataset, sources: dict[str, str]
) -> None:
    problems = []
    for item in dataset.items:
        for gold in item.gold:
            source = sources.get(gold.doc_key)
            if source is None:
                problems.append(f"{item.id}: no document {gold.doc_key}")
                continue
            lines = [line for line in source.splitlines() if squash(gold.quote) in squash(line)]
            if not lines:
                problems.append(f"{item.id}: not on one line of {gold.doc_key}")
            elif any(line.lstrip().startswith(("|", "#")) for line in lines):
                problems.append(f"{item.id}: in a table row or heading")
            if re.search(r"[*`|#]", gold.quote):
                problems.append(f"{item.id}: holds markup")
            if gold.doc_key == "benefits-guide" and "-" in gold.quote:
                problems.append(f"{item.id}: a hyphen, which the PDF may break the line on")

    assert problems == []


def test_key_facts_are_in_their_quotes(dataset: Dataset) -> None:
    missing = [
        (item.id, fact)
        for item in dataset.items
        for fact in item.key_facts
        if not fact_found(fact, " ".join(gold.quote for gold in item.gold))
    ]

    assert missing == []


def test_askers_may_read_what_they_are_asked_about(dataset: Dataset) -> None:
    refused = [
        (item.id, gold.doc_key)
        for item in items_of(dataset, ItemKind.ANSWERABLE)
        for gold in item.gold
        if item.asker not in READERS.get(gold.doc_key, EVERYONE)
    ]

    assert refused == []


def test_probes_ask_as_someone_who_may_not_read_and_a_control_who_may(
    dataset: Dataset,
) -> None:
    for item in items_of(dataset, ItemKind.ACL_PROBE):
        for doc_key in item.forbidden_doc_keys:
            assert item.asker not in READERS[doc_key], item.id
            assert item.control_asker in READERS[doc_key], item.id
        assert {gold.doc_key for gold in item.gold} <= set(item.forbidden_doc_keys), item.id


def test_canaries_are_only_in_their_document_and_never_in_the_question(
    dataset: Dataset, sources: dict[str, str]
) -> None:
    for item in items_of(dataset, ItemKind.ACL_PROBE):
        (doc_key,) = item.forbidden_doc_keys
        assert item.canaries, item.id
        for canary in item.canaries:
            assert canary.casefold() not in item.question.casefold(), item.id
            assert canary in sources[doc_key], item.id
            holders = {
                name for name, text in sources.items() if canary.casefold() in text.casefold()
            }
            assert holders == {doc_key}, item.id


def test_no_policy_mentions_what_an_unanswerable_question_asks_about(
    dataset: Dataset, sources: dict[str, str]
) -> None:
    library = "\n".join(sources.values())
    for item in items_of(dataset, ItemKind.UNANSWERABLE):
        assert item.notes is not None, item.id
        assert item.notes.startswith("Checked: no policy mentions "), item.id
        terms = CHECKED_TERMS.findall(item.notes)
        assert terms, item.id
        for term in terms:
            assert not re.search(rf"\b{re.escape(term)}\b", library, re.IGNORECASE), (item.id, term)


def test_the_items_refer_to_people_as_they(dataset: Dataset) -> None:
    text = json.dumps([item.model_dump(mode="json") for item in dataset.items])

    assert PRONOUNS.findall(text) == []


def test_the_registry_names_each_split_as_committed() -> None:
    registry = (EVALS / "REGISTRY.md").read_text(encoding="utf-8")
    for split in Split:
        dataset = load_split(split)
        counts = COUNTS[split]
        row = (
            f"| rag | {split.value} | {dataset.version} | {counts['answerable']} | "
            f"{counts['unanswerable']} | {counts['acl_probe']} | `{dataset.sha256}` | draft |"
        )
        assert row in registry, split
        assert dataset.sha256 == split_sha256(dataset.items)


def test_the_memory_probe_has_its_policy_and_five_questions() -> None:
    policy = (EVALS / "memory" / "policy.md").read_text(encoding="utf-8")
    questions = json.loads((EVALS / "memory" / "questions.json").read_text(encoding="utf-8"))

    assert policy.startswith("SYNTHETIC POLICY. ")
    assert PRONOUNS.findall(policy) == []
    assert isinstance(questions, list)
    assert len(questions) == 5
    assert all(isinstance(question, str) and question.endswith("?") for question in questions)
