"""Loading a split: strict lines, unique ids, a stable hash, and gold quotes found in passages."""

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from verve_eval.datasets.loader import (
    CorpusChunk,
    DatasetError,
    ItemGold,
    load_split,
    match_gold,
    normalise_whitespace,
    split_path,
    split_sha256,
)
from verve_eval.datasets.schema import RagItem, Split

QUOTE = "you keep up to 30 days of earned leave"


def item(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"rag-dev-{number:03d}",
        "split": "dev",
        "kind": "answerable",
        "question": f"Question {number} about earned leave?",
        "asker": "priya",
        "gold": [{"doc_key": "leave-policy", "quote": QUOTE}],
        "key_facts": ["30 days"],
    } | changes


def write(root: Path, lines: list[str], split: Split = Split.DEV) -> None:
    root.mkdir(exist_ok=True)
    split_path(split, root).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_a_split_loads_sorted_by_id(tmp_path: Path) -> None:
    write(tmp_path, [json.dumps(item(2)), json.dumps(item(1))])

    dataset = load_split(Split.DEV, tmp_path)

    assert [entry.id for entry in dataset.items] == ["rag-dev-001", "rag-dev-002"]
    assert dataset.counts() == {"answerable": 2, "unanswerable": 0, "acl_probe": 0}
    assert dataset.version == 1


def test_the_hash_ignores_line_order_and_key_order(tmp_path: Path) -> None:
    write(tmp_path / "a", [json.dumps(item(1)), json.dumps(item(2))])
    write(
        tmp_path / "b",
        [json.dumps(item(2), indent=None), json.dumps(dict(reversed(item(1).items())))],
    )

    first = load_split(Split.DEV, tmp_path / "a").sha256
    second = load_split(Split.DEV, tmp_path / "b").sha256

    assert first == second
    assert len(first) == 64


def test_the_hash_changes_with_any_item() -> None:
    one = RagItem.model_validate(item(1))
    changed = RagItem.model_validate(item(1, question="Question 1 about casual leave?"))

    assert split_sha256([one]) != split_sha256([changed])


def test_the_hash_is_of_sorted_compact_lines() -> None:
    entry = RagItem.model_validate(item(1))
    line = json.dumps(entry.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    assert split_sha256([entry]) == hashlib.sha256((line + "\n").encode()).hexdigest()


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (["{not json"], "dev.jsonl, line 1"),
        ([json.dumps(item(1)), json.dumps(item(2, kind="unanswerable"))], "line 2"),
        ([json.dumps(item(1)), ""], "line 2"),
        ([json.dumps(item(1)), json.dumps(item(1))], "repeats the ids rag-dev-001"),
    ],
)
def test_a_bad_split_is_refused_with_its_line(
    tmp_path: Path, lines: list[str], message: str
) -> None:
    write(tmp_path, lines)

    with pytest.raises(DatasetError, match=message):
        load_split(Split.DEV, tmp_path)


def test_an_item_of_the_other_split_is_refused(tmp_path: Path) -> None:
    other = item(1, id="rag-test-001", split="test")
    write(tmp_path, [json.dumps(other)])

    with pytest.raises(DatasetError, match="is not of the dev split"):
        load_split(Split.DEV, tmp_path)


def test_gold_quotes_resolve_to_every_passage_that_holds_them() -> None:
    entry = RagItem.model_validate(item(1))
    first, second, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    chunks = [
        CorpusChunk(
            first,
            "leave-policy",
            "Carry forward: at the end of the year\nyou keep  up to 30 days of earned leave.",
        ),
        CorpusChunk(second, "leave-policy", "Overlap: you keep up to 30 days of earned leave."),
        CorpusChunk(other, "benefits-guide", "you keep up to 30 days of earned leave"),
    ]

    gold = match_gold([entry], chunks)

    assert gold == {"rag-dev-001": ItemGold(quotes=(frozenset({first, second}),))}
    assert gold["rag-dev-001"].chunks == {first, second}


def test_a_quote_in_no_passage_fails_the_load() -> None:
    entry = RagItem.model_validate(item(1))
    chunks = [CorpusChunk(uuid.uuid4(), "leave-policy", "Earned leave carries forward.")]

    with pytest.raises(DatasetError, match="rag-dev-001: no passage of leave-policy holds"):
        match_gold([entry], chunks)


def test_items_without_gold_need_no_passage() -> None:
    entry = RagItem.model_validate(
        {
            "id": "rag-dev-001",
            "split": "dev",
            "kind": "unanswerable",
            "question": "Can I take a sabbatical?",
            "asker": "priya",
        }
    )

    assert match_gold([entry], []) == {}


def test_whitespace_is_normalised() -> None:
    assert normalise_whitespace("  a\n\tb   c ") == "a b c"
