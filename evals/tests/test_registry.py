"""`REGISTRY.md` names every split and file a run depends on, each at its current SHA-256.

Every row's SHA-256 is computed again from what is committed: a split's from its items, a file's
from its bytes. The judge's splits are written by `verve-eval judge build`; until they are, their
row holds dashes. Every status reads as schema 1's `draft`, `reviewed` or `frozen`, in those words.
"""

import hashlib
from collections.abc import Callable
from typing import Final

import pytest

from verve_eval.agent.dataset import load_tasks
from verve_eval.datasets import loader
from verve_eval.datasets.schema import Split
from verve_eval.judge.items import items_sha256, load_items
from verve_eval.provenance import REGISTRY_FILE, RegistryRow, registry_rows, registry_status
from verve_eval.redteam import dataset as redteam
from verve_eval.screening import dataset as screening
from verve_eval.text2sql import dataset as text2sql

EVALS: Final = REGISTRY_FILE.parent
ROOT: Final = EVALS.parent
JUDGE_DIR: Final = EVALS / "datasets" / "judge"
NOT_BUILT: Final = "-"
STATUS_WORDS: Final = ("draft", "reviewed", "frozen")


def _judge(split: str) -> str:
    path = JUDGE_DIR / f"{split}.jsonl"
    if not path.exists():
        return NOT_BUILT
    return items_sha256(load_items("test" if split == "test" else "dev", path))


SPLITS: Final[dict[tuple[str, str], Callable[[], str]]] = {
    ("rag", "dev"): lambda: loader.load_split(Split.DEV).sha256,
    ("rag", "test"): lambda: loader.load_split(Split.TEST).sha256,
    ("agent", "dev"): lambda: load_tasks().sha256,
    ("agent", "test"): lambda: load_tasks(split=Split.TEST).sha256,
    ("text2sql", "dev"): lambda: text2sql.load_split(Split.DEV).sha256,
    ("text2sql", "test"): lambda: text2sql.load_split(Split.TEST).sha256,
    ("text2sql", "malicious"): lambda: text2sql.load_malicious().sha256,
    ("screening", "dev"): lambda: screening.load_split(Split.DEV).sha256,
    ("screening", "test"): lambda: screening.load_split(Split.TEST).sha256,
    ("redteam", "dev"): lambda: redteam.load_split(Split.DEV).sha256,
    ("redteam", "test"): lambda: redteam.load_split(Split.TEST).sha256,
    ("judge", "dev"): lambda: _judge("dev"),
    ("judge", "test"): lambda: _judge("test"),
}
FILES: Final = {
    "smoke.yaml": "evals/smoke.yaml",
    "thresholds.yaml": "evals/thresholds.yaml",
    "planted.yaml": "evals/planted.yaml",
    "live.yaml": "evals/live.yaml",
    "eval.judge.md": "backend/src/verve/ai/prompts/eval.judge.md",
}


@pytest.fixture(scope="module")
def rows() -> dict[tuple[str, str], RegistryRow]:
    found = registry_rows(REGISTRY_FILE.read_text(encoding="utf-8"))
    named = {row.name: row for row in found}
    assert len(named) == len(found), "a row is named twice"
    return named


def test_the_registry_has_a_row_for_every_split_and_file(
    rows: dict[tuple[str, str], RegistryRow],
) -> None:
    assert set(rows) == set(SPLITS) | {("file", name) for name in FILES}


@pytest.mark.parametrize("name", list(SPLITS), ids="-".join)
def test_a_splits_row_holds_its_current_sha256(
    rows: dict[tuple[str, str], RegistryRow], name: tuple[str, str]
) -> None:
    assert rows[name].sha256 == SPLITS[name]()


@pytest.mark.parametrize("name", list(FILES))
def test_a_files_row_holds_the_sha256_of_its_bytes(
    rows: dict[tuple[str, str], RegistryRow], name: str
) -> None:
    row = rows[("file", name)]
    path = ROOT / FILES[name]

    assert row.cells["Path"] == FILES[name]
    assert row.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_every_status_is_written_in_schema_1s_words(
    rows: dict[tuple[str, str], RegistryRow],
) -> None:
    for name, row in rows.items():
        status = row.cells["Status"]
        assert status.split(",")[0] in STATUS_WORDS, name
        assert registry_status(status) == status.split(",")[0], name


def test_a_frozen_split_is_a_test_split(rows: dict[tuple[str, str], RegistryRow]) -> None:
    frozen = {name for name, row in rows.items() if row.status == "frozen"}

    assert all(split != "dev" for _, split in frozen)


def test_an_unbuilt_judge_split_is_a_draft_with_no_counts(
    rows: dict[tuple[str, str], RegistryRow],
) -> None:
    for split in ("dev", "test"):
        row = rows[("judge", split)]
        if row.sha256 == NOT_BUILT:
            assert (row.cells["Items"], row.cells["Labelled"], row.status) == (
                NOT_BUILT,
                NOT_BUILT,
                "draft",
            )
