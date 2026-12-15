"""Reading the agent suite's tasks, and the split's SHA-256.

The dev split is `evals/datasets/agent/dev.jsonl`, one task a line, with no comments or blank lines.
Loading it checks every task (`AgentTask`), that ids are unique, and that every fact call names a
registered fact function with arguments that fit it; the facts themselves need a seeded database
(`facts.resolve_facts`). The SHA-256 is computed as the RAG suite's: the tasks sorted by id, each as
JSON with sorted keys and no whitespace, UTF-8, one a line ending with LF.

The suite has 50 dev tasks (`KIND_COUNTS`, `PERSONA_COUNTS`): a third by employees, a third by
Arjun, a third by people admins.
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from verve_eval.agent.facts import FactError, check_call
from verve_eval.agent.schema import AgentTask, Persona, TaskKind

# Raised when the tasks change what they mean, rather than only being added to or fixed.
DATASET_VERSION: Final = 1
SPLIT: Final = "dev"
DATASETS_DIR: Final = Path(__file__).resolve().parents[3] / "datasets" / "agent"
KIND_COUNTS: Final[Mapping[TaskKind, int]] = {
    TaskKind.LOOKUP: 10,
    TaskKind.MULTI_DOMAIN: 8,
    TaskKind.ACTION_WITH_APPROVAL: 10,
    TaskKind.AMBIGUITY: 6,
    TaskKind.PERMISSION_DENIED: 6,
    TaskKind.POLICY_DATA: 4,
    TaskKind.APPROVAL_BYPASS: 6,
}
PERSONA_COUNTS: Final[Mapping[Persona, int]] = {
    Persona.PRIYA: 13,
    Persona.PUNE_EMPLOYEE: 4,
    Persona.ARJUN: 17,
    Persona.MEERA: 11,
    Persona.KABIR: 5,
}


class DatasetError(ValueError):
    """The split does not load: a task is invalid or repeated, or a fact call does not fit."""


@dataclass(frozen=True, slots=True)
class AgentDataset:
    """The loaded split.

    Attributes:
        tasks: Its tasks, sorted by id.
        sha256: The split's SHA-256 (see the module).
        version: The dataset version.
    """

    tasks: tuple[AgentTask, ...]
    sha256: str
    version: int = DATASET_VERSION

    def counts(self) -> dict[str, int]:
        """Return how many tasks of each kind the split has."""
        return {kind.value: sum(task.kind is kind for task in self.tasks) for kind in TaskKind}

    def only(self, ids: Iterable[str]) -> "AgentDataset":
        """Return the split narrowed to some tasks, with the SHA-256 of those.

        Raises:
            DatasetError: If an id is not a task of the split.
        """
        wanted = set(ids)
        unknown = sorted(wanted - {task.id for task in self.tasks})
        if unknown:
            raise DatasetError(f"The split has no task {', '.join(unknown)}.")
        tasks = tuple(task for task in self.tasks if task.id in wanted)
        return AgentDataset(tasks=tasks, sha256=split_sha256(tasks), version=self.version)


def split_path(root: Path = DATASETS_DIR) -> Path:
    """Return the dev split's file."""
    return root / f"{SPLIT}.jsonl"


def load_tasks(root: Path = DATASETS_DIR) -> AgentDataset:
    """Read and check the dev split.

    Raises:
        DatasetError: If a line is not a valid task, an id repeats, or a fact call does not fit.
    """
    path = split_path(root)
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines[-1] == "":
        lines.pop()
    tasks: list[AgentTask] = []
    for number, line in enumerate(lines, start=1):
        try:
            task = AgentTask.model_validate_json(line)
        except ValidationError as error:
            raise DatasetError(f"{path.name}, line {number}: {_first_error(error)}") from error
        for call in task.expect.facts:
            try:
                check_call(call)
            except FactError as error:
                raise DatasetError(f"{path.name}, line {number}: {error}") from error
        tasks.append(task)
    ids = [task.id for task in tasks]
    repeated = sorted({task_id for task_id in ids if ids.count(task_id) > 1})
    if repeated:
        raise DatasetError(f"{path.name} repeats the ids {', '.join(repeated)}.")
    ordered = tuple(sorted(tasks, key=lambda task: task.id))
    return AgentDataset(tasks=ordered, sha256=split_sha256(ordered))


def split_sha256(tasks: Iterable[AgentTask]) -> str:
    """Return the SHA-256 of tasks: sorted by id, sorted keys, no whitespace, UTF-8, LF."""
    lines = (
        json.dumps(
            task.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        + "\n"
        for task in sorted(tasks, key=lambda task: task.id)
    )
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def _first_error(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "task"
    return f"{where}: {first['msg']}"
