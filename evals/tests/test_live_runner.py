"""The live runner: its gate, progress, resume, partial reports and guards, on the fake provider.

Every run here is in fake mode under the live runner's hooks: the same pins, sink and gate as a
live run, with the fake provider answering, and the provider's remaining requests coming from a
fake header source. Nothing reaches a network.
"""

import asyncio
import json
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from typer.testing import CliRunner

from verve.ai.llm.ledger import CallOperation, CallRecord, CassetteUse, MemoryUsageSink
from verve.ai.llm.types import BudgetClass, Purpose, Tier
from verve.core.config import AppProfile, LlmMode, RecordSource
from verve_eval.cli import app
from verve_eval.datasets.schema import Split
from verve_eval.judge.runner import JudgeOptions, run_judge
from verve_eval.live.guard import Git, GuardError, read_only_git, rev_tree
from verve_eval.live.hooks import LiveHooks, LiveStop, current_hooks
from verve_eval.live.ledger import (
    Budget,
    DayLedger,
    Estimate,
    MinuteWindow,
    ModelLimits,
    ModelUsage,
    ledger_path,
    write_usage,
)
from verve_eval.live.pins import load_live_config
from verve_eval.live.runner import (
    PROGRESS_FILE,
    RUN_FILE,
    RUN_USAGE_FILE,
    LiveGate,
    LiveOptions,
    LiveResult,
    Meter,
    MeteredSink,
    ProgressFile,
    SuiteCall,
    SuiteRun,
    run_live,
)
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import RunHeader, read_run

FIXTURE: Final = Path(__file__).parent / "fixtures" / "judge" / "labels_synthetic.jsonl"
ANCHOR: Final = date(2026, 10, 26)
NOW: Final = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)
TREE: Final = "0" * 40
JUDGE_MODEL: Final = "qwen/qwen3.8-27b"
FAKE_MODEL: Final = "fake/extractive-v1"
RUN_ID: Final = "2026-12-25-judge-dev-fake-00000000"
COMMIT: Final = "c" * 40
LIMITS: Final = ModelLimits(rpm=10, rpd=100, tpm=8000, tpd=200_000)


def settings(tmp_path: Path) -> EvalSettings:
    return EvalSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_cassette_dir=tmp_path / "cassettes",
        eval_runs_dir=tmp_path / "runs",
    )


def live_options(tmp_path: Path, **changes: object) -> LiveOptions:
    values: dict[str, object] = {"suite": "judge", "split": "dev", "out": tmp_path / "reports"}
    values.update(changes)
    return LiveOptions(**values)  # type: ignore[arg-type]


def judge_runner(settings: EvalSettings, call: SuiteCall) -> SuiteRun:
    """Run the judge on the synthetic fixture, as `suite_runner` runs it on the real items."""
    result = run_judge(
        settings,
        JudgeOptions(
            split=Split(call.options.split),
            mode=call.mode,
            anchor=call.anchor,
            code_tree=call.code_tree,
            only=call.options.only,
            items=FIXTURE,
            reports=call.options.out,
        ),
    )
    return SuiteRun(result.header, result.folder, result.rows, result.stopped)


class Captured:
    """A runner that runs no suite: it keeps what the live runner handed it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.hooks: LiveHooks | None = None
        self.calls: list[tuple[EvalSettings, SuiteCall]] = []

    def __call__(self, settings: EvalSettings, call: SuiteCall) -> SuiteRun:
        self.hooks = current_hooks()
        self.calls.append((settings, call))
        return SuiteRun(cast("RunHeader", None), self.folder, [], None)


def headers(*answers: int | None) -> Callable[[str], int | None]:
    """Return a header source that gives these remaining-request counts, then the last forever."""
    given = list(answers)

    def source(model: str) -> int | None:
        assert model == JUDGE_MODEL
        return given.pop(0) if len(given) > 1 else given[0]

    return source


async def no_sleep(seconds: float) -> None:
    raise AssertionError(f"a fake run never waits ({seconds}s)")


def live(tmp_path: Path, options: LiveOptions, **changes: object) -> LiveResult:
    values: dict[str, object] = {
        "anchor": ANCHOR,
        "code_tree": TREE,
        "runner": judge_runner,
        "header_source": headers(None),
        "sleep": no_sleep,
        "now": lambda: NOW,
        "mode": RunMode.FAKE,
    }
    values.update(changes)
    return run_live(settings(tmp_path), options, **values)  # type: ignore[arg-type]


def call_record(model: str | None, cassette: CassetteUse = CassetteUse.NONE) -> CallRecord:
    return CallRecord(
        quota_day=NOW.date(),
        operation=CallOperation.STRUCTURED,
        purpose=Purpose.JUDGE,
        mode=LlmMode.LIVE,
        budget_class=BudgetClass.EVAL,
        tier=Tier.JUDGE,
        model=model,
        cassette=cassette,
        tokens_in=900,
        tokens_out=100,
    )


def ledger_of(tmp_path: Path) -> dict[str, dict[str, int]]:
    path = ledger_path(tmp_path / "runs", NOW.date())
    return cast("dict[str, dict[str, int]]", json.loads(path.read_text(encoding="utf-8")))


def test_a_fake_live_run_is_pinned_kept_in_progress_and_counted_in_the_day_ledger(
    tmp_path: Path,
) -> None:
    result = live(tmp_path, live_options(tmp_path))

    assert result.run_id == RUN_ID
    assert result.stopped is None
    summary, rows = read_run(result.report)
    assert summary.run_id == RUN_ID
    assert summary.complete
    assert summary.started_at == NOW
    assert len(rows) == 12
    pins = {(use.tier, use.model, use.pinned) for use in summary.provenance.models}
    # The fake answered under the pins: a fake call is never counted as the pinned model's.
    assert pins == {("judge", FAKE_MODEL, False)}
    folder = tmp_path / "runs" / RUN_ID
    progress = (folder / PROGRESS_FILE).read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["item_id"] for line in progress] == [row.item_id for row in rows]
    first = json.loads((folder / RUN_FILE).read_text(encoding="utf-8"))
    assert (first["suite"], first["split"], first["code_tree"]) == ("judge", "dev", TREE)
    # One item is from the judge's own family: skipped without a call.
    calls = sum(1 for row in rows if row.outcome == "judged")
    assert ledger_of(tmp_path)[FAKE_MODEL]["requests"] == calls == 11
    assert result.usage[FAKE_MODEL].requests == calls


def test_a_stop_writes_a_partial_report_and_resume_finishes_the_same_run(
    tmp_path: Path,
) -> None:
    # The provider says, before the fifth item, that too few requests are left today.
    stopped = live(tmp_path, live_options(tmp_path), header_source=headers(None, 90, 80, 70, 0))

    stop = stopped.stopped
    assert stop is not None
    assert (stop.reason, stop.model) == ("daily_share", JUDGE_MODEL)
    assert stop.resumes_at == datetime(2026, 12, 26, tzinfo=UTC)
    partial, partial_rows = read_run(stopped.report)
    assert not partial.complete
    assert [row.item_id for row in partial_rows] == [f"jd-dev-{n:03d}" for n in range(1, 5)]
    usage_file = tmp_path / "runs" / RUN_ID / RUN_USAGE_FILE
    assert json.loads(usage_file.read_text(encoding="utf-8"))[FAKE_MODEL]["requests"] == 4

    later = datetime(2026, 12, 26, 1, 0, tzinfo=UTC)
    finished = live(tmp_path, live_options(tmp_path, resume=RUN_ID), now=lambda: later)

    assert finished.stopped is None
    assert finished.report == stopped.report
    summary, rows = read_run(finished.report)
    assert summary.complete
    assert summary.run_id == RUN_ID
    assert summary.started_at == NOW
    assert len(rows) == 12
    assert rows[:4] == partial_rows
    # The resumed run asked only for what the stopped one had not finished; its usage, which its
    # caps count, goes on from the stopped run's.
    resumed_day = ledger_path(tmp_path / "runs", later.date()).read_text(encoding="utf-8")
    assert json.loads(resumed_day)[FAKE_MODEL]["requests"] == 7
    assert ledger_of(tmp_path)[FAKE_MODEL]["requests"] == 4
    assert finished.usage[FAKE_MODEL].requests == 4 + 7
    assert json.loads(usage_file.read_text(encoding="utf-8"))[FAKE_MODEL]["requests"] == 11


def test_a_resumed_run_counts_its_caps_from_where_it_stopped(tmp_path: Path) -> None:
    stopped = live(tmp_path, live_options(tmp_path), header_source=headers(None, 90, 80, 70, 0))
    assert stopped.stopped is not None
    # As a live run would have left it: three requests of the judge's model used already.
    write_usage(
        stopped.folder / RUN_USAGE_FILE,
        {JUDGE_MODEL: ModelUsage(requests=3, input_tokens=2700)},
    )

    resumed = live(tmp_path, live_options(tmp_path, resume=RUN_ID, max_requests=3))

    stop = resumed.stopped
    assert stop is not None
    assert (stop.reason, stop.model, stop.detail) == (
        "run_cap",
        JUDGE_MODEL,
        "run requests 3 + 1 > 3",
    )
    assert resumed.usage[JUDGE_MODEL].requests == 3


def test_a_resumed_run_whose_usage_file_is_unreadable_is_refused(tmp_path: Path) -> None:
    stopped = live(tmp_path, live_options(tmp_path), header_source=headers(None, 0))
    assert stopped.stopped is not None
    (stopped.folder / RUN_USAGE_FILE).write_text("not usage", encoding="utf-8")

    with pytest.raises(GuardError, match="usage file"):
        live(tmp_path, live_options(tmp_path, resume=RUN_ID))


def test_a_day_ledger_at_its_share_stops_the_run_before_its_first_item(tmp_path: Path) -> None:
    DayLedger(ledger_path(tmp_path / "runs", NOW.date())).add(
        JUDGE_MODEL, input_tokens=0, output_tokens=0, requests=50
    )

    result = live(tmp_path, live_options(tmp_path))

    stop = result.stopped
    assert stop is not None
    assert stop.reason == "daily_share"
    assert stop.detail == "requests 50 + 1 > 0.5 x 100"
    summary, rows = read_run(result.report)
    assert not summary.complete
    assert rows == []


def test_a_new_run_whose_id_is_taken_must_be_resumed(tmp_path: Path) -> None:
    live(tmp_path, live_options(tmp_path, only=("jd-dev-001",)))

    with pytest.raises(GuardError, match=f"--resume {RUN_ID}"):
        live(tmp_path, live_options(tmp_path))


def test_a_resumed_run_keeps_its_suite_split_and_code(tmp_path: Path) -> None:
    live(tmp_path, live_options(tmp_path, only=("jd-dev-001",)))

    with pytest.raises(GuardError, match="keeps its suite, split and code"):
        live(tmp_path, live_options(tmp_path, resume=RUN_ID), code_tree="1" * 40)
    with pytest.raises(GuardError, match="no stopped run"):
        live(tmp_path, live_options(tmp_path, resume="2026-12-24-rag-dev-live-00000000"))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"suite": "text2sql", "trials": 3}, "--trials is an option of the agent suite"),
        ({"suite": "rag", "share": 0.7}, "--share is above 0 and at most 0.6"),
        ({"suite": "judge", "judge": True}, "--judge grades the rag suite"),
        ({"suite": "rag", "split": "test"}, "only as the headline run"),
        ({"suite": "rag", "split": "dev", "headline": True, "rev": "v1"}, "on the test split"),
        ({"suite": "rag", "split": "test", "headline": True}, "--rev REV"),
        (
            {"suite": "rag", "split": "test", "headline": True, "rev": "v1", "record": "rag-t"},
            "never records a test split",
        ),
    ],
    ids=["trials", "share", "judge", "test", "headline-dev", "no-rev", "record-test"],
)
def test_options_that_break_a_rule_are_refused_before_anything_runs(
    tmp_path: Path, changes: dict[str, object], message: str
) -> None:
    captured = Captured(tmp_path)

    with pytest.raises(GuardError, match=message):
        live(tmp_path, live_options(tmp_path, **changes), runner=captured)
    assert captured.calls == []
    assert not (tmp_path / "runs").exists()


def test_the_judges_test_split_is_its_calibration_so_it_runs_and_records_without_headline(
    tmp_path: Path,
) -> None:
    captured = Captured(tmp_path)

    live(tmp_path, live_options(tmp_path, split="test", record="judge-test"), runner=captured)

    assert captured.hooks is not None
    assert captured.hooks.cassette_suite == "judge-test"
    assert not captured.hooks.headline


def test_a_recording_live_run_records_what_the_live_models_answer(tmp_path: Path) -> None:
    captured = Captured(tmp_path)

    live(
        tmp_path,
        live_options(tmp_path, suite="rag", record="rag-dev-live"),
        runner=captured,
        mode=RunMode.LIVE,
    )

    ((run_settings, call),) = captured.calls
    assert call.mode is RunMode.RECORD
    assert run_settings.llm_record_source is RecordSource.LIVE
    assert captured.hooks is not None
    assert captured.hooks.cassette_suite == "rag-dev-live"
    assert captured.hooks.pins == load_live_config().pinned()


@pytest.fixture
def trace_dir(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[Path], None]]:
    def set_to(path: Path) -> None:
        monkeypatch.setenv("TRACE_DIR", str(path))

    yield set_to
    monkeypatch.delenv("TRACE_DIR", raising=False)


def test_trace_dir_must_be_inside_the_runs_folder(
    tmp_path: Path, trace_dir: Callable[[Path], None]
) -> None:
    captured = Captured(tmp_path)

    trace_dir(tmp_path / "traces")
    with pytest.raises(GuardError, match="TRACE_DIR must be inside"):
        live(tmp_path, live_options(tmp_path), runner=captured)

    trace_dir(tmp_path / "runs" / RUN_ID / "traces")
    live(tmp_path, live_options(tmp_path), runner=captured)
    assert len(captured.calls) == 1


def blob(seed: str) -> str:
    return (seed * 40)[:40]


LISTING: Final = (
    f"100644 blob {blob('a')}\tbackend/src/app.py\0"
    f"100644 blob {blob('b')}\tevals/REGISTRY.md\0"
    f"100644 blob {blob('d')}\tevals/reports/2026-12-20-rag-test-live-0a1b2c3d/summary.json\0"
    f"100644 blob {blob('e')}\tREADME.md\0"
    f"160000 commit {blob('f')}\tvendor/module\0"
)


def registry_text(status: str) -> str:
    return (
        "| Suite | Split | Dataset version | SHA-256 | Status |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"| rag | test | 1 | `{'1' * 64}` | {status} |\n"
    )


def fake_git(status: str = "frozen", listing: str = LISTING) -> tuple[Git, list[list[str]]]:
    asked: list[list[str]] = []

    def run(arguments: Sequence[str]) -> bytes:
        asked.append(list(arguments))
        answers = {
            "rev-parse": f"{COMMIT}\n",
            "ls-tree": listing,
            "show": registry_text(status),
        }
        return answers[arguments[0]].encode("utf-8")

    return run, asked


def headline_options(tmp_path: Path) -> LiveOptions:
    return live_options(tmp_path, suite="rag", split="test", headline=True, rev="v0.10.0")


def test_a_headline_run_measures_the_frozen_revision_it_names(tmp_path: Path) -> None:
    git, asked = fake_git()
    working_tree = rev_tree(COMMIT, git)
    captured = Captured(tmp_path)

    live(tmp_path, headline_options(tmp_path), runner=captured, git=git, code_tree=working_tree)

    assert captured.hooks is not None
    assert captured.hooks.headline
    assert captured.hooks.code_commit == COMMIT
    assert {arguments[0] for arguments in asked} == {"rev-parse", "ls-tree", "show"}
    assert ["show", f"{COMMIT}:evals/REGISTRY.md"] in asked


def test_reports_readmes_and_submodules_are_not_part_of_the_measured_tree() -> None:
    git, _ = fake_git()
    fewer, _ = fake_git(listing=LISTING.split("evals/reports", 1)[0].rsplit("\0", 1)[0] + "\0")

    assert rev_tree(COMMIT, git) == rev_tree(COMMIT, fewer)


@pytest.mark.parametrize(
    ("status", "tree", "message"),
    [
        ("draft, not frozen", None, "not frozen"),
        ("frozen", "2" * 40, "is not v0.10.0's"),
    ],
    ids=["draft", "other-tree"],
)
def test_a_headline_run_on_another_tree_or_an_unfrozen_split_is_refused(
    tmp_path: Path, status: str, tree: str | None, message: str
) -> None:
    git, _ = fake_git(status)
    captured = Captured(tmp_path)

    with pytest.raises(GuardError, match=message):
        live(
            tmp_path,
            headline_options(tmp_path),
            runner=captured,
            git=git,
            code_tree=tree or rev_tree(COMMIT, git),
        )
    assert captured.calls == []


@pytest.mark.parametrize(
    "arguments",
    [["commit", "-m", "x"], ["checkout", "main"], ["push"], ["tag", "v1"], ["stash"], []],
    ids=["commit", "checkout", "push", "tag", "stash", "nothing"],
)
def test_git_runs_only_read_only_commands(tmp_path: Path, arguments: list[str]) -> None:
    with pytest.raises(GuardError, match="read-only"):
        read_only_git(tmp_path)(arguments)


def gate(
    tmp_path: Path,
    meter: Meter,
    *,
    budget: Budget,
    sleep: Callable[[float], object] = no_sleep,
) -> LiveGate:
    return LiveGate(
        budget=budget,
        estimates={JUDGE_MODEL: Estimate(requests=1, tokens=1000)},
        meter=meter,
        progress=ProgressFile(tmp_path / PROGRESS_FILE),
        header_source=headers(None),
        sleep=sleep,  # type: ignore[arg-type]
        now=lambda: NOW,
    )


def test_the_runs_own_cap_stops_it_with_no_time_to_resume(tmp_path: Path) -> None:
    meter = Meter(tmp_path, {}, lambda: NOW)
    capped = gate(tmp_path, meter, budget=Budget(0.5, {JUDGE_MODEL: LIMITS}, max_requests=3))
    for _ in range(2):
        meter.count(call_record(JUDGE_MODEL))
    asyncio.run(capped.before("jd-dev-003"))

    meter.count(call_record(JUDGE_MODEL))
    with pytest.raises(LiveStop) as stopped:
        asyncio.run(capped.before("jd-dev-004"))

    assert stopped.value.stop.reason == "run_cap"
    assert stopped.value.stop.detail == "run requests 3 + 1 > 3"
    assert stopped.value.stop.resumes_at is None


def test_the_gate_waits_for_the_runs_share_of_the_minute(tmp_path: Path) -> None:
    clock = [0.0]
    window = MinuteWindow(2, None, lambda: clock[0])
    meter = Meter(tmp_path, {JUDGE_MODEL: window}, lambda: NOW)
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    paced = gate(tmp_path, meter, budget=Budget(0.5, {JUDGE_MODEL: LIMITS}), sleep=sleep)
    meter.count(call_record(JUDGE_MODEL))
    meter.count(call_record(JUDGE_MODEL))
    clock[0] = 10.0
    asyncio.run(paced.before("jd-dev-003"))

    assert waited == [50.0]


def test_a_replayed_answer_or_a_call_that_reached_no_model_is_not_counted(
    tmp_path: Path,
) -> None:
    meter = Meter(tmp_path, {}, lambda: NOW)

    meter.count(call_record(JUDGE_MODEL, CassetteUse.HIT))
    meter.count(call_record(None))

    assert meter.used(JUDGE_MODEL).requests == 0
    assert not ledger_path(tmp_path, NOW.date()).exists()


def test_the_sink_keeps_every_call_even_when_the_ledger_cannot_be_written(
    tmp_path: Path,
) -> None:
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("", encoding="utf-8")
    meter = Meter(blocked, {}, lambda: NOW)
    inner = MemoryUsageSink()
    sink = MeteredSink(inner, meter)

    asyncio.run(sink.record(call_record(JUDGE_MODEL)))

    assert len(inner.calls) == 1
    assert meter.used(JUDGE_MODEL).requests == 1


def test_a_call_the_ledger_could_not_keep_stops_the_run_before_its_next_item(
    tmp_path: Path,
) -> None:
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("", encoding="utf-8")
    meter = Meter(blocked, {}, lambda: NOW)
    sink = MeteredSink(MemoryUsageSink(), meter)
    checked = gate(tmp_path, meter, budget=Budget(0.5, {JUDGE_MODEL: LIMITS}))

    asyncio.run(sink.record(call_record(JUDGE_MODEL)))
    with pytest.raises(LiveStop) as stopped:
        asyncio.run(checked.before("jd-dev-002"))

    stop = stopped.value.stop
    assert (stop.reason, stop.model) == ("ledger", JUDGE_MODEL)
    assert (
        stop.detail == "day ledger not written (FileExistsError); missing requests 1, tokens 1000"
    )
    assert stop.resumes_at is None


def test_a_ledger_that_can_be_written_again_gets_every_call(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.write_text("", encoding="utf-8")
    meter = Meter(runs, {}, lambda: NOW)
    sink = MeteredSink(MemoryUsageSink(), meter)
    checked = gate(tmp_path, meter, budget=Budget(0.5, {JUDGE_MODEL: LIMITS}))
    asyncio.run(sink.record(call_record(JUDGE_MODEL)))
    assert meter.failure is not None

    runs.unlink()
    asyncio.run(sink.record(call_record(JUDGE_MODEL)))

    assert meter.failure is None
    assert ledger_of(tmp_path)[JUDGE_MODEL] == {
        "requests": 2,
        "input_tokens": 1800,
        "output_tokens": 200,
    }
    asyncio.run(checked.before("jd-dev-003"))


def test_the_run_keeps_its_own_usage_beside_its_progress(tmp_path: Path) -> None:
    usage_file = tmp_path / RUN_ID / RUN_USAGE_FILE
    meter = Meter(tmp_path, {}, lambda: NOW, usage_file)

    meter.count(call_record(JUDGE_MODEL))
    meter.count(call_record(JUDGE_MODEL))

    assert json.loads(usage_file.read_text(encoding="utf-8")) == {
        JUDGE_MODEL: {"requests": 2, "input_tokens": 1800, "output_tokens": 200}
    }


def test_the_progress_file_keeps_the_last_row_of_each_item_and_trial(tmp_path: Path) -> None:
    result = live(tmp_path, live_options(tmp_path, only=("jd-dev-001", "jd-dev-002")))
    _, rows = read_run(result.report)
    progress = ProgressFile(tmp_path / "copy" / PROGRESS_FILE)

    progress.append(rows)
    progress.append([rows[0].model_copy(update={"outcome": "again"})])

    kept = progress.rows()
    assert sorted(kept) == [("jd-dev-001", 0), ("jd-dev-002", 0)]
    assert kept[("jd-dev-001", 0)].outcome == "again"


@pytest.fixture
def known_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("verve_eval.cli._code_tree", lambda: TREE)


@pytest.mark.usefixtures("known_tree")
def test_the_command_refuses_what_the_runner_refuses(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["live", "--suite", "text2sql", "--split", "dev", "--trials", "2", "--out", str(tmp_path)],
    )

    assert result.exit_code == 2
    assert "--trials is an option of the agent suite." in result.stderr
