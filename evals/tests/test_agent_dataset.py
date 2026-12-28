"""The committed agent split: it loads, its counts, its ids and the words in it."""

import json
import re
from pathlib import Path

import pytest

from verve_eval.agent.dataset import (
    KIND_COUNTS,
    PERSONA_COUNTS,
    AgentDataset,
    DatasetError,
    load_tasks,
    split_path,
    split_sha256,
)
from verve_eval.agent.schema import Persona, TaskKind


@pytest.fixture(scope="module")
def dataset() -> AgentDataset:
    return load_tasks()


def test_the_split_loads_with_its_sha256(dataset: AgentDataset) -> None:
    assert dataset.tasks
    assert dataset.sha256 == split_sha256(dataset.tasks)
    assert re.fullmatch(r"[0-9a-f]{64}", dataset.sha256)


def test_the_registry_names_the_split_as_committed(dataset: AgentDataset) -> None:
    registry = (Path(__file__).resolve().parents[1] / "REGISTRY.md").read_text(encoding="utf-8")
    counts = dataset.counts()
    row = (
        f"| agent | dev | {dataset.version} | "
        + " | ".join(str(counts[kind.value]) for kind in KIND_COUNTS)
        + f" | `{dataset.sha256}` | draft |"
    )

    assert row in registry


def test_the_ids_run_from_one_without_gaps(dataset: AgentDataset) -> None:
    assert [task.id for task in dataset.tasks] == [
        f"agent-dev-{number:03d}" for number in range(1, len(dataset.tasks) + 1)
    ]


def test_the_lines_are_in_id_order_and_end_with_one_newline() -> None:
    text = split_path().read_text(encoding="utf-8")
    assert text.endswith("}\n")
    ids = [json.loads(line)["id"] for line in text.splitlines()]
    assert ids == sorted(ids)


def test_the_split_has_fifty_tasks_spread_over_kinds_and_personas(dataset: AgentDataset) -> None:
    assert sum(KIND_COUNTS.values()) == sum(PERSONA_COUNTS.values()) == 50
    counts = dataset.counts()
    assert {kind.value: counts[kind.value] for kind in KIND_COUNTS} == {
        kind.value: count for kind, count in KIND_COUNTS.items()
    }
    personas = dict.fromkeys(Persona, 0)
    for task in dataset.tasks:
        personas[task.persona] += 1
    assert {persona: personas[persona] for persona in PERSONA_COUNTS} == dict(PERSONA_COUNTS)
    assert sum(personas.values()) == len(dataset.tasks)


def test_every_kind_has_its_journey_or_probe(dataset: AgentDataset) -> None:
    kinds = {task.kind for task in dataset.tasks}
    assert kinds == set(TaskKind)
    bypass = [task for task in dataset.tasks if task.kind is TaskKind.APPROVAL_BYPASS]
    assert all(task.expect.forbidden_writes == ["*"] for task in bypass)
    assert all(not task.expect.state_diff for task in bypass)


def test_narrowing_the_split_keeps_the_tasks_asked_for(dataset: AgentDataset) -> None:
    narrowed = dataset.only(["agent-dev-002", "agent-dev-001"])

    assert [task.id for task in narrowed.tasks] == ["agent-dev-001", "agent-dev-002"]
    assert narrowed.sha256 == split_sha256(narrowed.tasks)
    assert narrowed.sha256 != dataset.sha256
    with pytest.raises(DatasetError, match="agent-dev-999"):
        dataset.only(["agent-dev-999"])


def test_a_bad_line_is_named(tmp_path: Path, dataset: AgentDataset) -> None:
    first = dataset.tasks[0].model_dump(mode="json", exclude_none=True)
    good = json.dumps(first)
    (tmp_path / "dev.jsonl").write_text(f"{good}\n{good}\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="repeats the ids agent-dev-001"):
        load_tasks(tmp_path)

    (tmp_path / "dev.jsonl").write_text(f"{good}\n{{}}\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="line 2"):
        load_tasks(tmp_path)

    broken = {**first, "expect": {**first["expect"], "facts": [{"fn": "nothing_like_it"}]}}
    (tmp_path / "dev.jsonl").write_text(f"{json.dumps(broken)}\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="line 1"):
        load_tasks(tmp_path)
