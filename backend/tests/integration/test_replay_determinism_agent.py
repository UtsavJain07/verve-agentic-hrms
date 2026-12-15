"""Two replays of the J7 and J8 turns, each on a fresh copy of the seeded company, agree exactly.

The runner runs each journey's task twice on its own copy of one template; the two event streams
must be equal once the timings are removed (`at`, `ms` and every `*_ms`). With the `agent-dev`
recordings committed the runs replay them; until then they run on the fake provider, which
answers the same request the same way, as the recordings do.
"""

import asyncio
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from testkit.databases import Roles
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile
from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.metrics import TaskResult
from verve_eval.agent.runner import (
    AgentRunOptions,
    agent_settings,
    run_task_in_copy,
    seed_template,
)
from verve_eval.database import create_eval_database, drop_eval_database
from verve_eval.rag.runner import EvalSettings, RunMode

REPOSITORY: Final = Path(__file__).resolve().parents[3]
ANCHOR: Final = load_anchor_date(REPOSITORY / "evals" / "anchor.yaml")
RECORDINGS: Final = REPOSITORY / "evals" / "cassettes" / "agent-dev"
J7: Final = "agent-dev-001"
J8: Final = "agent-dev-002"
TIMINGS: Final = frozenset({"at", "ms"})


def recorded() -> bool:
    return RECORDINGS.is_dir() and any(
        path.is_file() for path in RECORDINGS.rglob("*") if "spool" not in path.parts
    )


def without_timings(value: Any) -> Any:
    """Return a value with every `at`, `ms` and `*_ms` key removed, at any depth."""
    if isinstance(value, Mapping):
        return {
            key: without_timings(item)
            for key, item in value.items()
            if key not in TIMINGS and not str(key).endswith("_ms")
        }
    if isinstance(value, list):
        return [without_timings(item) for item in value]
    return value


def stream(result: TaskResult) -> list[Any]:
    return [
        without_timings({"events": turn.events, "decisions": turn.decisions})
        for turn in result.turns
    ]


def test_timings_are_removed_at_any_depth() -> None:
    event = {"type": "node.completed", "ms": 4, "calls": [{"ms": 3, "latency_ms": 2, "m": 1}]}

    assert without_timings(event) == {"type": "node.completed", "calls": [{"m": 1}]}
    assert without_timings([{"at": "x", "first_piece_ms": 1, "seq": 2}]) == [{"seq": 2}]


def test_two_replays_of_j7_and_j8_give_the_same_events(admin_url: str, roles: Roles) -> None:
    settings = EvalSettings.model_validate(
        {
            "app_profile": AppProfile.TEST,
            "app_anchor_date": ANCHOR,
            "llm_cassette_dir": REPOSITORY / "evals" / "cassettes",
        }
    )
    mode = RunMode.REPLAY if recorded() else RunMode.FAKE
    options = AgentRunOptions(mode=mode, anchor=ANCHOR, code_tree="0" * 40)
    llm = agent_settings(settings, options)
    tasks = load_tasks().only([J7, J8]).tasks
    template = create_eval_database(
        admin_url,
        owner_password=roles.owner_password,
        app_password=roles.app_password,
        suffix="_tpl",
    )

    async def twice() -> list[tuple[TaskResult, TaskResult]]:
        await seed_template(llm, options, template)
        pairs = []
        for task in tasks:
            first, second = [
                await run_task_in_copy(
                    llm, options, task, trial=1, template=template, admin_url=admin_url
                )
                for _ in range(2)
            ]
            pairs.append((first, second))
        return pairs

    try:
        pairs = asyncio.run(twice())
    finally:
        drop_eval_database(admin_url, template.name)

    assert [first.task_id for first, _ in pairs] == [J7, J8]
    for first, second in pairs:
        assert first.turns[0].events, first.task_id
        assert stream(first) == stream(second), first.task_id
        assert first.grade.passed == second.grade.passed
