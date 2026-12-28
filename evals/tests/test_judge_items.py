"""Building the judge's items from recorded answers: candidates, exclusions, bands and the split."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Final

import pytest

from verve_eval.datasets.loader import load_split
from verve_eval.datasets.schema import ItemKind, Split
from verve_eval.judge import items as judge_items
from verve_eval.judge.items import (
    ABSTENTION_SENTENCE,
    CASSETTES_DIR,
    DEFAULT_SOURCES,
    JUDGE_DIR,
    DevItems,
    build_items,
    load_items,
    read_candidates,
    read_items,
)
from verve_eval.judge.schema import EVIDENCE_MAX

LIVE_MODEL: Final = "openai/gpt-oss-120b"
DEV: Final = DevItems.load()
ANSWERABLE: Final = [item for item in DEV.rag.values() if item.kind is ItemKind.ANSWERABLE]
EVERY_ITEM: Final = sorted(DEV.rag.values(), key=lambda item: item.id)


def policy_user(question: str, sources: list[str]) -> str:
    blocks = "\n\n".join(
        f'<source id="{n}" title="Policy {n}" version="v1" section="1. Scope">\n{text}\n</source>'
        for n, text in enumerate(sources, start=1)
    )
    return f"Sources:\n\n{blocks}\n\nQuestion: {question}"


def entry(
    prompt_id: str,
    user: str,
    answer: str,
    *,
    model: str = LIVE_MODEL,
    source: str = "live",
) -> dict[str, Any]:
    digest = hashlib.sha256(f"{prompt_id}{user}{answer}{model}{source}".encode()).hexdigest()
    return {
        "format": 1,
        "operation": "chat",
        "recorded_on": "2026-12-20",
        "request": {
            "prompt": {"id": prompt_id, "version": 1, "sha256": "0" * 64},
            "messages": [
                {"role": "system", "content": "rules"},
                {"role": "user", "content": user},
            ],
        },
        "request_sha256": digest,
        "response": {"text": answer, "finish_reason": "stop"},
        "served_by": {"model": model, "provider": "groq", "source": source},
    }


def write(root: Path, suite: str, entries: list[dict[str, Any]]) -> None:
    folder = root / suite / "chat"
    folder.mkdir(parents=True, exist_ok=True)
    for value in entries:
        (folder / f"{value['request_sha256']}.json").write_text(json.dumps(value), "utf-8")


def many_answers(count: int) -> list[dict[str, Any]]:
    """Policy answers over the dev questions: facts all found, none found, or an abstention."""
    made = []
    for index in range(count):
        item = ANSWERABLE[index % len(ANSWERABLE)]
        facts = " and ".join(item.key_facts)
        shape = index % 3
        if shape == 0:
            answer = f"The policy says {facts} [1]. Answer {index}."
        elif shape == 1:
            answer = f"The policy is silent on numbers here [1]. Answer {index}."
        else:
            # One abstention per question: the same reply to one question is a duplicate.
            item, answer = EVERY_ITEM[index // 3], "NOT_COVERED"
        user = policy_user(item.question, [f"Policy text {index} with {facts}.", "Other text."])
        made.append(entry("knowledge.answer", user, answer))
    return made


def test_the_committed_recordings_hold_no_live_candidate_yet() -> None:
    candidates, excluded = read_candidates(CASSETTES_DIR, DEFAULT_SOURCES, DEV)

    assert candidates == []
    assert excluded["not_live"] > 0


def test_only_live_final_answers_from_another_family_are_candidates(tmp_path: Path) -> None:
    item = ANSWERABLE[0]
    user = policy_user(item.question, ["The policy text."])
    write(
        tmp_path,
        "rag-dev",
        [
            entry("knowledge.answer", user, "Kept one [1]."),
            entry("knowledge.answer", user, "Fake one [1].", model="fake/extractive-v1"),
            entry("knowledge.answer", user, "Recorded by the fake [1].", source="fake"),
            entry("knowledge.answer", user, "Same family [1].", model="qwen/qwen3.8-27b"),
            entry("knowledge.rewrite", user, "A rewrite."),
            entry("knowledge.answer", user, "Kept one  [1].", model="openai/gpt-oss-20b"),
        ],
    )

    candidates, excluded = read_candidates(tmp_path, [("rag-dev", "default")], DEV)

    assert [" ".join(c.answer_sentences[0].split()) for c in candidates] == ["Kept one [1]."]
    assert excluded == {
        "duplicate": 1,
        "not_a_final_answer": 1,
        "not_live": 2,
        "same_family": 1,
    }
    (kept,) = candidates
    assert kept.source.dataset_item == item.id
    assert kept.asker == item.asker.value
    assert kept.expected is not None
    assert kept.expected.key_facts == item.key_facts


def test_a_policy_answer_keeps_only_the_sources_it_cited_cut_at_1500(tmp_path: Path) -> None:
    item = ANSWERABLE[1]
    long_text = "word " * 400
    user = policy_user(item.question, ["Not cited.", long_text, "Also cited."])
    write(tmp_path, "rag-dev", [entry("knowledge.answer", user, "One [2]. Two [2, 3].")])

    (candidate,), _ = read_candidates(tmp_path, [("rag-dev", "keyword_only")], DEV)

    assert [e.ref for e in candidate.evidence] == ["Policy 2", "Policy 3"]
    assert len(candidate.evidence[0].text) == EVIDENCE_MAX
    assert candidate.evidence[0].text.endswith("…")
    assert candidate.answer_sentences == ["One [2].", "Two [2, 3]."]
    assert candidate.source.setting == "keyword_only"


def test_a_copilot_answer_keeps_every_tool_result_and_its_task(tmp_path: Path) -> None:
    task = next(iter(DEV.agent.values()))
    user = (
        f"<question>{task.turns[0].say}</question>\n\n<calendar>\nMon\n</calendar>\n\n"
        "<sources>\n[1] Leave balance: 4 days\n  Type: CL\n"
        '[2] <data kind="passage">A policy line.</data>\n</sources>\n\n<notes>\n\n</notes>'
    )
    write(tmp_path, "agent-dev", [entry("copilot.synthesize", user, "You have 4 days [1].")])

    (candidate,), _ = read_candidates(tmp_path, [("agent-dev", "default")], DEV)

    assert candidate.source.suite == "agent"
    assert candidate.source.dataset_item == task.id
    assert candidate.asker == task.persona.value
    assert [(e.kind, e.ref, e.text) for e in candidate.evidence] == [
        ("tool_result", "source 1", "Leave balance: 4 days\n  Type: CL"),
        ("tool_result", "source 2", "A policy line."),
    ]
    assert candidate.band == "no_facts"


def test_answers_in_the_browser_journeys_count_as_e2e(tmp_path: Path) -> None:
    item = ANSWERABLE[2]
    user = policy_user(item.question, ["Text."])
    write(tmp_path, "e2e", [entry("knowledge.answer", user, "NOT_COVERED")])

    (candidate,), _ = read_candidates(tmp_path, [("e2e", "default")], DEV)

    assert candidate.source.suite == "e2e"
    assert candidate.answer_sentences == [ABSTENTION_SENTENCE]
    assert candidate.band == "abstain"


def test_a_build_splits_40_and_80_by_band_and_flow_without_labels(tmp_path: Path) -> None:
    write(tmp_path / "cassettes", "rag-dev", many_answers(150))

    result = build_items(tmp_path / "cassettes", tmp_path / "out", dev=DEV)

    dev = read_items(tmp_path / "out" / "dev.jsonl")
    test = read_items(tmp_path / "out" / "test.jsonl")
    assert (len(dev), len(test)) == (40, 80)
    assert [item.id for item in dev] == [f"jd-dev-{n:03d}" for n in range(1, 41)]
    assert all(item.label is None for item in dev + test)
    assert dict(result.candidates) == {
        "abstain": 50,
        "all": 50,
        "some": 0,
        "none": 50,
        "no_facts": 0,
    }
    bands_dev = Counter(judge_items.band_of(item.answer_sentences, item.expected) for item in dev)
    assert all(abs(count - 40 / 3) <= 1 for count in bands_dev.values())
    assert {item.source.entry_sha256 for item in dev}.isdisjoint(
        item.source.entry_sha256 for item in test
    )
    assert result.shortfall == ["band some: 0 candidates, under 30"]
    lines = (tmp_path / "out" / "dev.jsonl").read_text(encoding="utf-8").splitlines()
    assert lines[0] == json.dumps(json.loads(lines[0]), ensure_ascii=False)
    assert "verdict" not in lines[0]


def test_a_build_is_reproducible_and_never_overwrites_labels(tmp_path: Path) -> None:
    write(tmp_path / "cassettes", "rag-dev", many_answers(30))
    build_items(tmp_path / "cassettes", tmp_path / "a", dev=DEV, need=12)
    build_items(tmp_path / "cassettes", tmp_path / "b", dev=DEV, need=12)

    for name in ("dev.jsonl", "test.jsonl"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    with pytest.raises(FileExistsError, match="--force"):
        build_items(tmp_path / "cassettes", tmp_path / "a", dev=DEV, need=12)
    result = build_items(tmp_path / "cassettes", tmp_path / "a", dev=DEV, need=12, force=True)
    assert (len(result.dev), len(result.test)) == (4, 8)


def test_a_short_build_says_how_many_answers_are_missing(tmp_path: Path) -> None:
    write(tmp_path / "cassettes", "rag-dev", many_answers(9))

    result = build_items(tmp_path / "cassettes", tmp_path / "out", dev=DEV)

    assert "total: 9 candidates, 111 short" in result.shortfall
    assert len(result.dev) + len(result.test) == 9


def test_items_not_built_yet_are_named_with_the_command_that_builds_them(tmp_path: Path) -> None:
    missing = tmp_path / "dev.jsonl"

    with pytest.raises(ValueError, match="judge build") as refused:
        load_items("dev", missing)

    assert str(missing) in str(refused.value)


def test_the_builder_opens_only_dev_datasets(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[Split] = []

    def recording(split: Split, root: Path) -> object:
        opened.append(split)
        return load_split(split, root)

    monkeypatch.setattr(judge_items, "load_split", recording)
    DevItems.load()

    assert opened == [Split.DEV]


def test_no_judge_item_asks_a_test_question() -> None:
    test_questions = {
        " ".join(item.question.casefold().split()) for item in load_split(Split.TEST).items
    }
    for split in ("dev", "test"):
        path = JUDGE_DIR / f"{split}.jsonl"
        if not path.exists():
            continue
        for item in read_items(path):
            assert " ".join(item.question.casefold().split()) not in test_questions, item.id
