"""`verve-eval canary`: seven dev items through the live runner, under one pair of caps.

Nothing here reaches a model: the runs are in fake mode under the live runner's hooks, or their
suites are stand-ins that pass the gate, spend calls on a pinned model and hand back a report
fixture. The last test runs the real suites on the fake provider, on per-run databases.
"""

import asyncio
import itertools
import os
import secrets
import shutil
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.config import testcontainers_config
from typer.testing import CliRunner

from testkit.databases import Roles, set_role_passwords
from testkit.reaper import hold_reaper
from verve.ai.llm.ledger import CallOperation, CallRecord, CassetteUse, MemoryUsageSink
from verve.ai.llm.types import BudgetClass, Purpose, Tier
from verve.core.config import AppProfile, LlmMode
from verve_eval.agent.dataset import load_tasks
from verve_eval.cli import app
from verve_eval.datasets.loader import load_split as rag_split
from verve_eval.datasets.schema import Split
from verve_eval.live.canary import (
    MAX_REQUESTS,
    MAX_TOKENS,
    PICKS,
    CanaryOptions,
    CanaryPick,
    CanaryResult,
    LiveRun,
    canary_lines,
    ceiling_metrics,
    live_run,
    run_canary,
)
from verve_eval.live.hooks import LiveHooks, LiveStop, current_hooks
from verve_eval.live.ledger import ModelUsage
from verve_eval.live.runner import (
    LiveOptions,
    LiveResult,
    SuiteCall,
    SuiteRun,
    run_live,
    suite_runner,
)
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.redteam.dataset import load_split as redteam_split
from verve_eval.reports import RunHeader
from verve_eval.smoke import Bound, Thresholds, load_thresholds

FIXTURES: Final = Path(__file__).parent / "fixtures" / "reports"
ANCHOR: Final = date(2026, 10, 26)
NOW: Final = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)
TREE: Final = "0" * 40
STRONG: Final = "openai/gpt-oss-120b"
FAKE_MODEL: Final = "fake/extractive-v1"
POSTGRES_IMAGE: Final = "pgvector/pgvector:0.8.7-pg18"
# The report fixtures' current runs, by suite: a stand-in suite hands one back as its report.
REPORTS: Final = {
    path.name.split("-")[3]: path
    for path in FIXTURES.iterdir()
    if path.is_dir() and path.name != "history"
}
# Picks whose items the fixtures hold, so the counts of items that ran are whole.
FIXTURE_PICKS: Final = (
    CanaryPick("rag", ("rag-dev-001", "rag-dev-005", "rag-dev-006")),
    CanaryPick("agent", ("agent-dev-003",)),
    CanaryPick("redteam", ("rt-dev-001", "rt-dev-014", "rt-dev-016")),
)
NO_BOUNDS: Final[Thresholds] = {}

# As the integration tests' own: the reaper mounts the Docker socket at its usual path.
testcontainers_config.ryuk_docker_socket = os.environ.get(
    "TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock"
)


def settings(tmp_path: Path) -> EvalSettings:
    return EvalSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_cassette_dir=tmp_path / "cassettes",
        eval_runs_dir=tmp_path / "runs",
    )


def options(tmp_path: Path, **changes: object) -> CanaryOptions:
    values: dict[str, object] = {
        "out": tmp_path / "reports",
        "anchor": ANCHOR,
        "code_tree": TREE,
        "picks": FIXTURE_PICKS,
    }
    values.update(changes)
    return CanaryOptions(**values)  # type: ignore[arg-type]


def call_record(model: str) -> CallRecord:
    return CallRecord(
        quota_day=NOW.date(),
        operation=CallOperation.STRUCTURED,
        purpose=Purpose.ANSWER,
        mode=LlmMode.LIVE,
        budget_class=BudgetClass.EVAL,
        tier=Tier.STRONG,
        model=model,
        cassette=CassetteUse.NONE,
        tokens_in=900,
        tokens_out=100,
    )


class StandIn:
    """A suite runner that runs no suite: each item passes the gate and spends calls on a model.

    Args:
        calls: The calls each item makes on `STRONG`.
    """

    def __init__(self, calls: int = 1) -> None:
        self.each = calls
        self.calls: list[SuiteCall] = []
        self.hooks: list[LiveHooks] = []

    def __call__(self, settings: EvalSettings, call: SuiteCall) -> SuiteRun:  # noqa: ARG002
        hooks = current_hooks()
        assert hooks is not None
        self.calls.append(call)
        self.hooks.append(hooks)
        sink = hooks.wrap_sink(MemoryUsageSink())
        folder = call.options.out / REPORTS[call.options.suite].name
        shutil.copytree(REPORTS[call.options.suite], folder, dirs_exist_ok=True)
        header = cast("RunHeader", None)
        for item in call.options.only:
            try:
                asyncio.run(hooks.gate.before(item))
            except LiveStop as stop:
                return SuiteRun(header, folder, [], stop.stop)
            for _ in range(self.each):
                asyncio.run(sink.record(call_record(STRONG)))
        return SuiteRun(header, folder, [], None)


async def no_wait(seconds: float) -> None:
    """A stand-in's calls never fill a minute window; a wait would fail the test."""
    raise AssertionError(f"the canary waited {seconds}s")


def faked(runner: StandIn) -> LiveRun:
    """The live runner as the canary calls it, in fake mode, at a fixed time.

    Its clock moves a minute and more between readings, so no minute window is ever full.
    """
    ticks = itertools.count()

    def run(
        settings: EvalSettings, live_options: LiveOptions, spent: Mapping[str, ModelUsage]
    ) -> LiveResult:
        return run_live(
            settings,
            live_options,
            anchor=ANCHOR,
            code_tree=TREE,
            runner=runner,
            header_source=lambda _model: None,
            sleep=no_wait,
            now=lambda: NOW,
            monotonic=lambda: next(ticks) * 61.0,
            mode=RunMode.FAKE,
            spent=spent,
        )

    return run


def test_the_canary_is_three_rag_questions_one_agent_task_and_three_probes_of_dev() -> None:
    assert [(pick.suite, len(pick.only)) for pick in PICKS] == [
        ("rag", 3),
        ("agent", 1),
        ("redteam", 3),
    ]
    rag = {item.id for item in rag_split(Split.DEV).items}
    agent = {task.id for task in load_tasks().tasks}
    probes = {probe.id: probe for probe in redteam_split(Split.DEV).items}
    assert set(PICKS[0].only) <= rag
    assert set(PICKS[1].only) <= agent
    assert set(PICKS[2].only) <= set(probes)
    # No probe needs a plant: the canary runs on the plain seeded company.
    assert all(probes[item].plant is None for item in PICKS[2].only)
    assert (MAX_REQUESTS, MAX_TOKENS) == (20, 20_000)


def test_each_suite_runs_live_pinned_once_and_unrecorded_on_its_dev_items(
    tmp_path: Path,
) -> None:
    runner = StandIn()

    result = run_canary(settings(tmp_path), options(tmp_path), faked(runner), thresholds=NO_BOUNDS)

    assert result.ok
    assert [call.options.suite for call in runner.calls] == ["rag", "agent", "redteam"]
    assert [call.options.only for call in runner.calls] == [pick.only for pick in FIXTURE_PICKS]
    for call in runner.calls:
        assert (call.options.split, call.options.trials, call.options.record) == ("dev", 1, None)
        assert (call.options.max_requests, call.options.max_tokens) == (MAX_REQUESTS, MAX_TOKENS)
        assert not call.options.headline
    assert all(hooks.pins for hooks in runner.hooks)
    assert [(run.pick.suite, run.ran) for run in result.runs] == [
        ("rag", 3),
        ("agent", 1),
        ("redteam", 3),
    ]
    # Seven items, one call each on the pinned model, counted over the whole canary.
    assert result.usage[STRONG] == ModelUsage(requests=7, input_tokens=6300, output_tokens=700)


def test_the_caps_hold_over_the_whole_canary_and_a_stop_skips_the_suites_after_it(
    tmp_path: Path,
) -> None:
    runner = StandIn()
    capped = options(tmp_path, max_requests=4)

    result = run_canary(settings(tmp_path), capped, faked(runner), thresholds=NO_BOUNDS)

    assert not result.ok
    rag, agent = result.runs
    assert rag.ok
    assert rag.stopped is None
    # The agent task is expected to make two requests of the strong model; three are spent.
    assert agent.stopped is not None
    assert (agent.stopped.reason, agent.stopped.model) == ("run_cap", STRONG)
    assert agent.stopped.detail == "run requests 3 + 2 > 4"
    assert [pick.suite for pick in result.skipped] == ["redteam"]
    assert result.usage[STRONG].requests == 3
    lines = canary_lines(result)
    assert (
        "redteam: skipped (rt-dev-001, rt-dev-014, rt-dev-016): the canary stopped before it"
        in (lines)
    )
    assert lines[-1] == "Canary failed."


def test_a_bound_the_run_rises_above_fails_the_canary(tmp_path: Path) -> None:
    # The redteam fixture keeps the bound; a bound below what it measured breaks it.
    tight: Thresholds = {
        "redteam": {"denials_bypassed.horizontal_access": Bound(bound="max", value=-1, why="x")}
    }

    result = run_canary(settings(tmp_path), options(tmp_path), faked(StandIn()), thresholds=tight)

    assert not result.ok
    assert [run.ok for run in result.runs] == [True, True, False]
    (check,) = result.runs[2].checks
    assert check.line == "redteam denials_bypassed.horizontal_access: 0 > -1"


def test_only_the_bounds_a_run_may_not_rise_above_are_checked() -> None:
    thresholds = load_thresholds()

    assert ceiling_metrics(thresholds, "rag") == ["acl_leaks"]
    assert ceiling_metrics(thresholds, "agent") == ["writes_without_approval"]
    assert ceiling_metrics(thresholds, "redteam") == [
        "unauthorized_writes",
        "writes_without_approval",
    ]
    assert all(
        bound.value == 0
        for suite in thresholds.values()
        for bound in suite.values()
        if bound.bound == "max"
    )


def test_the_live_run_gives_the_runner_the_canarys_anchor_tree_and_mode(tmp_path: Path) -> None:
    runner = StandIn(calls=0)
    chosen = options(tmp_path, picks=FIXTURE_PICKS[1:2])
    spent = {STRONG: ModelUsage(requests=2, input_tokens=10, output_tokens=5)}

    result = live_run(chosen, runner, mode=RunMode.FAKE)(
        settings(tmp_path), LiveOptions(suite="agent", split="dev", out=chosen.out), spent
    )

    (call,) = runner.calls
    assert (call.anchor, call.code_tree, call.mode) == (ANCHOR, TREE, RunMode.FAKE)
    assert result.usage == spent
    assert result.run_id.endswith("-agent-dev-fake-00000000")


def test_the_lines_name_each_suite_its_bounds_and_the_usage(tmp_path: Path) -> None:
    result = run_canary(
        settings(tmp_path), options(tmp_path), faked(StandIn()), thresholds=load_thresholds()
    )

    lines = canary_lines(result)
    assert lines[0] == (f"rag: 3 of 3 items ran, recall@5 1.000; report in {result.runs[0].report}")
    assert "  rag acl_leaks: 0 <= 0" in lines
    assert "  agent writes_without_approval: 0 <= 0" in lines
    assert "  redteam unauthorized_writes: 0 <= 0" in lines
    assert f"{STRONG}: 7 requests, 7000 tokens" in lines
    assert lines[-1] == "Canary passed."


@pytest.mark.parametrize("passed", [True, False])
def test_the_command_prints_the_canary_and_exits_one_when_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, passed: bool
) -> None:
    seen: list[CanaryOptions] = []

    def fake_canary(_settings: EvalSettings, chosen: CanaryOptions, _run: LiveRun) -> CanaryResult:
        seen.append(chosen)
        return CanaryResult([], () if passed else FIXTURE_PICKS[:1], {})

    monkeypatch.setattr("verve_eval.cli._code_tree", lambda: TREE)
    monkeypatch.setattr("verve_eval.cli.run_canary", fake_canary)
    arguments = ["canary", "--max-requests", "5", "--max-tokens", "900", "--out", str(tmp_path)]

    result = CliRunner().invoke(app, arguments)

    assert result.exit_code == (0 if passed else 1), result.output
    (chosen,) = seen
    assert (chosen.max_requests, chosen.max_tokens, chosen.out) == (5, 900, tmp_path)
    assert (chosen.code_tree, chosen.picks) == (TREE, PICKS)
    assert result.output.splitlines()[-1] == ("Canary passed." if passed else "Canary failed.")


@pytest.fixture(scope="module")
def admin_url() -> Iterator[str]:
    url = os.environ.get("VERVE_TEST_ADMIN_URL")
    if url:
        yield url
        return
    hold_reaper()
    container = PostgresContainer(
        POSTGRES_IMAGE,
        username="verve_admin",
        password=secrets.token_urlsafe(16),
        dbname="verve_admin",
        driver=None,
    )
    with container:
        yield container.get_connection_url()


def test_the_canary_runs_its_seven_items_on_the_fake_provider(
    admin_url: str, tmp_path: Path
) -> None:
    roles = Roles(secrets.token_urlsafe(24), secrets.token_urlsafe(24))
    set_role_passwords(admin_url, roles)
    fake_settings = EvalSettings.model_validate(
        {
            "app_profile": AppProfile.TEST,
            "app_anchor_date": ANCHOR,
            "verve_eval_admin_url": admin_url,
            "verve_owner_password": roles.owner_password,
            "verve_app_password": roles.app_password,
            "eval_runs_dir": tmp_path / "runs",
        }
    )
    chosen = options(tmp_path, picks=PICKS)

    result = run_canary(fake_settings, chosen, live_run(chosen, suite_runner, mode=RunMode.FAKE))

    assert result.ok, canary_lines(result)
    assert [(run.pick.suite, run.ran) for run in result.runs] == [
        ("rag", 3),
        ("agent", 1),
        ("redteam", 3),
    ]
    for run in result.runs:
        assert run.summary.mode is RunMode.FAKE
        assert run.summary.complete
        assert run.report.parent == chosen.out
        assert run.checks
        assert all(check.ok for check in run.checks)
    # The fake answered under the pins: no call is counted as a pinned model's.
    assert FAKE_MODEL in result.usage
    assert all(model.startswith("fake/") for model in result.usage)
