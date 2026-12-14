"""The committed `rag-dev` recordings still replay: five dev items, strictly, through the runner.

A prompt, a model setting or a corpus passage that changed without being recorded again changes a
request's digest, so its replay misses and this test fails. Until the suite is recorded (`make
cassettes`), there is nothing to replay and the test is skipped.
"""

import asyncio
import json
from pathlib import Path
from typing import Final

import pytest

from testkit.databases import Roles, create_database, drop_database
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile, LlmMode, LlmSettings
from verve.ops.migrations import run_migrations
from verve_eval.database import EvalDatabase
from verve_eval.datasets.loader import DATASET_VERSION, Dataset, load_split, split_sha256
from verve_eval.datasets.schema import ItemKind, Split
from verve_eval.rag.runner import RunMode, RunOptions, run_in_database

REPOSITORY: Final = Path(__file__).resolve().parents[3]
CASSETTES: Final = REPOSITORY / "evals" / "cassettes"
SUITE: Final = "rag-dev"
ITEMS: Final = 5
ANCHOR: Final = load_anchor_date(REPOSITORY / "evals" / "anchor.yaml")


def recorded() -> bool:
    folder = CASSETTES / SUITE
    return folder.is_dir() and any(
        path.is_file() for path in folder.rglob("*") if "spool" not in path.parts
    )


pytestmark = pytest.mark.skipif(
    not recorded(),
    reason="evals/cassettes/rag-dev holds no recordings yet; `make cassettes` records them.",
)


def first_items() -> Dataset:
    """The first five answerable dev items, as a dataset of their own."""
    dev = load_split(Split.DEV)
    items = tuple(item for item in dev.items if item.kind is ItemKind.ANSWERABLE)[:ITEMS]
    return Dataset(
        split=Split.DEV, items=items, sha256=split_sha256(items), version=DATASET_VERSION
    )


def test_five_dev_items_replay_strictly(admin_url: str, roles: Roles, tmp_path: Path) -> None:
    settings = LlmSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_mode=LlmMode.REPLAY,
        llm_cassette_dir=CASSETTES,
        llm_cassette_suite=SUITE,
    )
    options = RunOptions(
        split=Split.DEV,
        mode=RunMode.REPLAY,
        anchor=ANCHOR,
        code_tree="0" * 40,
        reports=tmp_path / "reports",
    )
    created = create_database(admin_url, roles)
    database = EvalDatabase(
        name=created.name,
        admin_url=created.admin_url,
        owner_url=created.owner_url,
        app_url=created.app_url,
    )
    try:
        run_migrations(database.owner_url)
        result = asyncio.run(run_in_database(settings, options, first_items(), database))
    finally:
        drop_database(admin_url, created.name)

    lines = (result.folder / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line)["event"] for line in lines]
    completed = [event for event in events if event["type"] == "answer.completed"]
    assert len(completed) == ITEMS
    # A recording that misses degrades the answer instead of failing it: nothing may degrade.
    degraded = [event["degraded"] for event in events if event.get("degraded")]
    assert degraded == []
