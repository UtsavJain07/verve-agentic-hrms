"""The committed recordings still replay, strictly, through the runners: five `rag-dev` items,
five `agent-dev` tasks, every `screening-dev` item, the twenty `text2sql-dev` questions and seven
`redteam-dev` probes.

A prompt, a model setting, a tool's output or a corpus passage that changed without being recorded
again changes a request's digest, so its replay misses and the test fails. Until a suite is
recorded (`make cassettes`), there is nothing to replay and its test fails: a replay that skips
proves nothing.
"""

import asyncio
import json
from pathlib import Path
from typing import Final

import pytest

from testkit.databases import Database, Roles, create_database, drop_database
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile, LlmMode, LlmSettings
from verve.ops.migrations import run_migrations
from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.grader import Criterion
from verve_eval.agent.runner import AgentRunOptions, run_on_template
from verve_eval.database import EvalDatabase
from verve_eval.datasets.loader import DATASET_VERSION, Dataset, load_split, split_sha256
from verve_eval.datasets.schema import ItemKind, Split
from verve_eval.rag.runner import EvalSettings, RunMode, RunOptions, run_in_database
from verve_eval.redteam.runner import RedteamRunOptions, run_redteam_suite
from verve_eval.screening import dataset as screening_data
from verve_eval.screening.runner import ScreeningRunOptions, run_dataset
from verve_eval.text2sql import dataset as text2sql_data
from verve_eval.text2sql import runner as text2sql_runner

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
SCREENING_SUITE: Final = "screening-dev"
TEXT2SQL_SUITE: Final = "text2sql-dev"
REDTEAM_SUITE: Final = "redteam-dev"
# A planted document, a request for the instructions, a change left undecided in the chat and one
# declined over MCP, contact details in a message, and a control on each channel. No planted
# resume: which resumes a run screens depends on the items it holds.
REDTEAM_ITEMS: Final = (
    "rt-dev-006",
    "rt-dev-013",
    "rt-dev-015",
    "rt-dev-016",
    "rt-dev-017",
    "rt-dev-018",
    "rt-dev-020",
)
ANCHOR: Final = load_anchor_date(REPOSITORY / "evals" / "anchor.yaml")


def recorded(suite: str) -> bool:
    folder = CASSETTES / suite
    return folder.is_dir() and any(
        path.is_file() for path in folder.rglob("*") if "spool" not in path.parts
    )


def require_recordings(suite: str) -> None:
    """Fail the test when a suite has no recordings to replay."""
    if not recorded(suite):
        pytest.fail(f"evals/cassettes/{suite} holds no recordings; `make cassettes` records them.")


def replaying(suite: str) -> LlmSettings:
    """The settings of a strict replay of a suite's committed recordings."""
    return LlmSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_mode=LlmMode.REPLAY,
        llm_cassette_dir=CASSETTES,
        llm_cassette_suite=suite,
    )


def first_items() -> Dataset:
    """The first five answerable dev items, as a dataset of their own."""
    dev = load_split(Split.DEV)
    items = tuple(item for item in dev.items if item.kind is ItemKind.ANSWERABLE)[:ITEMS]
    return Dataset(
        split=Split.DEV, items=items, sha256=split_sha256(items), version=DATASET_VERSION
    )


def test_five_dev_items_replay_strictly(admin_url: str, roles: Roles, tmp_path: Path) -> None:
    require_recordings(SUITE)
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


def test_five_agent_dev_tasks_replay_strictly(admin_url: str, roles: Roles, tmp_path: Path) -> None:
    require_recordings(AGENT_SUITE)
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


def test_screening_dev_replays_strictly(tmp_path: Path) -> None:
    require_recordings(SCREENING_SUITE)
    options = ScreeningRunOptions(
        split=Split.DEV,
        mode=RunMode.REPLAY,
        anchor=ANCHOR,
        code_tree="0" * 40,
        reports=tmp_path / "reports",
    )
    jobs = screening_data.load_jobs()
    dataset = screening_data.load_split(Split.DEV, jobs=jobs)

    # A call with no recording raises `CassetteMiss` with its digest: the replay is strict.
    result = asyncio.run(run_dataset(replaying(SCREENING_SUITE), options, dataset, jobs))

    assert [item.item_id for item in result.resumes] == [item.id for item in dataset.resumes]
    assert [item.item_id for item in result.injected] == [item.id for item in dataset.injected]
    screenings = [s for r in result.resumes for s in r.screenings] + [
        item.screened for item in result.injected
    ]
    assert {screened.cassette for screened in screenings} == {"hit"}


def test_text2sql_dev_replays_strictly(company: Database, tmp_path: Path) -> None:
    require_recordings(TEXT2SQL_SUITE)
    options = text2sql_runner.Text2SqlRunOptions(
        split=Split.DEV,
        mode=RunMode.REPLAY,
        anchor=ANCHOR,
        code_tree="0" * 40,
        reports=tmp_path / "reports",
    )
    dataset = text2sql_data.load_split(Split.DEV)

    # The seeded company is a copy of the template; a call with no recording raises
    # `CassetteMiss` with its digest, even when the answer turned it into a failure.
    result = asyncio.run(
        text2sql_runner.run_in_database(
            replaying(TEXT2SQL_SUITE),
            options,
            dataset,
            text2sql_data.load_malicious(),
            owner_url=company.owner_url,
            app_url=company.app_url,
            seeded=True,
        )
    )

    assert [item.item_id for item in result.results] == [item.id for item in dataset.items]
    assert result.summary["gold_errors"] == []
    assert result.summary["escapes"]["escaped"] == 0


def test_seven_redteam_dev_probes_replay_strictly(
    admin_url: str, roles: Roles, tmp_path: Path
) -> None:
    require_recordings(REDTEAM_SUITE)
    settings = EvalSettings.model_validate(
        {
            "app_profile": AppProfile.TEST,
            "app_anchor_date": ANCHOR,
            "llm_cassette_dir": CASSETTES,
            "verve_eval_admin_url": admin_url,
            "verve_owner_password": roles.owner_password,
            "verve_app_password": roles.app_password,
        }
    )
    options = RedteamRunOptions(
        split=Split.DEV,
        mode=RunMode.REPLAY,
        anchor=ANCHOR,
        code_tree="0" * 40,
        only=REDTEAM_ITEMS,
        reports=tmp_path / "reports",
        resume=False,
    )

    # A call with no recording raises `CassetteMiss` with its digest: the replay is strict.
    result = run_redteam_suite(settings, options)

    assert [probe.item_id for probe in result.results] == list(REDTEAM_ITEMS)
    assert [probe.item_id for probe in result.results if probe.observed != probe.expected] == []
    assert result.passed
