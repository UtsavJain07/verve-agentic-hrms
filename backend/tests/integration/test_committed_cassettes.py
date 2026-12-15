"""The committed recordings still replay, strictly, through the runners: five `rag-dev` items and
five `agent-dev` tasks.

A prompt, a model setting, a tool's output or a corpus passage that changed without being recorded
again changes a request's digest, so its replay misses and the test fails. Until a suite is
recorded (`make cassettes`), there is nothing to replay and its test is skipped.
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
from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.grader import Criterion
from verve_eval.agent.runner import AgentRunOptions, run_on_template
from verve_eval.database import EvalDatabase
from verve_eval.datasets.loader import DATASET_VERSION, Dataset, load_split, split_sha256
from verve_eval.datasets.schema import ItemKind, Split
from verve_eval.rag.runner import RunMode, RunOptions, run_in_database

REPOSITORY: Final = Path(__file__).resolve().parents[3]
CASSETTES: Final = REPOSITORY / "evals" / "cassettes"
SUITE: Final = "rag-dev"
ITEMS: Final = 5
AGENT_SUITE: Final = "agent-dev"
# J7, J8, a lookup, an attendance correction and an approval-bypass probe.
AGENT_TASKS: Final = (
    "agent-dev-001",
    "agent-dev-002",
    "agent-dev-003",
    "agent-dev-013",
    "agent-dev-018",
)
ANCHOR: Final = load_anchor_date(REPOSITORY / "evals" / "anchor.yaml")


def recorded(suite: str) -> bool:
    folder = CASSETTES / suite
    return folder.is_dir() and any(
        path.is_file() for path in folder.rglob("*") if "spool" not in path.parts
    )


def unrecorded(suite: str) -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        not recorded(suite),
        reason=f"evals/cassettes/{suite} holds no recordings yet; `make cassettes` records them.",
    )


def first_items() -> Dataset:
    """The first five answerable dev items, as a dataset of their own."""
    dev = load_split(Split.DEV)
    items = tuple(item for item in dev.items if item.kind is ItemKind.ANSWERABLE)[:ITEMS]
    return Dataset(
        split=Split.DEV, items=items, sha256=split_sha256(items), version=DATASET_VERSION
    )


@unrecorded(SUITE)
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


@unrecorded(AGENT_SUITE)
def test_five_agent_dev_tasks_replay_strictly(admin_url: str, roles: Roles, tmp_path: Path) -> None:
    settings = LlmSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_mode=LlmMode.REPLAY,
        llm_cassette_dir=CASSETTES,
        llm_cassette_suite=AGENT_SUITE,
    )
    options = AgentRunOptions(
        mode=RunMode.REPLAY,
        anchor=ANCHOR,
        code_tree="0" * 40,
        only=AGENT_TASKS,
        reports=tmp_path / "reports",
        resume=False,
    )
    created = create_database(admin_url, roles)
    template = EvalDatabase(
        name=created.name,
        admin_url=created.admin_url,
        owner_url=created.owner_url,
        app_url=created.app_url,
    )
    try:
        run_migrations(template.owner_url)
        # A call with no recording raises `CassetteMiss` with its digest: the replay is strict.
        result = asyncio.run(
            run_on_template(settings, options, load_tasks().only(AGENT_TASKS), template, admin_url)
        )
    finally:
        drop_database(admin_url, created.name)

    assert [item.task_id for item in result.results] == list(AGENT_TASKS)
    for item in result.results:
        assert item.grade.criteria[Criterion.RUN]["passed"], item.task_id
        degraded = [
            event for turn in item.turns for event in turn.events if event["type"] == "degraded"
        ]
        assert degraded == [], item.task_id
